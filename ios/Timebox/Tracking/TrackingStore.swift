import Foundation
import Observation
import TimeboxCore

enum TrackingPanel: Identifiable {
    case editor(JSON?, Date, Date?)
    case notes(TrackingNotesDraft)
    case taskDescription(JSON)
    case transition(JSON?, plan: JSON?, task: JSON?, stopping: Bool)
    case record(JSON)
    case plan(JSON)
    case review

    var id: String {
        switch self {
        case .editor(let row, _, _): "actual-\(row?.id ?? 0)"
        case .notes(let editor): "notes-\(editor.activity.id)"
        case .taskDescription(let row): "description-\(row.id)"
        case .transition(let current, _, _, let stopping): "\(stopping ? "stop" : "track")-\(current?.id ?? 0)"
        case .record(let plan): "record-\(plan.id)"
        case .plan: "plan-now"
        case .review: "review"
        }
    }
}

@MainActor @Observable
final class TrackingStore {
    let account: ActiveAccount
    private let storage: AccountStorage
    @ObservationIgnored weak var planner: PlannerStore?
    @ObservationIgnored weak var workouts: WorkoutStore?
    private var journal: TrackingJournal
    private var anchor: (Date, ContinuousClock.Instant)?
    private var worker: Task<Void, Never>?
    private var closed = false
    private var storageProblem: String?
    private var syncAgain = false
    private var onlineWrite = false
    private(set) var issue: String?
    var feedback: String?
    var panel: TrackingPanel?
    private(set) var taskUndo: PlannerStore.Completion?
    private(set) var changingTask = false
    private(set) var taskProblem: String?

    init(account: ActiveAccount, storage: AccountStorage) {
        self.account = account
        self.storage = storage
        journal = TrackingJournal(account: account.id, origin: account.origin)
        do {
            if let bytes = try storage.read("activity-v1") {
                let saved = try JSONDecoder().decode(TrackingJournal.self, from: bytes)
                guard saved.account == account.id, saved.origin == account.origin else {
                    throw TrackingError("Return to the original account to recover these recordings.")
                }
                journal = saved
            }
        } catch {
            // Never replace an unreadable journal with an empty one.
            storageProblem = "Couldn’t read saved recordings. Reopen this account to retry."
            issue = storageProblem
        }
    }

    var hasServerTime: Bool { anchor != nil }

    var now: Date { serverTime(at: .now) ?? .now }

    func serverTime(at instant: ContinuousClock.Instant) -> Date? {
        guard let (server, origin) = anchor else { return nil }
        let delta = origin.duration(to: instant).components
        return server.addingTimeInterval(Double(delta.seconds) + Double(delta.attoseconds) / 1e18)
    }
    var timeZone: TimeZone {
        journal.snapshot["reporting_timezone"].string.flatMap(TimeZone.init(identifier:)) ?? account.timeZone
    }
    var snapshot: JSON { journal.snapshot }
    var pendingCorrection: String? { snapshot.isNull ? nil : journal.pendingCorrection }
    var deviceID: String { journal.device }
    var undoID: String? { journal.undoID }
    func hasOperation(_ id: String) -> Bool { journal.hasOperation(id.lowercased()) }
    var current: JSON? { journal.timeline.current }
    var records: [JSON] { journal.timeline.records }
    var hasPendingChanges: Bool { journal.hasPending || onlineWrite || storageProblem != nil }
    var onlineMutation: Bool { onlineWrite || journal.planChange != nil }
    var ready: Bool {
        !closed && storageProblem == nil && journal.ready && !onlineWrite && !changingTask && planner?.blocksTracking != true
    }
    var syncing: Bool { worker != nil }
    var rejected: [JSON] { journal.rejected }
    var needsReview: Bool { !journal.reviewed && !rejected.isEmpty }
    // Account builds omit inactivity check-ins, so a question from another
    // client is nothing the person can act on here.
    var needsAttention: Bool { needsReview || issue != nil || hasPendingChanges }
    var focused: Bool { journal.focusing && current != nil && !closed }
    // Keep the same sheet presenter alive after a remote Stop. Day must not
    // present a second copy of the editor while Focus is winding down.
    var presentsFocus: Bool {
        if case .notes(let editor) = panel, editor.inFocus { return !closed }
        return focused
    }
    var keepAwake: Bool { journal.keepAwake }
    var undoTarget: TrackingJournal.UndoTarget? { onlineWrite ? nil : journal.undoTarget }
    var currentPlan: JSON? {
        let instant = now
        return snapshot["plans"].array.first {
            guard let interval = TrackingTime.interval($0) else { return false }
            return interval.start <= instant && interval.end > instant
        }
    }

    func close() {
        workouts?.close()
        closed = true
        worker?.cancel()
        panel = nil
        taskUndo = nil
        taskProblem = nil
        anchor = nil
        journal = TrackingJournal(account: account.id, origin: account.origin)
    }

    private func save(_ updated: TrackingJournal) throws {
        guard !closed else { throw CancellationError() }
        if let storageProblem { throw TrackingError(storageProblem) }
        try storage.write(JSONEncoder().encode(updated), for: "activity-v1")
        journal = updated
    }

    private func call(_ request: TimeboxRequest) async throws -> JSON {
        guard !closed else { throw CancellationError() }
        let data = try await account.data(request)
        guard !closed else { throw CancellationError() }
        return data.isEmpty ? .null : try JSONDecoder().decode(JSON.self, from: data)
    }

    private func accept(_ response: JSON, id: String? = nil, plan: Bool = false) throws {
        var next = journal
        if plan {
            next.planChange = nil
            next.onlineUndo = response["plan_now_undo"].string.map(TrackingJournal.OnlineUndo.plan)
        }
        try next.accept(response, acknowledging: id)
        let rejectedChange = next.rejected.count > journal.rejected.count
        try save(next)
        if let server = TrackingTime.parse(next.snapshot["server_at"]), next.snapshot["server_at"] == response["server_at"] {
            anchor = (server, .now)
            if account.timeZone != timeZone { account.updateTimeZone(timeZone) }
        }
        if rejectedChange { feedback = "Activity changed. Review the rejected changes." }
    }

    func dismissCorrection(_ id: String) {
        guard pendingCorrection == id else { return }
        var next = journal
        next.dismissCorrection(id)
        do { try save(next) } catch { feedback = Self.message(error) }
    }

    func flush() async throws {
        guard !onlineWrite else { throw PlannerFailure.waiting }
        if journal.hasPending { await refresh() }
        if closed || hasPendingChanges || needsReview { throw PlannerFailure.waiting }
    }

    func refresh() async {
        schedule()
        await worker?.value
    }

    private func schedule() {
        guard !closed, storageProblem == nil else { return }
        syncAgain = true
        guard worker == nil else { return }
        worker = Task { [weak self] in
            guard let self else { return }
            defer { worker = nil }
            do {
                while syncAgain, !closed {
                    syncAgain = false
                    try await drain()
                    try accept(await call(TimeboxRequest(.get, "activity")))
                    issue = nil
                }
            } catch is CancellationError {
            } catch {
                if !closed { issue = Self.message(error) }
            }
        }
    }

    private func drain() async throws {
        if let plan = journal.planChange {
            do {
                try accept(await call(plan.request), plan: true)
            } catch let failure as HTTPFailure where [409, 422].contains(failure.status) {
                var next = journal
                next.planChange = nil
                next.onlineUndo = nil
                try save(next)
                try? accept(await call(TimeboxRequest(.get, "activity")))
                throw failure
            }
            await planner?.refresh()
        }
        while let command = journal.first, let id = command["operation_id"].string {
            do {
                let request = try TimeboxRequest(.post, "activity/commands", body: JSONEncoder().encode(command))
                try accept(await call(request), id: id)
                if !command["task_type_path"].isNull { await planner?.refresh() }
            } catch let failure as HTTPFailure where failure.status == 422 {
                var next = journal
                next.rejectPending()
                try save(next)
                feedback = "Activity changed. Review the rejected changes."
                if next.first != nil { continue }
                try? accept(await call(TimeboxRequest(.get, "activity")))
                throw failure
            }
        }
    }

    static func message(_ error: Error) -> String {
        if let failure = error as? HTTPFailure { return failure.detail ?? "Couldn’t sync activity. Try again." }
        if error is URLError { return "Couldn’t reach Timebox. Saved changes will retry when connected." }
        return error.localizedDescription
    }

    func gaps(on date: Date) -> [DateInterval] {
        let day = ReportingClock(timeZone: timeZone).dayInterval(containing: date)
        return TrackingTime.gaps(records: records, day: day, now: now)
    }
    func showGap(_ gap: DateInterval, at instant: Date) {
        let draft = TrackingTime.draft(in: gap, at: instant)
        showAdd(start: draft.start, end: draft.end)
    }
    func showAdd(start: Date, end: Date) { panel = .editor(nil, start, end) }
    func showEditor(_ actual: JSON, start: Date? = nil, end: Date? = nil) {
        guard let original = TrackingTime.parse(actual["start_at"]) else { return }
        let finished = actual["end_at"].isNull ? nil : (end ?? TrackingTime.parse(actual["end_at"]))
        panel = .editor(actual, start ?? original, finished)
    }
    func showStart(plan: JSON? = nil, task: JSON? = nil) {
        let selected = plan ?? (current == nil && task == nil ? currentPlan : nil)
        panel = .transition(current, plan: selected, task: task, stopping: false)
    }
    func showStop() {
        guard let current else { return }
        panel = .transition(current, plan: nil, task: nil, stopping: true)
    }
    func showRecord(plan: JSON) { panel = .record(plan) }
    func showPlanNow() { panel = .plan(snapshot) }
    func showReview() { panel = .review }
    func showNotes(_ activity: JSON) {
        panel = .notes(TrackingNotesDraft(activity: activity, inFocus: focused))
    }

    func saveCurrentNote(_ text: String, activity: JSON) async throws {
        try await flush()
        guard ready, issue == nil else { throw PlannerFailure.waiting }
        var next = journal
        let command = try next.currentNoteCommand(activity: activity, text: text, now: now)
        try save(next)
        onlineWrite = true
        defer { onlineWrite = false }
        let request = try TimeboxRequest(.post, "activity/commands", body: JSONEncoder().encode(command))
        let response = try await call(request)
        guard response["acknowledgement"]["operation_id"] == command["operation_id"] else {
            throw TrackingError("Missing activity acknowledgement.")
        }
        try accept(response)
        guard TrackingJournal.noteApplied(command, response: response), current == response["current"] else {
            throw TrackingError(TrackingNotesDraft.Conflict.changed.message)
        }
    }

    func markReviewed() throws {
        var next = journal
        next.reviewed = true
        try save(next)
    }

    @discardableResult
    func submit(_ action: TrackingJournal.Action, target: JSON? = nil, start: Date? = nil, end: Date? = nil,
                fields: JSON = [:], task: JSON? = nil, operation: UUID = UUID()) throws -> String {
        guard ready else { throw TrackingError("Sync activity before saving another change.") }
        var next = journal
        let id = try next.append(action, now: now, target: target, start: start, end: end,
                                 fields: fields, task: task, operation: operation)
        try save(next)
        feedback = next.undoID == id ? "Activity updated" : nil
        schedule()
        return id
    }

    static func selection(plan: JSON) -> JSON {
        var fields = plan.fields(["task_type_id", "name", "task_id", "note"])
        fields["planned_block_id"] = plan["id"]
        return fields
    }

    func countToward(_ plan: JSON, current row: JSON) throws {
        guard row["task_type_id"] == plan["task_type_id"], row["task_id"] == plan["task_id"],
              current == row else { throw TrackingError("Activity changed. Review the current plan.") }
        var fields = row.fields(["task_type_id", "task_id", "name", "note"])
        fields["planned_block_id"] = plan["id"]
        try submit(.edit, target: row, start: TrackingTime.parse(row["start_at"]), fields: fields)
    }

    func configureFocus(active: Bool? = nil, wake: Bool? = nil) {
        // A remote Stop can arrive between rendering and tapping Focus.
        if active == true && (!ready || current == nil) { return }
        var next = journal
        if let active { next.focusing = active }
        if let wake { next.keepAwake = wake }
        do { try save(next) } catch { feedback = Self.message(error) }
    }

    var focusTask: FocusTask? {
        guard let planner else { return nil }
        return FocusTask(timeline: journal.timeline, planner: planner.projection)
    }

    func completeFocusTask(_ expected: FocusTask) async throws {
        guard !changingTask, let planner, planner.writesEnabled else { throw PlannerFailure.waiting }
        func checkTarget() throws {
            guard focused, expected.matches(focusTask) else {
                throw TrackingError("The linked Task changed. Review it first.")
            }
        }
        try checkTarget()
        changingTask = true
        defer { changingTask = false }
        taskProblem = nil
        taskUndo = nil
        if planner.projection.canQueueCompletion(expected.task) {
            try await flush()
        } else {
            // The online endpoint takes neither a completion generation nor
            // a running_id. Check both before sending the Task ID.
            await planner.refresh()
            guard planner.issue == nil, planner.writesEnabled else {
                throw TrackingError("Refresh the planner before completing this Task.")
            }
            await refresh()
            guard issue == nil else { throw TrackingError("Connect to complete this Task.") }
        }
        try checkTarget()
        let completion = try await planner.completeLinkedTask(expected.task, beforeSend: checkTarget)
        if !closed { taskUndo = completion }
    }

    func checkTaskRejection(in operations: [PlannerOperation]) {
        guard case let .queued(id) = taskUndo,
              let reason = operations.first(where: { $0.id == id })?.rejection else { return }
        taskUndo = nil
        taskProblem = reason
    }

    /// Hides the Undo of a completion that was reopened on another surface.
    var availableTaskUndo: PlannerStore.Completion? {
        taskUndo.flatMap { planner?.canUndo($0) == true ? $0 : nil }
    }

    func dismissTaskFeedback(_ expected: PlannerStore.Completion?) {
        guard !changingTask, taskUndo == expected else { return }
        taskUndo = nil
        taskProblem = nil
    }

    func undoTaskCompletion(_ expected: PlannerStore.Completion) async {
        guard !changingTask, taskUndo == expected, let planner else { return }
        changingTask = true
        defer { changingTask = false }
        taskProblem = nil
        do {
            try await planner.undoCompletion(expected) {
                guard self.taskUndo == expected else { throw PlannerFailure.invalid }
            }
            taskUndo = nil
        } catch let failure as HTTPFailure where [404, 409, 410, 422].contains(failure.status) {
            taskUndo = nil
            taskProblem = failure.detail ?? "This completion can no longer be undone."
            await planner.refresh()
            await refresh()
        } catch is URLError { taskProblem = "Connect to undo this completion." }
        catch { taskProblem = DayIssue.explain(error) }
    }

    // Plan Now and Undo carry stable save IDs. Record as planned uses a fingerprint
    // and is never retried automatically after an unknown result.
    func planNow(_ preview: TrackingPlan) async throws {
        let body = try preview.request()
        try await flush()
        try await planner?.flush()
        guard ready, !hasPendingChanges, snapshot["plan_now_revision"] == preview.revision else {
            throw TrackingError("The plan changed. Reopen Plan Now to review it.")
        }
        var next = journal
        next.planChange = .save(body)
        next.onlineUndo = nil
        try save(next)
        await refresh()
        if journal.planChange != nil {
            feedback = "Plan confirmation pending. Reconnect to check this save."
        } else if journal.onlineUndo == nil {
            throw TrackingError(issue ?? "The plan changed. Review it and try again.")
        } else { feedback = "Plan and activity saved" }
    }

    func record(planID: Int, preview: JSON?) async throws -> JSON {
        guard planID > 0 else { throw TrackingError("Sync this Planned Block first.") }
        try await flush()
        try await planner?.flush()
        guard !hasPendingChanges, ready else { throw PlannerFailure.waiting }
        onlineWrite = true
        defer { onlineWrite = false }
        var body: JSON = [:]
        if let preview {
            body["until"] = preview["end_at"]
            body["fingerprint"] = preview["fingerprint"]
        }
        let path = "planned-blocks/\(planID)/record-actual-as-planned"
        let response: JSON
        do {
            response = try await call(TimeboxRequest(.post, path, body: JSONEncoder().encode(body)))
        } catch {
            await refresh()
            throw error
        }
        switch response["status"].string {
        case "recorded":
            var next = journal
            next.onlineUndo = .recording(planID, response["undo_token"])
            try save(next)
            feedback = "Recorded as planned"
            await refresh()
        case "already_recorded":
            feedback = "Already recorded"
            await refresh()
        case "confirmation_required": break
        default: throw URLError(.cannotParseResponse)
        }
        return response
    }

    func undo(_ expected: TrackingJournal.UndoTarget? = nil) async {
        do {
            guard let target = expected ?? undoTarget else {
                throw TrackingError("Activity changed. Undo is no longer available.")
            }
            try journal.validateUndo(target)
            if case .activity = target {
                try submit(.undoSwitch, target: current)
                feedback = "Activity restored"
                return
            }
            try await flush()
            try await planner?.flush()
            guard ready, !hasPendingChanges else { throw PlannerFailure.waiting }
            try journal.validateUndo(target)
            var next = journal
            switch journal.onlineUndo {
            case .plan(let id):
                next.planChange = .undo(id)
                next.onlineUndo = nil
                try save(next)
                await refresh()
                if let issue { throw TrackingError(issue) }
            case .recording(let id, let token):
                onlineWrite = true
                defer { onlineWrite = false }
                let path = "planned-blocks/\(id)/undo-record-actual-as-planned"
                let body: JSON = ["undo_token": token]
                do {
                    _ = try await call(TimeboxRequest(.post, path, body: JSONEncoder().encode(body)))
                } catch let failure as HTTPFailure where [404, 409, 422].contains(failure.status) {
                    next = journal
                    next.onlineUndo = nil
                    try save(next)
                    await refresh()
                    throw failure
                }
                next = journal
                next.onlineUndo = nil
                try save(next)
                await refresh()
            case nil: throw TrackingError("The activity changed. Undo is no longer available.")
            }
            feedback = "Activity restored"
        } catch { feedback = Self.message(error) }
    }
}

extension TrackingStore {
    func decision(_ id: String) -> [String]? { journal.proposals?[id] }

    func dismissProposal(_ id: String) throws {
        guard !id.isEmpty else { return }
        var next = journal
        next.dismissProposal(id)
        try save(next)
    }

    func preview(_ proposal: JSON, choice: Int?) throws -> TrackingProposal {
        guard ready else { throw TrackingError("Sync activity before confirming.") }
        return try TrackingProposal(proposal, journal: journal, selection: choice, now: now)
    }

    func confirm(_ proposal: JSON, choice: Int?, expected: TrackingProposal) async throws {
        try await flush()
        try await planner?.flush()
        if expected.cursor != nil {
            await refresh()
            if let issue { throw TrackingError(issue) }
        }
        let fresh = try preview(proposal, choice: choice)
        guard !hasPendingChanges, fresh == expected else {
            throw TrackingError("Activity changed. Review the updated proposal before confirming.")
        }
        var next = journal
        _ = try next.apply(fresh, now: now)
        try save(next)
        await refresh()
    }
}
