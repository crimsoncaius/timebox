import Foundation

/// Replay durable edits over a confirmed snapshot. Never send these projected rows as a sync base.
public struct PlannerProjection: Sendable {
    public private(set) var tasks: [JSON]
    public private(set) var projects: [JSON]
    public private(set) var types: [JSON]
    public private(set) var days: [JSON]
    public private(set) var recurring: [String: [JSON]]
    public private(set) var pending = Set<Int>()

    /// Day knows the plan's date. A running recording can span midnight or
    /// have no plan at all, so Focus can search the whole cached window by ID.
    public func linkedTask(_ id: Int, dated: [JSON]? = nil) -> JSON? {
        if let task = tasks.first(where: { $0.id == id }) { return task }
        func session(in rows: [JSON]) -> JSON? {
            rows.lazy.flatMap { $0["session_tasks"].array }.first { $0.id == id }
        }
        if let dated {
            return dated.first { $0.id == id } ?? session(in: dated) ?? session(in: tasks)
        }
        if let task = session(in: tasks) { return task }
        for rows in recurring.values {
            if let task = rows.first(where: { $0.id == id }) ?? session(in: rows) { return task }
        }
        return nil
    }

    /// Planner sync accepts completion only for ordinary top-level Tasks.
    public func canQueueCompletion(_ task: JSON) -> Bool {
        task["parent_id"].isNull && task["recurring_template_id"].isNull && task["recurrence_kind"].isNull &&
            tasks.contains { $0.id == task.id }
    }

    public init(snapshot: JSON, journal: PlannerJournal) {
        tasks = snapshot["tasks"]["items"].array
        projects = snapshot["projects"].array
        types = snapshot["task_types"].array
        days = snapshot["days"].array
        recurring = snapshot["recurring"].object.mapValues(\.array)
        let active = journal.operations.filter { $0.rejection == nil }
        let undone = Set(active.compactMap { $0.action["values"]["operation"].string })
        for op in active where !undone.contains(op.id) {
            let action = journal.command(op)
            let kind = action["kind"].string ?? ""
            let values = action["values"]
            let id = journal.resolve(op.localID)
            let index = tasks.firstIndex { $0.id == id }
            let time = JSON.string(op.accepted.ISO8601Format())
            switch kind {
            case "create":
                pending.insert(id)
                let base: JSON = ["id": .int(id), "created_at": time, "updated_at": time]
                if let parent = values["parent_id"].int {
                    guard let i = tasks.firstIndex(where: { $0.id == parent }) else { continue }
                    pending.insert(parent)
                    let children = tasks[i]["subtasks"].array
                    let child = base.merging(["parent_task_id": .int(parent), "title": values["title"],
                        "position": .int(children.count), "checked": false, "effectively_resolved": false])
                    tasks[i]["subtasks"] = .array(children + [child])
                } else {
                    let status = values["status"].string ?? "open"
                    let last = tasks.filter { $0["status"].string == status }.compactMap { $0["position"].int }.max() ?? 0
                    let defaults: JSON = ["description": "", "status": "open", "completion_generation": 0, "ready_to_plan": false,
                        "position": .int(last + 1), "is_blocked": false, "planned_dates": [], "subtasks": []]
                    tasks.append(base.merging(defaults).merging(values))
                }
            case "edit", "check", "trash":
                pending.insert(id)
                if let index {
                    if kind == "trash" { tasks.remove(at: index) }
                    else {
                        tasks[index] = tasks[index].merging(values)
                        if values.object["ready_to_plan"] != nil { tasks[index]["readiness_pending"] = true }
                        if values.object["task_type_id"] != nil { tasks[index]["task_type_path"] = .null }
                    }
                } else {
                    for i in tasks.indices {
                        var children = tasks[i]["subtasks"].array
                        guard let j = children.firstIndex(where: { $0.id == id }) else { continue }
                        pending.insert(tasks[i].id)
                        if kind == "trash" { children.remove(at: j) }
                        else {
                            children[j] = children[j].merging(values)
                            children[j]["effectively_resolved"] = children[j]["checked"]
                        }
                        tasks[i]["subtasks"] = .array(children)
                        break
                    }
                }
            case "type_edit", "type_create":
                if let old = action["expected"]["name"].string, let name = values["name"].string {
                    for i in types.indices {
                        let path = types[i]["name"].string ?? ""
                        if types[i].id == id || path.hasPrefix(old + "/") {
                            types[i]["name"] = .string(name + path.dropFirst(old.count))
                        }
                    }
                }
                for (local, path) in zip(op.created, values["paths"].array) {
                    types.append(["id": .int(local), "name": path])
                }
                types.sort { ($0["name"].string ?? "") < ($1["name"].string ?? "") }
            case "project_create":
                projects.append(["id": .int(id), "name": values["name"], "created_at": time, "updated_at": time])
            case "project_edit":
                if let i = projects.firstIndex(where: { $0.id == id }) { projects[i] = projects[i].merging(values) }
            case "project_order":
                let ids = values["ids"].array.compactMap(\.int)
                projects.sort { (ids.firstIndex(of: $0.id) ?? ids.count) < (ids.firstIndex(of: $1.id) ?? ids.count) }
            case "archive", "order":
                for item in values["placements"].array {
                    if let i = tasks.firstIndex(where: { $0.id == item["task_id"].int }) {
                        pending.insert(tasks[i].id)
                        if kind == "archive" { tasks.remove(at: i) }
                        else { tasks[i] = tasks[i].merging(item) }
                    }
                }
            case "complete", "reopen", "undo":
                guard let index else { continue }
                // A pending complete/Undo pair cancels visually, but both commands still run.
                if kind != "complete", let generation = tasks[index]["completion_generation"].int {
                    tasks[index]["completion_generation"] = .int(generation + 1)
                }
                guard !active.contains(where: { $0.id == values["operation"].string }) else { continue }
                pending.insert(id)
                let done = kind == "complete"
                if done {
                    let captured = TrackingTime.parse(values["captured_at"]) ?? op.accepted
                    removeFuturePlans(id, except: values["keep_id"].int, after: captured)
                }
                let children = tasks[index]["subtasks"].array.map { child in
                    child.merging(["effectively_resolved": done ? true : child["checked"]])
                }
                let status = done ? "completed" : (values["previous"].string ?? "open")
                tasks[index] = tasks[index].merging(["status": .string(status), "completed_at": values["captured_at"],
                    "ready_to_plan": false, "is_blocked": false, "blocking_reason": .null,
                    "reminder_at": .null, "subtasks": .array(children)])
                if kind == "undo" { tasks[index] = tasks[index].merging(values["restored"]) }
            case "plan", "block_create", "block_edit", "block_delete":
                let items = kind == "plan" ? values["placements"].array : [values]
                for (i, item) in items.enumerated() {
                    guard let date = action["date"].string ?? item["date"].string else { continue }
                    let blockID = op.created.indices.contains(i) ? op.created[i] : id
                    block(date, id: blockID, remove: kind == "block_delete", item: item)
                }
            default: break
            }
        }
        guard !active.isEmpty else { return }
        for i in tasks.indices {
            let row = tasks[i]
            tasks[i]["project"] = projects.first { $0.id == row["project_id"].int } ?? .null
            if let path = row["task_type_path"].string {
                tasks[i]["task_type"] = ["name": .string(path)]
            } else {
                tasks[i]["task_type"] = types.first { $0.id == row["task_type_id"].int } ?? .null
            }
        }
        let edits = OccurrenceEdits(tasks: tasks, operations: active)
        recurring = recurring.mapValues(edits.apply)
        for i in days.indices {
            days[i]["time_blocks"] = .array(days[i]["time_blocks"].array.map { block in
                var updated = block
                if let type = types.first(where: { $0.id == block["task_type_id"].int }) { updated["task_type"] = type }
                if let id = block["task_id"].int, let task = tasks.first(where: { $0.id == id }) {
                    updated["task"] = task.fields(["id", "title", "status", "task_type_id"])
                }
                return updated
            })
        }
    }

    /// The active Task list and a date's occurrence list can have different
    /// representatives. Overlay only edited IDs, keeping that date's Sessions.
    public struct OccurrenceEdits {
        private var updates: [Int: JSON] = [:]
        private var removed = Set<Int>()

        public init(tasks: [JSON], operations: [PlannerOperation]) {
            var edited: [Int: Set<String>] = [:]
            for op in operations where op.rejection == nil {
                let values = op.action["values"]
                switch op.action["kind"].string {
                case "edit": edited[op.localID, default: []].formUnion(values.object.keys)
                case "trash": removed.insert(op.localID)
                case "order":
                    for row in values["placements"].array {
                        if let id = row["task_id"].int { edited[id, default: []].insert("position") }
                    }
                case "archive": removed.formUnion(values["placements"].array.compactMap { $0["task_id"].int })
                default: break
                }
            }
            guard !edited.isEmpty else { return }
            for task in tasks where !task["recurring_template_id"].isNull {
                guard var fields = edited[task.id] else { continue }
                if fields.contains("ready_to_plan") { fields.insert("readiness_pending") }
                if fields.contains("task_type_id") { fields.insert("task_type") }
                updates[task.id] = task.fields(Array(fields))
            }
        }

        public func apply(_ dated: [JSON]) -> [JSON] {
            guard !updates.isEmpty || !removed.isEmpty else { return dated }
            return dated.compactMap { row in
                guard !removed.contains(row.id) else { return nil }
                guard let changes = updates[row.id] else { return row }
                return row.merging(changes)
            }
        }
    }

    private mutating func removeFuturePlans(_ id: Int, except: Int?, after time: Date) {
        for i in days.indices {
            let day = days[i]
            guard let key = day["date"].string, let zone = TimeZone(identifier: day["meta"]["timezone"].string ?? "") else { continue }
            let clock = ReportingClock(timeZone: zone)
            let dayStart = InsightDates(clock).date(key)
            let remaining = day["time_blocks"].array.filter { block in
                if block["lane"] != "planned" || block["task_id"].int != id || block.id == except { return true }
                let minute = block["start_minute"].int ?? 0
                let explicit = TrackingTime.parse(block["start_at"])
                let start = explicit ?? dayStart.flatMap {
                    clock.candidates(on: $0, hour: minute / 60, minute: minute % 60).first
                }
                return start.map { $0 <= time } ?? true
            }
            replaceBlocks(remaining, at: i)
        }
    }

    // A weekly quota can appear on several dates. Update the matching Session
    // in each projection without replacing siblings or date-specific metadata.
    private mutating func updateLinkedTask(_ id: Int, _ change: (JSON) -> JSON) {
        func update(_ row: JSON) -> JSON {
            if row.id == id { return change(row) }
            let sessions = row["session_tasks"].array
            guard sessions.contains(where: { $0.id == id }) else { return row }
            return row.merging(["session_tasks": .array(sessions.map { $0.id == id ? change($0) : $0 })])
        }
        pending.insert(id)
        tasks = tasks.map(update)
        recurring = recurring.mapValues { $0.map(update) }
    }

    private mutating func replaceBlocks(_ blocks: [JSON], at index: Int) {
        let planned = blocks.filter { $0["lane"] == "planned" }
        let before = Set(days[index]["time_blocks"].array.filter { $0["lane"] == "planned" }.compactMap { $0["task_id"].int })
        let after = Set(planned.compactMap { $0["task_id"].int })
        let day = days[index]["date"]
        for id in before.subtracting(after) {
            updateLinkedTask(id) { row in
                row.merging(["planned_dates": .array(row["planned_dates"].array.filter { $0 != day })])
            }
        }
        let minutes = planned.reduce(0) { $0 + ($1["end_minute"].int ?? 0) - ($1["start_minute"].int ?? 0) }
        days[index]["time_blocks"] = .array(blocks)
        days[index]["planned_minutes"] = .int(minutes)
    }

    private mutating func block(_ date: String, id: Int, remove: Bool, item: JSON) {
        guard let i = days.firstIndex(where: { $0["date"].string == date }) else { return }
        var blocks = days[i]["time_blocks"].array
        let old = blocks.first { $0.id == id }
        blocks.removeAll { $0.id == id }
        if !remove {
            let base: JSON = old ?? ["id": .int(id), "lane": "planned", "note": .null, "name": .null]
            var block = base.merging(item)
            let taskID = block["task_id"].int
            let task = taskID.flatMap { id in
                tasks.first { $0.id == id } ?? recurring[date]?.first { $0.id == id }
                    ?? (recurring[date] ?? []).lazy.flatMap { $0["session_tasks"].array }.first { $0.id == id }
            }
            // A new linked plan inherits the Task Type. An explicit clear on
            // edit, or the reserved path on create, deliberately opts out.
            if item.object["task_type_id"] != nil { block["task_type_path"] = .null }
            let path = block["task_type_path"].string
            let typeID = block["task_type_id"].int ?? (old == nil && path == nil ? task?["task_type_id"].int : nil)
            let type = types.first { $0.id == typeID }
                ?? types.first { $0["name"].string == (path ?? "unspecified") }
                ?? path.map { ["name": .string($0)] as JSON }
            block["task_type_id"] = type?["id"] ?? .null
            block["task_type"] = type ?? .null
            block["task"] = task?.fields(["id", "title", "status", "task_type_id"]) ?? .null
            for key in ["start_at", "end_at", "start_position", "end_position", "precise_duration_minutes"] { block[key] = .null }
            blocks.append(block)
            if let task, old == nil || item.object["task_id"] != nil {
                updateLinkedTask(task.id) { row in
                    var dates = row["planned_dates"].array.compactMap(\.string)
                    if !dates.contains(date) { dates.append(date) }
                    return row.merging(["ready_to_plan": false, "planned_dates": .array(dates.sorted().map(JSON.string))])
                }
            }
        }
        blocks.sort { ($0["start_minute"].int ?? 0) < ($1["start_minute"].int ?? 0) }
        replaceBlocks(blocks, at: i)
    }
}
