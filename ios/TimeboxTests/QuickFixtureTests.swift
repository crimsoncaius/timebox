import Foundation
import Testing
import TimeboxCore
@testable import Timebox

@MainActor
private final class QuickCredentials: AccountCredentialStore {
    private var value: StoredAccount?
    func read() -> StoredAccount? { value }
    func write(_ value: StoredAccount?) { self.value = value }
}

/// Only the provider outputs are scripted. The two installations sign in
/// separately and use independent planner storage, journals and device IDs.
@MainActor
struct QuickFixtureTests {
    private let deployment = AccountDeployment(port: 18426)

    private func open(_ installation: UUID) async throws -> (AccountSession, VoiceCapture) {
        let session = AccountSession(deployment: deployment, storage: QuickCredentials())
        await session.restore()
        await session.signIn(.new)
        let account = try #require(session.active)
        let storage = try AccountStorage(origin: account.origin, id: installation)
        let planner = try PlannerStore(account: account, storage: storage)
        let tracking = TrackingStore(account: account, storage: storage)
        planner.tracking = tracking
        tracking.planner = planner
        await planner.refresh()
        await tracking.refresh()
        try #require(planner.writesEnabled && tracking.ready)
        return (session, VoiceCapture(planner: planner, tracking: tracking))
    }

    private func settle(_ voice: VoiceCapture) async throws {
        let deadline = ContinuousClock.now.advanced(by: .seconds(10))
        while voice.busy && ContinuousClock.now < deadline { try await Task.sleep(for: .milliseconds(15)) }
        try #require(!voice.busy)
    }

    @Test(.enabled(if: ProcessInfo.processInfo.environment["TIMEBOX_QUICK_FIXTURE"] == "1"),
          .timeLimit(.minutes(1)))
    func groupedCaptureRetrySurvivesReopenAndRecordsOnce() async throws {
        let api = try TimeboxAPI(baseURL: deployment.origin)
        let marker = try await api.send(.init(.get, "ios-quick-fixture"), as: JSON.self)
        try #require(marker == ["script": "quick-recovery-v1"])
        let first = UUID(), second = UUID()
        defer {
            try? AccountStorage.erase(origin: deployment.origin, id: first)
            try? AccountStorage.erase(origin: deployment.origin, id: second)
        }
        let (session, capture) = try await open(first)
        let (reader, other) = try await open(second)
        defer { other.planner.close(); reader.signOut() }
        let device = capture.tracking.deviceID
        try #require(device != other.tracking.deviceID)
        try #require(capture.planner.account.id == other.planner.account.id)
        try #require(capture.tracking.records.isEmpty, "Restart the disposable fixture before rerunning.")

        // Simulate a local recognizer failure. Exercise the same callback as
        // SpeechRecorder, then recover via the authenticated synthetic PCM route.
        #expect(capture.cloud && !capture.personalHints)
        capture.cloud = false
        capture.personalHints = true
        capture.cloud = true
        #expect(!capture.personalHints)
        capture.captureFailed(TrackingError("No speech heard."))
        capture.cancel()
        await capture.refreshFailures()
        let silent = try #require(capture.failures.first)
        try #require(silent["command"].isNull && !capture.canRetry(silent))
        let attempt = try #require(silent["id"].string)
        await other.refreshFailures()
        let remote = try #require(other.failures.first)
        #expect(remote["id"] == silent["id"])
        #expect(!other.speakAgain(remote))
        try #require(capture.speakAgain(silent))
        let audio = try VoicePolicy.transcription(pcm: Data([1, 2, 3, 4]), hints: ["Timebox"])
        let transcript = try await capture.planner.account.data(audio)
        let text = try #require(try JSONDecoder().decode(JSON.self, from: transcript)["text"].string)
        capture.submit(text, spoken: true)
        try await settle(capture)
        let failed = try #require(capture.currentFailure)
        try #require(failed["status"] == "failed" && failed["stage"] == "interpretation")
        #expect(failed["id"] == silent["id"])
        #expect(failed["history"].array.first?["reason"] == "No speech heard.")
        let request = try #require(failed["request_ids"].array.first?.string)
        let reference = try #require(TrackingTime.parse(failed["occurred_at"]))
        capture.personalHints = true
        capture.planner.close()
        session.signOut()
        #expect(!capture.cloud && !capture.personalHints)

        let (reopened, voice) = try await open(first)
        defer { voice.planner.close(); reopened.signOut() }
        try #require(voice.tracking.deviceID == device)
        #expect(voice.cloud && !voice.personalHints)
        await voice.refreshFailures()
        await other.refreshFailures()
        let local = try #require(voice.failures.first)
        let shared = try #require(other.failures.first)
        #expect(shared["command"].string == text)
        #expect(!other.canRetry(shared) && !other.canReplace(shared))
        other.retry(failure: shared)
        #expect(!other.busy && other.preview == nil)
        let before = try await api.send(.init(.get, "ios-quick-fixture/calls"), as: JSON.self)
        #expect(before["calls"] == 1)
        try #require(voice.canRetry(local) && voice.tracking.records.isEmpty)
        voice.retry(failure: local)
        try await settle(voice)
        let proposal = try #require(voice.preview)
        #expect(proposal.result["request_id"].string == request)
        #expect(proposal.decision.at == reference)

        // A real change on the other phone invalidates this confirmation.
        let fields: JSON = ["name": "Earlier", "task_type_id": proposal.result["task_type_id"]]
        try other.tracking.submit(.add, start: reference.addingTimeInterval(-600),
                                  end: reference.addingTimeInterval(-300), fields: fields)
        try await other.tracking.flush()
        voice.confirm()
        try await settle(voice)
        let changed = try #require(voice.currentFailure)
        try #require(voice.canRetry(changed) && changed["stage"] == "recording")
        #expect(!voice.tracking.hasOperation(request))
        #expect(voice.tracking.records.count == 1)
        voice.retry(failure: changed)
        try await settle(voice)
        try #require(voice.preview?.result["request_id"].string == request)
        voice.confirm()
        voice.confirm()
        try await settle(voice)
        try #require(voice.tracking.hasOperation(request))
        #expect(!voice.canRetry(changed))
        #expect(voice.failures.isEmpty && voice.pendingRecordings.isEmpty)

        // Independent reads check one journal change and one durable receipt.
        await other.refreshFailures()
        #expect(other.failures.isEmpty)
        let activity = try await other.planner.request(.get, "activity")
        #expect(activity["records"].array.count == 2)
        #expect(activity["current"]["name"] == "Reading")
        #expect(TrackingTime.parse(activity["current"]["start_at"]) == reference)
        #expect(activity["operation_outcomes"][request]["outcome"] == "applied")
        let recovered = try await other.planner.request(.get, "assistant/quick-failures/\(attempt)")
        #expect(recovered["status"] == "recorded")
        #expect(recovered["request_ids"] == [.string(request)])
        #expect(recovered["history"].array.count == 3)
        let receipts = try await other.planner.request(.get, "assistant/reviews")["items"].array
        try #require(receipts.count == 1)
        #expect(receipts[0]["id"] == recovered["review_id"])
        #expect(receipts[0]["run_id"].string == request)
        #expect(receipts[0]["receipt"]["question"].string == text)
        let after = try await api.send(.init(.get, "ios-quick-fixture/calls"), as: JSON.self)
        #expect(after["calls"] == 2)

        // An explicit cancellation resolves the initial preview. Closing a
        // pending preview instead leaves it recoverable until dismissed.
        voice.planner.account.reviewPreferences.alwaysConfirmChanges = true
        voice.captureFailed(TrackingError("Recognition unavailable."))
        let missed = try #require(voice.currentFailure?["id"].string)
        voice.submit("Track a block named Walking")
        try await settle(voice)
        try #require(voice.preview?.attempt == missed)
        voice.cancelConfirmation()
        await voice.refreshFailures()
        let cancelled = try await other.planner.request(.get, "assistant/quick-failures/\(missed)")
        #expect(cancelled["status"] == "information" && cancelled["retryable"] == false)
        #expect(cancelled["history"].array.first?["command"].isNull == true)
        #expect(voice.failures.isEmpty)

        voice.submit("Track a block named Cooking")
        try await settle(voice)
        let proposed = try #require(voice.preview)
        voice.cancel()
        let pending = try #require(voice.failures.first)
        voice.retry(failure: pending)
        try await settle(voice)
        try #require(voice.preview?.attempt == proposed.attempt)
        await other.refreshFailures()
        let visible = try #require(other.failures.first)
        try #require(visible["id"].string == proposed.attempt)
        try await other.dismissFailure(visible)
        voice.confirm()
        try await settle(voice)
        #expect(voice.preview == nil && voice.failures.isEmpty)
        let unchanged = try await other.planner.request(.get, "activity")
        #expect(unchanged["cursor"] == activity["cursor"])
        #expect(unchanged["current"] == activity["current"])
        let dismissed = try await other.planner.request(.get, "assistant/quick-failures/\(proposed.attempt)")
        #expect(dismissed["dismissed"] == true && dismissed["review_id"].isNull)
    }
}
