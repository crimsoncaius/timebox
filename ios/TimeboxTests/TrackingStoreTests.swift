import Foundation
import Synchronization
import Testing
import TimeboxCore
@testable import Timebox

private final class TrackingLinkFixture: AuthenticatedAccountFixture, @unchecked Sendable {
    override func receive(_ url: URL, body: JSON) {
        switch url.path {
        case "/activity":
            // The plan crosses midnight and shares an ID with a different lane.
            let plan: JSON = ["id": 19, "task_id": 12, "start_at": "2026-12-19T23:45:00Z",
                              "end_at": "2026-12-20T00:45:00Z", "name": "Linked plan"]
            let actual: JSON = ["id": 19, "task_id": 12, "planned_block_id": 19,
                                "start_at": "2026-12-20T00:00:00Z", "end_at": .null, "note": "Recording only"]
            respond(["protocol": "activity-online-v1", "cursor": 2, "server_at": "2026-12-20T00:20:00Z",
                     "full_snapshot": true, "offline_ready": true, "reporting_timezone": "UTC",
                     "current": actual, "records": [actual], "plans": [plan]])
        case "/tasks/15":
            respond(["id": 15, "title": "Archived", "description": "Preserve", "archived_at": "2026-12-10T00:00:00Z"])
        case "/tasks/12/current-description":
            guard request.httpMethod == "PATCH",
                  body == ["activity_id": 19, "start_at": "2026-12-20T00:00:00Z",
                           "description": "Task only", "expected_description": "Original"] else {
                return respond(["detail": "The Task Description changed."], 409)
            }
            respond(["id": 12, "description": "Task only"])
        case "/sync/battle-plan/snapshot":
            respond(["revision": 2, "writes_enabled": true, "receipts": [],
                     "tasks": ["items": [["id": 12, "description": "Task only", "status": "open"]]]])
        default: respond([:], 503)
        }
    }
}

private final class FocusNotesFixture: AuthenticatedAccountFixture, @unchecked Sendable {
    static let stopped = Mutex(false)

    override func receive(_ url: URL, body: JSON) {
        let saving = url.path == "/activity/commands"
        if saving && Self.stopped.withLock({ $0 }) {
            return respond(["detail": "The Current Activity changed."], 422)
        }
        var row: JSON = ["id": 42, "start_at": "2026-12-20T00:00:00Z", "end_at": .null, "note": "Original"]
        var packet: JSON = ["protocol": "activity-online-v1", "cursor": 1, "server_at": "2026-12-20T00:20:00Z",
                            "full_snapshot": true, "offline_ready": true, "reporting_timezone": "UTC"]
        if saving {
            guard body["current_note_only"] == true && body["target_id"] == 42 else { return respond([:], 400) }
            row["note"] = body["note"]
            packet["cursor"] = 2
            packet["acknowledgement"] = ["operation_id": body["operation_id"], "outcome": "applied"]
        }
        if Self.stopped.withLock({ $0 }) {
            packet["cursor"] = 3
            row["end_at"] = "2026-12-20T00:19:00Z"
        }
        packet["records"] = [row]
        packet["current"] = row["end_at"].isNull ? row : .null
        respond(packet)
    }
}

private final class CheckInFixture: AuthenticatedAccountFixture, @unchecked Sendable {
    static let offline = Mutex(false)

    override func receive(_ url: URL, body: JSON) {
        if Self.offline.withLock({ $0 }) || url.path != "/activity" { return respond([:], 503) }
        let row: JSON = ["id": 42, "start_at": "2026-12-20T00:00:00Z", "end_at": .null]
        respond(["protocol": "activity-online-v1", "cursor": 1, "server_at": "2026-12-20T00:20:00Z",
                 "full_snapshot": true, "offline_ready": true, "reporting_timezone": "UTC",
                 "check_in": ["question": ["id": "remote", "activity_id": 42]],
                 "current": row, "records": [row]])
    }
}

private final class RejectedCorrectionFixture: AuthenticatedAccountFixture, @unchecked Sendable {
    static let commands = Mutex<[JSON]>([])

    override func receive(_ url: URL, body: JSON) {
        if url.path == "/activity/commands" {
            Self.commands.withLock { $0.append(body) }
            if body["kind"] == "edit" { return respond(["detail": "Only active tasks can record Actual time"], 422) }
            guard body["kind"] == "stop", body["target_id"] == 42, body["stop_if_unchanged"] == true else {
                return respond([:], 400)
            }
        }
        let end = Self.commands.withLock { $0.first { $0["kind"] == "stop" }?["effective"]["at"] ?? .null }
        let past: JSON = ["id": 41, "task_id": 12, "start_at": "2026-12-20T00:00:00Z", "end_at": "2026-12-20T00:05:00Z"]
        let row: JSON = ["id": 42, "start_at": "2026-12-20T00:10:00Z", "end_at": end]
        var packet: JSON = ["protocol": "activity-online-v1", "cursor": end.isNull ? 1 : 2,
                            "server_at": "2026-12-20T00:20:00Z", "full_snapshot": true, "offline_ready": true,
                            "reporting_timezone": "UTC", "records": [past, row], "current": end.isNull ? row : .null]
        if url.path == "/activity/commands" {
            packet["acknowledgement"] = ["operation_id": body["operation_id"], "outcome": "applied"]
        }
        respond(packet)
    }
}

@MainActor
struct TrackingStoreTests {
    @Test func rejectedCorrectionSendsTheIndependentStopInTheSameSync() async throws {
        RejectedCorrectionFixture.commands.withLock { $0 = [] }
        let session = await syntheticAccountSession(protocolClass: RejectedCorrectionFixture.self)
        let account = try #require(session.active)
        let storage = try AccountStorage(origin: account.origin, id: account.id)
        let store = TrackingStore(account: account, storage: storage)
        defer {
            store.close()
            storage.close()
            try? AccountStorage.erase(origin: account.origin, id: account.id)
            withExtendedLifetime(session) {}
        }
        await store.refresh()
        let past = try #require(store.records.first)
        let end = try #require(TrackingTime.parse("2026-12-20T00:19:01.123456Z"))
        let edit = try store.submit(.edit, target: past, start: TrackingTime.parse(past["start_at"]),
                                    end: TrackingTime.parse(past["end_at"]), fields: ["task_id": 12, "note": "Keep me"])
        let stop = try store.submit(.stop, target: store.current, start: end)
        await store.refresh()
        let sent = RejectedCorrectionFixture.commands.withLock { $0 }
        #expect(sent.map { $0["operation_id"].string } == [edit, stop])
        #expect(store.issue == nil && store.needsReview && !store.hasPendingChanges)
        #expect(store.rejected.map { $0["operation_id"].string } == [edit] && store.current == nil)
        #expect(store.records.last?["end_at"] == TrackingTime.stamp(end))
    }

    @Test func omittedCheckInDoesNotNeedAttentionButSyncIssuesAndPendingChangesDo() async throws {
        CheckInFixture.offline.withLock { $0 = false }
        let session = await syntheticAccountSession(protocolClass: CheckInFixture.self)
        let account = try #require(session.active)
        let storage = try AccountStorage(origin: account.origin, id: account.id)
        let store = TrackingStore(account: account, storage: storage)
        defer {
            store.close()
            storage.close()
            try? AccountStorage.erase(origin: account.origin, id: account.id)
            withExtendedLifetime(session) {}
        }
        await store.refresh()
        #expect(store.snapshot["check_in"]["question"]["id"] == "remote")
        #expect(store.current?.id == 42 && !store.needsAttention)
        CheckInFixture.offline.withLock { $0 = true }
        await store.refresh()
        #expect(store.issue != nil && store.needsAttention)
        CheckInFixture.offline.withLock { $0 = false }
        await store.refresh()
        #expect(!store.needsAttention)
        CheckInFixture.offline.withLock { $0 = true }
        try store.submit(.stop, target: store.current, start: store.now)
        #expect(store.hasPendingChanges && store.needsAttention)
    }

    @Test func focusKeepsOneEditorThroughARejectedSaveAndRemoteStopUntilDiscard() async throws {
        FocusNotesFixture.stopped.withLock { $0 = false }
        let session = await syntheticAccountSession(protocolClass: FocusNotesFixture.self)
        let account = try #require(session.active)
        let storage = try AccountStorage(origin: account.origin, id: account.id)
        let store = TrackingStore(account: account, storage: storage)
        defer {
            store.close()
            storage.close()
            try? AccountStorage.erase(origin: account.origin, id: account.id)
            withExtendedLifetime(session) {}
        }
        await store.refresh()
        let original = try #require(store.current)
        try await store.saveCurrentNote("Confirmed", activity: original)
        let confirmed = try #require(store.current)
        #expect(confirmed["note"] == "Confirmed" && !store.hasPendingChanges)
        store.configureFocus(active: true)
        store.showNotes(confirmed)
        guard case .notes(let editor) = store.panel else { Issue.record("Expected Notes"); return }
        editor.draft = "Keep me"
        FocusNotesFixture.stopped.withLock { $0 = true }
        await #expect(throws: HTTPFailure.self) { try await store.saveCurrentNote("Keep me", activity: confirmed) }
        #expect(store.current == confirmed && !store.hasPendingChanges)
        await store.refresh()
        #expect(!store.focused && store.presentsFocus && store.current == nil)
        guard case .notes(let retained) = store.panel else { Issue.record("Notes closed on Stop"); return }
        #expect(retained === editor && retained.draft == "Keep me" && retained.changed)
        await #expect(throws: TrackingError.self) { try await store.saveCurrentNote("Keep me", activity: confirmed) }
        store.panel = nil
        #expect(!store.presentsFocus && !store.hasPendingChanges)
    }

    @Test func focusAndTrackingHaveDistinctElapsedLabels() {
        #expect(TrackingLabel.elapsed(0) == "0 secs")
        #expect(TrackingLabel.elapsed(3605) == "1 hour 5 secs")
        #expect(TrackingLabel.elapsed(91_261) == "1 day 1 hour 21 mins 1 sec")
        #expect(TrackingLabel.runningTime(59) == "0:59")
        #expect(TrackingLabel.runningTime(3600) == "1:00:00")
        #expect(TrackingLabel.secondary(["name": "Walk", "task_type": ["name": "unspecified"]]) == nil)
        #expect(TrackingLabel.secondary(["name": "Walk", "task_type": ["name": "Health"]]) == "Health")
    }

    @Test func transitionTimelineSnapsInsideTheEditableRange() {
        let now = Date(timeIntervalSince1970: 1_800_000_925)
        let window = TrackingTransitionWindow(around: now)
        #expect(window.end.timeIntervalSince(window.start) == 10_800)
        #expect(now.timeIntervalSince(window.start) == 8_125)
        let first = window.start.addingTimeInterval(1_234.5)
        let boundary = window.start.addingTimeInterval(2_700.45)
        let edges = [first.addingTimeInterval(-20), boundary, now.addingTimeInterval(10)]
        func selected(_ fraction: Double) -> Date {
            window.selected(fraction: fraction, earliest: first, now: now, boundaries: edges)
        }
        #expect(selected(0) == first)
        #expect(selected(0.25) == boundary)
        #expect(selected(0.5) == window.start.addingTimeInterval(5_400))
        #expect(selected(1) == now)
    }

    private func withStorage(_ test: (ActiveAccount, AccountStorage) async throws -> Void) async throws {
        let session = await syntheticAccountSession()
        let account = try #require(session.active)
        let id = UUID()
        let storage = try AccountStorage(origin: account.origin, id: id)
        defer {
            storage.close()
            try? AccountStorage.erase(origin: account.origin, id: id)
            withExtendedLifetime(session) {}
        }
        try await test(account, storage)
    }

    @Test func failedColdRefreshKeepsOriginalOperationAndBlocksAnotherRecording() async throws {
        try await withStorage { account, storage async throws in
            var journal = TrackingJournal(account: account.id, origin: account.origin)
            try journal.accept(["protocol": "activity-online-v1", "server_at": TrackingTime.stamp(.now),
                                "full_snapshot": true, "offline_ready": true, "cursor": 1, "records": []])
            let operation = try journal.append(.start, now: .now, fields: ["name": "Offline"])
            try storage.write(JSONEncoder().encode(journal), for: "activity-v1")
            let store = TrackingStore(account: account, storage: storage)
            #expect(store.hasPendingChanges && !store.ready && store.current == nil)
            #expect(store.hasOperation(operation))
            // The synthetic session returns 404 for Activity Tracking.
            await store.refresh()
            #expect(store.issue != nil && store.hasPendingChanges)
            #expect(throws: TrackingError.self) { try store.submit(.start, fields: ["name": "Second"]) }
            store.configureFocus(wake: false)
            store.close()
            let bytes = try #require(try storage.read("activity-v1"))
            let reopened = try JSONDecoder().decode(TrackingJournal.self, from: bytes)
            #expect(!reopened.keepAwake)
            #expect(reopened.first == journal.first)
            #expect(reopened.device == journal.device)
        }
    }

    @Test func wrongAccountOrMalformedJournalCannotBeOverwritten() async throws {
        try await withStorage { account, storage async throws in
            let other = TrackingJournal(account: UUID(), origin: account.origin)
            for data in [try JSONEncoder().encode(other), Data("incomplete".utf8)] {
                try storage.write(data, for: "activity-v1")
                let store = TrackingStore(account: account, storage: storage)
                #expect(store.hasPendingChanges && !store.ready && store.issue != nil)
                store.configureFocus(wake: false)
                await store.refresh()
                #expect(try storage.read("activity-v1") == data)
                store.close()
            }
        }
    }

    @Test func unchangedRecordingHasNoSaveUntilTimeOrMetadataChanges() throws {
        let start = try #require(TrackingTime.parse("2026-12-19T17:48:30.663490Z"))
        let end = start.addingTimeInterval(1800)
        let record: JSON = ["start_at": TrackingTime.stamp(start), "end_at": TrackingTime.stamp(end),
                            "name": "Sort samples", "task_id": 4, "task_type_id": 7]
        func changed(_ row: JSON, stop: Date?, note: String = "", taskID: Int? = 4) -> Bool {
            TrackingEditor.changed(row, start: start, end: stop, name: "Sort samples", note: note,
                                   taskID: taskID, typeID: 7, path: nil)
        }
        #expect(!changed(record, stop: end))
        #expect(!changed(record.merging(["end_at": .null]), stop: nil))
        #expect(changed(record, stop: end.addingTimeInterval(60)))
        #expect(changed(record, stop: end, note: "Blue kit"))
        #expect(changed(record, stop: end, taskID: nil))
    }

    @Test func openingAnActualBlockOrGapCreatesOnlyAnEditorDraft() async throws {
        try await withStorage { account, storage async throws in
            let store = TrackingStore(account: account, storage: storage)
            let start = Date(timeIntervalSince1970: 1_800_000_000)
            let interval = DateInterval(start: start, duration: 3600)
            store.showGap(interval, at: start.addingTimeInterval(1200))
            guard case .editor(nil, let from, let to) = store.panel else { Issue.record("Missing gap draft"); return }
            #expect(from == start.addingTimeInterval(1200))
            #expect(to == start.addingTimeInterval(3000))
            let row: JSON = ["id": 18, "start_at": TrackingTime.stamp(start), "end_at": .null]
            store.showEditor(row)
            guard case .editor(let draft, let from, nil) = store.panel else { Issue.record("Missing running draft"); return }
            #expect(draft == row && from == start)
            #expect(try storage.read("activity-v1") == nil)
            store.close()
            #expect(store.panel == nil)
        }
    }

    @Test func recordingLinksOpenTheCorrectTaskAndOvernightPlanAndEditOnlyItsDescription() async throws {
        let session = await syntheticAccountSession(protocolClass: TrackingLinkFixture.self)
        let account = try #require(session.active)
        let storage = try AccountStorage(origin: account.origin, id: account.id)
        defer {
            storage.close()
            try? AccountStorage.erase(origin: account.origin, id: account.id)
            withExtendedLifetime(session) {}
        }
        let linked: JSON = ["id": 12, "title": "Write", "description": "Original", "status": "open"]
        let block: JSON = ["id": 19, "lane": "planned", "task_id": 12, "start_minute": 1425, "end_minute": 1440,
                           "start_at": "2026-12-19T23:45:00Z", "end_at": "2026-12-20T00:45:00Z"]
        let snapshot: JSON = ["revision": 1, "writes_enabled": true, "tasks": ["items": [linked], "timezone": "UTC"],
                              "days": [["date": "2026-12-19", "time_blocks": [block]]], "online_blocks": [19]]
        try storage.write(JSONEncoder().encode(snapshot), for: "planner")
        let planner = try PlannerStore(account: account, storage: storage)
        let store = TrackingStore(account: account, storage: storage)
        planner.tracking = store
        store.planner = planner
        defer { planner.close() }
        await store.refresh()
        let current = try #require(store.current)
        let baseline = try await TrackingLinks.task(for: current, planner: planner)
        #expect(baseline == linked)
        let archived = try await TrackingLinks.task(for: ["task_id": 15], planner: planner)
        #expect(TrackingLinks.inactive(archived) && archived["description"] == "Preserve")
        let plan = try #require(store.snapshot["plans"].array.first)
        let model = DayModel(planner: planner, tracking: store)
        let item = try await TrackingLinks.plannedBlock(plan, model: model)
        #expect(item.kind == .plan && item.record.id == current["planned_block_id"].int)
        #expect(item.sourceDate == "2026-12-19" && item.interval.duration == 3600)
        #expect(planner.operations.isEmpty)
        try await TrackingLinks.saveDescription("Task only", activity: current, baseline: baseline, store: store, planner: planner)
        #expect(planner.operations.isEmpty)
        #expect(planner.tasks.first?["description"] == "Task only")
        #expect(store.current == current && !store.hasPendingChanges)
        await #expect(throws: TrackingError.self) {
            try await TrackingLinks.saveDescription("Stale", activity: current, baseline: baseline, store: store, planner: planner)
        }
        #expect(planner.operations.isEmpty)
    }

    @Test func descriptionChangeRequiresTheOriginalTaskAndRunningActivity() throws {
        let task: JSON = ["id": 2, "description": "Initial", "status": "open"]
        let activity: JSON = ["id": 3, "task_id": 2, "note": "Do not copy", "start_at": "2026-12-20T00:00:00Z"]
        func patch(_ latest: JSON, _ current: JSON?) throws -> JSON {
            try TrackingLinks.descriptionPatch(activity: activity, baseline: task, current: current, latest: latest, text: "")
        }
        #expect(try patch(task, activity) == ["description": "", "expected_description": "Initial",
                                              "activity_id": 3, "start_at": activity["start_at"]])
        let changes: [JSON] = [["id": 8], ["archived_at": "now"], ["deleted_at": "now"],
                               ["description": "Updated elsewhere"], ["status": "completed"]]
        for change in changes {
            #expect(throws: TrackingError.self) { try patch(task.merging(change), activity) }
        }
        #expect(throws: TrackingError.self) { try patch(task, nil) }
        for change: JSON in [["id": 4], ["task_id": 5], ["end_at": "now"], ["start_at": "later"]] {
            #expect(throws: TrackingError.self) { try patch(task, activity.merging(change)) }
        }
    }

    @Test func planNowRequiresConfirmationForLaterPlansAndRechecksThePreview() throws {
        let now = try #require(TrackingTime.parse("2026-12-20T10:00:00Z"))
        let current: JSON = ["id": 1, "name": "Meeting", "start_at": "2026-12-20T09:30:00Z", "end_at": "2026-12-20T10:15:00Z"]
        let later: JSON = ["id": 2, "name": "Lunch", "start_at": "2026-12-20T10:20:00Z", "end_at": "2026-12-20T10:31:00Z"]
        func preview(_ delay: Double, _ minutes: Int = 30, revision: JSON = "first") -> TrackingPlan {
            let snapshot: JSON = ["plan_now_revision": revision, "plans": [current, later]]
            return TrackingPlan(snapshot: snapshot, selected: ["name": "Reading"], start: now.addingTimeInterval(delay), minutes: minutes)
        }
        let reviewed = preview(0)
        #expect(!preview(0, 20).replacesLaterPlans)
        #expect(reviewed.replacesLaterPlans)
        let summary = reviewed.replacementSummary(in: .gmt)
        #expect(summary.contains("Meeting · 10:00 to 10:15"))
        #expect(summary.contains("Lunch · 10:20 to 10:30"))
        #expect(reviewed.hasSameEffects(as: preview(2)))
        #expect(!reviewed.hasSameEffects(as: preview(60))) // A trim now removes all of Lunch.
        #expect(!reviewed.hasSameEffects(as: preview(0, revision: "updated")))
        #expect(!reviewed.hasSameEffects(as: preview(0, 15)))
    }
}

extension TrackingStoreTests {
    private func stores(_ account: ActiveAccount, _ storage: AccountStorage) throws -> (PlannerStore, TrackingStore) {
        let state: JSON = ["revision": 1, "writes_enabled": true, "tasks": [
            "items": [["id": 12, "title": "Check planner", "status": "open", "completed_at": .null]]
        ]]
        try storage.write(JSONEncoder().encode(state), for: "planner")
        let planner = try PlannerStore(account: account, storage: storage)
        let tracking = TrackingStore(account: account, storage: storage)
        planner.tracking = tracking
        tracking.planner = planner
        return (planner, tracking)
    }

    @Test func pendingDecisionReservesPlannerAndTrackingUntilRecovered() async throws {
        try await withStorage { account, storage async throws in
            let (planner, tracking) = try stores(account, storage)
            defer { planner.close() }
            #expect(planner.writesEnabled)
            #expect(!planner.blocksTracking)
            let pointer: JSON = ["operation_id": .string(UUID().uuidString)]
            try storage.write(JSONEncoder().encode(pointer), for: "assistant-confirmation.v1")
            let decisions = ProposalDecisions(planner: planner, tracking: tracking)
            defer { withExtendedLifetime(decisions) {} }
            #expect(decisions.pending)
            #expect(!planner.writesEnabled)
            #expect(planner.blocksTracking)
            #expect(throws: PlannerFailure.paused) { try planner.submit(["kind": "create", "values": ["title": "Later"]]) }
            await #expect(throws: PlannerFailure.waiting) { try await planner.request(.post, "assistant/example") }
            // Only the existing decision can reach the synthetic transport.
            await #expect(throws: HTTPFailure.self) {
                try await planner.request(.post, "assistant/example", allowPendingDecision: true)
            }
            #expect(planner.operations.isEmpty)
        }
    }

    @Test func unconfirmedCompletionSurvivesServerErrorsAndBlocksOnlineChanges() async throws {
        try await withStorage { account, storage async throws in
            let (planner, _) = try stores(account, storage)
            defer { planner.close() }
            let task = try #require(planner.tasks.first)
            let id = try planner.complete(task)
            try planner.undo(id)
            #expect(planner.tasks.first?["status"] == "open")
            #expect(planner.blocksTracking)
            // The synthetic transport returns 404. Only 409 and 422 are final.
            await planner.refresh()
            await #expect(throws: PlannerFailure.waiting) { try await planner.request(.post, "example") }
            let bytes = try #require(try storage.read("outbox"))
            let queue = try JSONDecoder().decode(PlannerJournal.self, from: bytes)
            #expect(queue.upload?.id == id)
            #expect(queue.operations.count == 2)
            #expect(queue.operations.last?.action["values"]["operation"].string == id)
            #expect(queue.operations.compactMap(\.rejection).isEmpty)
        }
    }
}
