import AVFoundation
import Foundation
import Speech
import SwiftUI
import Synchronization
import Testing
import TimeboxCore
@testable import Timebox

private final class QuickFixture: AuthenticatedAccountFixture, @unchecked Sendable {
    struct State: Sendable {
        var requests = [JSON]()
        var messages = [JSON]()
        var operations = [JSON]()
        var reports = [JSON]()
        var retainedTranscriptions = 0
        var offline = false
        var interrupted = false
        var changed = false
        var dismissals = [String]()
        var habitUndos = [String]()
        var typeChanges = [JSON]()
        var savedType: Int?
        var losesTypeReply = false
        var offlineAfterType = false

        func snapshot() -> JSON {
            var value: JSON = [
                "protocol": "activity-online-v1", "reporting_timezone": "Asia/Singapore",
                "full_snapshot": true, "cursor": 0, "offline_ready": true, "start_history_ready": true,
                "server_at": TrackingTime.stamp(QuickFixture.now), "records": [],
                "task_types": [["id": 7, "name": "Reading"]]
            ]
            if let command = operations.first, let id = command["operation_id"].string {
                value["cursor"] = savedType == nil ? 1 : 2
                value["records"] = [["id": 42, "task_type_id": .int(savedType ?? 7), "start_at": command["effective"]["at"]]]
                value["provenance"]["42"] = .string(id)
                value["operation_outcomes"][id] = ["outcome": "applied", "device_id": command["device_id"]]
                value["acknowledgement"] = ["outcome": "applied", "operation_id": .string(id)]
            } else if changed {
                value["cursor"] = 1
                value["records"] = [["id": 11, "task_type_id": 7, "name": "Other",
                                     "start_at": TrackingTime.stamp(QuickFixture.now.addingTimeInterval(-10))]]
            }
            return value
        }
    }

    static let now = Date(timeIntervalSince1970: 1_798_000_000)
    static let state = Mutex(State())

    override func receive(_ url: URL, body: JSON) {
        switch url.path {
        case "/activity":
            if Self.state.withLock({ $0.offline }) { return respond(["detail": "Offline"], 503) }
            respond(Self.state.withLock { $0.snapshot() })
        case "/assistant/current", "/assistant/conversations":
            respond(["conversation_id": .string(UUID().uuidString), "capabilities": body["capabilities"]])
        case let path where path.hasSuffix("/messages"):
            Self.state.withLock { $0.messages.append(body) }
            var stream = Data()
            for (index, kind) in ["started", "text_delta", "completed"].enumerated() {
                let payload: JSON = ["sequence": .int(index + 1), "run_id": body["run_id"], "text": "Answered"]
                stream.append(Data("event: \(kind)\ndata: ".utf8))
                stream.append((try? JSONEncoder().encode(payload)) ?? Data())
                stream.append(Data("\n\n".utf8))
            }
            send(200, stream, type: "text/event-stream")
        case let path where path.hasSuffix("/ack"):
            respond([:])
        case "/assistant/transcribe":
            guard request.httpMethod == "POST", request.value(forHTTPHeaderField: "X-API-Key") == nil,
                  body["pcm"] == "AQIDBA==" else { return respond([:], 400) }
            if body["retained"] == true {
                guard body["hints"] == [] else { return respond([:], 400) }
                let offline = Self.state.withLock { state in
                    state.retainedTranscriptions += 1
                    return state.offline
                }
                if offline { return respond([:], 503) }
            } else if body != ["pcm": "AQIDBA==", "hints": ["Timebox"]] {
                return respond([:], 400)
            }
            respond(["text": "Start reading"])
        case "/assistant/quick-tracking":
            guard request.value(forHTTPHeaderField: "X-Timebox-Voice-Assistant") == "true",
                  body["ambient_v1"] == true, body["allow_assistant"] == true,
                  !body["device_id"].isNull, !body["attempt_id"].isNull else { return respond([:], 422) }
            Self.state.withLock { $0.requests.append(body) }
            var response: JSON = ["request_id": body["request_id"], "question": body["message"]]
            if body["message"] == "Plan the day" {
                response["assistant"] = true
                response["message"] = "Continue in Assistant."
            } else if body["message"] == "I meditated" && body["quick_habits_v1"] == true {
                response["action"] = "habit_tick"
                response["message"] = "Ticked Meditation for today."
                response["habit_result"] = [
                    "status": "recorded",
                    "label": "Meditation",
                    "date": "2026-12-21",
                    "action": "tick",
                    "undo_available": true,
                ]
            } else if body["message"] == "I meditated" {
                response["assistant"] = true
                response["destination"] = "habits"
                response["message"] = "Continue in Assistant."
            } else if body["message"] == "I did reading" && body["quick_habits_v1"] == true {
                response["message"] = "Reading is already Met on Mon 21 Dec."
                response["habit_result"] = [
                    "status": "noop",
                    "label": "Reading",
                    "date": "2026-12-21",
                    "action": "tick",
                    "undo_available": false,
                ]
            } else {
                let live = body["message"] == "Start reading now"
                response["action"] = "track"
                response["task_type_id"] = 7
                response["timing"] = live ? "now" : "extract"
                response["timezone"] = "Asia/Singapore"
                response["received_at"] = body["reference_at"]
                response["effective_at"] = live ? body["reference_at"] : TrackingTime.stamp(Self.now.addingTimeInterval(-60))
                response["retry_window_seconds"] = 900
            }
            respond(response)
        case let path where path.hasPrefix("/assistant/quick-tracking/") && path.hasSuffix("/type"):
            let lost = Self.state.withLock { state -> Bool in
                state.typeChanges.append(body)
                state.savedType = body["task_type_id"].int
                state.offline = state.offlineAfterType
                return state.losesTypeReply
            }
            if lost { return respond(["detail": "Lost reply"], 504) }
            respond(["record": ["task_type_id": body["task_type_id"], "end_at": .null]])
        case let path where path.hasPrefix("/assistant/quick-tracking/") && path.hasSuffix("/undo"):
            Self.state.withLock { $0.habitUndos.append(path) }
            respond(["status": "undone", "message": "Habit tick undone."])
        case "/assistant/quick-failures" where request.httpMethod == "POST":
            Self.state.withLock { $0.reports.append(body) }
            var result = body
            result["dismissed"] = false
            result["retry_window_seconds"] = 900
            respond(result)
        case "/assistant/quick-failures":
            respond(["items": []])
        case let path where path.hasPrefix("/assistant/quick-failures/") && path.hasSuffix("/dismiss"):
            let accepted = Self.state.withLock { state -> Bool in
                if state.interrupted { return false }
                state.dismissals.append(path)
                return true
            }
            if accepted { respond(["dismissed": true]) }
            else { respond([:], 503) }
        case "/activity/commands":
            let snapshot = Self.state.withLock { state -> JSON? in
                state.operations.append(body)
                if state.interrupted { return nil }
                return state.snapshot()
            }
            if let snapshot { respond(snapshot) }
            else { respond(["detail": "Lost reply"], 504) }
        default: respond([:], 404)
        }
    }
}

@MainActor @Suite(.serialized)
struct VoiceSessionTests {
    private func withSession(coldStart: Bool = false, _ body: (VoiceCapture) async throws -> Void) async throws {
        QuickFixture.state.withLock { $0 = .init() }
        let session = await syntheticAccountSession(protocolClass: QuickFixture.self)
        let account = try #require(session.active)
        let storage = try AccountStorage(origin: account.origin, id: account.id)
        defer {
            storage.close()
            try? AccountStorage.erase(origin: account.origin, id: account.id)
            withExtendedLifetime(session) {}
        }
        let planner = try PlannerStore(account: account, storage: storage)
        let tracking = TrackingStore(account: account, storage: storage)
        planner.tracking = tracking
        tracking.planner = planner
        if !coldStart {
            await tracking.refresh()
            try #require(tracking.ready)
        }
        try await body(VoiceCapture(planner: planner, tracking: tracking))
    }

    private func finish(_ capture: VoiceCapture) async throws {
        let deadline = ContinuousClock.now.advanced(by: .seconds(8))
        while capture.busy && ContinuousClock.now < deadline { try await Task.sleep(for: .milliseconds(10)) }
        try #require(!capture.busy)
    }

    private func waitForPermissionStep(_ ready: @MainActor () -> Bool) async throws {
        let deadline = ContinuousClock.now.advanced(by: .seconds(2))
        while !ready() && ContinuousClock.now < deadline { try await Task.sleep(for: .milliseconds(5)) }
        try #require(ready())
    }

    @Test func permissionCallbacksBeforeReactivationResumeOnceAndKeepDenialVisible() async throws {
        let session = await syntheticAccountSession(protocolClass: QuickFixture.self)
        let account = try #require(session.active)
        var phase = ScenePhase.active
        var requests: [String] = []
        var completions = 0
        let recorder = SpeechRecorder(permissions: .init(
            phase: { phase },
            microphone: { requests.append("microphone"); phase = .inactive; return true },
            speech: { requests.append("speech"); phase = .inactive; return .denied }
        ))
        defer { recorder.cancel() }
        recorder.start(account: account, cloud: false, hints: [], checkCommand: true) { _ in completions += 1 }
        try await waitForPermissionStep { !requests.isEmpty }
        recorder.sceneChanged(.inactive)
        #expect(requests == ["microphone"])
        #expect(recorder.state == .permission)
        phase = .active
        recorder.sceneChanged(.active)
        try await waitForPermissionStep { requests.count == 2 }
        #expect(requests == ["microphone", "speech"])
        #expect(recorder.state == .permission && completions == 0)
        phase = .active
        recorder.sceneChanged(.active)
        recorder.sceneChanged(.active)
        try await waitForPermissionStep { completions == 1 }
        #expect(recorder.state == .ready && recorder.needsSettings)
        #expect(recorder.message?.contains("Speech recognition") == true)
    }

    @Test func leavingDuringPermissionCannotStartRecordingOnReturn() async throws {
        let session = await syntheticAccountSession(protocolClass: QuickFixture.self)
        let account = try #require(session.active)
        for background in [false, true] {
            var phase = ScenePhase.active
            var speechRequested = false
            var completions = 0
            let recorder = SpeechRecorder(permissions: .init(
                phase: { phase },
                microphone: { phase = .inactive; return true },
                speech: { speechRequested = true; return .denied }
            ))
            recorder.start(account: account, cloud: false, hints: [], checkCommand: true) { _ in completions += 1 }
            try await waitForPermissionStep { phase == .inactive }
            if background { recorder.sceneChanged(.background) }
            else { recorder.cancel() }
            phase = .active
            recorder.sceneChanged(.active)
            await Task.yield()
            #expect(!speechRequested && !recorder.active)
            #expect(completions == (background ? 1 : 0))
            #expect((recorder.message != nil) == background)
        }
    }

    @Test func overlaysInterruptListeningAndTranscriptionButAllowPermissionAlerts() {
        for state in [SpeechRecorder.State.listening, .finishing] {
            #expect(state.interrupted(by: .inactive))
            #expect(state.interrupted(by: .background))
            #expect(!state.interrupted(by: .active))
        }
        #expect(!SpeechRecorder.State.permission.interrupted(by: .inactive))
        #expect(SpeechRecorder.State.permission.interrupted(by: .background))
        #expect(!SpeechRecorder.State.ready.interrupted(by: .inactive))
    }

    @Test func oldPermissionGrantAndRetainedControlsCannotCaptureForTheNextSignIn() async throws {
        let session = await syntheticAccountSession(protocolClass: QuickFixture.self)
        let account = try #require(session.active)
        let storage = try AccountStorage(origin: account.origin, id: account.id)
        defer { storage.close(); try? AccountStorage.erase(origin: account.origin, id: account.id) }
        let planner = try PlannerStore(account: account, storage: storage)
        let voice = VoiceCapture(planner: planner, tracking: TrackingStore(account: account, storage: storage))
        var phase = ScenePhase.active
        var requests: [String] = []
        var callbacks = 0
        let recorder = SpeechRecorder(permissions: .init(
            phase: { phase },
            microphone: { requests.append("microphone"); phase = .inactive; return true },
            speech: { requests.append("speech"); return .denied }
        ))
        defer { recorder.cancel() }
        func start() {
            recorder.start(account: account, cloud: false, hints: [], checkCommand: true) { _ in callbacks += 1 }
        }

        start()
        try await waitForPermissionStep { phase == .inactive }
        session.signOut()
        await session.signIn(.bob)
        let replacement = try #require(session.active)
        #expect(!account.canCapture && replacement.canCapture)
        phase = .active
        recorder.sceneChanged(.active)
        try await waitForPermissionStep { !recorder.active }
        start()
        #expect(!recorder.active && callbacks == 0)
        #expect(requests == ["microphone"])

        // A delayed view action can still retain the former account's objects.
        voice.submit("Ask Timebox, what is next?")
        voice.submit("Start reading")
        voice.captureFailed(TrackingError("Interrupted"))
        #expect(voice.handoffs.isEmpty && voice.failures.isEmpty && !voice.hasPendingChanges)
        #expect(try storage.read("quick.attempts.v1") == nil)
    }

    @Test func syntheticAudioDrivesTheMeterButOnlyCloudConsentProducesTranscriptionBytes() throws {
        // Generate ten 10 ms chunks without requesting a microphone or running an audio engine.
        let format = try #require(AVAudioFormat(standardFormatWithSampleRate: 48_000, channels: 1))
        let buffer = try #require(AVAudioPCMBuffer(pcmFormat: format, frameCapacity: 480))
        buffer.frameLength = buffer.frameCapacity
        let channel = try #require(buffer.floatChannelData?[0])
        for i in 0..<Int(buffer.frameLength) { channel[i] = (i / 24).isMultiple(of: 2) ? 0.25 : -0.25 }
        for cloud in [false, true] {
            let chunks = Mutex([(Float, Data)]())
            let tap = VoiceTap(format: format, speech: nil, cloud: cloud) { level, pcm in
                chunks.withLock { $0.append((level, pcm)) }
            }
            for _ in 0..<10 { tap.receive(buffer) }
            let captured = chunks.withLock { $0 }
            #expect(captured.map(\.0) == Array(repeating: Float(0.25), count: 10))
            let pcm = captured.reduce(into: Data()) { $0.append($1.1) }
            if cloud {
                // 100 ms at 16 kHz, mono Int16. Allow for the converter's initial latency.
                #expect((2_880...3_200).contains(pcm.count))
                #expect(pcm.contains { $0 != 0 })
                _ = try VoicePolicy.transcription(pcm: pcm, hints: ["Timebox"])
            } else {
                #expect(pcm.isEmpty)
            }
        }
    }

    @Test func syntheticTranscriptionRequiresAValidCaptureAndLiveAccount() async throws {
        let session = await syntheticAccountSession(protocolClass: QuickFixture.self)
        let account = try #require(session.active)
        for invalid in [Data(), Data([1]), Data(count: VoicePolicy.maximumBytes)] {
            #expect(throws: TrackingError.self) { try VoicePolicy.transcription(pcm: invalid, hints: []) }
        }
        let request = try VoicePolicy.transcription(pcm: Data([1, 2, 3, 4]), hints: ["Timebox"])
        let bytes = try await account.data(request)
        #expect(try JSONDecoder().decode(JSON.self, from: bytes)["text"] == "Start reading")
        session.signOut()
        await #expect(throws: CancellationError.self) { try await account.data(request) }
    }

    @Test func retainedVoiceSurvivesOutageAndRequiresConsentAndReview() async throws {
        try await withSession { voice in
            let storage = voice.planner.storage
            let queue = voice.planner.localCommands
            let pcm = Data([1, 2, 3, 4])
            try #require(queue.audio(pcm))
            let id = try #require(queue.rows.keys.first)
            let capture = queue.rows[id]?["capture"]
            QuickFixture.state.withLock { $0.offline = true }
            await queue.transcribe(id, voice: voice)
            let reopened = LocalCommands(storage)
            #expect(reopened.rows[id]?["audio"].string == pcm.base64EncodedString())
            QuickFixture.state.withLock { $0.offline = false }
            voice.cloud = false
            await reopened.transcribe(id, voice: voice)
            #expect(QuickFixture.state.withLock { $0.retainedTranscriptions } == 1)
            voice.cloud = true
            await reopened.transcribe(id, voice: voice)
            let restored = LocalCommands(storage)
            let row = try #require(restored.rows[id])
            #expect(row["audio"].isNull && row["capture"] == capture)
            #expect(row["body"]["run_id"].string == id)
            #expect(row["body"]["message"] == "Start reading" && !row["reason"].isNull)
            #expect(QuickFixture.state.withLock { $0.requests.isEmpty && $0.retainedTranscriptions == 2 })
            restored.remove(id)
            try #require(restored.audio(pcm))
            restored.remove(try #require(restored.rows.keys.first))
            #expect(!LocalCommands(storage).pending)
        }
    }

    @Test func failedClockSyncKeepsWordsWithoutSendingOrRetryingAnUntrustedTime() async throws {
        try await withSession(coldStart: true) { voice in
            QuickFixture.state.withLock { $0.offline = true }
            voice.submit("Start reading now")
            try await finish(voice)
            let log = QuickFixture.state.withLock { $0 }
            #expect(log.requests.isEmpty)
            let failure = try #require(log.reports.last)
            #expect(failure["command"] == "Start reading now")
            #expect(failure["retryable"] == false)
        }
    }

    @Test func firstCommandUsesServerTimeForRequestAndRecovery() async throws {
        try await withSession(coldStart: true) { voice in
            voice.submit("Start reading one minute ago")
            try await finish(voice)
            let log = QuickFixture.state.withLock { $0 }
            let request = try #require(log.requests.first)
            let reference = try #require(TrackingTime.parse(request["reference_at"]))
            #expect(abs(reference.timeIntervalSince(QuickFixture.now)) < 5)
            #expect(log.reports.last?["occurred_at"] == request["reference_at"])
        }
    }

    @Test func retryReusesInterpretationAndLostReceiptReplaysOnlyJournalEntry() async throws {
        try await withSession { first in
            first.submit("Start reading one minute ago")
            try await finish(first)
            let original = try #require(first.preview?.result["request_id"].string)
            first.cancel()
            let voice = VoiceCapture(planner: first.planner, tracking: first.tracking)
            await voice.refreshFailures()
            let pending = try #require(voice.failures.first)
            try #require(voice.canRetry(pending))
            voice.retry(failure: pending)
            try await finish(voice)
            #expect(voice.preview?.result["request_id"].string == original)
            #expect(QuickFixture.state.withLock { $0.operations.isEmpty })
            QuickFixture.state.withLock { $0.interrupted = true }
            voice.confirm()
            try await finish(voice)
            #expect(voice.tracking.hasPendingChanges)
            #expect(!voice.canRetry(pending))
            #expect(voice.pendingRecordings.first?["request_id"].string == original)
            QuickFixture.state.withLock { $0.interrupted = false }
            await voice.refreshFailures()
            let log = QuickFixture.state.withLock { $0 }
            #expect(log.requests.count == 1)
            try #require(log.operations.count >= 2)
            #expect(log.operations.allSatisfy { $0 == log.operations.first })
            #expect(log.operations.first?["operation_id"].string == original)
            #expect(log.operations.first?["quick_tracking_id"].string == original)
            #expect(log.reports.last?["status"] == "recorded")
            #expect(voice.tracking.records.count == 1)
            #expect(voice.pendingRecordings.isEmpty)
            #expect(voice.failures.isEmpty)
        }
    }

    @Test(arguments: ["ambient", "internal", "always", "enabledDuringRequest", "disabledDuringRequest"])
    func liveQuickTrackingUsesAmbientPermissionAndRespectsAlwaysConfirm(_ mode: String) async throws {
        try await withSession { voice in
            let choices = voice.planner.account.reviewPreferences
            if mode == "internal" {
                choices.ambientReviewLater = false
                choices.internalReviewLater = true
            }
            if mode == "always" || mode == "enabledDuringRequest" { choices.alwaysConfirmChanges = true }
            voice.submit("Start reading now")
            if mode == "enabledDuringRequest" || mode == "disabledDuringRequest" {
                choices.alwaysConfirmChanges.toggle()
            }
            try await finish(voice)
            #expect((voice.preview == nil) == (mode == "ambient"))
            #expect(QuickFixture.state.withLock { $0.operations.count } == (mode == "ambient" ? 1 : 0))
        }
    }

    @Test func quickTypeCorrectionDoesNotStartAnotherRecording() async throws {
        try await withSession { voice in
            voice.submit("Start reading now")
            try await finish(voice)
            if voice.preview != nil { voice.confirm(); try await finish(voice) }
            let offer = try #require(voice.typeOffer)
            #expect(voice.status == "Tracking · Reading")
            #expect(offer.label == "Change type")
            try await voice.changeType(["id": 8, "name": "unspecified"], offer: offer)
            #expect(voice.status == "Tracking · No Task Type")
            #expect(voice.typeOffer == nil && !voice.canUndo)
            #expect(QuickFixture.state.withLock { $0.operations.count } == 1)
            #expect(QuickFixture.state.withLock { $0.typeChanges.first?["operation_id"].string } != nil)
        }
    }

    @Test(arguments: [false, true]) func lostTypeReplyIsCheckedBeforeUndo(offline: Bool) async throws {
        try await withSession { voice in
            voice.submit("Start reading now")
            try await finish(voice)
            if voice.preview != nil { voice.confirm(); try await finish(voice) }
            let offer = try #require(voice.typeOffer)
            let choice: JSON = ["id": 8, "name": "Meals"]
            QuickFixture.state.withLock { $0.losesTypeReply = true; $0.offlineAfterType = offline }
            if offline {
                await #expect(throws: TrackingError.self) { try await voice.changeType(choice, offer: offer) }
                await voice.undo()
                #expect(voice.status == "Reconnect to check whether the type change saved, then try Undo again.")
                #expect(voice.canUndo && !voice.tracking.hasPendingChanges)
                QuickFixture.state.withLock { $0.offline = false }
                await voice.undo()
                #expect(voice.status?.contains("Undo is no longer available") == true)
            } else {
                try await voice.changeType(choice, offer: offer)
                #expect(voice.status == "Tracking · Meals")
            }
            #expect(voice.typeOffer == nil && !voice.canUndo)
            #expect(voice.tracking.current?["task_type_id"] == 8)
            #expect(QuickFixture.state.withLock { $0.operations.count } == 1)
            #expect(QuickFixture.state.withLock { $0.typeChanges.count } == 1)
        }
    }

    @Test func changedActivityBlocksConfirmation() async throws {
        try await withSession { voice in
            voice.submit("Start reading one minute ago")
            try await finish(voice)
            try #require(voice.preview != nil)
            QuickFixture.state.withLock { $0.changed = true }
            voice.confirm()
            try await finish(voice)
            #expect(voice.status?.contains("Activity changed") == true)
            #expect(QuickFixture.state.withLock { $0.operations.isEmpty })
            #expect(voice.tracking.current?["name"] == "Other")
        }
    }

    @Test func interruptedDismissalSurvivesReopeningWithoutRepeatingACommand() async throws {
        try await withSession { voice in
            voice.submit("Start reading one minute ago")
            try await finish(voice)
            voice.cancel()
            let command = try #require(voice.failures.first)
            let id = try #require(command["id"].string)
            QuickFixture.state.withLock { $0.interrupted = true }
            try await voice.dismissFailure(command)
            #expect(!voice.canRetry(command))
            let resumed = VoiceCapture(planner: voice.planner, tracking: voice.tracking)
            let assistant = AssistantSession(planner: voice.planner, tracking: voice.tracking,
                                             day: DayAssistant(planner: voice.planner))
            let work = AccountWork(assistant: assistant, voice: resumed)
            #expect(work.pending)
            #expect(resumed.failures.isEmpty)
            #expect(resumed.localHistory.first?["dismissed"] == true)
            QuickFixture.state.withLock { $0.interrupted = false }
            await resumed.refreshFailures()
            #expect(!work.pending)
            let log = QuickFixture.state.withLock { $0 }
            #expect(resumed.localHistory.isEmpty)
            #expect(log.dismissals == ["/assistant/quick-failures/\(id)/dismiss"])
            #expect(log.requests.count == 1)
            #expect(log.operations.isEmpty)
            #expect(log.reports.last?["dismissed"].isNull == true)
        }
    }

    @Test func commandsCheckConflictsButInternalDictationStaysEditable() {
        #expect(VoicePolicy.checksCommand(automatic: true, screen: .null))
        #expect(VoicePolicy.checksCommand(automatic: false, screen: ["page": "day"]))
        #expect(!VoicePolicy.checksCommand(automatic: false, screen: ["page": "assistant"]))
    }

    @Test func explicitAskSkipsInterpretationAndRoutedAskKeepsRequestID() async throws {
        try await withSession { voice in
            voice.submit("Ask Timebox, what is next?")
            try #require(voice.handoffs.count == 1)
            #expect(voice.handoffs[0].message == "what is next?")
            #expect(voice.handoffs[0].body["direct_internal"] == true)
            #expect(voice.handoffs[0].body["input_mode"] == "text")
            voice.submit("Plan the day", spoken: true)
            try await finish(voice)
            try #require(voice.handoffs.count == 2)
            let log = QuickFixture.state.withLock { $0 }
            #expect(log.requests.count == 1)
            #expect(voice.handoffs[1].body["quick_request_id"] == log.requests.first?["request_id"])
            #expect(voice.handoffs[1].body["input_mode"] == "voice")
            #expect(voice.handoffs[1].body["direct_internal"].isNull)
            #expect(log.operations.isEmpty)
            #expect(voice.failures.isEmpty)
        }
    }

    @Test func handoffsWaitForForegroundAndPreviousTurnThenSendInOrderOnce() async throws {
        try await withSession { voice in
            let assistant = AssistantSession(planner: voice.planner, tracking: voice.tracking,
                                             day: DayAssistant(planner: voice.planner))
            @MainActor func waitForReply() async throws {
                let deadline = ContinuousClock.now.advanced(by: .seconds(5))
                while assistant.sending && ContinuousClock.now < deadline {
                    try await Task.sleep(for: .milliseconds(10))
                }
                try #require(!assistant.sending && assistant.issue == nil)
            }
            assistant.send("Earlier question")
            voice.submit("Ask Timebox, first")
            voice.submit("Ask Timebox, second", spoken: true)
            voice.cancel() // The Quick sheet closed.
            let queued = voice.handoffs
            try #require(queued.count == 2 && assistant.sending)
            #expect(voice.nextHandoff(to: assistant, active: true) == nil)
            voice.sendHandoff(queued[0].id, to: assistant, active: true)
            try await waitForReply()
            voice.sendHandoff(queued[0].id, to: assistant, active: false)
            #expect(voice.handoffs.count == 2 && !assistant.sending)
            assistant.draft = "Keep my draft"
            for entry in queued {
                let next = try #require(voice.nextHandoff(to: assistant, active: true))
                #expect(next.id == entry.id)
                voice.sendHandoff(next.id, to: assistant, active: true)
                voice.sendHandoff(next.id, to: assistant, active: true)
                try await waitForReply()
            }
            let sent = QuickFixture.state.withLock { $0.messages }
            #expect(sent.map { $0["message"] } == ["Earlier question", "first", "second"])
            #expect(sent.dropFirst().map { $0["run_id"].string } == queued.map { Optional($0.id) })
            #expect(sent.dropFirst().map { $0["input_mode"] } == ["text", "voice"])
            #expect(assistant.draft == "Keep my draft")
            #expect(voice.handoffs.isEmpty)
        }
    }

    @Test func queuedHandoffsCanBeCancelledAndNeverSurviveSignOut() async throws {
        let session = await syntheticAccountSession(protocolClass: QuickFixture.self)
        let account = try #require(session.active)
        let storage = try AccountStorage(origin: account.origin, id: account.id)
        defer { storage.close(); try? AccountStorage.erase(origin: account.origin, id: account.id) }
        let planner = try PlannerStore(account: account, storage: storage)
        let voice = VoiceCapture(planner: planner, tracking: TrackingStore(account: account, storage: storage))
        voice.submit("Ask Timebox, cancel this request")
        let id = try #require(voice.handoffs.first?.id)
        voice.discardHandoff(id)
        #expect(voice.handoffs.isEmpty)
        voice.submit("Ask Timebox, private question")
        session.signOut()
        #expect(voice.handoffs.isEmpty)
    }

    @Test func quickHabitTickSavesWithUndoAndRespectsAlwaysConfirm() async throws {
        try await withSession { voice in
            voice.submit("I meditated")
            try await finish(voice)
            #expect(voice.status == "Ticked Meditation for today.")
            #expect(voice.canUndo)
            #expect(voice.undoLabel == "Undo habit tick")
            #expect(voice.preview == nil)
            #expect(voice.handoffs.isEmpty)
            #expect(QuickFixture.state.withLock { $0.operations.isEmpty })
            let savedID = try #require(QuickFixture.state.withLock { $0.requests.last?["request_id"].string })
            #expect(QuickFixture.state.withLock { $0.requests.last?["quick_habits_v1"] } == true)

            await voice.undo()
            #expect(voice.status == "Habit tick undone.")
            #expect(!voice.canUndo)
            #expect(QuickFixture.state.withLock { $0.habitUndos } == ["/assistant/quick-tracking/\(savedID)/undo"])

            // Already-met habit returns clean informational status with no failure or Undo.
            voice.submit("I did reading")
            try await finish(voice)
            #expect(voice.status == "Reading is already Met on Mon 21 Dec.")
            #expect(!voice.canUndo)
            #expect(voice.failures.isEmpty)

            // Always confirm omits quick_habits_v1 and hands off to Habits confirmation instead.
            voice.planner.account.reviewPreferences.alwaysConfirmChanges = true
            voice.submit("I meditated")
            try await finish(voice)
            #expect(QuickFixture.state.withLock { $0.requests.last?["quick_habits_v1"].isNull } == true)
            #expect(voice.handoffs.count == 1)
        }
    }
}
