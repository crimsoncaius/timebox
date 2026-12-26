import Foundation

/// Keep the two picker values independent until Save. A clock change can leave
/// a perfectly valid calendar day and minute without a corresponding instant.
public struct TaskDeadlineDraft: Codable, Equatable, Sendable {
    public enum Mode: String, Codable, Sendable { case none, date, timed }

    public var mode: Mode
    public var day: CalendarDay
    public var minute: Int

    public init(_ task: JSON, clock: ReportingClock, defaultDue: Date) {
        let instant = TrackingTime.parse(task["deadline_at"])
        if instant == nil, let date = CalendarDay(key: task["deadline_date"].string) {
            mode = .date
            day = date
            minute = 0
        } else {
            mode = instant == nil ? .none : .timed
            day = CalendarDay(instant ?? defaultDue, clock: clock)
            minute = DayAxis(clock: clock).minute(instant ?? defaultDue)
        }
    }

    public func instant(at minute: Int, in clock: ReportingClock) -> Date? {
        let start = day.start(in: clock)
        guard CalendarDay(start, clock: clock) == day else { return nil }
        return clock.candidates(on: start, hour: minute / 60, minute: minute % 60).first
    }

    /// An empty patch preserves the exact server timestamp, including its
    /// occurrence in a repeated hour and any fractional seconds. nil blocks Save.
    public func changes(from task: JSON, in clock: ReportingClock) -> JSON? {
        var values: JSON = ["deadline_date": .null, "deadline_at": .null]
        switch mode {
        case .none: break
        case .date: values["deadline_date"] = .string(day.key)
        case .timed:
            if let original = TrackingTime.parse(task["deadline_at"]),
               CalendarDay(original, clock: clock) == day, DayAxis(clock: clock).minute(original) == minute {
                return [:]
            }
            guard let instant = instant(at: minute, in: clock) else { return nil }
            values["deadline_at"] = TrackingTime.stamp(instant)
        }
        return .object(values.object.filter { task[$0.key] != $0.value })
    }
}
