import Foundation
import Synchronization
import Testing
import TimeboxCore
@testable import Timebox

private let conversation = "f0000000-0000-4000-9000-000000000001"
private let runID = "f0000000-0000-4000-9000-000000000002"
private let proposal = "f0000000-0000-4000-9000-000000000003"
private let operation = "f0000000-0000-4000-9000-000000000004"
private let submission = "f0000000-0000-4000-9000-000000000005"
private let undoOperation = "f0000000-0000-4000-9000-000000000006"
private let slot = "assistant-confirmation.v1"
private let reviewPath = "task-proposals/" + proposal
private let submitBody: JSON = ["revision": 1, "operation_id": .string(operation), "submission_id": .string(submission)]
private let pointer: JSON = submitBody.merging([
    "proposal_id": .string(proposal), "family": "task", "path": .string(reviewPath + "/confirm"), "body": submitBody
])

@MainActor private final class DecisionCredentials: AccountCredentialStore {
    private var saved: StoredAccount?
    func read() -> StoredAccount? { saved }
    func write(_ value: StoredAccount?) { saved = value }
}

/// Mirrors assistant_task_operations.statuses. A submission can be unseen even
/// after its proposal has expired or another client has already committed it.
private final class DecisionTransport: URLProtocol, @unchecked Sendable {
    struct Scenario: Sendable {
        var status: String
        var failRefresh = false
        var transcriptStatus = "interrupted"
        var closed = false
        /// The reason and HTTP status for a refused Undo.
        var refusal: (reason: String, code: Int)?
        var mismatched = false
        var undoStatus = "available"
        var calls = [String]()
        var submitted: [JSON] = []
    }
    static let scenario = Mutex(Scenario(status: "pending"))

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func stopLoading() {}

    private func input() -> JSON {
        var bytes = request.httpBody ?? Data()
        if let stream = request.httpBodyStream {
            stream.open()
            defer { stream.close() }
            var buffer = [UInt8](repeating: 0, count: 1024)
            while stream.hasBytesAvailable {
                let count = stream.read(&buffer, maxLength: buffer.count)
                if count <= 0 { break }
                bytes.append(contentsOf: buffer.prefix(count))
            }
        }
        return (try? JSONDecoder().decode(JSON.self, from: bytes)) ?? .null
    }

    override func startLoading() {
        guard let url = request.url else { return }
        func respond(_ body: JSON, code: Int = 200) {
            let response = HTTPURLResponse(url: url, statusCode: code, httpVersion: nil,
                                           headerFields: ["Content-Type": "application/json"])!
            client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: (try? JSONEncoder().encode(body)) ?? Data())
            client?.urlProtocolDidFinishLoading(self)
        }
        let state = Self.scenario.withLock { scenario in
            scenario.calls.append(url.path)
            return scenario
        }
        let ids: JSON = ["proposal_id": .string(proposal), "operation_id": .string(operation)]
        let review = ids.merging(["conversation_id": .string(conversation), "originating_run_id": .string(runID),
            "status": .string(state.status), "source_completed_at": "2026-12-02T13:59:00Z",
            "expires_at": TrackingTime.stamp(.now.addingTimeInterval(300)), "revision": 1, "schema_version": 1,
            "review_targets": [["title": "Updated"]], "content_hash": "checked"])
        let receipt: JSON = ids.merging(["schema_version": 1, "revision": 1, "conversation_id": .string(conversation),
            "outcome": "applied", "committed_at": "2026-12-02T14:00:00Z", "changes": [
                ["target_id": 17, "fields": ["title": "Updated"]]], "effects": [:], "created": [:]])
        switch url.path {
        case "/auth/v1/token":
            respond(["access_token": "local", "refresh_token": "local", "expires_in": 3600, "token_type": "bearer"])
        case "/auth/session":
            respond(["account_id": .string(UUID().uuidString.lowercased()), "timezone": "Asia/Singapore"])
        case "/assistant/conversations":
            respond(["items": [["conversation_id": .string(conversation), "title": "Tracking",
                                "closed_at": state.closed ? "2026-12-03T01:10:00Z" : .null]], "next_before": .null])
        case "/assistant/conversations/" + conversation where request.httpMethod == "DELETE":
            Self.scenario.withLock { $0.closed = true }
            respond([:], code: 204)
        case "/assistant/conversations/" + conversation:
            let completed: JSON = ["review": review, "result": ids.merging(["status": "applied", "receipt": receipt])]
            respond(["conversation_id": .string(conversation), "attempts": [[
                "run_id": .string(runID), "tracking_mode": "review_later", "question": "Track writing",
                "acknowledged": true, "task_proposals": state.transcriptStatus == "completed" ? [completed] : [],
                "status": .string(state.transcriptStatus), "created_at": "2026-12-03T01:00:00Z"
            ]]])
        case "/assistant/tracking-results/" + runID:
            respond(["status": "recorded", "review_id": 7, "action": "start", "name": "Write",
                     "at": "2026-12-03T01:00:00Z", "undo_available": true])
        case "/assistant/task-operations/status":
            let observed: JSON = ["submission_id": .string(submission), "operation_id": .string(operation),
                                  "state": "not_seen", "conclusive": false]
            respond(["operations": [ids.merging(["status": .string(state.status), "submission": observed,
                "undo_result": ["operation_id": .string(undoOperation), "status": .string(state.undoStatus), "receipt": .null],
                "receipt": state.status == "applied" ? receipt : .null])]])
        case "/assistant/task-operations/" + operation + "/undo":
            let body = input()
            guard let refusal = state.refusal else { respond(["detail": "Unexpected Undo"], code: 500); return }
            Self.scenario.withLock {
                $0.submitted.append(body)
                if refusal.reason == "undo_conflict" { $0.undoStatus = "conflict" }
            }
            respond(["proposal_id": .string(proposal), "operation_id": .string(undoOperation), "status": "pending",
                     "receipt": .null, "submission": ["operation_id": .string(undoOperation), "state": "rejected",
                         "submission_id": state.mismatched ? .string(submission) : body["submission_id"],
                         "reason": .string(refusal.reason)]], code: refusal.code)
        case "/assistant/" + reviewPath:
            respond(review)
        case "/assistant/" + reviewPath + "/confirm":
            let body = input()
            Self.scenario.withLock { $0.submitted.append(body) }
            respond(ids.merging(["status": "applied", "receipt": receipt, "submission": [
                "submission_id": .string(submission), "operation_id": .string(operation), "state": "applied"]]))
        case "/sync/battle-plan/snapshot":
            if state.failRefresh { respond(["detail": "Offline"], code: 503); return }
            respond(["revision": 2, "writes_enabled": true, "tasks": ["items": [["id": 17, "title": "Updated"]]]])
        case "/activity":
            respond(["protocol": "activity-online-v1", "server_at": TrackingTime.stamp(.now),
                     "full_snapshot": true, "offline_ready": true, "cursor": 1, "records": []])
        default: respond(["detail": "Unexpected path"], code: 404)
        }
    }
}

@Suite(.serialized)
@MainActor
struct ProposalDecisionTests {
    private func run(status: String? = nil, failRefresh: Bool = false,
                     _ body: (AssistantSession) async throws -> Void) async throws {
        DecisionTransport.scenario.withLock { $0 = .init(status: status ?? "pending", failRefresh: failRefresh) }
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [DecisionTransport.self]
        let session = AccountSession(deployment: .init(port: 18056), storage: DecisionCredentials(), configuration: config)
        await session.restore()
        await session.signIn(.alice)
        let account = try #require(session.active)
        let storage = try AccountStorage(origin: account.origin, id: account.id)
        defer {
            storage.close()
            try? AccountStorage.erase(origin: account.origin, id: account.id)
            withExtendedLifetime(session) {}
        }
        let initial: JSON = ["revision": 1, "writes_enabled": true,
            "tasks": ["items": [["id": 17, "title": "Filtered out", "ready_to_plan": true]]]]
        try storage.write(JSONEncoder().encode(initial), for: "planner")
        if status != nil { try storage.write(JSONEncoder().encode(pointer), for: slot) }
        let planner = try PlannerStore(account: account, storage: storage)
        let tracking = TrackingStore(account: account, storage: storage)
        planner.tracking = tracking
        tracking.planner = planner
        defer { planner.close() }
        try await body(AssistantSession(planner: planner, tracking: tracking, day: DayAssistant(planner: planner)))
    }

    @Test func unseenSubmissionOnExpiredProposalReleasesBothWriters() async throws {
        try await run(status: "expired") { session in
            #expect(session.decisions.pending)
            #expect(session.planner.blocksTracking)
            await session.decisions.recover()
            #expect(!session.decisions.pending)
            #expect(session.planner.writesEnabled)
            #expect(!session.planner.blocksTracking)
            let saved = try session.planner.storage.read(slot)
            #expect(saved == nil)
            #expect(DecisionTransport.scenario.withLock { $0.submitted.isEmpty })
        }
    }

    @Test func repeatChecksForAnExistingReceiptBeforeSending() async throws {
        try await run(status: "applied") { session in
            await session.decisions.repeatSubmission()
            #expect(DecisionTransport.scenario.withLock { $0.submitted.isEmpty })
            #expect(!session.decisions.pending)
            #expect(session.decisions.results[proposal]?["status"] == "applied")
            #expect(session.planner.tasks.first?["title"] == "Updated")
        }
    }

    @Test func repeatOfUnseenPendingConfirmationUsesOriginalSubmission() async throws {
        try await run(status: "pending") { session in
            await session.decisions.recover()
            try #require(session.decisions.pending)
            DecisionTransport.scenario.withLock { $0.calls = [] }
            await session.decisions.repeatSubmission()
            let scenario = DecisionTransport.scenario.withLock { $0 }
            let beforePost = scenario.calls.prefix { !$0.hasSuffix("/confirm") }
            #expect(beforePost.contains("/assistant/task-operations/status"))
            #expect(beforePost.contains("/assistant/" + reviewPath))
            #expect(scenario.submitted == [submitBody])
            #expect(!session.decisions.pending)
        }
    }

    private func appliedReview() throws -> AssistantReview {
        try AssistantReview(family: .task, proposal: ["proposal_id": .string(proposal), "operation_id": .string(operation),
            "conversation_id": .string(conversation), "originating_run_id": .string(runID), "status": "applied",
            "schema_version": 1, "revision": 1, "content_hash": "checked", "review_targets": [["title": "Draft notes"]],
            "expires_at": TrackingTime.stamp(.now.addingTimeInterval(300))], conversation: conversation, run: runID)
    }

    @Test func refusedUndoExplainsTheConflictAndLetsEditsContinue() async throws {
        try await run { session in
            DecisionTransport.scenario.withLock { $0 = .init(status: "applied", refusal: ("undo_conflict", 409)) }
            let review = try appliedReview()
            await session.decisions.perform("check", review, historical: false)
            try #require(session.decisions.results[proposal]?["undo_result"]["status"] == "available")
            await session.decisions.perform("undo", review, historical: false)
            #expect(DecisionTransport.scenario.withLock { $0.submitted.count } == 1)
            let result = try #require(session.decisions.results[proposal])
            #expect(result["undo_result"]["status"] == "conflict")
            #expect(result["status"] == "applied" && !result["receipt"].isNull)
            #expect(!session.decisions.pending && session.decisions.issue == nil)
            #expect(session.planner.writesEnabled && !session.planner.blocksTracking)
            #expect(try session.planner.storage.read(slot) == nil)
        }
    }

    @Test func mismatchedRefusalKeepsRecoveryAvailable() async throws {
        try await run { session in
            DecisionTransport.scenario.withLock {
                $0 = .init(status: "applied", refusal: ("undo_conflict", 409), mismatched: true)
            }
            await session.decisions.perform("undo", try appliedReview(), historical: false)
            #expect(session.decisions.pending && session.decisions.issue != nil)
            #expect(!session.planner.writesEnabled)
            #expect(try session.planner.storage.read(slot) != nil)
        }
    }

    @Test func failedReconciliationRetainsTheReceiptBarrierUntilRefreshSucceeds() async throws {
        try await run(status: "applied", failRefresh: true) { session in
            await session.decisions.recover()
            #expect(session.decisions.pending)
            #expect(!session.planner.writesEnabled)
            let saved = try session.planner.storage.read(slot)
            #expect(saved != nil)
            DecisionTransport.scenario.withLock { $0.failRefresh = false }
            await session.decisions.recover()
            #expect(!session.decisions.pending)
            #expect(session.planner.writesEnabled)
            #expect(session.planner.tasks.first?["title"] == "Updated")
            #expect(DecisionTransport.scenario.withLock { $0.submitted.isEmpty })
        }
    }

    @Test(arguments: ["focus_keep_awake", "inactivity_prompts", "day_planning_reminder", "day_review_reminder", "planned_block_reminders"])
    func deviceSettingReviewsAreReadOnlyOnAccountBuilds(_ key: String) async throws {
        try await run { session in
            let setting: JSON = ["proposal_id": .string(proposal), "conversation_id": .string(conversation),
                "run_id": .string(runID), "schema_version": 1, "kind": "setting", "applier": "device",
                "status": "pending", "expires_at": TrackingTime.stamp(.now.addingTimeInterval(300)),
                "changes": [["summary": "Disable on this device"]],
                "device_change": ["setting": .string(key), "enabled": false]]
            let review = try AssistantReview(family: .domain, proposal: setting, conversation: conversation, run: runID)
            session.tracking.configureFocus(wake: true)
            DecisionTransport.scenario.withLock { $0.calls = [] }
            for action in ["confirm", "dismiss", "check"] {
                await session.decisions.perform(action, review, historical: false)
            }
            #expect(session.tracking.keepAwake)
            #expect(session.decisions.results[proposal] == nil && !session.decisions.pending)
            #expect(DecisionTransport.scenario.withLock { $0.calls.isEmpty })
        }
    }

    @Test func emptyScreenDoesNotExposeTasksHiddenByTheCurrentFilter() async throws {
        try await run { session in
            try #require(!session.planner.tasks.isEmpty)
            for page in [Destination.battlePlan, .day] {
                session.updateScreen(page, date: .now, extras: [:])
                #expect(session.context["tasks"].array.isEmpty)
            }
        }
    }

    @Test func restoredRunningConversationRejectsAnotherSend() async throws {
        try await run { session in
            DecisionTransport.scenario.withLock { $0.transcriptStatus = "running" }
            await session.open(conversation)
            try #require(session.exchanges.last?.status == "running")
            session.send("Do it again")
            #expect(!session.sending)
            #expect(session.exchanges.count == 1)
            #expect(!DecisionTransport.scenario.withLock { $0.calls.contains { $0.hasSuffix("/messages") } })
            // AccountPlanner calls stop() when the view disappears. This run
            // belongs to a different client and should remain untouched.
            session.stop()
            #expect(session.exchanges.last?.status == "running")
        }
    }

    @Test func closingConversationKeepsItsHistoryEntry() async throws {
        try await run { session in
            await session.loadHistory()
            try #require(session.history.count == 1)
            await session.close(conversation)
            #expect(DecisionTransport.scenario.withLock { $0.closed })
            #expect(session.history.first?["conversation_id"].string == conversation)
        }
    }

    @Test func interruptedReviewLaterChecksRunWithoutSendingAgain() async throws {
        try await run { session in
            await session.open(conversation)
            try #require(session.exchanges.last?.status == "interrupted")
            await session.checkResult(runID)
            let result = try #require(session.exchanges.last?.result)
            #expect(result["status"] == "recorded")
            #expect(result["undo_available"] == true)
            let calls = DecisionTransport.scenario.withLock { $0.calls }
            #expect(calls.contains("/assistant/tracking-results/" + runID))
            #expect(!calls.contains { $0.hasSuffix("/messages") })
        }
    }

    @Test func restoredReceiptReplacesCachedPendingResult() async throws {
        try await run { session in
            let pending: JSON = ["operation_id": .string(operation), "proposal_id": .string(proposal),
                "conversation_id": .string(conversation), "originating_run_id": .string(runID),
                "status": "pending", "revision": 1, "schema_version": 1, "review_targets": [["title": "Updated"]]]
            let initial = try AssistantReview(family: .task, proposal: pending, conversation: conversation, run: runID)
            await session.decisions.perform("check", initial, historical: false)
            try #require(session.decisions.results[proposal]?["status"] == "pending")
            DecisionTransport.scenario.withLock {
                $0.status = "applied"
                $0.transcriptStatus = "completed"
            }
            await session.open(conversation)
            let restored = try #require(session.exchanges.last?.reviews.first)
            let effective = session.decisions.results[proposal] ?? restored.result
            #expect(effective["status"] == "applied")
            #expect(effective["receipt"]["operation_id"].string == operation)
        }
    }

    @Test func historyRestoresOriginalPlannerCardUsingItsReportingTimeZone() throws {
        let card: JSON = ["schema_version": 1, "snapshot_id": "older-plan", "date": "2026-12-03",
            "reporting_timezone": "Asia/Singapore", "read_at": "2026-12-03T02:10:00Z",
            "planned_blocks": [["start_minute": 540, "end_minute": 580, "task_type": "work", "name": "Write"]]]
        let exchange = try AssistantExchange(saved: ["run_id": .string(runID), "status": "completed",
            "question": "My plan", "cards": [card]], conversation: conversation)
        let restored = try #require(exchange.cards.first)
        let block = try #require(restored["blocks"].array.first)
        #expect(block["lane"] == "planned")
        #expect(block["name"] == "Write")
        #expect(TrackingTime.parse(block["start_at"]) == TrackingTime.parse("2026-12-03T01:00:00Z"))
        #expect(TrackingTime.parse(block["end_at"]) == TrackingTime.parse("2026-12-03T01:40:00Z"))
    }
}
