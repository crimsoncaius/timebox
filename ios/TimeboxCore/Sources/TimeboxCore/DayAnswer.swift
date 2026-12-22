import Foundation

/// One read-only snapshot. Keep the full exchange whenever any row cannot be located.
public struct DayAnswer: Sendable {
    public struct Row: Identifiable, Sendable, Equatable {
        public let id: String
        public let actual: Bool
        public let title: String
        public let start: Date
        public let destination: Date
        public let range: String
        public let duration: String

        public func matches(_ item: DayItem) -> Bool {
            item.id == id && item.interval.start == start
        }
    }

    public let date: Date
    public let rows: [Row]
    public let taskType: String?
    public let recurringNotMaterialized: Bool
    private let morning: Bool

    public var notes: [String] {
        var result: [String] = []
        if let taskType, !taskType.isEmpty { result.append("Task Type: \(taskType)") }
        if recurringNotMaterialized { result.append("Future recurring work isn’t included.") }
        return result
    }

    public var countLabel: String? {
        rows.count > 3 ? "\(rows.count) blocks" : nil
    }

    public init?(_ exchange: AssistantExchange, axis: DayAxis) {
        guard exchange.status == "completed", !exchange.historical, exchange.problem == nil,
              exchange.ask.isNull, exchange.tracking.isNull, exchange.reviews.isEmpty,
              exchange.result.isNull, exchange.navigation.isNull, exchange.handoff == nil,
              !exchange.answer.contains("?"), exchange.cards.count == 1,
              let card = exchange.cards.first, card["schema_version"] == 2,
              card["actual_unavailable_reason"].isNull,
              let zone = card["reporting_timezone"].string, TimeZone(identifier: zone) == axis.zone,
              let key = card["date"].string, let date = axis.calendarDate(key),
              axis.clock.dateKey(for: date) == key else { return nil }
        let tomorrow = axis.shift(date, by: 1)
        var rows: [Row] = []
        var morning = true
        for block in card["blocks"].array {
            guard let id = block["id"].int, id > 0,
                  let lane = block["lane"].string, ["planned", "actual"].contains(lane),
                  card["lane"] == "both" || card["lane"].string == lane,
                  let start = DayAxis.parse(block["start_at"]), let end = DayAxis.parse(block["end_at"]),
                  start < tomorrow, end >= start, end >= date,
                  let minutes = block["minutes_in_date"].int, minutes >= 0 else { return nil }
            let actual = lane == "actual"
            let title = [block["name"], block["task_title"], block["task_type"]]
                .compactMap(\.string).first { !$0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }
            let destination = max(date, start)
            let finish = end >= tomorrow ? "24:00" : axis.label(end)
            let range = axis.label(destination) + "–" + (block["running"] == true ? "Now" : finish)
            morning = morning && end < tomorrow && axis.minute(end) <= 720
            rows.append(Row(id: "\(actual ? "actual" : "plan").\(id)", actual: actual,
                            title: title ?? "Activity", start: start, destination: destination,
                            range: range, duration: DayAxis.length(Double(minutes) * 60)))
        }
        guard !rows.isEmpty, Set(rows.map(\.id)).count == rows.count else { return nil }
        let filter = card["task_type"].string?.trimmingCharacters(in: .whitespacesAndNewlines)
        self.rows = rows
        self.date = date
        self.taskType = filter?.isEmpty == false ? filter : nil
        self.recurringNotMaterialized = card["recurring_not_materialized"] == true
        self.morning = morning
    }

    public func heading(selected: Date, axis: DayAxis) -> String {
        if date == axis.day(selected), axis.clock.dateKey(for: date) == axis.clock.today {
            return morning ? "This morning" : "Today"
        }
        let format = DateFormatter()
        format.timeZone = axis.zone
        format.dateFormat = "EEEE · d MMMM"
        return format.string(from: date)
    }
}
