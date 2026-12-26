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
