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
        // Check the offsets either side of the date. Calendar's repeated-time search only finds whole-hour repeats.
        var utc = Calendar(identifier: .gregorian)
        utc.timeZone = .gmt
        var parts = calendar.dateComponents([.era, .year, .month, .day], from: day)
        parts.hour = hour
        parts.minute = minute
        guard let wall = utc.date(from: parts) else { return [] }
        let zone = calendar.timeZone
        let offsets = Set([-86_400, 86_400].map { zone.secondsFromGMT(for: wall.addingTimeInterval($0)) })
        return offsets.compactMap { offset in
            let instant = wall.addingTimeInterval(-TimeInterval(offset))
            return zone.secondsFromGMT(for: instant) == offset ? instant : nil
        }.sorted()
    }
}
