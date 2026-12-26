import Foundation
import Synchronization
import Testing
import TimeboxCore
@testable import Timebox

/// A revision can stay fixed across changes to write admission and the
/// reporting date. Mirror the server's null Task list for that checkpoint.
private final class PlannerSyncFixture: AuthenticatedAccountFixture, @unchecked Sendable {
    struct Server: Sendable {
        var now = Date(timeIntervalSince1970: 1_797_782_398) // 23:59:58 in Singapore
        var tasks: [JSON] = [["id": 1, "title": "One", "description": "First"], ["id": 2, "title": "Two"]]
        var revision = 1
        var writes = true
        var checkpointError: Int?
        var hold = false
        var offlineFirstTask = false
        var commands: [JSON] = []
        var corrections: [JSON] = []
        var receipts: [JSON] = []
        var snapshots: [JSON] = []

        mutating func snapshot(_ request: JSON, base: String?) -> (JSON, Int) {
            snapshots.append(request.merging(["base": base.map(JSON.string) ?? .null]))
            if !request["revision"].isNull, let checkpointError {
                return (["detail": "Fetch a new window"], checkpointError)
            }
            let requested = request["operations"].array
            var packet: JSON = ["revision": .int(revision), "writes_enabled": .bool(writes),
                                "receipts": .array(receipts.filter { requested.contains($0["operation_id"]) }),
                                "tasks": .null, "projects": [], "task_types": []]
            if request["revision"].int != revision {
                let clock = ReportingClock(timeZone: TimeZone(identifier: "Asia/Singapore")!)
                packet["tasks"] = ["items": .array(tasks), "server_now_iso": TrackingTime.stamp(now),
                                   "timezone": "Asia/Singapore"]
                packet["days"] = [["date": .string(clock.dateKey(for: now)), "time_blocks": []]]
                packet["token"] = "window"
            }
            return (packet, 200)
        }

        mutating func edit(_ request: JSON) -> (JSON, Int)? {
            commands.append(request)
            if hold { return nil }
            let target = request["target"]
            if offlineFirstTask && target == 1 { return (["detail": "Temporarily unavailable"], 503) }
            guard let index = tasks.firstIndex(where: { $0["id"] == target }),
                  request["kind"] == "edit" else { return ([:], 422) }
            let row = tasks[index]
            guard request["expected"].object.allSatisfy({ row[$0.key] == $0.value }) else {
                return (["detail": "The Task changed."], 409)
            }
            tasks[index] = row.merging(request["values"])
            revision += 1
            let receipt: JSON = ["operation_id": request["operation_id"], "task_id": target, "revision": .int(revision)]
            receipts.append(receipt)
            return (receipt, 200)
        }
    }

    static let server = Mutex(Server())

    override func receive(_ url: URL, body: JSON) {
        let result: (JSON, Int)? = Self.server.withLock { state in
            switch url.path {
            case "/sync/battle-plan/snapshot":
                let base = URLComponents(url: url, resolvingAgainstBaseURL: false)?
                    .queryItems?.first { $0.name == "base" }?.value
                return state.snapshot(body, base: base)
            case "/sync/battle-plan/commands": return state.edit(body)
            case "/assistant/reviews/42/correct-event":
                state.corrections.append(body)
                return ([:], state.corrections.count == 1 ? 503 : 200)
            case "/forbidden": return ([:], 403)
            default: return ([:], 404)
            }
        }
        if let result { respond(result.0, result.1) }
    }
}

@Suite(.serialized)
@MainActor
struct PlannerSyncTests {
    private func run(_ exercise: (AccountSession, PlannerStore) async throws -> Void) async throws {
        PlannerSyncFixture.server.withLock { $0 = .init() }
        let session = await syntheticAccountSession(protocolClass: PlannerSyncFixture.self)
        let account = try #require(session.active)
        let storage = try AccountStorage(origin: account.origin, id: account.id)
        let planner = try PlannerStore(account: account, storage: storage, now: {
            PlannerSyncFixture.server.withLock { $0.now }
        })
        defer {
            planner.close()
            try? AccountStorage.erase(origin: account.origin, id: account.id)
        }
        session.onErase = { origin, owner in
            planner.close()
            try AccountStorage.erase(origin: origin, id: owner)
        }
        #expect(!planner.writesEnabled)
        await planner.refresh()
        try #require(planner.writesEnabled && planner.tasks.count == 2)
        try await exercise(session, planner)
    }

    @Test func newTaskDraftReopensOnlyInItsOwnAccountAndNeverEntersSyncUntilSave() async throws {
        try await run { _, planner in
            let account = planner.account
            let other = UUID()
            let separate = try AccountStorage(origin: account.origin, id: other)
            defer { separate.close(); try? AccountStorage.erase(origin: account.origin, id: other) }
            let draft = NewTaskDraft(original: ["status": "open"], fields: [
                "title": "Pack the samples", "description": "Blue kit", "status": "in_progress",
                "project_id": 7, "importance": "high", "task_type_id": .null
            ], subtasks: "Collect\nLabel", typePath: "office/packing", due: Date(timeIntervalSince1970: 1800000000),
                                      dateOnly: "2027-01-18", timed: false,
                                      subtaskInput: "Label box", subtaskIndex: 1)
            try planner.persistTaskDraft(draft)
            #expect(planner.hasTaskDraft && !planner.hasPendingChanges && !planner.syncing)
            #expect(try separate.read("new-task.v1") == nil)
            planner.close()
            #expect(!planner.hasTaskDraft)
            #expect(throws: CancellationError.self) { try planner.persistTaskDraft(nil) }
            let reopened = try PlannerStore(account: account, storage: AccountStorage(origin: account.origin, id: account.id))
            defer { reopened.close() }
            #expect(reopened.taskDraft == draft)
            #expect(reopened.tasks.count == 2 && !reopened.hasPendingChanges)
            try reopened.persistTaskDraft(nil)
            #expect(!reopened.hasTaskDraft)
            #expect(try reopened.storage.read("new-task.v1") == nil)
            #expect(PlannerSyncFixture.server.withLock { $0.commands.isEmpty })
        }
    }

    @Test func failedLocalTransactionNeverPublishesOrUploadsAPartialDraft() async throws {
        try await run { _, planner in
            let blocker = try AccountStorage(origin: planner.account.origin, id: planner.account.id)
            defer { blocker.close() }
            let before = try planner.storage.read("outbox")
            let draft: JSON = ["title": "Sample kit"]
            let saved = NewTaskDraft(original: [:], fields: draft, subtasks: "Check labels",
                                     typePath: nil, due: .now, dateOnly: nil, timed: false)
            try planner.persistTaskDraft(saved)
            // A second SQLite writer prevents BEGIN IMMEDIATE. Exercise the real
            // failure path without filling the simulator's disk.
            try blocker.transaction {
                #expect(throws: AccountStorage.Failure.self) {
                    try planner.createTask(draft, subtasks: ["Check labels"])
                }
            }
            #expect(planner.tasks.count == 2)
            #expect(!planner.hasPendingChanges && !planner.syncing)
            #expect(try planner.storage.read("outbox") == before)
            #expect(planner.taskDraft == saved)
            #expect(try planner.storage.read("new-task.v1") != nil)
            await planner.refresh()
            #expect(PlannerSyncFixture.server.withLock { $0.commands.isEmpty })
            let local = try planner.createTask(draft, subtasks: ["Check labels"])
            #expect(!planner.hasTaskDraft)
            #expect(try planner.storage.read("new-task.v1") == nil)
            #expect(local == -1)
            #expect(planner.operations.count == 2)
            #expect(planner.tasks.last?["subtasks"].array.first?["title"] == "Check labels")
        }
    }

    @Test func correctionSurvivesUncertainResponseButNeverLocksAnUnsentDraft() async throws {
        try await run { _, planner in
            let account = planner.account
            let body: JSON = ["operation_id": .string(UUID().uuidString.lowercased()), "revision": 3,
                              "name": .null, "task_type_id": 7, "effective_at": TrackingTime.stamp(.now)]
            PlannerSyncFixture.server.withLock { $0.offlineFirstTask = true }
            try planner.edit(planner.tasks[0], changes: ["title": "Pending"])
            await #expect(throws: PlannerFailure.waiting) { try await planner.correctRecording(42, body: body) }
            #expect(try planner.pendingCorrection(42) == nil)
            #expect(PlannerSyncFixture.server.withLock { $0.corrections.isEmpty })

            PlannerSyncFixture.server.withLock { $0.offlineFirstTask = false }
            try await planner.flush()
            await #expect(throws: HTTPFailure.self) { try await planner.correctRecording(42, body: body) }
            #expect(planner.pendingCorrectionIDs == [42])
            planner.close()
            let storage = try AccountStorage(origin: account.origin, id: account.id)
            let reopened = try PlannerStore(account: account, storage: storage)
            defer { reopened.close() }
            let tracking = TrackingStore(account: account, storage: storage)
            let assistant = AssistantSession(planner: reopened, tracking: tracking, day: DayAssistant(planner: reopened))
            let work = AccountWork(assistant: assistant, voice: VoiceCapture(planner: reopened, tracking: tracking))
            #expect(work.instruction?.contains("corrections") == true)
            let saved = try #require(try reopened.pendingCorrection(42))
            #expect(saved.object["name"] == .null)
            #expect(reopened.pendingCorrectionIDs == [42])
            #expect(PlannerSyncFixture.server.withLock { $0.corrections } == [body])
            try await reopened.correctRecording(42, body: ["name": "Different draft"])
            #expect(PlannerSyncFixture.server.withLock { $0.corrections } == [body, body])
            #expect(try storage.pendingCorrectionIDs().isEmpty)
            #expect(!work.pending)
        }
    }

    @Test func pauseStopsAdmissionWhileDisjointAndPreviouslyAcceptedEditsDrain() async throws {
        try await run { _, planner in
            PlannerSyncFixture.server.withLock { $0.writes = false; $0.offlineFirstTask = true }
            try planner.edit(planner.tasks[0], changes: ["title": "Waiting"])
            try planner.edit(planner.tasks[1], changes: ["title": "Independent"])
            let original = try #require(planner.operations.first)
            await planner.refresh()
            #expect(planner.operations.map(\.id) == [original.id])
            #expect(PlannerSyncFixture.server.withLock { $0.tasks[1]["title"] } == "Independent")
            #expect(!planner.writesEnabled)
            #expect(throws: PlannerFailure.self) { try planner.edit(planner.tasks[1], changes: ["title": "Paused"]) }
            #expect(throws: PlannerFailure.self) { try planner.createTask(["title": "Paused"], subtasks: []) }
            PlannerSyncFixture.server.withLock { $0.offlineFirstTask = false }
            try await planner.flush()
            let server = PlannerSyncFixture.server.withLock { $0 }
            #expect(server.commands.map { $0["target"] } == [1, 2, 1])
            #expect(server.commands.first == server.commands.last)
            #expect(server.tasks[0]["title"] == "Waiting")
            #expect(!planner.hasPendingChanges && !planner.writesEnabled)
            let bytes = try #require(try planner.storage.read("planner"))
            #expect(try JSONDecoder().decode(JSON.self, from: bytes)["writes_enabled"] == false)
            PlannerSyncFixture.server.withLock { $0.writes = true }
            await planner.refresh()
            #expect(planner.writesEnabled)
            #expect(planner.revision == server.revision)
        }
    }

    @Test func staleTitleRetainsItsDependentDraftAndProtectsUnrelatedFields() async throws {
        try await run { _, planner in
            let observed = planner.tasks[0]
            PlannerSyncFixture.server.withLock { $0.tasks[0]["title"] = "Other device"; $0.revision += 1 }
            try planner.edit(observed, changes: ["title": "Local"])
            try planner.edit(planner.tasks[0], changes: ["title": "Local again"])
            try planner.edit(planner.tasks[1], changes: ["title": "Disjoint"])
            await planner.refresh()
            let queue = try #require(try planner.storage.read("outbox"))
            let saved = try JSONDecoder().decode(PlannerJournal.self, from: queue)
            try #require(saved.operations.map { $0.action["values"]["title"] } == ["Local", "Local again"])
            #expect(saved.operations.allSatisfy { $0.rejection != nil })
            #expect(planner.tasks.map { $0["title"] } == ["Other device", "Disjoint"])
            #expect(PlannerSyncFixture.server.withLock { $0.commands.map { $0["target"] } } == [1, 2])
            await #expect(throws: PlannerFailure.self) { try await planner.flush() }
            for op in saved.operations { try planner.discard(op) }
            try planner.edit(observed, changes: ["description": "New details"])
            try await planner.flush()
            #expect(planner.tasks[0]["title"] == "Other device")
            #expect(planner.tasks[0]["description"] == "New details")
        }
    }

    @Test func choosingUnsetOnAnEmptyTypeStillReachesTheServer() async throws {
        try await run { _, planner in
            let row = planner.tasks[0]
            let changes: JSON = ["title": row["title"], "description": "Add captions", "task_type_id": .null]
            try planner.edit(row, changes: changes, clearingType: true)
            try planner.edit(planner.tasks[1], changes: ["description": "Untouched type", "task_type_id": .null])
            try await planner.flush()
            let sent = PlannerSyncFixture.server.withLock { $0.commands }
            #expect(sent.map { $0["values"] } == [["description": "Add captions", "task_type_id": .null],
                                                  ["description": "Untouched type"]])
            #expect(sent.first?["expected"] == ["description": "First", "task_type_id": .null])
        }
    }

    @Test(arguments: [409, 410])
    func expiredCheckpointRechecksReceiptWithoutReplayingChange(_ status: Int) async throws {
        try await run { _, planner in
            PlannerSyncFixture.server.withLock { $0.checkpointError = status }
            try planner.edit(planner.tasks[0], changes: ["title": "Updated"])
            let id = try #require(planner.operations.first?.id)
            await planner.refresh()
            let server = PlannerSyncFixture.server.withLock { $0 }
            try #require(server.snapshots.count == 3)
            #expect(server.snapshots[1]["base"] == "window")
            #expect(server.snapshots[2]["base"].isNull && server.snapshots[2]["revision"].isNull)
            #expect(server.snapshots[2]["operations"] == [.string(id)])
            #expect(server.commands.count == 1)
            #expect(!planner.hasPendingChanges && planner.issue == nil)
        }
    }

    @Test func unchangedRevisionStillRollsTheReportingDayAndExpiresOldWindows() async throws {
        try await run { _, planner in
            #expect(planner.days.first?["date"] == "2026-12-20")
            for seconds in [1, 2, 59, 1, -120] {
                PlannerSyncFixture.server.withLock { $0.now.addTimeInterval(Double(seconds)) }
                await planner.refresh()
                if seconds == 2 { #expect(planner.days.first?["date"] == "2026-12-21") }
            }
            let reads = PlannerSyncFixture.server.withLock { $0.snapshots.map { $0["revision"] } }
            #expect(reads == [.null, 1, .null, 1, .null, .null])
        }
    }

    @Test(.timeLimit(.minutes(1)), arguments: [false, true])
    func pendingUploadRequiresExplicitDiscardUnlessRevoked(_ revoked: Bool) async throws {
        try await run { session, planner in
            let account = planner.account
            let tracking = TrackingStore(account: account, storage: planner.storage)
            planner.tracking = tracking
            let assistant = AssistantSession(planner: planner, tracking: tracking, day: DayAssistant(planner: planner))
            let work = AccountWork(assistant: assistant, voice: VoiceCapture(planner: planner, tracking: tracking))
            PlannerSyncFixture.server.withLock { $0.hold = true }
            try planner.edit(planner.tasks[0], changes: ["title": "Private draft"])
            while PlannerSyncFixture.server.withLock({ $0.commands.isEmpty }) {
                try await Task.sleep(for: .milliseconds(10))
            }
            try #require(work.pending)
            await #expect(throws: AccountChange.PendingChanges.self) {
                try await session.apply(.signOutEverywhere, to: account, hasPendingChanges: work.pending)
            }
            #expect(session.active === account)
            #expect(planner.tasks.first?["title"] == "Private draft")
            if revoked {
                await #expect(throws: HTTPFailure.self) { try await account.data(.init(.get, "forbidden")) }
            } else { session.signOut() }
            #expect(session.active == nil)
            #expect(!planner.ready && !planner.writesEnabled)
            #expect(planner.tasks.isEmpty && planner.operations.isEmpty)
            let reopened = try AccountStorage(origin: account.origin, id: account.id)
            defer { reopened.close() }
            #expect(try reopened.read("planner") == nil)
            #expect(try reopened.read("outbox") == nil)
            await #expect(throws: CancellationError.self) { try await account.info() }
        }
    }
}
