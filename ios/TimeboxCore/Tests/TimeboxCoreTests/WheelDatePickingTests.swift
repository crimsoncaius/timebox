import Foundation
import Testing
@testable import TimeboxCore

struct WheelDatePickingTests {
    @Test func yearRangeDefaultsAndExpandsForOutliers() {
        let today = CalendarDay(year: 2026, month: 12, day: 21)
        #expect(WheelDatePicking.yearRange(initial: today, today: today) == 1900...2100)
        #expect(WheelDatePicking.yearRange(initial: CalendarDay(year: 1850, month: 1, day: 1), today: today) == 1850...2100)
        #expect(WheelDatePicking.yearRange(initial: today, today: today, minimum: CalendarDay(year: 2200, month: 6, day: 1)) == 1900...2200)
    }

    @Test func unboundedPresetsOfferTodayTomorrowAndNextMonday() {
        let monday = CalendarDay(year: 2026, month: 12, day: 21)
        #expect(WheelDatePicking.presets(today: monday) == [
            DatePick(label: "Today", day: CalendarDay(year: 2026, month: 12, day: 21)),
            DatePick(label: "Tomorrow", day: CalendarDay(year: 2026, month: 12, day: 22)),
            DatePick(label: "Next Mon", day: CalendarDay(year: 2026, month: 12, day: 28)),
        ])
        let sunday = CalendarDay(year: 2026, month: 12, day: 20)
        #expect(WheelDatePicking.presets(today: sunday).last?.day == CalendarDay(year: 2026, month: 12, day: 21))
    }

    @Test func boundedPresetsStepFromMinimumAndClampMonthLengths() {
        let start = CalendarDay(year: 2026, month: 1, day: 31)
        #expect(WheelDatePicking.presets(today: CalendarDay(year: 2026, month: 1, day: 10), minimum: start) == [
            DatePick(label: "Same as start", day: CalendarDay(year: 2026, month: 1, day: 31)),
            DatePick(label: "+1 week", day: CalendarDay(year: 2026, month: 2, day: 7)),
            DatePick(label: "+1 month", day: CalendarDay(year: 2026, month: 2, day: 28)),
            DatePick(label: "+3 months", day: CalendarDay(year: 2026, month: 4, day: 30)),
        ])
    }

    @Test func relativeLabelsScaleFromDaysToWeeksMonthsAndYears() {
        let today = CalendarDay(year: 2026, month: 12, day: 21)
        #expect(WheelDatePicking.relativeLabel(today, today: today) == "today")
        #expect(WheelDatePicking.relativeLabel(today.adding(days: 1), today: today) == "tomorrow")
        #expect(WheelDatePicking.relativeLabel(today.adding(days: -1), today: today) == "yesterday")
        #expect(WheelDatePicking.relativeLabel(today.adding(days: 5), today: today) == "in 5 days")
        #expect(WheelDatePicking.relativeLabel(today.adding(days: -7), today: today) == "7 days ago")
        #expect(WheelDatePicking.relativeLabel(today.adding(days: 21), today: today) == "in 3 weeks")
        #expect(WheelDatePicking.relativeLabel(CalendarDay(year: 2027, month: 3, day: 31), today: today) == "in 3 months")
        #expect(WheelDatePicking.relativeLabel(CalendarDay(year: 2028, month: 12, day: 21), today: today) == "in 2 years")
    }

    @Test func invalidLabelsIncludeYearOnlyWhenItDiffersFromSelection() {
        let uk = Locale(identifier: "en_GB")
        let minDay = CalendarDay(year: 2027, month: 1, day: 4)
        #expect(WheelDatePicking.invalidButtonLabel(selected: CalendarDay(year: 2026, month: 12, day: 28), minimum: minDay, locale: uk) == "Before 4 Jan 2027")
        #expect(WheelDatePicking.invalidButtonLabel(selected: CalendarDay(year: 2027, month: 1, day: 2), minimum: minDay, locale: uk) == "Before 4 Jan")
        #expect(WheelDatePicking.invalidErrorLabel(minimum: minDay, locale: uk) == "Choose Mon 4 Jan 2027 or later.")
    }

    @Test func monthAndYearChangesClampDayToTargetMonthLength() {
        #expect(WheelDatePicking.withMonth(CalendarDay(year: 2026, month: 1, day: 31), month: 2) == CalendarDay(year: 2026, month: 2, day: 28))
        #expect(WheelDatePicking.withMonth(CalendarDay(year: 2028, month: 1, day: 31), month: 2) == CalendarDay(year: 2028, month: 2, day: 29))
        #expect(WheelDatePicking.withYear(CalendarDay(year: 2028, month: 2, day: 29), year: 2026) == CalendarDay(year: 2026, month: 2, day: 28))
        #expect(WheelDatePicking.withDay(CalendarDay(year: 2026, month: 2, day: 10), day: 31) == CalendarDay(year: 2026, month: 2, day: 28))
    }
}
