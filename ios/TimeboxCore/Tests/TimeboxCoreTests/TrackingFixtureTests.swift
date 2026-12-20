import Foundation
import Testing
@testable import TimeboxCore

/// Run only against a fresh disposable fixture. The test intentionally changes Alice's
/// timeline. Start ios/Testing/fixture.py serve --port 18266, then set this environment flag.
@Test(.enabled(if: ProcessInfo.processInfo.environment["TIMEBOX_TRACKING_FIXTURE"] == "1"))
func trackingAgainstDisposableAccount() async throws {
    let port = try #require(Int(ProcessInfo.processInfo.environment["TIMEBOX_TRACKING_FIXTURE_PORT"] ?? "18266"))
    try #require((1024...65534).contains(port))
    let origin = try #require(URL(string: "http://127.0.0.1:\(port)"))
    let api = try TimeboxAPI(baseURL: origin)
    let grant = TimeboxRequest(.post, "auth/v1/token", query: [.init(name: "grant_type", value: "dev")],
                               body: try JSONEncoder().encode(["profile": "alice"]))
    let auth = try await api.send(grant, as: JSON.self)
    let token = try #require(auth["access_token"].string)
    func request(_ method: TimeboxRequest.Method, _ path: String, _ body: JSON? = nil) async throws -> JSON {
        let request = TimeboxRequest(method, path, body: try body.map { try JSONEncoder().encode($0) })
        let data = try await api.data(for: request, bearer: token)
        return data.isEmpty ? .null : try JSONDecoder().decode(JSON.self, from: data)
    }
    _ = try await request(.post, "auth/session", ["timezone": "Asia/Singapore"])
    var state = TrackingJournal(account: UUID(), origin: origin)
    try state.accept(await request(.get, "activity"))
    try #require(state.timeline.current == nil)
    let selected = try #require(state.snapshot["task_types"].array.first)
    let fields: JSON = ["name": "iPhone journal", "task_type_id": selected["id"]]
    let now = try #require(TrackingTime.parse(state.snapshot["server_at"]))
    let add = try state.append(.add, now: now, start: now.addingTimeInterval(-2000),
                               end: now.addingTimeInterval(-1900), fields: fields)
    let added = try #require(state.timeline.records.last)
    try state.append(.edit, now: now, target: added, start: now.addingTimeInterval(-2000),
                     end: now.addingTimeInterval(-1800), fields: fields.merging(["note": "Edited"]))
    // Simulate a committed request whose response was lost and a subsequent process restart.
    let firstReply = try await request(.post, "activity/commands", state.first)
    state = try JSONDecoder().decode(TrackingJournal.self, from: JSONEncoder().encode(state))
    try state.accept(await request(.post, "activity/commands", state.first), acknowledging: add)
    #expect(firstReply["cursor"] == state.snapshot["cursor"])
    while let command = state.first {
        try state.accept(await request(.post, "activity/commands", command),
                         acknowledging: command["operation_id"].string)
    }
    let edited = try #require(state.timeline.records.last)
    #expect(edited["note"] == "Edited")
    try state.append(.delete, now: now, target: edited, start: TrackingTime.parse(edited["start_at"]),
                     end: TrackingTime.parse(edited["end_at"]))
    try state.append(.start, now: now, fields: fields)
    let switched = try state.append(.switch, now: now, target: state.timeline.current,
                                    fields: fields.merging(["name": "Other"]))
    while let command = state.first {
        try state.accept(await request(.post, "activity/commands", command),
                         acknowledging: command["operation_id"].string)
    }
    try #require(state.undoID == switched)
    try state.append(.undoSwitch, now: .now, target: state.timeline.current)
    try state.append(.stop, now: .now, target: state.timeline.current)
    while let command = state.first {
        try state.accept(await request(.post, "activity/commands", command),
                         acknowledging: command["operation_id"].string)
    }
    #expect(state.timeline.current == nil)
    #expect(state.timeline.records.last?["name"] == fields["name"])

    // Device A commits a switch but loses the HTTP response. The only state
    // on disk is its original envelope. Device B then corrects the open row.
    let restartAt = try #require(TrackingTime.parse(state.snapshot["server_at"]))
    let restart = try state.append(.start, now: restartAt, fields: fields)
    try state.accept(await request(.post, "activity/commands", state.first), acknowledging: restart)
    let switchAt = try #require(TrackingTime.parse(state.snapshot["server_at"]))
    let switchID = try state.append(.switch, now: switchAt, target: state.timeline.current,
                                    fields: fields.merging(["name": "Review before restart"]))
    let disk = try JSONEncoder().encode(state)
    let originalCommand = try #require(state.first)
    let committed = try await request(.post, "activity/commands", originalCommand)
    let runningID = try #require(committed["current"]["id"].int)
    var stale = state
    try stale.accept(committed, acknowledging: switchID)
    try #require(stale.undoID == switchID)

    var other = TrackingJournal(account: state.account, origin: origin)
    try other.accept(await request(.get, "activity"))
    let observed = try #require(other.timeline.current)
    let correctedAt = try #require(TrackingTime.parse(other.snapshot["server_at"]))
    let correction = try other.append(.edit, now: correctedAt, target: observed,
                                      start: TrackingTime.parse(observed["start_at"]),
                                      fields: observed.merging(["note": "Confirmed from another device"]))
    try other.accept(await request(.post, "activity/commands", other.first), acknowledging: correction)
    #expect(other.timeline.current?.id == runningID)

    state = try JSONDecoder().decode(TrackingJournal.self, from: disk)
    #expect(state.first == originalCommand && !state.ready && state.undoTarget == nil)
    let replayed = try await request(.post, "activity/commands", state.first)
    #expect(replayed["cursor"] == other.snapshot["cursor"])
    #expect(replayed["acknowledgement"]["outcome"] == "superseded")
    let reconciled = try state.accept(replayed, acknowledging: switchID)
    #expect(reconciled && !state.hasPending && state.undoTarget == nil)
    #expect(state.timeline.records.filter { $0.id == runningID }.count == 1)
    #expect(state.timeline.current?["note"] == "Confirmed from another device")
    #expect(throws: TrackingError.self) { try state.validateUndo(.activity(switchID)) }

    // A correction can supersede several operations together. The single
    // notice for that batch must survive a refresh behind another screen.
    let notice = try #require(state.pendingCorrection)
    let outcomes = replayed["operation_outcomes"]
    #expect(outcomes[switchID]["outcome"] == "superseded")
    #expect(outcomes[notice]["device_id"].string == state.device && outcomes[notice]["outcome"] == "superseded")
    var unseen = try JSONDecoder().decode(TrackingJournal.self, from: JSONEncoder().encode(state))
    #expect(try !unseen.accept(await request(.get, "activity")))
    #expect(unseen.pendingCorrection == notice)
    unseen.dismissCorrection(notice)
    state = try JSONDecoder().decode(TrackingJournal.self, from: JSONEncoder().encode(unseen))
    #expect(try !state.accept(await request(.get, "activity")))
    #expect(state.pendingCorrection == nil)

    // A device still showing the old successful response must not be able to
    // overwrite the newer correction, even if it already queued Undo offline.
    try stale.append(.undoSwitch, now: .now, target: stale.timeline.current)
    do {
        _ = try await request(.post, "activity/commands", stale.first)
        Issue.record("A stale Undo overwrote a newer correction")
    } catch let error as HTTPFailure { #expect(error.status == 422) }
    let confirmed = try await request(.get, "activity")
    #expect(confirmed["cursor"] == replayed["cursor"] && confirmed["current"] == replayed["current"])
    let stopAt = try #require(TrackingTime.parse(confirmed["server_at"]))
    let stop = try state.append(.stop, now: stopAt, target: state.timeline.current)
    try state.accept(await request(.post, "activity/commands", state.first), acknowledging: stop)

    let plan = TrackingPlan(snapshot: state.snapshot, selected: fields, start: Date(), minutes: 5)
    let body = try plan.request()
    let saved = try await request(.post, "activity/plan-now", body)
    let tokenID = try #require(saved["plan_now_undo"].string)
    let replay = try await request(.post, "activity/plan-now", body)
    #expect(replay["plan_now_undo"] == saved["plan_now_undo"])
    let undone = try await request(.post, "activity/plan-now/\(tokenID)/undo")
    #expect(undone["current"].isNull)
    let second = TrackingPlan(snapshot: undone, selected: fields, start: Date(), minutes: 5)
    let savedAgain = try await request(.post, "activity/plan-now", second.request())
    let planID = try #require(savedAgain["current"]["planned_block_id"].int)
    let path = "planned-blocks/\(planID)/"
    let preview = try await request(.post, path + "record-actual-as-planned", [:])
    try #require(preview["status"] == "confirmation_required")
    let recorded = try await request(.post, path + "record-actual-as-planned",
                                     ["until": preview["end_at"], "fingerprint": preview["fingerprint"]])
    try #require(recorded["status"] == "recorded")
    _ = try await request(.post, path + "undo-record-actual-as-planned", ["undo_token": recorded["undo_token"]])
    let final = try await request(.get, "activity")
    #expect(final["current"]["id"] == savedAgain["current"]["id"])
}
