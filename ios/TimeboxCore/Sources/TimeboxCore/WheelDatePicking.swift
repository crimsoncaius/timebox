import Foundation

/// Pure arithmetic, presets, and labels shared by the wheel date picker sheet,
/// matching Android's `WheelDatePicker`.
public enum WheelDatePicking {
    public static let defaultMinYear = 1900
    public static let defaultMaxYear = 2100

    /// Year wheel bounds, covering 1900–2100 and expanding if any referenced date falls outside.
    public static func yearRange(initial: CalendarDay, today: CalendarDay, minimum: CalendarDay? = nil) -> ClosedRange<Int> {
        let years = [initial.year, today.year] + (minimum.map { [$0.year] } ?? [])
        let low = min(defaultMinYear, years.min() ?? defaultMinYear)
        let high = max(defaultMaxYear, years.max() ?? defaultMaxYear)
        return low...high
    }

    public static func isValid(_ date: CalendarDay, minimum: CalendarDay?) -> Bool {
        minimum.map { date >= $0 } ?? true
    }

    public static func withDay(_ date: CalendarDay, day: Int) -> CalendarDay {
        let limit = CalendarMonth(date).length
        return CalendarDay(year: date.year, month: date.month, day: min(max(day, 1), limit))
    }

    public static func withMonth(_ date: CalendarDay, month: Int) -> CalendarDay {
        let clampedMonth = min(max(month, 1), 12)
        let limit = CalendarMonth(year: date.year, month: clampedMonth).length
        return CalendarDay(year: date.year, month: clampedMonth, day: min(date.day, limit))
    }

    public static func withYear(_ date: CalendarDay, year: Int) -> CalendarDay {
        let limit = CalendarMonth(year: year, month: date.month).length
        return CalendarDay(year: year, month: date.month, day: min(date.day, limit))
    }

    public static func addingMonths(_ date: CalendarDay, count: Int) -> CalendarDay {
        let target = CalendarMonth(date).adding(months: count)
        return CalendarDay(year: target.year, month: target.month, day: min(date.day, target.length))
    }

    /// Quick-jump presets above the date wheels: relative to `minimum` when bounded, otherwise `today`.
    public static func presets(today: CalendarDay, minimum: CalendarDay? = nil) -> [DatePick] {
        if let minimum {
            return [
                DatePick(label: "Same as start", day: minimum),
                DatePick(label: "+1 week", day: minimum.adding(days: 7)),
                DatePick(label: "+1 month", day: addingMonths(minimum, count: 1)),
                DatePick(label: "+3 months", day: addingMonths(minimum, count: 3)),
            ]
        }
        let untilMonday = 8 - today.isoWeekday
        return [
            DatePick(label: "Today", day: today),
            DatePick(label: "Tomorrow", day: today.adding(days: 1)),
            DatePick(label: "Next Mon", day: today.adding(days: untilMonday)),
        ]
    }

    /// Compact relative distance from `today`: "today", "in 5 days", "3 weeks ago", "in 3 months".
    public static func relativeLabel(_ date: CalendarDay, today: CalendarDay) -> String {
        let calendar = DatePickerCalendar.arithmetic
        let days = calendar.dateComponents(
            [.day],
            from: calendar.date(from: today.components)!,
            to: calendar.date(from: date.components)!
        ).day!
        if days == 0 { return "today" }
        if days == 1 { return "tomorrow" }
        if days == -1 { return "yesterday" }
        let distance = abs(days)
        let span: String
        if distance < 14 {
            span = "\(distance) days"
        } else if distance < 63 {
            span = "\(Int((Double(distance) / 7.0).rounded())) weeks"
        } else if distance < 350 {
            span = "\(max(2, Int((Double(distance) / 30.4).rounded()))) months"
        } else {
            let years = max(1, Int((Double(distance) / 365.25).rounded()))
            span = years == 1 ? "1 year" : "\(years) years"
        }
        return days > 0 ? "in \(span)" : "\(span) ago"
    }

    public static func titleLabel(_ day: CalendarDay, locale: Locale = .current) -> String {
        format(day, pattern: "EEE d MMM", locale: locale)
    }

    public static func actionDateLabel(_ day: CalendarDay, locale: Locale = .current) -> String {
        format(day, pattern: "d MMM", locale: locale)
    }

    public static func spokenLabel(_ day: CalendarDay, locale: Locale = .current) -> String {
        let formatter = DateFormatter()
        formatter.calendar = DatePickerCalendar.arithmetic
        formatter.timeZone = DatePickerCalendar.arithmetic.timeZone
        formatter.locale = locale
        formatter.dateStyle = .full
        formatter.timeStyle = .none
        return formatter.string(from: DatePickerCalendar.arithmetic.date(from: day.components)!)
    }

    public static func invalidButtonLabel(selected: CalendarDay, minimum: CalendarDay, locale: Locale = .current) -> String {
        let pattern = minimum.year == selected.year ? "d MMM" : "d MMM yyyy"
        return "Before \(format(minimum, pattern: pattern, locale: locale))"
    }

    public static func invalidErrorLabel(minimum: CalendarDay, locale: Locale = .current) -> String {
        "Choose \(format(minimum, pattern: "EEE d MMM yyyy", locale: locale)) or later."
    }

    public static func shortMonths(locale: Locale = .current) -> [String] {
        var calendar = Calendar(identifier: .gregorian)
        calendar.locale = locale
        return calendar.shortMonthSymbols
    }

    private static func format(_ day: CalendarDay, pattern: String, locale: Locale) -> String {
        let formatter = DateFormatter()
        formatter.calendar = DatePickerCalendar.arithmetic
        formatter.timeZone = DatePickerCalendar.arithmetic.timeZone
        formatter.locale = locale
        formatter.dateFormat = pattern
        return formatter.string(from: DatePickerCalendar.arithmetic.date(from: day.components)!)
    }
}
