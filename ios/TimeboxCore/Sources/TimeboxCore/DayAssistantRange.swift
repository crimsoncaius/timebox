import Foundation

/// The Assistant accepts an editable, single-Day wall-clock draft for a new plan.
/// Its answer must be a strict four-field object, without IDs or write permissions.
public struct DayAssistantRange: Equatable, Sendable {
    public let name: String
    public let key: String
    public let date: Date
    public private(set) var start: Int
    public private(set) var end: Int
    public var minutes: Int { end - start }

    public init?(_ row: JSON, axis: DayAxis) {
        guard let name = row["name"].string, !name.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              let key = row["date"].string, let date = axis.calendarDate(key), axis.clock.dateKey(for: date) == key,
              let start = row["start_minute"].int, let end = row["end_minute"].int,
              start >= 0, end <= 1440, start < end else { return nil }
        self.name = name
        self.key = key
        self.date = date
        self.start = start
        self.end = end
    }

    public var payload: JSON {
        ["name": .string(name), "date": .string(key), "start_minute": .int(start), "end_minute": .int(end)]
    }

    public var answer: String {
        "Schedule \(name) on \(key) from \(DayAxis.time(start)) to \(DayAxis.time(end)). Keep other blocks unchanged."
    }

    /// The day in the question, as in "Gym · tomorrow · What time?".
    public func dayLabel(now: Date, axis: DayAxis) -> String {
        let today = axis.day(now)
        if key == axis.clock.dateKey(for: today) { return "today" }
        if key == axis.clock.dateKey(for: axis.shift(today, by: 1)) { return "tomorrow" }
        let format = DateFormatter()
        format.locale = Locale(identifier: "en_US_POSIX")
        format.timeZone = axis.zone
        format.dateFormat = "EEE d MMM"
        return format.string(from: date)
    }

    public func card(_ axis: DayAxis) -> DayItem? {
        guard let plan = DayItem.planned(payload, on: date, axis: axis, grid: true) else { return nil }
        return DayItem(kind: .assistant, record: payload, sourceDate: key, interval: plan.interval)
    }

    public func shift(_ edge: DayItem.Drag, by delta: Int) -> Self {
        var result = self
        switch edge {
        case .move:
            result.start = max(0, min(1440 - minutes, start + delta))
            result.end = result.start + minutes
        case .start: result.start = max(0, min(end - 1, start + delta))
        case .end: result.end = max(start + 1, min(1440, end + delta))
        }
        return result
    }

    /// The time fields: Start moves the whole draft and End resizes it.
    public func adjust(_ field: DayItem.Drag, by delta: Int) -> Self {
        shift(field == .start ? .move : field, by: delta)
    }

    public func conflict(_ plans: [DayItem], axis: DayAxis) -> DayItem? {
        guard let range = card(axis)?.interval else { return nil }
        return plans.first { $0.kind == .plan && $0.interval.start < range.end && range.start < $0.interval.end }
    }

    public func isValid(on axis: DayAxis) -> Bool {
        guard let span = card(axis)?.interval, span.duration > 0,
              axis.clock.dateKey(for: date) == key, axis.grid(span) != nil else { return false }
        return axis.minute(span.start) == start && (end == 1440 || axis.minute(span.end) == end)
    }

    public func nextFree(_ plans: [DayItem], axis: DayAxis) -> Self? {
        var proposal = self
        let midnight = axis.shift(date, by: 1)
        let sorted = plans.filter { $0.kind == .plan }.sorted { $0.interval.start < $1.interval.start }
        // Advance to the first usable wall minute after each obstacle. Elapsed-time
        // comparison also catches a block projected from the previous date.
        guard axis.clock.dateKey(for: date) == key else { return nil }
        for _ in 0...sorted.count {
            // A wall-clock candidate can be unavailable even with no plan at
            // that time. Skip the missing part of a clock-change day.
            while !proposal.isValid(on: axis) {
                guard proposal.end < 1440 else { return nil }
                proposal = proposal.shift(.move, by: 1)
            }
            guard let obstacle = proposal.conflict(sorted, axis: axis) else { return proposal }
            let end = obstacle.interval.end
            guard end < midnight else { return nil }
            var next = max(proposal.start + 1, axis.minute(end))
            while next < 1440 && axis.gridTime(next, on: date) < end { next += 1 }
            guard next <= 1440 - minutes else { return nil }
            proposal = shift(.move, by: next - start)
        }
        return nil
    }
}

/// These are the server's before/after labels in the reporting zone at save time.
public struct DayReschedule: Equatable, Sendable {
    public let title: String
    public let previous: String
    public let current: String

    public init?(_ receipt: JSON) {
        let change = receipt["reschedule"]
        guard receipt["status"] == "recorded", receipt["action"] == "day",
              let title = change["title"].string, let previous = change["previous"].string,
              let current = change["current"].string,
              [title, previous, current].allSatisfy({ !$0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty })
        else { return nil }
        self.title = title
        self.previous = previous
        self.current = current
    }
}

public struct DayArrival: Identifiable, Equatable, Sendable {
    public let id: String
    public let name: String
    public let instant: Date
    public let end: Date?

    public init?(_ row: JSON, axis: DayAxis) {
        guard let key = row["date"].string, let date = axis.calendarDate(key), axis.clock.dateKey(for: date) == key,
              let start = row["start_minute"].int, (0..<1440).contains(start),
              let name = row["name"].string, ["planned", "actual"].contains(row["lane"].string),
              row.id > 0 else { return nil }
        id = "\(row["lane"] == "actual" ? "actual" : "plan").\(row.id)"
        self.name = name
        instant = axis.gridTime(start, on: date)
        if let minute = row["end_minute"].int, minute > start && minute <= 1440 {
            end = axis.gridTime(minute, on: date)
        } else { end = nil }
    }
}

/// Only visible time counts against a saved block's highlight while its cue is held.
public struct DayArrivalTimer: Sendable {
    private var deadline: ContinuousClock.Instant
    private var heldSince: ContinuousClock.Instant?
    public var expiry: ContinuousClock.Instant? { heldSince == nil ? deadline : nil }

    public init(now: ContinuousClock.Instant = .now) {
        deadline = now.advanced(by: .seconds(4))
    }

    public mutating func hold(_ pressed: Bool, now: ContinuousClock.Instant = .now) {
        if pressed {
            if heldSince == nil { heldSince = now }
        } else if let heldSince {
            deadline = deadline.advanced(by: heldSince.duration(to: now))
            self.heldSince = nil
        }
    }
}
