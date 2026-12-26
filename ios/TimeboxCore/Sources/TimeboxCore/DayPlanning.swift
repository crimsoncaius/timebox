import Foundation

public struct DayIssue: LocalizedError {
    public let message: String
    public init(_ message: String) { self.message = message }
    public var errorDescription: String? { message }

    public static func explain(_ error: Error) -> String {
        if let failure = error as? HTTPFailure, let detail = failure.detail { return detail }
        if error is URLError { return "Connect to refresh this Day or save an online change." }
        return error.localizedDescription
    }
}

/// Positions on Day measure elapsed time. A grid command measures wall-clock minutes.
/// These are distinct on both the short and long Days of a clock change.
public struct DayAxis: Sendable {
    public let clock: ReportingClock
    public init(clock: ReportingClock) { self.clock = clock }

    public var calendar: Calendar { clock.calendar }
    public var zone: TimeZone { calendar.timeZone }

    public func day(_ date: Date) -> Date { calendar.startOfDay(for: date) }

    public func calendarDate(_ key: String?) -> Date? {
        guard let key else { return nil }
        return try? Date.ISO8601FormatStyle(timeZone: zone).year().month().day().parse(key)
    }

    public static func time(_ minutes: Int) -> String {
        String(format: "%02d:%02d", minutes / 60, minutes % 60)
    }

    public func shift(_ date: Date, by days: Int) -> Date {
        day(calendar.date(byAdding: .day, value: days, to: day(date))!)
    }

    public func neighbors(_ date: Date) -> [Date] {
        [shift(date, by: -1), day(date), shift(date, by: 1)]
    }

    public func week(_ date: Date) -> [Date] {
        let monday = calendar.dateInterval(of: .weekOfYear, for: date)!.start
        return (0..<7).map { shift(monday, by: $0) }
    }

    public func minute(_ date: Date) -> Int {
        calendar.component(.hour, from: date) * 60 + calendar.component(.minute, from: date)
    }

    public func gridTime(_ minute: Int, on date: Date) -> Date {
        if minute == 1440 { return shift(date, by: 1) }
        // Match the service's first occurrence and skipped-hour rules.
        var parts = calendar.dateComponents([.year, .month, .day], from: date)
        parts.hour = minute / 60
        parts.minute = minute % 60
        return calendar.date(from: parts)!
    }

    public func grid(_ interval: DateInterval) -> JSON? {
        let start = minute(interval.start)
        let end = interval.end == shift(interval.start, by: 1) ? 1440 : minute(interval.end)
        guard start < end, gridTime(start, on: interval.start) == interval.start,
              gridTime(end, on: interval.start) == interval.end else { return nil }
        return ["start_minute": .int(start), "end_minute": .int(end)]
    }

    public func label(_ date: Date, relativeTo reference: Date? = nil) -> String {
        let m = minute(date)
        let mark = gridTime(m, on: date) < date.addingTimeInterval(-60) ? "²" : ""
        let weekday = reference.map { day($0) != day(date) } == true
            ? calendar.shortWeekdaySymbols[calendar.component(.weekday, from: date) - 1] + " " : ""
        return weekday + Self.time(m) + mark
    }

    public func range(_ interval: DateInterval) -> String {
        "\(label(interval.start)) – \(label(interval.end, relativeTo: interval.start))"
    }

    public func spokenRange(_ interval: DateInterval, on date: Date) -> String {
        func edge(_ instant: Date) -> String {
            let raw = label(instant, relativeTo: date)
            return raw.replacingOccurrences(of: "²", with: ", second occurrence")
        }
        return "\(edge(interval.start)) to \(edge(interval.end))"
    }

    public func change(_ interval: DateInterval) -> String? {
        let delta = zone.secondsFromGMT(for: interval.end) - zone.secondsFromGMT(for: interval.start)
        guard delta != 0 else { return nil }
        return "Clocks \(delta > 0 ? "+" : "−")\(Self.length(Double(abs(delta))))"
    }

    public static func length(_ seconds: TimeInterval) -> String {
        let minutes = max(0, Int(seconds / 60))
        if minutes == 0 && seconds > 0 { return "<1m" }
        if minutes < 60 { return "\(minutes)m" }
        return minutes % 60 == 0 ? "\(minutes / 60)h" : "\(minutes / 60)h \(minutes % 60)m"
    }

    public static func parse(_ value: JSON) -> Date? {
        guard let raw = value.string else { return nil }
        if let dot = raw.firstIndex(of: ".") {
            let digits = raw[raw.index(after: dot)...].prefix(while: \.isNumber)
            guard let fraction = Double("0." + digits),
                  let base = try? Date(String(raw[..<dot] + raw[digits.endIndex...]), strategy: .iso8601)
            else { return nil }
            return base.addingTimeInterval(fraction)
        }
        return try? Date(raw, strategy: .iso8601)
    }

    /// Preserve subsecond offsets from the service while moving either edge.
    public static func instant(_ date: Date) -> JSON {
        let micros = Int64((date.timeIntervalSince1970 * 1_000_000).rounded())
        let seconds = floor(Double(micros) / 1_000_000)
        let fraction = micros - Int64(seconds) * 1_000_000
        let whole = Date(timeIntervalSince1970: seconds).ISO8601Format()
        return .string(whole.dropLast() + String(format: ".%06lldZ", fraction))
    }
}

public struct DayItem: Identifiable, Equatable, Sendable {
    public enum Kind: String, Sendable { case plan, draft, actual, assistant }
    public enum Drag: Sendable { case move, start, end }
    public let kind: Kind
    public let record: JSON
    public let sourceDate: String
    public let interval: DateInterval

    public init(kind: Kind, record: JSON, sourceDate: String, interval: DateInterval) {
        self.kind = kind
        self.record = record
        self.sourceDate = sourceDate
        self.interval = interval
    }

    public var id: String { "\(kind.rawValue).\(record.id)" }
    public var actual: Bool { kind == .actual }
    public var running: Bool { actual && record["end_at"].isNull }
    public var imported: Bool { !record["google_calendar"].isNull }
    public var title: String {
        if kind == .draft { return DayPlanning.taskLabel(record) }
        return record["name"].string ?? record["task"]["title"].string ?? record["title"].string
            ?? record["task_type"]["name"].string ?? (actual ? "Actual Block" : "Planned Block")
    }

    public static func planned(_ row: JSON, on date: Date, axis: DayAxis, grid: Bool) -> DayItem? {
        let start: Date
        var end: Date
        if !grid, let a = DayAxis.parse(row["start_at"]), let b = DayAxis.parse(row["end_at"]) {
            start = a
            end = b
        } else {
            guard let left = row["start_minute"].int, let right = row["end_minute"].int,
                  (0..<1440).contains(left), (left...1440).contains(right) else { return nil }
            start = axis.gridTime(left, on: date)
            end = axis.gridTime(right, on: date)
            if end < start { end = start.addingTimeInterval(Double(right - left) * 60) }
        }
        guard end >= start else { return nil }
        return DayItem(kind: .plan, record: row, sourceDate: axis.clock.dateKey(for: date),
                       interval: DateInterval(start: start, end: end))
    }

    public static func recording(_ row: JSON, now: Date, axis: DayAxis) -> DayItem? {
        guard let start = DayAxis.parse(row["start_at"]) else { return nil }
        let end = DayAxis.parse(row["end_at"]) ?? now
        guard end >= start else { return nil }
        return DayItem(kind: .actual, record: row, sourceDate: axis.clock.dateKey(for: start),
                       interval: DateInterval(start: start, end: end))
    }

    public func dragged(_ edge: Drag, seconds: Double) -> DateInterval {
        // Snap the displacement, keeping the original minute and second offsets.
        adjusted(edge, by: Int((seconds / 300).rounded()) * 5)
    }

    public func adjusted(_ edge: Drag, by minutes: Int) -> DateInterval {
        let delta = Double(minutes) * 60
        let left = interval.start
        let right = interval.end
        let minimum = min(60, interval.duration)
        switch edge {
        case .move: return DateInterval(start: left.addingTimeInterval(delta), duration: interval.duration)
        case .start:
            return DateInterval(start: min(left.addingTimeInterval(delta), right.addingTimeInterval(-minimum)), end: right)
        case .end:
            return DateInterval(start: left, end: max(right.addingTimeInterval(delta), left.addingTimeInterval(minimum)))
        }
    }

    public func matches(_ row: JSON) -> Bool {
        row.id == record.id && (Self.expectedKeys + ["start_at", "end_at", "updated_at", "google_calendar"])
            .allSatisfy { record[$0] == row[$0] }
    }

    public static let expectedKeys = ["start_minute", "end_minute", "task_id", "task_type_id", "name", "note"]
}

public enum DayPlanning {
    public static func typeSelection(_ typeID: Int?, explicit: Bool, editing: DayItem?,
                                     linked: Bool, types: [JSON], draftPath: String? = nil) -> JSON {
        if editing == nil, let draftPath {
            return ["task_type_path": .string(draftPath)]
        }
        guard let typeID else {
            guard explicit else { return [:] }
            if linked && editing == nil {
                // On creation a linked Task supplies its own type even when sent null.
                // The reserved type is the service's explicit override for this case.
                if let unspecified = types.first(where: { $0["name"] == "unspecified" }) {
                    return ["task_type_id": unspecified["id"]]
                }
                return ["task_type_path": "unspecified"]
            }
            return ["task_type_id": .null]
        }
        if editing?.record["task_type_id"].int == typeID { return [:] }
        return ["task_type_id": .int(typeID)]
    }

    public static func taskLabel(_ task: JSON) -> String {
        let title = task["title"].string ?? "Task"
        guard let parent = task["parent_title"].string, !parent.isEmpty else { return title }
        return "\(parent) · \(title)"
    }

    /// Tasks a recording can link to. A finished Task stays available only for time before its completion.
    /// Session Tasks share titles across quotas, so search also matches the quota.
    public static func trackable(_ tasks: [JSON], search: String, historicalEnd: Date? = nil,
                                 pending: (Int) -> Bool = { _ in false }) -> [JSON] {
        let query = search.trimmingCharacters(in: .whitespacesAndNewlines)
        var seen = Set<Int>()
        return tasks.flatMap { [$0] + $0["session_tasks"].array }.filter { task in
            guard task.id > 0, !pending(task.id), task["archived_at"].isNull, task["deleted_at"].isNull,
                  task["recurrence_kind"] != "quota_parent", seen.insert(task.id).inserted else { return false }
            if task["status"] == "completed" {
                guard let historicalEnd, let date = TrackingTime.parse(task["completed_at"]), historicalEnd <= date else { return false }
            }
            return query.isEmpty || taskLabel(task).localizedCaseInsensitiveContains(query)
        }
    }

    /// A blank query is the Ready to Plan rail. A nil query is the full eligibility
    /// check used again at placement and commit, including To Do search results.
    public static func picker(_ tasks: [JSON], search: String? = nil) -> [JSON] {
        var seen = Set<Int>()
        let query = search?.trimmingCharacters(in: .whitespacesAndNewlines)
        var result = [JSON]()
        func visit(_ task: JSON) {
            let sessions = task["session_tasks"].array
            if !sessions.isEmpty {
                for session in sessions { visit(session) }
                return
            }
            guard task.id != 0, ["open", "in_progress"].contains(task["status"].string),
                  task["is_blocked"].bool != true, task["deleted_at"].isNull, task["archived_at"].isNull,
                  task["recurrence_kind"] != "quota_parent", seen.insert(task.id).inserted else { return }
            if let query {
                if query.isEmpty {
                    guard task["status"] == "in_progress" ||
                        (!task["recurrence_kind"].isNull && task["ready_to_plan"].bool == true) else { return }
                } else if task["title"].string?.localizedCaseInsensitiveContains(query) != true { return }
            }
            var row = task
            if task.id < 0 { row["readiness_pending"] = true }
            result.append(row)
        }
        for task in tasks.sorted(by: { ($0["position"].int ?? 0) < ($1["position"].int ?? 0) }) { visit(task) }
        return result
    }

    public static func candidates(_ tasks: [JSON], search: String? = nil) -> [JSON] {
        picker(tasks, search: search).filter { $0["readiness_pending"] != true }
    }

    public static func validate(_ interval: DateInterval, against others: [DayItem], except: DayItem? = nil) throws {
        guard interval.duration > 0 else { throw DayIssue("Choose an end time after the start.") }
        if let conflict = others.first(where: {
            $0.id != except?.id && !$0.actual && $0.interval.start < interval.end && interval.start < $0.interval.end
        }) { throw DayIssue("This overlaps “\(conflict.title)”. Choose a different time.") }
    }

    public static func timing(_ interval: DateInterval, editing item: DayItem?, exact: Bool, axis: DayAxis) throws -> JSON {
        if let item, interval == item.interval { return [:] }
        if !exact, item == nil || item?.sourceDate == axis.clock.dateKey(for: interval.start),
           let grid = axis.grid(interval) { return grid }
        guard item != nil else {
            throw DayIssue("Plan within one day, using the first occurrence of a repeated time. You can move a saved block across midnight.")
        }
        guard interval.duration <= 86_400 else { throw DayIssue("An exact interval can last up to 24 hours.") }
        return ["start_at": DayAxis.instant(interval.start), "end_at": DayAxis.instant(interval.end)]
    }

    public static func action(_ kind: String, date: String? = nil, values: JSON, item: DayItem? = nil,
                       task: JSON? = nil, axis: DayAxis) -> JSON {
        var result: JSON = ["kind": .string(kind), "values": values, "timezone": .string(axis.zone.identifier)]
        if let date { result["date"] = .string(date) }
        if let item {
            result["target"] = .int(item.record.id)
            result["expected"] = .object(Dictionary(uniqueKeysWithValues:
                DayItem.expectedKeys.map { ($0, item.record[$0]) }))
        } else if let task {
            result["expected"] = ["ready_to_plan": task["ready_to_plan"]]
        }
        return result
    }

    public static func session(_ drafts: [DayItem], existing: [DayItem], axis: DayAxis) throws -> JSON {
        guard !drafts.isEmpty else { throw DayIssue("Place at least one Task.") }
        var ids = Set<Int>()
        let placements = try drafts.map { draft -> JSON in
            guard ids.insert(draft.record.id).inserted else { throw DayIssue("Place each Task once.") }
            try validate(draft.interval, against: existing + drafts, except: draft)
            var values = try timing(draft.interval, editing: nil, exact: false, axis: axis)
            values["date"] = .string(axis.clock.dateKey(for: draft.interval.start))
            values["task_id"] = .int(draft.record.id)
            return values
        }
        return ["placements": .array(placements)]
    }
}

extension DayPlanning {
    /// Prefer a later opening on ties and never shorten a draft to make it fit.
    public static func slot(near date: Date, duration: TimeInterval = 1800, in window: DateInterval,
                            occupied: [DateInterval], grid: DayAxis? = nil) -> DateInterval? {
        guard duration > 0 else { return nil }
        let snapped = Date(timeIntervalSince1970: (date.timeIntervalSince1970 / 300).rounded() * 300)
        var cursor = window.start
        var best: Date?
        func accept(_ proposed: Date) {
            if let previous = best {
                let before = abs(previous.timeIntervalSince(snapped))
                let after = abs(proposed.timeIntervalSince(snapped))
                if before < after || (before == after && previous >= proposed) { return }
            }
            best = proposed
        }
        func consider(until end: Date) {
            guard end.timeIntervalSince(cursor) >= duration else { return }
            let latest = end.addingTimeInterval(-duration)
            guard let grid else { return accept(min(max(snapped, cursor), latest)) }
            // Creating a plan needs a representable pair of whole wall minutes.
            // An adjacent imported or exact block can have a sub-minute edge.
            let lower = Date(timeIntervalSince1970: ceil(cursor.timeIntervalSince1970 / 60) * 60)
            let upper = Date(timeIntervalSince1970: floor(latest.timeIntervalSince1970 / 60) * 60)
            guard lower <= upper else { return }
            let closest = min(max(snapped, lower), upper)
            var offset = 0.0
            while closest.addingTimeInterval(offset) <= upper || closest.addingTimeInterval(-offset) >= lower {
                for candidate in [closest.addingTimeInterval(offset), closest.addingTimeInterval(-offset)]
                    where lower <= candidate && candidate <= upper {
                    if grid.grid(DateInterval(start: candidate, duration: duration)) != nil {
                        accept(candidate)
                        return
                    }
                }
                offset += 60
            }
        }
        for interval in occupied.sorted() where interval.end > window.start && interval.start < window.end {
            consider(until: interval.start)
            cursor = max(cursor, interval.end)
        }
        consider(until: window.end)
        return best.map { DateInterval(start: $0, duration: duration) }
    }
}
