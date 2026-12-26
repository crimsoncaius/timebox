import Foundation

public struct InsightDates: Sendable {
    public let clock: ReportingClock
    public init(_ clock: ReportingClock) { self.clock = clock }
    public var today: Date { clock.calendar.startOfDay(for: clock.now) }

    public func date(_ key: String?) -> Date? {
        guard let key, key.count == 10 else { return nil }
        let parts = key.split(separator: "-").compactMap { Int($0) }
        guard parts.count == 3, let date = clock.calendar.date(from: DateComponents(
            year: parts[0], month: parts[1], day: parts[2]
        )), clock.dateKey(for: date) == key else { return nil }
        return date
    }

    public func key(_ date: Date) -> String { clock.dateKey(for: date) }

    public func shifted(_ date: Date, by count: Int, unit: String = "day") -> Date {
        let component: Calendar.Component = unit == "week" ? .weekOfYear : unit == "month" ? .month : .day
        return clock.calendar.date(byAdding: component, value: count, to: date) ?? date
    }

    public func start(_ date: Date, unit: String) -> Date {
        let component: Calendar.Component = unit == "week" ? .weekOfYear : unit == "month" ? .month : .day
        return clock.calendar.dateInterval(of: component, for: date)?.start ?? date
    }

    /// Today can move back with the Reporting Time Zone, leaving a saved range partly or wholly in the future.
    public func throughToday(_ start: Date, _ end: Date) -> (start: Date, end: Date) {
        (min(start, today), min(end, today))
    }

    /// A shortened first period still uses the full target and follows calendar boundaries.
    public func periodEnd(from date: Date, every count: Int, unit: String) -> Date {
        shifted(shifted(start(date, unit: unit), by: count, unit: unit), by: -1)
    }

    public func grid(containing date: Date) -> [Date] {
        let first = start(start(date, unit: "month"), unit: "week")
        return (0..<42).map { shifted(first, by: $0) }
    }

    /// Only the loaded month can show that a date is empty. Adjacent dates are unknown unless Trends contributed them.
    public static func recordingStatus(_ day: String, recorded: Bool, loadedMonth: String?) -> String {
        if recorded { return "Time recorded" }
        return String(day.prefix(7)) == loadedMonth ? "No time recorded" : "Recorded time not loaded"
    }

    public func canSelectGoalDay(_ day: Date, goal: JSON) -> Bool {
        guard let start = goal["start_date"].string else { return false }
        let key = key(day)
        return key >= start && key <= clock.today && (goal["end_date"].string.map { key <= $0 } ?? true)
    }
}

public struct TrendRow: Sendable, Identifiable {
    public let item: JSON
    public let depth: Int
    public var id: String { item["path"].string ?? "" }
    public var hasChildren: Bool { !item["children"].array.isEmpty }

    public static func rows(_ items: [JSON], expanded: Set<String>, depth: Int = 0) -> [TrendRow] {
        items.sorted {
            let a = $0["duration_seconds"].double ?? 0
            let b = $1["duration_seconds"].double ?? 0
            return a == b ? ($0["path"].string ?? "") < ($1["path"].string ?? "") : a > b
        }.flatMap { item -> [TrendRow] in
            let row = TrendRow(item: item, depth: depth)
            guard row.hasChildren, expanded.contains(row.id) else { return [row] }
            var children = item["children"].array
            if (item["direct_seconds"].double ?? 0) > 0 {
                children.append(["path": .string(row.id + "/"), "name": "(direct)",
                                 "duration_seconds": item["direct_seconds"], "days": item["direct_days"]])
            }
            return [row] + rows(children, expanded: expanded, depth: depth + 1)
        }
    }
}

/// History exposes rendered summaries. Only group consecutive, unambiguous additions
/// within the same minute. An individual acknowledgement still uses the entry's own ID.
public struct HistoryGroup: Identifiable, Sendable {
    public struct Block: Identifiable, Sendable {
        public let entry: JSON
        public let name: String
        public let date: String
        public let time: String
        public let details: String
        public var id: Int { entry.id }

        init?(_ item: JSON) {
            guard item["source"] == "mcp", item["review_id"].isNull, item["attempt_status"].isNull,
                  let title = item["summary"].string?.wholeMatch(of: /Added Planned Block “(.+)”/),
                  item["details"].array.count == 1,
                  let line = item["details"].array.first?.string?.wholeMatch(
                    of: /Time (\d{4}-\d{2}-\d{2}) (\d\d:\d\d) to (\d\d:\d\d)\.(.*)/),
                  InsightDates(ReportingClock(timeZone: .gmt)).date(String(line.1)) != nil else { return nil }
            entry = item
            name = String(title.1)
            date = String(line.1)
            time = "\(line.2)–\(line.3)"
            details = String(line.4).trimmingCharacters(in: .whitespaces)
        }
    }

    public let first: JSON
    public private(set) var blocks: [Block] = []
    public var id: Int { first.id }
    public var pending: [Int] { blocks.filter { $0.entry["needs_review"] == true }.map(\.id) }

    public static func group(_ items: [JSON]) -> [HistoryGroup] {
        var groups: [HistoryGroup] = []
        var previousMinute: Double?
        for entry in items {
            guard let block = Block(entry), let instant = TrackingTime.parse(entry["occurred_at"]) else {
                previousMinute = nil
                groups.append(HistoryGroup(first: entry))
                continue
            }
            let minute = floor(instant.timeIntervalSince1970 / 60)
            if minute != previousMinute { groups.append(HistoryGroup(first: entry)) }
            groups[groups.count - 1].blocks.append(block)
            previousMinute = minute
        }
        for index in groups.indices {
            groups[index].blocks.sort { ($0.date, $0.time) < ($1.date, $1.time) }
        }
        return groups
    }
}
