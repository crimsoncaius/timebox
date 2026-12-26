@preconcurrency import AVFoundation
import Foundation
import Observation
@preconcurrency import Speech
import SwiftUI
import TimeboxCore

/// The audio tap is serial and runs off the main actor. Only meter samples and
/// bounded, in-memory PCM chunks cross to the UI.
final class VoiceTap: @unchecked Sendable {
    private let converter: AVAudioConverter?
    private let speech: SFSpeechAudioBufferRecognitionRequest?
    private let cloud: Bool
    private let report: @Sendable (Float, Data) -> Void

    init(format: AVAudioFormat, speech: SFSpeechAudioBufferRecognitionRequest?, cloud: Bool,
         report: @escaping @Sendable (Float, Data) -> Void) {
        self.speech = speech
        self.cloud = cloud
        self.report = report
        let target = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: 16_000, channels: 1, interleaved: false)!
        converter = cloud ? AVAudioConverter(from: format, to: target) : nil
    }

    private final class Input: @unchecked Sendable {
        var buffer: AVAudioPCMBuffer?
        init(_ buffer: AVAudioPCMBuffer) { self.buffer = buffer }
        func take(_ status: UnsafeMutablePointer<AVAudioConverterInputStatus>) -> AVAudioBuffer? {
            status.pointee = buffer == nil ? .noDataNow : .haveData
            defer { buffer = nil }
            return buffer
        }
    }

    func receive(_ buffer: AVAudioPCMBuffer) {
        speech?.append(buffer)
        guard let samples = buffer.floatChannelData?[0], buffer.frameLength > 0 else { return }
        let count = Int(buffer.frameLength)
        var total: Float = 0
        for i in 0..<count { total += samples[i] * samples[i] }
        let rms = sqrt(total / Float(count))
        var pcm = Data()
        if cloud, let converter {
            let input = Input(buffer)
            let frames = ceil(Double(count) * 16_000 / buffer.format.sampleRate) + 16
            if let output = AVAudioPCMBuffer(pcmFormat: converter.outputFormat, frameCapacity: UInt32(frames)) {
                var error: NSError?
                let status = converter.convert(to: output, error: &error) { _, status in input.take(status) }
                if status != .error, let channel = output.int16ChannelData?[0] {
                    pcm = Data(bytes: channel, count: Int(output.frameLength) * 2)
                }
            }
        }
        report(rms, pcm)
    }

    nonisolated static func install(_ tap: VoiceTap, on input: AVAudioInputNode, format: AVAudioFormat) {
        input.installTap(onBus: 0, bufferSize: 1024, format: format) { buffer, _ in tap.receive(buffer) }
    }
}

@Observable @MainActor
final class SpeechRecorder {
    enum State {
        case ready, permission, listening, finishing

        func interrupted(by phase: ScenePhase) -> Bool {
            switch self {
            case .ready: false
            case .permission: phase == .background
            case .listening, .finishing: phase != .active
            }
        }
    }

    struct Permissions {
        var phase: @MainActor () -> ScenePhase = {
            let app = UIApplication.shared
            guard app.isProtectedDataAvailable, app.applicationState != .background else { return .background }
            return app.applicationState == .active ? .active : .inactive
        }
        var microphone: @MainActor () async -> Bool = {
            #if TIMEBOX_DEV && targetEnvironment(simulator)
            if QuickTrackingLaunch.deniedMicrophoneTest { return false }
            #endif
            return await AVAudioApplication.requestRecordPermission()
        }
        var speech: @MainActor () async -> SFSpeechRecognizerAuthorizationStatus = {
            await withCheckedContinuation { continuation in
                SFSpeechRecognizer.requestAuthorization { @Sendable status in continuation.resume(returning: status) }
            }
        }
    }

    private let permissions: Permissions
    @ObservationIgnored private var activation: CheckedContinuation<Void, Never>?

    init(permissions: Permissions = Permissions()) { self.permissions = permissions }

    private(set) var state: State = .ready
    private(set) var levels = [Float]()
    private(set) var needsSettings = false
    var message: String?
    var usedFallback = false
    var active: Bool { state != .ready }

    @ObservationIgnored private lazy var engine = AVAudioEngine()
    @ObservationIgnored private var installed = false
    @ObservationIgnored private var audioActive = false
    @ObservationIgnored private var recognizer: SFSpeechRecognizer?
    @ObservationIgnored private var recognition: SFSpeechRecognitionTask?
    @ObservationIgnored private var input: SFSpeechAudioBufferRecognitionRequest?
    @ObservationIgnored private var work: Task<Void, Never>?
    @ObservationIgnored private var generation = UUID()
    @ObservationIgnored private var pcm = Data()
    @ObservationIgnored private var began = Date()
    @ObservationIgnored private var lastSound: Date?
    @ObservationIgnored private var lastLevel = Date.distantPast
    @ObservationIgnored private var readings: [VoicePolicy.Reading] = []
    @ObservationIgnored private var retainAudio: ((Data) -> Bool)?
    @ObservationIgnored private var result: ((Result<String, TrackingError>) -> Void)?
    @ObservationIgnored private var hints = [String]()
    @ObservationIgnored private var cloud = false
    @ObservationIgnored private var account: ActiveAccount?
    @ObservationIgnored private var checkCommand = false

    // iOS may deliver a permission response before its alert has dismissed.
    // Keep the same capture pending only through that inactive transition.
    private func awaitForeground(_ run: UUID) async -> Bool {
        guard run == generation else { return false }
        while permissions.phase() == .inactive {
            await withCheckedContinuation { activation = $0 }
            guard run == generation else { return false }
        }
        return checkForeground(run)
    }

    private func checkForeground(_ run: UUID) -> Bool {
        guard run == generation else { return false }
        guard account?.canCapture == true else {
            cancel()
            return false
        }
        guard permissions.phase() == .active else {
            interrupted()
            return false
        }
        return true
    }

    private func wakePermissionCheck() {
        let waiting = activation
        activation = nil
        waiting?.resume()
    }

    func sceneChanged(_ phase: ScenePhase) {
        if phase == .active { wakePermissionCheck() }
        else if state.interrupted(by: phase) { interrupted() }
    }

    func start(account: ActiveAccount, cloud: Bool, hints: [String], checkCommand: Bool,
               retainAudio: ((Data) -> Bool)? = nil, result: @escaping (Result<String, TrackingError>) -> Void) {
        cancel()
        guard account.canCapture else { return }
        self.account = account
        self.cloud = cloud
        self.hints = hints
        self.checkCommand = checkCommand
        self.result = result
        self.retainAudio = retainAudio
        let run = generation
        state = .permission
        work = Task { [self] in
            guard await awaitForeground(run) else { return }
            let allowed = await permissions.microphone()
            guard await awaitForeground(run) else { return }
            guard allowed else {
                fail("Microphone access is off. Type the request or allow access in Settings.", run: run, settings: true)
                return
            }
            let access = await permissions.speech()
            guard await awaitForeground(run) else { return }
            if access == .authorized, let recognizer = SFSpeechRecognizer(locale: Locale(identifier: "en-US")),
               recognizer.isAvailable,
               !cloud || recognizer.supportsOnDeviceRecognition {
                self.recognizer = recognizer
                let request = SFSpeechAudioBufferRecognitionRequest()
                request.requiresOnDeviceRecognition = recognizer.supportsOnDeviceRecognition
                request.shouldReportPartialResults = false
                request.contextualStrings = hints
                input = request
                recognition = recognizer.recognitionTask(with: request) { @Sendable [weak self] result, error in
                    let alternatives = result?.isFinal == true ? result?.transcriptions.prefix(5).map { text in
                        let scores = text.segments.map(\.confidence).filter { $0 > 0 }
                        return VoicePolicy.Reading(text: text.formattedString,
                                                  confidence: scores.isEmpty ? nil : scores.reduce(0, +) / Float(scores.count))
                    } : nil
                    let failed = error != nil
                    Task { @MainActor in
                        guard let self, run == self.generation else { return }
                        if let alternatives { self.readings = alternatives }
                        if self.state == .listening, alternatives != nil || (failed && !self.cloud) { self.finish() }
                    }
                }
            } else if !cloud {
                fail("Speech recognition is unavailable. Type the request or check Speech Recognition in Settings.",
                     run: run, settings: access == .denied)
                return
            }
            do {
                let audio = AVAudioSession.sharedInstance()
                try audio.setCategory(.record, mode: .measurement)
                try audio.setActive(true)
                audioActive = true
                let node = engine.inputNode
                let format = node.outputFormat(forBus: 0)
                guard format.sampleRate > 0 && format.channelCount > 0 else { throw URLError(.cannotOpenFile) }
                let tap = VoiceTap(format: format, speech: input, cloud: cloud) { [weak self] meter, chunk in
                    Task { @MainActor in self?.append(meter, chunk, run: run) }
                }
                VoiceTap.install(tap, on: node, format: format)
                installed = true
                began = .now
                try engine.start()
                state = .listening
                while run == generation, state == .listening {
                    try await Task.sleep(for: .milliseconds(100))
                    let now = Date.now
                    if now.timeIntervalSince(began) >= 30 {
                        fail("Recording reached 30 seconds. Try a shorter request.", run: run)
                    } else if let lastSound, now.timeIntervalSince(lastSound) >= 2 {
                        finish()
                    } else if lastSound == nil && now.timeIntervalSince(began) > 7 {
                        fail("No speech heard. Try again or type the request.", run: run)
                    }
                }
            } catch is CancellationError {
            } catch { fail("The microphone isn’t available. Try again or type the request.", run: run) }
        }
    }

    private func append(_ level: Float, _ chunk: Data, run: UUID) {
        guard run == generation, state == .listening else { return }
        if pcm.count + chunk.count >= VoicePolicy.maximumBytes {
            fail("Recording reached 30 seconds. Try a shorter request.", run: run)
            return
        }
        pcm.append(chunk)
        if level > 0.008 { lastSound = .now }
        if Date.now.timeIntervalSince(lastLevel) >= 0.06 {
            lastLevel = .now
            levels = Array((levels + [min(1, level * 12)]).suffix(34))
        }
    }

    func finish() {
        guard state == .listening, checkForeground(generation) else { return }
        let run = generation
        if Date.now.timeIntervalSince(began) >= 30 {
            fail("Recording reached 30 seconds. Try a shorter request.", run: run)
            return
        }
        state = .finishing
        stopAudio()
        work?.cancel()
        work = Task { [self] in
            guard checkForeground(run) else { return }
            let recording = pcm
            var remote: String?
            if cloud, !pcm.isEmpty, let account {
                let request = try? VoicePolicy.transcription(pcm: pcm, hints: hints)
                pcm = Data()
                if let request, let bytes = try? await account.data(request) {
                    remote = (try? JSONDecoder().decode(JSON.self, from: bytes))?["text"].string
                }
            }
            for _ in 0..<30 where run == generation && readings.isEmpty && input != nil {
                try? await Task.sleep(for: .milliseconds(100))
            }
            guard !Task.isCancelled, checkForeground(run) else { return }
            if remote?.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty == true { remote = nil }
            let best = remote ?? VoicePolicy.preferred(readings, hints: hints)
            guard let text = best?.trimmingCharacters(in: .whitespacesAndNewlines),
                  !text.isEmpty, text.unicodeScalars.count <= 4000 else {
                if cloud, best == nil, !recording.isEmpty, retainAudio?(recording) == true {
                    fail(LocalCommands.recording, run: run)
                } else { fail("No usable speech. Repeat the request or type it.", run: run) }
                return
            }
            if checkCommand, let conflict = VoicePolicy.conflict(text, alternatives: readings, cloud: remote != nil) {
                fail(conflict, run: run)
                return
            }
            let output = result
            cancel()
            usedFallback = cloud && remote == nil
            output?(.success(text))
        }
    }

    func interrupted() {
        if active { fail("Recording interrupted. Repeat the request or type it.", run: generation) }
    }

    private func fail(_ text: String, run: UUID, settings: Bool = false) {
        guard run == generation else { return }
        let output = result
        cancel()
        needsSettings = settings
        message = text
        output?(.failure(TrackingError(text)))
    }

    private func stopAudio() {
        if installed {
            engine.inputNode.removeTap(onBus: 0)
            installed = false
        }
        engine.stop()
        input?.endAudio()
        try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
        audioActive = false
    }

    func cancel() {
        generation = UUID()
        work?.cancel()
        work = nil
        wakePermissionCheck()
        if installed || audioActive { stopAudio() }
        recognition?.cancel()
        recognition = nil
        recognizer = nil
        input = nil
        result = nil
        retainAudio = nil
        lastSound = nil
        levels = []
        pcm = Data()
        readings = []
        hints = []
        account = nil
        needsSettings = false
        message = nil
        usedFallback = false
        state = .ready
    }
}
