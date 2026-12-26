import Foundation
import Testing
@testable import TimeboxCore

private let base = Date(timeIntervalSince1970: 1_700_000_000)
private func at(_ minutes: Int) -> Date { base.addingTimeInterval(Double(minutes * 60)) }
private func row(_ id: Int, _ start: Int, _ end: Int? = nil) -> JSON {
    ["id": .int(id), "task_type_id": 7, "name": "Original",
     "start_at": TrackingTime.stamp(at(start)), "end_at": end.map { TrackingTime.stamp(at($0)) } ?? .null]
}
private func snapshot(_ rows: [JSON] = [], cursor: Int = 0) -> JSON {
    ["protocol": "activity-online-v1", "server_at": TrackingTime.stamp(base),
     "full_snapshot": true, "offline_ready": true, "switch_history_ready": true, "start_history_ready": true,
     "records": .array(rows), "cursor": .int(cursor), "task_types": [["id": 7, "name": "Work"]],
     "current": rows.first { $0["end_at"].isNull } ?? .null]
}
private func journal(_ rows: [JSON] = []) throws -> TrackingJournal {
    var value = TrackingJournal(account: UUID(), origin: URL(string: "https://example.test")!)
    try value.accept(snapshot(rows), wall: base)
    return value
}

@Test(arguments: [false, true], [false, true])
func trackingRecoversOnlyTheOriginalStopAcrossRestart(undo: Bool, conflict: Bool) throws {
    let past = row(1, 1, 4)
    let running = row(2, 5)
    var state = try journal(undo ? [running] : [past, running])
    var canonical = snapshot([past, running], cursor: 1)
    if undo {
        let operation = UUID()
        let id = try state.append(.add, now: at(6), start: at(1), end: at(4),
                                  fields: ["name": "Original", "task_type_id": 7,
                                           "quick_tracking_id": .string(operation.uuidString.lowercased())], operation: operation)
        canonical["provenance"] = ["1": .string(id)]
        canonical["acknowledgement"] = ["operation_id": .string(id), "outcome": "applied"]
        try state.accept(canonical, acknowledging: id)
        try state.append(.undoSwitch, now: at(7), target: state.timeline.current)
        canonical["records"] = [past.merging(["name": "Renamed"]), running]
    } else {
        try state.append(.edit, now: at(7), target: past, start: at(1), end: at(4), fields: ["note": "Keep me"])
    }
    let failed = try #require(state.first)
    let end = at(8).addingTimeInterval(0.123456)
    let id = try state.append(.stop, now: at(10), target: state.timeline.current, start: end)
    let encoded = try JSONEncoder().encode(state)
    let original = try #require(try JSONDecoder().decode(JSON.self, from: encoded)["pending"].array.last?["body"])
    if undo {
        #expect(original["predecessor_id"] == failed["operation_id"] && original["target_id"].isNull)
    }
    var reopened = try JSONDecoder().decode(TrackingJournal.self, from: encoded)
    #expect(reopened.snapshot.isNull)
    if conflict {
        canonical["acknowledgement"] = ["operation_id": failed["operation_id"], "outcome": "conflict"]
        try reopened.accept(canonical, acknowledging: failed["operation_id"].string)
    } else {
        reopened.rejectPending()
    }
    let stop = try #require(reopened.first)
    var expected = original.object
    expected["predecessor_id"] = nil
    expected["target_id"] = 2
    expected["stop_if_unchanged"] = true
    #expect(stop == .object(expected))
    #expect(stop["effective"]["at"] == TrackingTime.stamp(end))
    #expect(reopened.rejected == [failed] && !reopened.reviewed)
    var retry = try JSONDecoder().decode(TrackingJournal.self, from: JSONEncoder().encode(reopened))
    #expect(retry.first == stop)
    let ended = running.merging(["end_at": TrackingTime.stamp(end)])
    var saved = snapshot([past, ended], cursor: 3)
    saved["acknowledgement"] = ["operation_id": .string(id), "outcome": "applied"]
    try retry.accept(saved, acknowledging: id)
    #expect(!retry.hasPending && retry.timeline.current == nil && retry.timeline.records.last == ended)
    #expect(retry.rejected == [failed])
}

@Test func trackingKeepsStopsDependentOnRejectedRunningChangesForReview() throws {
    let running = row(2, 5)
    for action in [TrackingJournal.Action.switch, .edit] {
        var state = try journal([running])
        try state.append(action, now: at(7), target: running, start: at(6), fields: ["name": "Changed"])
        try state.append(.stop, now: at(8), target: state.timeline.current)
        state.rejectPending()
        #expect(!state.hasPending && state.rejected.count == 2 && state.timeline.current == running)
    }
}

@MainActor
@Test(arguments: [false, true])
func focusNotesKeepTheOriginalTextAndTargetAcrossStopSwitchAndRelink(linked: Bool) throws {
    var original = row(1, 2)
    original["note"] = "A's note"
    if linked { original["task_id"] = 12 }
    let task: JSON = ["id": 12, "description": "A's description", "status": "open"]
    let editor = TrackingNotesDraft(activity: original, inFocus: true)
    if linked { editor.task = task }
    #expect(editor.original == (linked ? "A's description" : "A's note"))
    #expect(!editor.changed)
    editor.draft = "Copy this draft"
    var session = try journal([original])
    session.focusing = true
    #expect(editor.conflict(current: session.timeline.current, latestTask: task) == nil)
    try session.accept(snapshot([original.merging(["end_at": TrackingTime.stamp(at(7))])], cursor: 1))
    #expect(!session.focusing && editor.inFocus)
    #expect(editor.conflict(current: session.timeline.current, latestTask: task) == .ended)
    try session.accept(snapshot([row(2, 7)], cursor: 2))
    #expect(editor.conflict(current: session.timeline.current, latestTask: task) == .ended)
    #expect(editor.conflict(current: original.merging(["task_id": 21]), latestTask: task) == .changed)
    #expect(editor.conflict(current: original.merging(["start_at": TrackingTime.stamp(at(3))]), latestTask: task) == .changed)
    if linked {
        #expect(editor.conflict(current: original, latestTask: task.merging(["description": "Newer"])) == .description)
    } else {
        #expect(editor.conflict(current: original.merging(["note": "Newer"]), latestTask: nil) == .changed)
    }
    #expect(editor.changed && editor.draft == "Copy this draft")
    #expect(editor.activity == original)
}

@Test func currentNoteReservesASequenceWithoutProjectingOrQueuingTheDraft() throws {
    let observed = row(1, 2).merging(["note": "Original", "planned_block_id": 5])
    var state = try journal([observed])
    let command = try state.currentNoteCommand(activity: observed, text: "Changed", now: at(5))
    #expect(!state.hasPending && state.timeline.current == observed)
    #expect(command["current_note_only"] == true && command["target_id"] == 1 && command["note"] == "Changed")
    #expect(command["effective"] == ["mode": "range", "at": observed["start_at"]])
    #expect(command["target_start_at"] == observed["start_at"] && command["target_source"] == "baseline:1")
    for key in ["name", "task_id", "task_type_id", "planned_block_id"] { #expect(command.object[key] == nil) }
    var reply = snapshot([observed.merging(["note": "Changed"])], cursor: 1)
    reply["acknowledgement"] = ["operation_id": command["operation_id"], "outcome": "applied"]
    #expect(TrackingJournal.noteApplied(command, response: reply))
    for outcome: JSON in ["superseded", "conflict"] {
        reply["acknowledgement"]["outcome"] = outcome
        #expect(!TrackingJournal.noteApplied(command, response: reply))
    }
    reply["acknowledgement"]["outcome"] = "applied"
    reply["current"] = row(2, 3)
    #expect(!TrackingJournal.noteApplied(command, response: reply))
    // A lost reply must not make the sequence available for a later Stop.
    var restarted = try JSONDecoder().decode(TrackingJournal.self, from: JSONEncoder().encode(state))
    try restarted.accept(snapshot([observed]))
    let clear = try restarted.currentNoteCommand(activity: observed, text: "  ", now: at(6))
    #expect(clear["sequence"] == 2 && clear["clear_fields"] == ["note"])
    #expect(!restarted.hasPending)
    try restarted.append(.stop, now: at(7), target: observed)
    #expect(restarted.first?["sequence"] == 3)
}

@Test func afterRefreshAnOldNoteCannotBeSentOrRetargeted() throws {
    let observed = row(1, 2)
    for rows in [[], [row(2, 3)], [row(1, 3)], [observed.merging(["task_id": 12])],
                 [observed.merging(["name": "Renamed"])], [observed.merging(["note": "Corrected"])]] {
        var state = try journal([observed])
        try state.accept(snapshot(rows, cursor: 1))
        #expect(throws: TrackingError.self) {
            try state.currentNoteCommand(activity: observed, text: "Do not send", now: at(8))
        }
        #expect(state.timeline.records == rows && !state.hasPending)
    }
}

@Test func onlyNewSupersededOperationsNotifyAfterRelaunch() throws {
    var session = try journal()
    let ours: JSON = ["device_id": .string(session.device), "outcome": "superseded"]
    var update = snapshot([row(1, 5, 15)], cursor: 1)
    var automated = ours
    automated["superseded_by"] = "assistant"
    update["operation_outcomes"] = ["first": automated]
    #expect(try !session.accept(update))
    #expect(session.pendingCorrection == nil)
    update["operation_outcomes"] = ["first": ours, "second": ["device_id": "another", "outcome": "superseded"]]
    #expect(try session.accept(update))
    #expect(try !session.accept(update))
    let saved = try JSONEncoder().encode(session)
    var restored = try JSONDecoder().decode(TrackingJournal.self, from: saved)
    #expect(restored.snapshot.isNull)
    #expect(!restored.ready)
    #expect(restored.pendingCorrection == "first")
    update["cursor"] = 2
    update["operation_outcomes"] = ["first": ours, "third": ["device_id": "another", "outcome": "superseded"]]
    #expect(try !restored.accept(update))
    #expect(restored.pendingCorrection == "first")
    update["cursor"] = 3
    update["operation_outcomes"] = ["first": ours, "fourth": ours]
    #expect(try restored.accept(update))
    #expect(try !restored.accept(update))
    restored.dismissCorrection("first")
    #expect(restored.pendingCorrection == "fourth")
    restored.dismissCorrection("fourth")
    var seen = try JSONDecoder().decode(TrackingJournal.self, from: JSONEncoder().encode(restored))
    #expect(try !seen.accept(update))
    #expect(seen.pendingCorrection == nil)
}

@Test func trackingGapsAreBoundedByTheReportingDayAndExistingActivity() {
    let day = DateInterval(start: base, duration: 86400)
    let rows = [row(1, 15, 40), row(2, 54, 60), row(3, 75, 80)]
    let gaps = TrackingTime.gaps(records: rows, day: day, now: at(130))
    #expect(gaps == [DateInterval(start: at(60), end: at(75)), DateInterval(start: at(80), end: at(130))])
    #expect(TrackingTime.draft(in: gaps[0], at: at(70)) == gaps[0])
    #expect(TrackingTime.draft(in: gaps[1], at: at(86)) == DateInterval(start: at(85), end: at(115)))
    #expect(TrackingTime.gaps(records: rows, day: day, now: at(1500)) == [gaps[0]])
    #expect(TrackingTime.gaps(records: rows, day: day, now: at(-1)).isEmpty)
}

@Test func trackingJournalSurvivesSuspensionAndGuardsAcknowledgements() throws {
    var state = try journal()
    let start = try state.append(.start, now: at(2), fields: ["task_type_id": 7])
    let running = try #require(state.timeline.current)
    try state.append(.switch, now: at(4), target: running, fields: ["name": "Break", "task_type_id": 7])
    try state.append(.stop, now: at(6), target: state.timeline.current)
    #expect(state.timeline.records.map { $0["end_at"] } == [TrackingTime.stamp(at(4)), TrackingTime.stamp(at(6))])
    var restarted = try JSONDecoder().decode(TrackingJournal.self, from: JSONEncoder().encode(state))
    #expect(restarted.first == state.first)
    #expect(restarted.snapshot.isNull)
    #expect(!restarted.ready)
    var reply = snapshot([row(42, 2)], cursor: 1)
    reply["acknowledgement"] = ["operation_id": "wrong", "outcome": "applied"]
    #expect(throws: TrackingError.self) { try restarted.accept(reply, acknowledging: start) }
    #expect(restarted.first == state.first)
    reply["acknowledgement"]["operation_id"] = .string(start)
    try restarted.accept(reply, acknowledging: start)
    #expect(restarted.first?["predecessor_id"].string == start)
    #expect(restarted.timeline.current == nil)
    try restarted.accept(snapshot())
    #expect(restarted.snapshot["cursor"] == 1)
    restarted.rejectPending()
    #expect(!restarted.hasPending && restarted.rejected.count == 2)
    #expect(restarted.timeline.current?.id == 42)
}

@Test func trackingBackdateRestoresSplitHistoryAndRefusesStaleUndo() throws {
    let original = [row(1, 0, 10), row(2, 12)]
    var state = try journal(original)
    let op = try state.append(.switch, now: at(20), target: state.timeline.current, start: at(4),
                              fields: ["task_type_id": 7, "name": "Changed"])
    #expect(state.timeline.records.first?["end_at"] == TrackingTime.stamp(at(4)))
    #expect(state.undoID == op)
    var stale = state
    try state.append(.undoSwitch, now: at(22), target: state.timeline.current)
    #expect(state.timeline.records == original)
    var changed = snapshot([row(1, 0, 4), row(4, 4)], cursor: 5)
    changed["acknowledgement"] = ["operation_id": .string(op), "outcome": "superseded"]
    try stale.accept(changed, acknowledging: op)
    #expect(stale.undoID == nil)
    #expect(throws: TrackingError.self) { try stale.append(.undoSwitch, now: at(25)) }
}

@Test func trackingCorrectionPreservesExplicitClearsAndProvenance() throws {
    var state = try journal([row(1, 0, 3)])
    let op = try state.append(.add, now: at(10), start: at(5), end: at(9),
                              fields: ["name": "Write", "task_type_id": 7])
    let pending = try #require(state.timeline.records.last)
    #expect(throws: TrackingError.self) {
        try state.append(.edit, now: at(11), target: pending, start: at(2), end: at(5))
    }
    try state.append(.edit, now: at(11), target: pending, start: at(4), end: at(8),
                     fields: ["task_type_id": 7, "clear_fields": ["name"]])
    var response = snapshot([row(1, 0, 3), row(42, 5, 9)], cursor: 1)
    response["provenance"] = ["42": .string(op)]
    response["acknowledgement"] = ["operation_id": .string(op), "outcome": "applied"]
    try state.accept(response, acknowledging: op)
    #expect(state.first?["target_source"].string == op)
    #expect(state.timeline.records.last?.id == 42)
    #expect(state.timeline.records.last?["name"].isNull == true)
    #expect(state.timeline.records.last?["start_at"] == TrackingTime.stamp(at(4)))
    #expect(state.first?["planned_block_id"] == .null)
    #expect(state.first?.object["planned_block_id"] == nil)
}

@Test func trackingNewerRemoteStopWinsOverDelayedLocalStart() throws {
    var state = try journal()
    try state.append(.start, now: at(4), fields: ["task_type_id": 7])
    var remote = snapshot([], cursor: 3)
    remote["coverage"] = [["start": TrackingTime.stamp(at(8)),
                           "order": [TrackingTime.stamp(at(9)), "other", 2, "remote-stop"]]]
    try state.accept(remote)
    #expect(state.timeline.current == nil)
    #expect(state.timeline.records.first?["end_at"] == TrackingTime.stamp(at(8)))
}

@Test func trackingPlanNowKeepsMatchingPlanAndListsExactReplacements() throws {
    var value = snapshot()
    value["plans"] = .array([row(1, 1, 7), row(2, 7, 12), row(3, 12, 15)])
    value["plan_now_revision"] = "revision"
    let preview = TrackingPlan(snapshot: value, selected: ["name": "Original", "task_type_id": 7],
                               start: at(5), minutes: 7)
    #expect(preview.matching?.id == 1)
    #expect(try preview.request()["replace_plan_ids"] == [2])
    #expect(TrackingPlan.effect(row(7, 0, 16), start: at(5), end: at(12)) == "Split")
}

@Test func trackingPlanNowNeverExtendsAnEndedPlanOverOneThatBeganSince() {
    var running = row(9, 2)
    running["planned_block_id"] = 1
    var value = snapshot([running])
    value["plan_now_revision"] = "revision"
    let selected: JSON = ["name": "Original", "task_type_id": 7]
    func plan(_ id: Int, _ start: Int, _ end: Int, _ name: String = "Jog") -> JSON {
        row(id, start, end).merging(["name": .string(name)])
    }
    func preview(_ plans: [JSON]) -> TrackingPlan {
        value["plans"] = .array(plans)
        return TrackingPlan(snapshot: value, selected: selected, start: at(60), minutes: 15)
    }
    let ended = row(1, 1, 7)
    #expect(preview([ended, plan(2, 10, 20)]).matching == nil)
    let covering = preview([ended, plan(2, 10, 90)])
    #expect(covering.matching == nil && covering.affected.map(\.id) == [2])
    #expect(preview([plan(3, 0, 1), ended, plan(4, 60, 70)]).matching?.id == 1)
    #expect(preview([ended, plan(5, 50, 70, "Original")]).matching?.id == 5)
}

private func assistantProposal(_ action: String, target: JSON? = nil) -> JSON {
    var data: JSON = ["schema_version": 2, "action": .string(action), "task_types": [],
                      "proposal_id": "proposal", "proposed_at": TrackingTime.stamp(at(10)),
                      "expires_at": TrackingTime.stamp(at(30)), "reporting_timezone": "UTC"]
    if let target { data["target"] = target.merging(["task_type": ["id": 7, "path": "Work"]]) }
    return data
}
private func assistantJournal(_ rows: [JSON]) throws -> TrackingJournal {
    var state = try journal(rows)
    try state.accept(snapshot(rows).merging(["reporting_timezone": "UTC"]))
    return state
}

@Test func trackingAssistantSplitAndDismissalSurviveRelaunchWithoutRepetition() throws {
    let original = row(8, 1, 7)
    var state = try assistantJournal([original])
    var split = assistantProposal("split", target: original)
    split["at"] = TrackingTime.stamp(at(4))
    split["block_name"] = "New part"
    let preview = try TrackingProposal(split, journal: state, selection: nil, now: at(11))
    #expect(!state.hasPending)
    let ids = try state.apply(preview, now: at(12))
    #expect(ids.count == 2)
    #expect(state.first?["assistant_proposal_id"] == "proposal")
    #expect(state.timeline.records.map { $0["name"] } == ["Original", "New part"])
    #expect(state.timeline.records[0]["end_at"] == state.timeline.records[1]["start_at"])
    state.dismissProposal("other")
    let restarted = try JSONDecoder().decode(TrackingJournal.self, from: JSONEncoder().encode(state))
    #expect(restarted.proposals?["proposal"] == ids)
    #expect(restarted.proposals?["other"] == [])
    #expect(throws: TrackingError.self) { try state.apply(preview, now: at(13)) }
}

@Test func trackingAssistantRejectsStaleTargetsExpiredCardsAndFailedSplits() throws {
    let original = row(8, 1, 7)
    let state = try assistantJournal([original])
    let removal = assistantProposal("delete", target: original)
    #expect(throws: TrackingError.self) { try TrackingProposal(removal, journal: state, selection: nil, now: at(32)) }
    let stale = assistantProposal("edit", target: row(8, 2, 7))
    #expect(throws: TrackingError.self) { try TrackingProposal(stale, journal: state, selection: nil, now: at(12)) }
    var split = assistantProposal("split", target: original)
    split["at"] = TrackingTime.stamp(at(9))
    #expect(throws: TrackingError.self) { try TrackingProposal(split, journal: state, selection: nil, now: at(12)) }
    #expect(!state.hasPending)
}

@Test func trackingAssistantPreservesNotesAndTaskLinksWhenAppending() throws {
    let original = row(42, 1, 7).merging(["note": "Context", "task_id": 11, "planned_block_id": 22])
    var state = try assistantJournal([original])
    var edit = assistantProposal("edit", target: original)
    edit["target"]["task"] = ["id": 11, "title": "Draft"]
    edit["note_mode"] = "append"
    edit["note"] = "Follow up"
    edit["clear"] = ["block_name"]
    let change = try TrackingProposal(edit, journal: state, selection: nil, now: at(12))
    _ = try state.apply(change, now: at(12))
    let corrected = try #require(state.timeline.records.first)
    #expect(corrected["note"] == "Context\nFollow up")
    #expect(corrected["name"].isNull)
    #expect(corrected["task_id"] == 11 && corrected["planned_block_id"] == 22)
}

@Test func trackingQuickStopCanResolveARecordedIntervalWithoutCurrentActivity() throws {
    var state = try journal([row(1, 0, 5)])
    let op = UUID()
    let id = op.uuidString.lowercased()
    let fields: JSON = ["quick_tracking_id": .string(id), "quick_received_at": TrackingTime.stamp(at(9))]
    try state.append(.stop, now: at(8), start: at(4), fields: fields, operation: op)
    #expect(state.first?["action_at"] == TrackingTime.stamp(at(9)))
    #expect(state.first?["selection_snapshot"] == true)
    #expect(state.first?.object["quick_received_at"] == nil)
    #expect(state.timeline.records.first?["end_at"] == TrackingTime.stamp(at(4)))
    #expect(state.hasOperation(id) && state.undoID == id)
    try state.append(.undoSwitch, now: at(10))
    #expect(state.timeline.records.first?["end_at"] == TrackingTime.stamp(at(5)))
}

@Test(arguments: [false, true], [false, true])
func delayedQuickConflictKeepsTheOtherDevicesRecording(stop: Bool, laterStop: Bool) throws {
    let original = row(1, 1)
    var state = try journal([original])
    let op = UUID()
    var fields: JSON = ["quick_tracking_id": .string(op.uuidString.lowercased()),
                        "quick_received_at": TrackingTime.stamp(at(2))]
    if !stop { fields["task_type_id"] = 7; fields["name"] = "Early" }
    let id = try state.append(stop ? .stop : .switch, now: at(4), target: original,
                              start: at(2), fields: fields, operation: op)
    let command = try #require(state.first)
    let rows = laterStop ? [row(1, 1, 3)] : [row(1, 1, 3), row(2, 3).merging(["name": "Later"])]
    var saved = snapshot(rows, cursor: 2)
    saved["acknowledgement"] = ["operation_id": .string(id), "outcome": "conflict"]
    try state.accept(saved, acknowledging: id)
    #expect(state.timeline.records == rows && state.undoID == nil)
    var restored = try JSONDecoder().decode(TrackingJournal.self, from: JSONEncoder().encode(state))
    try restored.accept(snapshot(rows, cursor: 2))
    #expect(restored.rejected == [command] && !restored.hasPending && restored.undoID == nil)
    #expect(restored.timeline.records == rows)
}

@Test func trackingDraftPathOnlyTravelsWithItsOwningActivity() throws {
    var state = try journal()
    let plan: JSON = ["id": 24, "task_id": 9, "task_type_id": 7]
    let path: JSON = ["task_type_path": "work/review", "task_id": 9]
    let draft = TrackingSelection.fields(typeID: nil, draftPath: "work/review", automatic: false,
                                         unspecifiedID: 3, taskID: 9, plan: plan)
    #expect(draft == path)
    #expect(!state.hasPending)
    #expect(state.snapshot["task_types"].array.count == 1)
    let existing = TrackingSelection.fields(typeID: 7, draftPath: nil, automatic: false,
                                            unspecifiedID: 3, taskID: 9, plan: plan)
    #expect(existing == ["task_type_id": 7, "task_id": 9, "planned_block_id": 24])
    #expect(TrackingSelection.fields(typeID: nil, draftPath: nil, automatic: true,
                                    unspecifiedID: 3, taskID: nil, plan: nil) == [:])
    #expect(TrackingSelection.fields(typeID: nil, draftPath: nil, automatic: false,
                                    unspecifiedID: nil, taskID: nil, plan: nil) == ["task_type_path": "unspecified"])
    #expect(throws: TrackingError.self) {
        try state.append(.start, now: at(1), fields: path.merging(["task_type_id": .null]))
    }
    #expect(!state.hasPending)
    try state.append(.add, now: at(4), start: at(1), end: at(3), fields: draft, task: ["id": 9, "title": "Read"])
    let body = try #require(state.first)
    #expect(body.object["task_type_id"] == nil)
    #expect(body["task_type_path"] == "work/review" && body["task_id"] == 9)
    #expect(state.timeline.records.first?["task_type"]["name"] == "work/review")
    #expect(state.snapshot["task_types"].array.count == 1)
    let persisted = try JSONEncoder().encode(state)
    let restarted = try JSONDecoder().decode(TrackingJournal.self, from: persisted)
    #expect(restarted.first == body)
}

@Test func trackingDraftPathKeepsUndoAcrossSwitchAcknowledgement() throws {
    var state = try journal([row(1, 0)])
    let operation = try state.append(.switch, now: at(4), target: state.timeline.current,
                                     fields: ["task_type_path": "work/review"])
    #expect(state.undoID == operation)
    #expect(state.timeline.current?["task_type"]["name"] == "work/review")
    let confirmed = row(82, 4).merging(["name": .null, "task_type_id": 99,
                                       "task_type": ["id": 99, "name": "work/review"]])
    var reply = snapshot([row(1, 0, 4), confirmed], cursor: 1)
    reply["provenance"] = ["82": .string(operation)]
    reply["acknowledgement"] = ["operation_id": .string(operation), "outcome": "applied"]
    try state.accept(reply, acknowledging: operation)
    #expect(!state.hasPending)
    #expect(state.undoID == operation)
    let changed = confirmed.merging(["task_type_id": 100, "task_type": ["id": 100, "name": "work/other"]])
    reply["records"] = .array([row(1, 0, 4), changed])
    reply["cursor"] = 2
    try state.accept(reply)
    #expect(state.undoID == nil)
}

@Test func trackingPlanNowDraftPathRequiresNoNameOrTemporaryID() throws {
    var value = snapshot()
    value["plans"] = .array([row(1, 1, 7).merging(["name": .null])])
    value["plan_now_revision"] = "revision"
    let selection: JSON = ["task_type_path": "work/review"]
    let preview = TrackingPlan(snapshot: value, selected: selection, start: at(5), minutes: 30)
    let command = try preview.request()
    #expect(command.object["task_type_id"] == nil)
    #expect(command["task_type_path"] == "work/review")
    #expect(command["replace_plan_ids"] == [1])
    let existing = TrackingPlan(snapshot: value, selected: ["task_type_path": "Work"], start: at(5), minutes: 30)
    #expect(existing.matching?.id == 1)
    #expect(try existing.request()["replace_plan_ids"] == [])
    #expect(throws: TrackingError.self) {
        try TrackingPlan(snapshot: value, selected: selection.merging(["task_type_id": 7]), start: at(5), minutes: 30).request()
    }
}

@Test func trackingUndoMustMatchTheOperationOfferedByTheButton() throws {
    var state = try journal([row(1, 0)])
    let first = try state.append(.switch, now: at(5), target: state.timeline.current,
                                 fields: ["task_type_id": 7, "name": "Review"])
    let firstButton = try #require(state.undoTarget)
    #expect(firstButton == .activity(first))
    let second = try state.append(.switch, now: at(9), target: state.timeline.current,
                                  fields: ["task_type_id": 7, "name": "Write"])
    #expect(throws: TrackingError.self) { try state.validateUndo(firstButton) }
    try state.validateUndo(.activity(second))
    #expect(state.timeline.current?["name"] == "Write")
    try state.append(.undoSwitch, now: at(10), target: state.timeline.current)
    #expect(state.timeline.current?["name"] == "Review")
    #expect(state.undoTarget == nil)

    var online = try journal()
    online.onlineUndo = .plan("first")
    let offered = try #require(online.undoTarget)
    online.onlineUndo = .recording(48, "undo-token")
    #expect(throws: TrackingError.self) { try online.validateUndo(offered) }
    try online.validateUndo(.online(.recording(48, "undo-token")))
    let reopened = try JSONDecoder().decode(TrackingJournal.self, from: JSONEncoder().encode(online))
    #expect(reopened.undoTarget == nil)
}

@Test func trackingUnknownReceiptRetainsTheExactPendingChainForRestart() throws {
    var state = try journal()
    let first = try state.append(.start, now: at(1), fields: ["task_type_id": 7, "name": "Review"])
    let second = try state.append(.switch, now: at(2), target: state.timeline.current,
                                  fields: ["task_type_id": 7, "name": "Write"])
    let initial = state.first
    var response = snapshot([row(1, 1)], cursor: 1)
    response["acknowledgement"] = ["operation_id": .string(first), "outcome": "unknown"]
    #expect(throws: TrackingError.self) { try state.accept(response, acknowledging: first) }
    #expect(state.rejected.isEmpty && state.first == initial && state.undoID == second)
    #expect(state.timeline.current?["name"] == "Write")
    var reopened = try JSONDecoder().decode(TrackingJournal.self, from: JSONEncoder().encode(state))
    response["acknowledgement"]["outcome"] = "applied"
    try reopened.accept(response, acknowledging: first)
    #expect(reopened.first?["operation_id"].string == second)
    #expect(reopened.first?["predecessor_id"].string == first)
    response["acknowledgement"] = ["operation_id": .string(second), "outcome": "conflict"]
    try reopened.accept(response, acknowledging: second)
    #expect(!reopened.hasPending && !reopened.reviewed)
    #expect(reopened.rejected.map { $0["operation_id"].string } == [second])
}

@Test func trackingLaterRemoteCorrectionStaysWholeOverOlderPendingTime() throws {
    var state = try journal()
    try state.append(.add, now: at(12), start: at(4), end: at(10), fields: ["name": "Unconfirmed"])
    let winner = row(72, 0, 16)
    var remote = snapshot([winner], cursor: 3)
    remote["coverage"] = [["start": winner["start_at"], "end": winner["end_at"], "record_id": 72,
                           "order": [TrackingTime.stamp(at(20)), "other", 3, "corrected"]]]
    try state.accept(remote)
    #expect(state.timeline.records == [winner])
    #expect(state.hasPending)
}

@Test func trackingSplitCorrectionTargetsTheExactFragmentUntilServerIDsArrive() throws {
    var state = try journal()
    let op = try state.append(.add, now: at(13), start: at(3), end: at(12),
                              fields: ["name": "Local", "task_type_id": 7])
    let middle = row(73, 7, 9)
    var remote = snapshot([middle], cursor: 3)
    remote["coverage"] = [["start": middle["start_at"], "end": middle["end_at"], "record_id": 73,
                           "order": [TrackingTime.stamp(at(16)), "other", 3, "corrected"]]]
    try state.accept(remote)
    let fragments = state.timeline.records
    try #require(fragments.count == 3)
    #expect(Set(fragments.map(\.id)).count == 3)
    #expect(state.timeline.source(fragments[0]) == .string(op))
    #expect(state.timeline.source(fragments[2]) == .string(op))
    try state.append(.edit, now: at(19), target: fragments[2], start: at(9), end: at(11),
                     fields: ["name": "Edited suffix", "task_type_id": 7])
    #expect(state.timeline.records.map { $0["name"] } == ["Local", "Original", "Edited suffix"])
    #expect(state.timeline.records.first == fragments[0])
    #expect(state.timeline.records.last?["end_at"] == TrackingTime.stamp(at(11)))

    // Acknowledging the earlier command replaces both temporary fragment IDs.
    var accepted = snapshot([row(91, 3, 7).merging(["name": "Local"]), middle, row(92, 9, 12)], cursor: 4)
    accepted["provenance"] = ["91": .string(op), "92": .string(op)]
    accepted["acknowledgement"] = ["operation_id": .string(op), "outcome": "superseded"]
    try state.accept(accepted, acknowledging: op)
    #expect(state.first?.object["target_id"] == nil)
    #expect(state.first?["target_source"] == .string(op))
    #expect(state.first?["target_start_at"] == TrackingTime.stamp(at(9)))
    #expect(state.timeline.records.map(\.id) == [91, 73, 92])
    #expect(state.timeline.records.last?["name"] == "Edited suffix")
}
