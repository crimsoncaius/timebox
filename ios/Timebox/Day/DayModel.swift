import Foundation
import Observation
import TimeboxCore

/// Only previews and unsaved placements live here. PlannerStore owns all accepted changes.
@MainActor @Observable
final class DayModel {
    let planner: PlannerStore
    let tracking: TrackingStore
    @ObservationIgnored var scroll = DayScrollMemory()
    @ObservationIgnored private var reportingZone: TimeZone
    var scale = 1.0
    private var previews: [String: JSON] = [:]
    private var datedTasks: [String: [JSON]] = [:]
    private var generation = 0
    private(set) var saving = false
    private(set) var planning = false
    private(set) var drafts: [DayItem] = []
    var armed: JSON?
    var notice: String?
    var loadProblem: String?
    var taskProblem: String?
    enum Completion {
        case queued(String)
        case online(Int, JSON)
    }
    var completion: Completion?

    init(planner: PlannerStore, tracking: TrackingStore) {
        self.planner = planner
        self.tracking = tracking
        reportingZone = planner.clock.calendar.timeZone
    }

    var axis: DayAxis {
        let now = tracking.now
        return DayAxis(clock: ReportingClock(timeZone: planner.clock.calendar.timeZone, now: { now }))
    }
    func key(_ date: Date) -> String { planner.clock.dateKey(for: date) }

    private func cached(_ key: String) -> JSON? {
        planner.days.first { $0["date"].string == key }
    }

    func loaded(_ date: Date) -> Bool {
        cached(key(date)) != nil || previews[key(date)] != nil
    }

    func online(_ item: DayItem) -> Bool {
        item.imported || planner.onlineBlocks.contains(item.record.id) || cached(item.sourceDate) == nil
    }

    func reconcileZone() -> Bool {
        guard axis.zone != reportingZone else { return false }
        reportingZone = axis.zone
        generation += 1
        scroll = DayScrollMemory()
        previews.removeAll()
        datedTasks.removeAll()
        if planning { cancel(); notice = "Reporting Time Zone changed. Review the new dates before planning." }
        return true
    }

    func load(_ date: Date, refresh: Bool = false) async {
        generation += 1
        let request = generation
        loadProblem = nil
        if refresh {
            await planner.refresh()
            await tracking.refresh()
        }
        let keys = [key(date), key(axis.shift(date, by: -1)), key(axis.shift(date, by: 1))]
        let retained = Set(keys + drafts.map(\.sourceDate))
        previews = previews.filter { retained.contains($0.key) }
        datedTasks = datedTasks.filter { retained.contains($0.key) }
        // GET is deliberately read-only for Days which have never been saved.
        for k in keys where cached(k) == nil {
            guard request == generation, !Task.isCancelled else { return }
            do {
                let day = try await planner.request(.get, "days/\(k)")
                guard request == generation, !Task.isCancelled else { return }
                previews[k] = day
            } catch {
                guard request == generation, !Task.isCancelled else { return }
                if k == keys.first { loadProblem = DayIssue.explain(error) }
            }
        }
    }

    func loadTasks(_ date: Date) async {
        let k = key(date)
        taskProblem = nil
        guard planner.recurring[k] == nil else { return }
        do {
            let result = try await planner.request(.get, "tasks", query: [.init(name: "planning_date", value: k)])
            if !Task.isCancelled { datedTasks[k] = result["items"].array }
        } catch {
            if !Task.isCancelled { taskProblem = DayIssue.explain(error) }
        }
    }

    private func scopedTasks(_ date: Date) -> [JSON] {
        let k = key(date)
        let ordinary = planner.tasks.filter { $0["recurring_template_id"].isNull }
        if let recurring = planner.recurring[k] { return ordinary + recurring }
        let dated = datedTasks[k]?.filter { !$0["recurring_template_id"].isNull } ?? []
        let edits = PlannerProjection.OccurrenceEdits(tasks: planner.tasks, operations: planner.operations)
        return ordinary + edits.apply(dated)
    }

    func picker(_ date: Date, search: String, includePlaced: Bool = false) -> [JSON] {
        let rows = DayPlanning.picker(scopedTasks(date), search: search)
        guard !includePlaced, !drafts.isEmpty else { return rows }
        let ids = Set(drafts.map(\.record.id))
        return rows.filter { !ids.contains($0.id) }
    }

    private func candidates(_ date: Date, search: String? = nil) -> [JSON] {
        DayPlanning.candidates(scopedTasks(date), search: search)
    }

    func available(_ date: Date, search: String? = nil) -> [JSON] {
        let ids = Set(drafts.map(\.record.id))
        return candidates(date, search: search).filter { !ids.contains($0.id) }
    }

    func unavailableSelections(on date: Date) -> Set<Int> {
        guard planning, !saving, armed != nil || !drafts.isEmpty else { return [] }
        var checks = drafts.map { ($0.interval.start, $0.record) }
        if let armed { checks.append((date, armed)) }
        var invalid = Set<Int>()
        for (k, selections) in Dictionary(grouping: checks, by: { key($0.0) }) {
            guard let day = selections.first?.0 else { continue }
            let eligible = Set(candidates(day).map(\.id))
            let scoped = planner.recurring[k] != nil || datedTasks[k] != nil
            for (_, row) in selections where !eligible.contains(row.id) {
                // Keep an occurrence until its own date has actually loaded.
                if scoped || row["recurring_template_id"].isNull { invalid.insert(row.id) }
            }
        }
        return invalid
    }

    func removeUnavailable(_ ids: Set<Int>) {
        guard !ids.isEmpty else { return }
        if let armed, ids.contains(armed.id) { self.armed = nil }
        drafts.removeAll { ids.contains($0.record.id) }
    }

    func linkedTask(_ item: DayItem) -> JSON? {
        guard let id = item.record["task_id"].int else { return nil }
        if let row = planner.tasks.first(where: { $0.id == id }) { return row }
        let dated = planner.recurring[item.sourceDate] ?? datedTasks[item.sourceDate] ?? []
        if let row = dated.first(where: { $0.id == id }) { return row }
        for row in dated + planner.tasks {
            if let session = row["session_tasks"].array.first(where: { $0.id == id }) { return session }
        }
        return item.record["task"].id == id ? item.record["task"] : nil
    }

    func transition(_ task: JSON, on item: DayItem) async throws {
        guard !saving else { throw DayIssue("Wait for the previous change to finish.") }
        saving = true
        defer { saving = false }
        try await assertCurrent(item, online: online(item))
        guard let current = linkedTask(item), current.id == task.id, current["status"] == task["status"],
              current["deleted_at"].isNull, current["archived_at"].isNull else {
            throw DayIssue("The linked Task changed. Reopen this block to review it.")
        }
        let done = current["status"] == "completed"
        if current["recurring_template_id"].isNull, planner.tasks.contains(where: { $0.id == task.id }) {
            if done {
                try planner.submit(["kind": "reopen", "target": current["id"],
                                    "expected": current.fields(["status", "completed_at"])])
                completion = nil
            } else {
                // Only an active recording protects its plan during completion.
                completion = .queued(try planner.complete(current))
            }
        } else {
            let path = "tasks/\(current.id)/" + (done ? "reopen" : "complete")
            let response = try await planner.request(.post, path)
            completion = done || response["undo_token"].isNull ? nil : .online(current.id, response["undo_token"])
            if cached(item.sourceDate) == nil { await load(item.interval.start) }
        }
    }

    func undoCompletion() async {
        guard !saving, let completion else { return }
        saving = true
        defer { saving = false }
        do {
            switch completion {
            case let .queued(operation): try planner.undo(operation)
            case let .online(id, token):
                try await planner.request(.post, "tasks/\(id)/undo-completion", body: ["undo_token": token])
            }
            self.completion = nil
        } catch { notice = DayIssue.explain(error) }
    }

    private func plans(_ dates: [Date]) -> [DayItem] {
        var seen = Set<Int>()
        return dates.flatMap { date -> [DayItem] in
            let k = key(date)
            let local = cached(k)
            let rows = (local ?? previews[k])?["time_blocks"].array ?? []
            return rows.compactMap { row in
                guard row["lane"] == "planned", seen.insert(row.id).inserted else { return nil }
                let grid = local != nil && !planner.onlineBlocks.contains(row.id)
                return DayItem.planned(row, on: date, axis: axis, grid: grid)
            }
        }
    }

    func items(_ date: Date, now: Date) -> [DayItem] {
        let dates = axis.neighbors(date)
        let left = dates[0], right = axis.shift(date, by: 2)
        let actual = tracking.records.compactMap { row -> DayItem? in
            guard let item = DayItem.recording(row, now: now, axis: axis),
                  item.interval.start < right && item.interval.end >= left else { return nil }
            return item
        }
        let visibleDrafts = drafts.filter { $0.interval.start >= left && $0.interval.start < right }
        return (plans(dates) + visibleDrafts + actual).sorted { $0.interval.start < $1.interval.start }
    }

    func begin() { planning = true }

    func cancel() {
        planning = false
        drafts = []
        armed = nil
    }

    func remove(_ draft: DayItem) {
        drafts.removeAll { $0.id == draft.id }
    }

    func place(_ task: JSON, _ interval: DateInterval) throws {
        guard planning else { throw DayIssue("Open Plan to place this Task.") }
        guard !saving else { throw DayIssue("Wait for the previous change to finish.") }
        let date = interval.start
        guard loaded(date), let current = candidates(date).first(where: { $0.id == task.id }) else {
            throw DayIssue("This Task is unavailable for this date. Refresh Day and choose again.")
        }
        let draft = DayItem(kind: .draft, record: current, sourceDate: key(date), interval: interval)
        _ = try DayPlanning.timing(interval, editing: nil, exact: false, axis: axis)
        try DayPlanning.validate(interval, against: plans([date]) + drafts, except: draft)
        remove(draft)
        drafts.append(draft)
        armed = nil
    }

    func commit() async throws {
        guard !saving else { throw DayIssue("Wait for the previous change to finish.") }
        saving = true
        defer { saving = false }
        for draft in drafts {
            let day = draft.interval.start
            guard draft.sourceDate == key(day), loaded(day),
                  candidates(day).contains(where: { $0.id == draft.record.id && $0["title"] == draft.record["title"] })
            else { throw DayIssue("A Task changed or is unavailable. Review your placements before saving.") }
        }
        let dates = Array(Set(drafts.map { axis.day($0.interval.start) }))
        let body = try DayPlanning.session(drafts, existing: plans(dates), axis: axis)
        if dates.allSatisfy({ cached(key($0)) != nil }) {
            _ = try planner.submit(DayPlanning.action("plan", values: body, axis: axis))
        } else {
            let result = try await planner.request(.post, "days/plan", body: body)
            for day in result["days"].array {
                if let k = day["date"].string { previews[k] = day }
            }
        }
        cancel()
    }

    private func assertCurrent(_ item: DayItem, online: Bool) async throws {
        var source = cached(item.sourceDate)
        if online {
            source = try await planner.request(.get, "days/\(item.sourceDate)")
            previews[item.sourceDate] = source
        }
        guard source?["time_blocks"].array.contains(where: item.matches) == true else {
            if online { await planner.refresh() }
            throw DayIssue("This block changed. Reopen it before editing.")
        }
    }

    func save(_ item: DayItem?, interval: DateInterval, changes: JSON = [:], task: JSON? = nil) async throws {
        guard !saving else { throw DayIssue("Wait for the previous change to finish.") }
        saving = true
        defer { saving = false }
        let date = interval.start
        let k = item?.sourceDate ?? key(date)
        let direct = item.map(online) ?? (cached(k) == nil)
        let timing = try DayPlanning.timing(interval, editing: item, exact: direct && item != nil, axis: axis)
        let exact = !timing["start_at"].isNull
        if exact, item?.record.id ?? 0 < 0 {
            throw DayIssue("Sync the new block before moving it across dates.")
        }
        if !timing.object.isEmpty {
            try DayPlanning.validate(interval, against: plans(axis.neighbors(date)) + drafts, except: item)
        }
        if let task, !candidates(date).contains(where: { $0.id == task.id }) {
            throw DayIssue("This Task is unavailable to plan. Choose another Task.")
        }
        if let item { try await assertCurrent(item, online: direct || exact) }
        var values = changes
        for (field, value) in timing.object { values[field] = value }
        if item == nil { values["lane"] = "planned" }
        guard !values.object.isEmpty else { return }
        if direct || exact {
            if let type = values["task_type_id"].int, type < 0 {
                try await planner.flush()
                let resolved = planner.resolved(type)
                guard resolved > 0 else { throw DayIssue("Sync the new Task Type before saving this block.") }
                values["task_type_id"] = .int(resolved)
            }
            let path = "days/\(k)/blocks" + (item.map { "/\($0.record.id)" } ?? "")
            previews[k] = try await planner.request(item == nil ? .post : .patch, path, body: values)
            await load(date)
        } else {
            let action = DayPlanning.action(item == nil ? "block_create" : "block_edit", date: k,
                                            values: values, item: item, task: task, axis: axis)
            _ = try planner.submit(action)
        }
    }

    func delete(_ item: DayItem) async throws {
        guard !saving else { throw DayIssue("Wait for the previous change to finish.") }
        saving = true
        defer { saving = false }
        let k = item.sourceDate
        let direct = online(item)
        try await assertCurrent(item, online: direct)
        if direct {
            previews[k] = try await planner.request(.delete, "days/\(k)/blocks/\(item.record.id)")
            await load(item.interval.start)
        } else {
            _ = try planner.submit(DayPlanning.action("block_delete", date: k, values: [:], item: item, axis: axis))
        }
    }

    func move(_ item: DayItem, to interval: DateInterval) async {
        guard !saving, interval != item.interval else { return }
        do {
            guard item.actual || (loaded(interval.start) && loaded(interval.end.addingTimeInterval(-0.001))) else {
                throw DayIssue("Load both dates before moving a block across midnight.")
            }
            switch item.kind {
            case .assistant: return // Draft answers are handled without a planner write.
            case .draft: try place(item.record, interval)
            case .plan: try await save(item, interval: interval)
            case .actual:
                let row = item.record
                try tracking.submit(.edit, target: row, start: interval.start, end: interval.end,
                                    fields: row.fields(["task_type_id", "task_id", "name", "note"]),
                                    task: row["task"].isNull ? nil : row["task"])
            }
        } catch { notice = DayIssue.explain(error) }
    }
}
