import Foundation

/// Cards retain the dates and zone of the original read. A link uses the same
/// civil date in the account's current reporting zone, even after a zone change.
public enum AssistantSnapshotLink: Equatable, Sendable {
    case day(Date)
    case trends(start: Date, end: Date)

    public init?(_ card: JSON, dates: InsightDates) {
        switch card["schema_version"].int {
        case 1, 2:
            guard let date = dates.date(card["date"].string) else { return nil }
            self = .day(date)
        case 3:
            guard let start = dates.date(card["start"].string),
                  let end = dates.date(card["end"].string), start <= end else { return nil }
            self = .trends(start: min(start, dates.today), end: min(end, dates.today))
        default: return nil
        }
    }
}

/// Bucketed snapshots repeat each path across periods. Parent totals already
/// include descendants, so only the visible roots contribute to each denominator.
public struct AssistantTypeReport: Sendable {
    public struct Row: Identifiable, Sendable {
        public let id: String
        public let name: String
        public let depth: Int
        public let expandable: Bool
        public let planned: Double?
        public let actual: Double?
    }

    private let rows: [Row]
    public let planned: Double
    public let actual: Double
    public let maximum: Double

    public init(_ card: JSON) {
        let groups = Dictionary(grouping: card["types"].array) { $0["task_type"].string ?? "" }
        var children = [String: [String]]()
        var seen = Set<String>()
        for item in card["types"].array {
            guard let path = item["task_type"].string, !path.isEmpty, seen.insert(path).inserted else { continue }
            var ancestor = path[...]
            while let slash = ancestor.lastIndex(of: "/") {
                ancestor = ancestor[..<slash]
                if groups[String(ancestor)] != nil { break }
            }
            let parent = ancestor != path && groups[String(ancestor)] != nil ? String(ancestor) : ""
            children[parent, default: []].append(path)
        }

        let lane = card["lane"].string
        var result = [Row]()
        func append(_ parent: String, depth: Int) {
            for path in children[parent] ?? [] {
                let values = groups[path] ?? []
                func sum(_ field: String) -> Double {
                    values.reduce(0) { $0 + max(0, $1[field].double ?? 0) }
                }
                let name = parent.isEmpty ? path : String(path.dropFirst(parent.count + 1))
                result.append(Row(id: path, name: name, depth: depth, expandable: children[path] != nil,
                                  planned: lane == "actual" ? nil : sum("planned_seconds"),
                                  actual: lane == "planned" ? nil : sum("actual_seconds")))
                append(path, depth: depth + 1)
            }
        }
        append("", depth: 0)
        rows = result
        let roots = result.filter { $0.depth == 0 }
        planned = roots.reduce(0) { $0 + ($1.planned ?? 0) }
        actual = roots.reduce(0) { $0 + ($1.actual ?? 0) }
        maximum = roots.reduce(1) { max($0, $1.planned ?? 0, $1.actual ?? 0) }
    }

    public func visible(expanded: Set<String>) -> [Row] {
        var depth = 0
        return rows.filter { row in
            guard row.depth <= depth else { return false }
            depth = row.depth + (expanded.contains(row.id) ? 1 : 0)
            return true
        }
    }
}
