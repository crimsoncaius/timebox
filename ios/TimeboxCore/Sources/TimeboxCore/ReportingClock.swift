import Foundation

/// Planner dates follow the account's Reporting Time Zone even when the phone travels.
public struct ReportingClock: Sendable {
    public let calendar: Calendar
    private let readNow: @Sendable () -> Date

    public init(timeZone: TimeZone, now: @escaping @Sendable () -> Date = { Date() }) {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = timeZone
        calendar.firstWeekday = 2
        self.calendar = calendar
        self.readNow = now
    }

    public var now: Date { readNow() }
    public var today: String { dateKey(for: now) }

    public func dateKey(for instant: Date) -> String {
        Date.ISO8601FormatStyle(timeZone: calendar.timeZone).year().month().day().format(instant)
    }

    public func dayInterval(containing instant: Date) -> DateInterval {
        // Every representable Gregorian date has a day. Its length can differ from 24 hours.
        calendar.dateInterval(of: .day, for: instant)!
    }

    /// An editor gets zero choices in a skipped hour and two in a repeated hour.
    public func candidates(on day: Date, hour: Int, minute: Int) -> [Date] {
        guard (0..<24).contains(hour), (0..<60).contains(minute) else { return [] }
        let occurrences: [Calendar.RepeatedTimePolicy] = [.first, .last]
        let instants = occurrences.compactMap { occurrence in
            calendar.date(bySettingHour: hour, minute: minute, second: 0, of: day,
                          matchingPolicy: .strict, repeatedTimePolicy: occurrence)
        }
        return Set(instants.filter { calendar.isDate($0, inSameDayAs: day) }).sorted()
    }
}
