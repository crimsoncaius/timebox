import Foundation
import Testing
@testable import TimeboxCore

struct PlannerJournalTests {
    let base: JSON = [
        "tasks": ["items": [["id": 1, "title": "A"], ["id": 2, "title": "B"]]],
        "days": [["date": "2026-04-05", "meta": ["server_now_iso": "a"], "time_blocks": []]],
        "recurring": ["2026-04-05": []], "writes_enabled": true, "token": "before", "revision": 1,
        "online_blocks": [14], "task_types": [["id": 2, "name": "unspecified"]]
    ]

    @Test func integralIDsNullAndBooleanRemainDistinct() throws {
        let fields: JSON = ["a": 1, "b": true, "c": .null, "d": 9_007_199_254_740_993, "e": 4.5]
        let value = try JSONDecoder().decode(JSON.self, from: JSONEncoder().encode(fields))
        #expect(value == fields)
        #expect(value.object["missing"] == nil)
        #expect(value.object["c"] == .null)
        #expect(value["b"].int == nil)
    }

    @Test func initialOutboxFormatReopensAtCapacityWithoutLosingAnOperation() throws {
        // Keep the stored v1 shape independent of the current encoder.
        let operations: [JSON] = (1...4095).map { id in
            let key = JSON.string(UUID().uuidString.lowercased())
            return ["id": key, "accepted": 800000000, "created": [.int(-id)],
                    "action": ["kind": "create", "operation_id": key, "values": ["title": "Pending"]]]
        }
        let v1: JSON = ["operations": .array(operations), "aliases": .object([:]), "next": -4096]
        var journal = try JSONDecoder().decode(PlannerJournal.self, from: JSONEncoder().encode(v1))
        let action: JSON = ["kind": "create", "values": ["title": "Last"]]
        let last = try journal.append(action)
        #expect(last.localID == -4096)
        #expect(throws: PlannerFailure.waiting) { try journal.append(action) }
        let restored = try JSONDecoder().decode(PlannerJournal.self, from: JSONEncoder().encode(journal))
        #expect(restored.operations.count == 4096)
        #expect(restored.operations.first?.id == operations.first?["id"].string)
        #expect(restored.operations.last?.id == last.id)
    }

    @Test func provisionalTypePathBelongsToTheNewTaskOnly() throws {
        var journal = PlannerJournal()
        let created = try journal.append(["kind": "create", "values": ["title": "Review", "task_type_path": "work/design"]])
        let local = PlannerProjection(snapshot: base, journal: journal)
        #expect(local.types == base["task_types"].array)
        #expect(local.tasks.last?["task_type"]["name"] == "work/design")
        #expect(journal.command(created)["values"].object["task_type_id"] == nil)
        _ = try journal.append(["kind": "edit", "target": .int(created.localID),
                                "values": ["task_type_id": .null], "expected": ["task_type_id": .null]])
        #expect(PlannerProjection(snapshot: base, journal: journal).tasks.last?["task_type"].isNull == true)
    }

    @Test func replayAfterCommitAndDependentRename() throws {
        var journal = PlannerJournal()
        let created = try journal.append(["kind": "create", "values": ["title": "Blue"]])
        let edit = try journal.append(["kind": "edit", "target": .int(created.localID),
                                       "values": ["title": "Green"], "expected": ["title": "Blue"]])
        journal = try JSONDecoder().decode(PlannerJournal.self, from: JSONEncoder().encode(journal))
        #expect(journal.upload?.action == created.action)
        let projected = PlannerProjection(snapshot: base, journal: journal)
        #expect(projected.tasks.last?["title"] == "Green")
        #expect(projected.pending.contains(created.localID))
        let ack: JSON = ["revision": 2, "task_id": 3, "operation_id": .string(created.id)]
        #expect(throws: PlannerFailure.inconsistent) { try journal.reconcile(["revision": 1, "receipts": [ack]]) }
        #expect(journal.upload?.id == created.id)
        try journal.reconcile(["revision": 2, "receipts": [ack]])
        #expect(journal.upload?.id == edit.id)
        #expect(journal.command(edit)["target"] == 3)
        #expect(journal.command(edit)["operation_id"].string == edit.id)
        #expect(journal.resolve(created.localID) == 3)
    }

    @Test func rejectDependentsPreservesOtherWork() throws {
        var journal = PlannerJournal()
        let type = try journal.append(["kind": "type_create", "values": ["name": "a/b", "paths": ["a", "a/b"]]])
        let task = try journal.append(["kind": "create", "values": ["title": "A", "task_type_id": .int(type.localID)]])
        _ = try journal.append(["kind": "create", "values": ["parent_id": .int(task.localID), "title": "Child"]])
        let free = try journal.append(["kind": "create", "values": ["title": "B"]])
        journal.reject(type.id, reason: "Conflict")
        #expect(journal.upload?.id == free.id)
        #expect(journal.operations.filter { $0.rejection != nil }.count == 3)
        #expect(PlannerProjection(snapshot: base, journal: journal).tasks.count == 3)
        journal.discard(free.id)
        #expect(journal.upload?.id == free.id)
    }

    @Test func incrementalWindowPreservesOrderingAndClocks() throws {
        var packet: JSON = ["revision": 2, "writes_enabled": true, "token": "after", "days": [],
            "recurring": [:], "tasks": ["items": [["id": 3, "title": "C"]]],
            "delta": ["base": "before", "revision": 1, "task_ids": [3, 2], "day_clocks": ["2026-04-05": "b"]]]
        let merged = try PlannerSnapshot.merging(packet, into: base)
        #expect(merged["tasks"]["items"].array.map(\.id) == [3, 2])
        #expect(merged["days"].array.first?["meta"]["server_now_iso"] == "b")
        #expect(merged["recurring"] == base["recurring"])
        packet["delta"]["base"] = "wrong"
        #expect(throws: PlannerFailure.inconsistent) { try PlannerSnapshot.merging(packet, into: base) }
        let paused = try PlannerSnapshot.merging(["revision": 1, "writes_enabled": false, "tasks": .null], into: base)
        #expect(paused["days"] == base["days"])
        #expect(paused["online_blocks"] == [14])
        #expect(paused["writes_enabled"] == false)
    }

    @Test func projectSubtaskAndTypeReferencesFollowReceipts() throws {
        var journal = PlannerJournal()
        let type = try journal.append(["kind": "type_create", "values": ["name": "home/art", "paths": ["home", "home/art"]]])
        let project = try journal.append(["kind": "project_create", "values": ["name": "Spring"]])
        let parent = try journal.append(["kind": "create", "values": ["title": "Paint",
            "project_id": .int(project.localID), "task_type_id": .int(type.localID)]])
        let child = try journal.append(["kind": "create", "values": ["title": "Draft", "parent_id": .int(parent.localID)]])
        _ = try journal.append(["kind": "check", "target": .int(child.localID), "values": ["checked": true]])
        let row = try #require(PlannerProjection(snapshot: base, journal: journal).tasks.last)
        #expect(row["task_type"]["name"] == "home/art")
        #expect(row["project"]["name"] == "Spring")
        #expect(row["subtasks"].array.first?["effectively_resolved"] == true)
        try journal.reconcile(["revision": 4, "receipts": [
            ["revision": 2, "operation_id": .string(type.id), "result": ["ids": [22, 23]]],
            ["revision": 3, "operation_id": .string(project.id), "task_id": 17]]])
        #expect(journal.command(parent)["values"]["task_type_id"] == 23)
        #expect(journal.command(parent)["values"]["project_id"] == 17)
    }
}

extension PlannerJournalTests {
    @Test func timeoutAndRejectionRespectResourceOrderAndEntityNamespaces() throws {
        var journal = PlannerJournal()
        let first = try journal.append(["kind": "edit", "target": 5, "values": ["title": "Local"]])
        _ = try journal.append(["kind": "edit", "target": 5, "values": ["description": "Pending"]])
        let child = try journal.append(["kind": "create", "values": ["parent_id": 5, "title": "New child"]])
        _ = try journal.append(["kind": "check", "target": .int(child.localID), "values": ["checked": true]])
        let other = try journal.append(["kind": "project_edit", "target": 5, "values": ["name": "Independent"]])
        #expect(journal.nextUpload(excluding: [first.id])?.id == other.id)
        journal.reject(first.id, reason: "Conflict")
        #expect(journal.operations.compactMap(\.rejection).count == 4)
        #expect(journal.upload?.id == other.id)
        #expect(throws: PlannerFailure.invalid) {
            try journal.append(["kind": "check", "target": .int(child.localID)])
        }
        let retry = try journal.append(["kind": "edit", "target": 5, "values": ["description": "New edit"]])
        journal.reject(other.id, reason: "Changed")
        #expect(journal.upload?.id == retry.id)
    }

    @Test func failedBlockDoesNotRejectAnUnrelatedBlockOnTheSameDay() throws {
        var journal = PlannerJournal()
        let first = try journal.append(["kind": "block_edit", "date": "2026-04-05", "target": 3])
        let second = try journal.append(["kind": "block_edit", "date": "2026-04-05", "target": 4])
        let nextDay = try journal.append(["kind": "block_edit", "date": "2026-04-06", "target": 5])
        #expect(journal.nextUpload(excluding: [first.id])?.id == nextDay.id)
        journal.reject(first.id, reason: "Changed")
        #expect(journal.upload?.id == second.id)
    }

    @Test func failedReceiptBatchIsAtomicAndPreservesNewlySubmittedEdits() throws {
        var journal = PlannerJournal()
        let a = try journal.append(["kind": "create", "values": ["title": "Alpha"]])
        let b = try journal.append(["kind": "create", "values": ["title": "Bravo"]])
        let first: JSON = ["operation_id": .string(a.id), "revision": 2, "task_id": 8]
        let second: JSON = ["operation_id": .string(b.id), "revision": 3, "task_id": 0]
        let concurrent = try journal.append(["kind": "edit", "target": .int(a.localID), "values": ["title": "New"]])
        #expect(throws: PlannerFailure.inconsistent) { try journal.reconcile(["revision": 4, "receipts": [first, second]]) }
        #expect(journal.resolve(a.localID) == a.localID)
        #expect(journal.operations.count == 3)
        try journal.reconcile(["revision": 4, "receipts": [first, second.merging(["task_id": 9])]])
        #expect(journal.upload?.id == concurrent.id)
        #expect(journal.command(concurrent)["target"] == 8)
    }

    @Test func plannedTypeClearAndFinalRemovalFollowServerSemantics() throws {
        var state = base
        state["task_types"] = [["id": 2, "name": "unspecified"], ["id": 3, "name": "work"]]
        state["tasks"]["items"] = [["id": 1, "task_type_id": 3, "ready_to_plan": true]]
        var journal = PlannerJournal()
        let create: JSON = ["kind": "block_create", "date": "2026-04-05",
                            "values": ["task_id": 1, "start_minute": 60, "end_minute": 90]]
        var cleared = create
        cleared["values"]["task_type_path"] = "unspecified"
        var alternate = PlannerJournal()
        _ = try alternate.append(cleared)
        func block(_ queue: PlannerJournal) -> JSON {
            PlannerProjection(snapshot: state, journal: queue).days[0]["time_blocks"].array.first ?? .null
        }
        #expect(block(alternate)["task_type_id"] == 2)
        let id = try journal.append(create).localID
        #expect(block(journal)["task_type_id"] == 3)
        _ = try journal.append(["kind": "block_edit", "date": "2026-04-05", "target": .int(id),
                                "values": ["task_type_id": .null]])
        #expect(block(journal)["task_type_id"] == 2)
        _ = try journal.append(["kind": "block_edit", "date": "2026-04-05", "target": .int(id),
                                "values": ["name": "Follow up"]])
        #expect(block(journal)["task_type_id"] == 2)
        _ = try journal.append(["kind": "block_delete", "date": "2026-04-05", "target": .int(id)])
        let current = PlannerProjection(snapshot: state, journal: journal)
        #expect(current.days[0]["planned_minutes"] == 0)
        #expect(current.tasks[0]["planned_dates"] == [])
        #expect(current.tasks[0]["ready_to_plan"] == false)
    }

    @Test func completionKeepsItsOriginalGenerationAcrossRestartAndConflict() throws {
        var state = base
        let original: JSON = ["id": 1, "status": "open", "completion_generation": 3]
        let captured: JSON = "2026-04-05T02:00:50Z"
        let legacy: JSON = ["status": "open", "completed_at": .null]
        #expect(legacy.completionExpectation == legacy)
        for expected in [legacy, original.completionExpectation] {
            var journal = PlannerJournal()
            let op = try journal.append(["kind": "complete", "target": 1, "expected": expected,
                                         "values": ["captured_at": captured]])
            let remote = original.merging(["completion_generation": 4, "reminder_at": "2026-04-06T00:00:00Z"])
            state["tasks"]["items"] = .array([remote])
            state["days"] = [["date": "2026-04-06", "meta": ["timezone": "UTC"], "time_blocks": [
                ["id": 10, "lane": "planned", "task_id": 1, "start_minute": 540, "note": "Keep"]]]]
            journal = try JSONDecoder().decode(PlannerJournal.self, from: JSONEncoder().encode(journal))
            let queued = try #require(journal.upload)
            #expect(journal.command(queued)["expected"] == expected)
            journal.reject(op.id, reason: "Review")
            #expect(journal.operations.first?.rejection == "Review")
            #expect(journal.operations.first?.action == op.action)
            let view = PlannerProjection(snapshot: state, journal: journal)
            #expect(view.tasks == [remote])
            #expect(view.days.first?["time_blocks"].array.first?["note"] == "Keep")
        }
    }

    @Test func completionUsesCapturedInstantAndUndoRestoresUnconfirmedPlan() throws {
        var state = base
        state["tasks"]["items"] = [["id": 1, "status": "in_progress", "completion_generation": 3, "planned_dates": ["2026-04-05"],
                                    "subtasks": [["id": 7, "checked": false]]]]
        state["days"] = [["date": "2026-04-05", "meta": ["timezone": "Asia/Singapore"],
                          "time_blocks": [
            ["id": 10, "lane": "planned", "task_id": 1, "start_minute": 600, "end_minute": 650],
            ["id": 11, "lane": "planned", "task_id": 1, "start_minute": 650, "end_minute": 700],
            ["id": 12, "lane": "planned", "task_id": 1, "start_minute": 710, "end_minute": 730,
             "start_at": "2026-04-05T02:00:00.123456Z"]
        ]]]
        let captured: JSON = "2026-04-05T02:00:00.123455Z"
        var journal = PlannerJournal()
        let completion = try journal.append(["kind": "complete", "target": 1, "values": [
            "captured_at": captured, "keep_id": 11]], now: Date(timeIntervalSince1970: 0))
        let done = PlannerProjection(snapshot: state, journal: journal)
        #expect(done.days[0]["time_blocks"].array.map(\.id) == [10, 11])
        #expect(done.tasks[0]["completed_at"] == captured)
        #expect(done.tasks[0].completionExpectation["completion_generation"] == 3)
        #expect(done.tasks[0]["subtasks"].array.first?["effectively_resolved"] == true)
        var reopened = journal
        _ = try reopened.append(["kind": "reopen", "target": 1, "expected": done.tasks[0].completionExpectation])
        #expect(PlannerProjection(snapshot: state, journal: reopened).tasks[0]["completion_generation"] == 4)
        _ = try journal.append(["kind": "undo", "target": 1, "values": [
            "operation": .string(completion.id), "previous": "in_progress"]])
        let undo = PlannerProjection(snapshot: state, journal: journal)
        #expect(undo.tasks[0]["status"] == "in_progress")
        #expect(undo.tasks[0].completionExpectation["completion_generation"] == 4)
        #expect(undo.days[0]["time_blocks"].array.map(\.id) == [10, 11, 12])
    }
}

struct PlannerCompletionReviewTests {
    private let blocked: JSON = ["is_blocked": true, "blocking_reason": "Need receipt", "ready_to_plan": true,
                                 "reminder_at": "2026-04-06T09:00:00Z"]
    private func snapshot(_ rows: [JSON]) -> JSON { ["tasks": ["items": .array(rows)]] }

    @Test func undoOfASavedCompletionShowsTheStateItWillRestore() throws {
        let before = blocked.merging(["id": 1, "title": "Review invoice", "status": "in_progress",
                                      "completion_generation": 3, "subtasks": []])
        var journal = PlannerJournal()
        // The completion has already left the queue. Only the Undo can say what it restores.
        _ = try journal.append(before.completionUndo("saved"))
        journal = try JSONDecoder().decode(PlannerJournal.self, from: JSONEncoder().encode(journal))
        let saved = before.merging(["status": "completed", "completed_at": "2026-04-05T02:00:00Z", "is_blocked": false,
                                    "blocking_reason": .null, "ready_to_plan": false, "reminder_at": .null])
        let row = try #require(PlannerProjection(snapshot: snapshot([saved]), journal: journal).tasks.first)
        #expect(row["status"] == "in_progress" && row["completed_at"].isNull)
        #expect(row.fields(Array(blocked.object.keys)) == blocked)
        #expect(row["completion_generation"] == 4)
        // An Undo queued by an older build keeps its previous projection.
        var older = PlannerJournal()
        _ = try older.append(["kind": "undo", "target": 1, "values": ["operation": "saved", "previous": "open"]])
        #expect(PlannerProjection(snapshot: snapshot([saved]), journal: older).tasks.first?["is_blocked"] == false)
    }

    @Test func rejectedCompletionsNameTheirTaskAndBothStates() throws {
        var journal = PlannerJournal()
        for (id, title) in [(1, "Write report"), (2, "Check graphics")] {
            let op = try journal.append(["kind": "complete", "target": .int(id), "expected": ["status": "in_progress"],
                                         "values": ["captured_at": "2026-04-05T02:00:00Z"]], title: title)
            journal.reject(op.id, reason: "The planner changed. Review the saved change.")
        }
        journal = try JSONDecoder().decode(PlannerJournal.self, from: JSONEncoder().encode(journal))
        #expect(journal.operations.allSatisfy { journal.command($0)["title"].isNull })
        let rows: [JSON] = [["id": 1, "title": "Final report", "status": "open", "is_blocked": true, "blocking_reason": "Need data"]]
        let reviews = journal.operations.compactMap { PlannerReview($0, target: $0.localID, tasks: rows) }
        #expect(reviews == [
            .init(title: "Final report", action: "Complete Task", saved: "Active → Done", current: "To Do · Blocked: Need data"),
            .init(title: "Check graphics", action: "Complete Task", saved: "Active → Done", current: "No longer in Tasks")
        ])
    }

    @Test func otherTaskChangesUseTheSameReview() throws {
        let rows: [JSON] = [["id": 1, "title": "Report", "status": "completed", "subtasks": [
            ["id": 7, "title": "Cite sources", "checked": false]]]]
        let cases: [(JSON, String, String, String, String)] = [
            (["kind": "reopen", "target": 1, "expected": ["status": "completed"]], "Report", "Reopen Task", "Done → To Do", "Done"),
            (["kind": "undo", "target": 1, "values": ["operation": "x", "previous": "in_progress"]],
             "Report", "Undo completion", "Done → Active", "Done"),
            (["kind": "check", "target": 7, "values": ["checked": true]], "Cite sources", "Check Subtask", "Checked", "Unchecked"),
            (["kind": "check", "target": 7, "values": ["checked": false]], "Cite sources", "Uncheck Subtask", "Unchecked", "Unchecked"),
            (["kind": "trash", "target": 1], "Report", "Move to Trash", "In Trash", "Done")
        ]
        for (action, title, label, saved, current) in cases {
            var journal = PlannerJournal()
            let op = try journal.append(action)
            #expect(PlannerReview(op, target: op.localID, tasks: rows)
                == .init(title: title, action: label, saved: saved, current: current))
        }
        var journal = PlannerJournal()
        let edit = try journal.append(["kind": "edit", "target": 1, "values": ["title": "New"]])
        #expect(PlannerReview(edit, target: 1, tasks: rows) == nil)
    }
}

/// Follow-ups to a record created offline, and edits queued beside a conflict.
struct PlannerReplayTests {
    private let date: JSON = "2026-04-05"

    private func receipt(_ op: PlannerOperation, _ id: Int, _ created: JSON) -> JSON {
        ["operation_id": .string(op.id), "revision": 2, "task_id": .int(id), "result": ["created": [created]]]
    }

    private func relaunch(_ journal: PlannerJournal) throws -> PlannerJournal {
        try JSONDecoder().decode(PlannerJournal.self, from: JSONEncoder().encode(journal))
    }

    private func placement(_ id: Int, _ position: Int, _ status: String = "open") -> JSON {
        ["task_id": .int(id), "status": .string(status), "position": .int(position), "is_blocked": false]
    }

    private func order(_ next: [JSON], from previous: [JSON]) -> JSON {
        ["kind": "order", "values": ["placements": .array(next)], "expected": ["placements": .array(previous)]]
    }

    @Test func staleProjectMoveKeepsOtherWorkInThatProject() throws {
        for destination in [8, nil] as [Int?] {
            var journal = PlannerJournal()
            // A Project created offline is still pending while the move conflicts.
            let project = try destination ?? journal.append(["kind": "project_create", "values": ["name": "Prep"]]).localID
            let move = try journal.append(["kind": "edit", "target": 1, "expected": ["project_id": .null],
                                           "values": ["project_id": .int(project)]])
            let again = try journal.append(["kind": "edit", "target": 1, "expected": ["project_id": .int(project)],
                                            "values": ["project_id": .null]])
            let badges = try journal.append(["kind": "create", "values": ["title": "Order guest badges",
                                                                         "project_id": .int(project)]])
            let other = try journal.append(["kind": "edit", "target": 2, "expected": ["project_id": .null],
                                            "values": ["project_id": .int(project)]])
            let child = try journal.append(["kind": "create", "values": ["title": "Print", "parent_id": .int(badges.localID)]])
            journal.reject(move.id, reason: "The planner changed.")
            journal = try relaunch(journal)
            #expect(journal.operations.filter { $0.rejection != nil }.map(\.id) == [move.id, again.id])
            let kept = journal.operations.filter { $0.rejection == nil }.map(\.id)
            #expect(kept.suffix(3) == [badges.id, other.id, child.id])
        }
    }

    @Test func rejectedProjectOrTypeStillRejectsWorkThatNeedsIt() throws {
        var journal = PlannerJournal()
        let project = try journal.append(["kind": "project_create", "values": ["name": "Prep"]])
        let task = try journal.append(["kind": "create", "values": ["title": "Badges", "project_id": .int(project.localID)]])
        let arranged = try journal.append(order([placement(task.localID, 0)], from: [placement(task.localID, 1)]))
        let block = try journal.append(["kind": "block_create", "date": date, "values": ["task_id": .int(task.localID)]])
        let free = try journal.append(["kind": "edit", "target": 4, "values": ["title": "Free"]])
        journal.reject(project.id, reason: "Duplicate")
        #expect(journal.operations.filter { $0.rejection != nil }.map(\.id) == [project.id, task.id, arranged.id, block.id])
        #expect(journal.upload?.id == free.id)
    }

    @Test func staleOrderLeavesARenameAndTheRenameLeavesTheOrder() throws {
        var journal = PlannerJournal()
        let first = try journal.append(order([placement(2, 0), placement(1, 1)], from: [placement(2, 1), placement(1, 0)]))
        let rename = try journal.append(["kind": "edit", "target": 1, "expected": ["title": "A"], "values": ["title": "AA"]])
        let second = try journal.append(order([placement(1, 0), placement(2, 1)], from: [placement(1, 1), placement(2, 0)]))
        let elsewhere = try journal.append(order([placement(9, 0)], from: [placement(9, 3)]))
        var reversed = journal
        journal.reject(first.id, reason: "The planner changed.")
        #expect(journal.operations.filter { $0.rejection != nil }.map(\.id) == [first.id, second.id])
        reversed.reject(rename.id, reason: "The planner changed.")
        #expect(reversed.operations.filter { $0.rejection == nil }.map(\.id) == [first.id, second.id, elsewhere.id])
    }

    @Test func orderOfANewTaskExpectsItsAssignedPosition() throws {
        let state: JSON = ["tasks": ["items": [["id": 1, "title": "A", "status": "open", "position": 3]]]]
        var journal = PlannerJournal()
        let created = try journal.append(["kind": "create", "values": ["title": "Call supplier"]])
        let local = created.localID
        let guess = try #require(PlannerProjection(snapshot: state, journal: journal).tasks.last?["position"].int)
        #expect(guess == 4)
        let active = try journal.append(order([placement(1, 0), placement(local, 0, "in_progress")],
                                              from: [placement(1, 3), placement(local, guess)]))
        let back = try journal.append(order([placement(local, 0)], from: [placement(local, 0, "in_progress")]))
        let rename = try journal.append(["kind": "edit", "target": 1, "expected": ["title": "A"], "values": ["title": "AA"]])
        journal = try relaunch(journal)
        try journal.reconcile(["revision": 2, "receipts": [receipt(created, 7, ["position": 5, "task_type_id": .null])]])
        journal = try relaunch(journal)
        #expect(journal.operations.map(\.id) == [active.id, back.id, rename.id])
        #expect(journal.command(journal.operations[0])["expected"]["placements"] == [placement(1, 3), placement(7, 5)])
        #expect(journal.command(journal.operations[0])["values"] == ["placements": [placement(1, 0), placement(7, 0, "in_progress")]])
        #expect(journal.command(journal.operations[1])["expected"]["placements"] == [placement(7, 0, "in_progress")])
    }

    @Test func followUpsToABlockExpectItsAssignedType() throws {
        let state: JSON = ["days": [["date": date]], "task_types": [["id": 2, "name": "unspecified"]]]
        for kind in ["block_edit", "block_delete"] {
            var journal = PlannerJournal()
            let created = try journal.append(["kind": "block_create", "date": date, "values": [
                "name": "Review footage", "task_type_path": "studio prep", "start_minute": 60, "end_minute": 90]])
            func expected() throws -> JSON {
                let block = try #require(PlannerProjection(snapshot: state, journal: journal).days[0]["time_blocks"].array.first)
                return block.fields(DayItem.expectedKeys)
            }
            let target = JSON.int(created.localID)
            _ = try journal.append(["kind": "block_edit", "date": date, "target": target, "expected": expected(),
                                    "values": ["note": "Bring cards"]])
            _ = try journal.append(["kind": "block_edit", "date": date, "target": target, "expected": expected(),
                                    "values": ["task_type_id": 2]])
            _ = try journal.append(["kind": .string(kind), "date": date, "target": target, "expected": expected(),
                                    "values": kind == "block_edit" ? ["name": "Edit"] : [:]])
            journal = try relaunch(journal)
            try journal.reconcile(["revision": 2, "receipts": [receipt(created, 11, ["task_type_id": 30])]])
            let sent = journal.operations.map(journal.command)
            #expect(sent.map { $0["target"] } == [11, 11, 11])
            #expect(sent.map { $0["expected"]["task_type_id"] } == [30, 30, 2])
            #expect(sent.map { $0["expected"]["note"] } == [.null, "Bring cards", "Bring cards"])
            #expect(sent[0]["values"] == ["note": "Bring cards"])
        }
    }

    @Test func explicitTypeSurvivesTheReceiptForANewPath() throws {
        for choice in [JSON.null, 4] {
            for late in [false, true] {
                var journal = PlannerJournal()
                let created = try journal.append(["kind": "create", "values": [
                    "title": "Proofread article", "task_type_path": "editing/long form"]])
                let edit: JSON = ["kind": "edit", "target": .int(created.localID),
                                  "values": ["task_type_id": choice, "description": "Add captions"],
                                  "expected": ["task_type_id": .null, "description": ""]]
                let result: JSON = ["revision": 2, "receipts": [receipt(created, 7, ["task_type_id": 15])]]
                if late { try journal.reconcile(result) }
                _ = try journal.append(edit)
                if !late { try journal.reconcile(result) }
                let sent = journal.command(try #require(journal.upload))
                #expect(sent["target"] == 7)
                #expect(sent["values"] == edit["values"])
                #expect(sent["expected"] == ["task_type_id": 15, "description": ""])
                // The choice has replaced the server's value, so a later edit expects it.
                _ = try journal.append(["kind": "edit", "target": .int(created.localID),
                                        "values": ["task_type_id": 9], "expected": ["task_type_id": choice]])
                #expect(journal.command(journal.operations[1])["expected"]["task_type_id"] == choice)
                journal = try relaunch(journal)
                #expect(journal.resolve(created.localID) == 7 && journal.operations.count == 2)
            }
        }
    }

    @Test func assignedValuesReachOnlyTheirOwnRecordAndOldReceiptsChangeNothing() throws {
        var journal = PlannerJournal()
        let plan = try journal.append(["kind": "plan", "values": ["placements": [["task_id": 1], ["task_id": 3]]]])
        for id in plan.created {
            _ = try journal.append(["kind": "block_delete", "date": date, "target": .int(id), "expected": ["task_type_id": .null]])
        }
        _ = try journal.append(["kind": "block_delete", "date": date, "target": 21, "expected": ["task_type_id": .null]])
        let old = journal
        let ids: JSON = ["ids": [21, 22]]
        func reconciled(_ result: JSON) throws -> [JSON] {
            var next = old
            try next.reconcile(["revision": 2, "receipts": [["operation_id": .string(plan.id), "revision": 2,
                                                            "task_id": 21, "result": result]]])
            return next.operations.map { next.command($0)["expected"]["task_type_id"] }
        }
        #expect(try reconciled(ids.merging(["created": [["task_type_id": 5], ["task_type_id": 6]]])) == [5, 6, .null])
        #expect(try reconciled(ids) == [.null, .null, .null])
    }
}
