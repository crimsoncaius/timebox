import Foundation

/// A day in the account's Reporting Time Zone, kept apart from the instant that named it.
public struct CalendarDay: Hashable, Comparable, Sendable {
    public let year: Int
    public let month: Int
    public let day: Int

    public init(year: Int, month: Int, day: Int) {
        self.year = year
        self.month = month
        self.day = day
    }

    public init(_ instant: Date, clock: ReportingClock) {
        let parts = clock.calendar.dateComponents([.year, .month, .day], from: instant)
        self.init(year: parts.year!, month: parts.month!, day: parts.day!)
    }

    /// The start of this day on [clock]; a skipped midnight resolves to the day's first instant.
    public func start(in clock: ReportingClock) -> Date {
        clock.calendar.date(from: DateComponents(year: year, month: month, day: day))!
    }

    /// This day at the wall-clock time [instant] shows, as a deadline with a time keeps its time.
    public func keepingTime(of instant: Date, in clock: ReportingClock) -> Date {
        let time = clock.calendar.dateComponents([.hour, .minute], from: instant)
        return clock.candidates(on: start(in: clock), hour: time.hour ?? 0, minute: time.minute ?? 0).first
            ?? start(in: clock)
    }

    public static func < (lhs: CalendarDay, rhs: CalendarDay) -> Bool {
        (lhs.year, lhs.month, lhs.day) < (rhs.year, rhs.month, rhs.day)
    }

    public func adding(days: Int) -> CalendarDay {
        let calendar = DatePickerCalendar.arithmetic
        let date = calendar.date(byAdding: .day, value: days, to: calendar.date(from: components)!)!
        let parts = calendar.dateComponents([.year, .month, .day], from: date)
        return CalendarDay(year: parts.year!, month: parts.month!, day: parts.day!)
    }

    /// 1 is Monday and 7 is Sunday, whatever the device locale.
    public var isoWeekday: Int {
        let weekday = DatePickerCalendar.arithmetic.component(.weekday, from: DatePickerCalendar.arithmetic.date(from: components)!)
        return (weekday + 5) % 7 + 1
    }

    var components: DateComponents { DateComponents(year: year, month: month, day: day) }
}

/// One month shown by the date picker.
public struct CalendarMonth: Hashable, Sendable {
    public let year: Int
    public let month: Int

    public init(year: Int, month: Int) {
        let index = year * 12 + month - 1
        self.year = Int((Double(index) / 12).rounded(.down))
        self.month = index - self.year * 12 + 1
    }

    public init(_ day: CalendarDay) { self.init(year: day.year, month: day.month) }

    public func adding(months: Int) -> CalendarMonth { CalendarMonth(year: year, month: month + months) }

    public var first: CalendarDay { CalendarDay(year: year, month: month, day: 1) }
    public var length: Int {
        DatePickerCalendar.arithmetic.range(of: .day, in: .month, for: DatePickerCalendar.arithmetic.date(from: first.components)!)!.count
    }
    public var last: CalendarDay { CalendarDay(year: year, month: month, day: length) }
}

/// A named shortcut above the month grid, such as "Tomorrow".
public struct DatePick: Hashable, Sendable {
    public let label: String
    public let day: CalendarDay
}

/// The arithmetic behind Timebox's Monday-first date picker, shared with Android's `TimeboxDatePicker`.
public enum DatePickerCalendar {
    static let arithmetic: Calendar = {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(identifier: "UTC")!
        return calendar
    }()

    /// The month's weeks, always Monday to Sunday. Days outside the month are nil.
    public static func weeks(_ month: CalendarMonth) -> [[CalendarDay?]] {
        let lead = month.first.isoWeekday - 1
        let cells: [CalendarDay?] = Array(repeating: nil, count: lead) + (1...month.length).map {
            CalendarDay(year: month.year, month: month.month, day: $0)
        }
        return stride(from: 0, to: cells.count, by: 7).map { start in
            let week = Array(cells[start..<min(start + 7, cells.count)])
            return week + Array(repeating: nil, count: 7 - week.count)
        }
    }

    public static func allowed(_ day: CalendarDay, min: CalendarDay?, max: CalendarDay?) -> Bool {
        (min.map { day >= $0 } ?? true) && (max.map { day <= $0 } ?? true)
    }

    public static func clamp(_ day: CalendarDay, min: CalendarDay?, max: CalendarDay?) -> CalendarDay {
        if let min, day < min { return min }
        if let max, day > max { return max }
        return day
    }

    /// Whether any day of [month] can be chosen.
    public static func allowed(_ month: CalendarMonth, min: CalendarDay?, max: CalendarDay?) -> Bool {
        (min.map { month.last >= $0 } ?? true) && (max.map { month.first <= $0 } ?? true)
    }

    /// Today, Tomorrow and next Monday: the near dates a deadline usually wants.
    public static func upcomingPicks(today: CalendarDay) -> [DatePick] {
        let untilMonday = 8 - today.isoWeekday
        return [DatePick(label: "Today", day: today), DatePick(label: "Tomorrow", day: today.adding(days: 1)),
                DatePick(label: "Next Monday", day: today.adding(days: untilMonday))]
    }

    public static func recentPicks(today: CalendarDay) -> [DatePick] {
        let earlier = today.adding(days: -2)
        return [DatePick(label: "Today", day: today), DatePick(label: "Yesterday", day: today.adding(days: -1)),
                DatePick(label: Calendar.current.weekdaySymbols[earlier.isoWeekday % 7], day: earlier)]
    }

    /// "Today", "Tomorrow", "In 3 days", "2 days ago".
    public static func relativeLabel(_ day: CalendarDay, today: CalendarDay) -> String {
        let days = arithmetic.dateComponents([.day], from: arithmetic.date(from: today.components)!,
                                             to: arithmetic.date(from: day.components)!).day!
        switch days {
        case 0: return "Today"
        case 1: return "Tomorrow"
        case -1: return "Yesterday"
        case let n where n > 0: return "In \(n) days"
        default: return "\(-days) days ago"
        }
    }
}
