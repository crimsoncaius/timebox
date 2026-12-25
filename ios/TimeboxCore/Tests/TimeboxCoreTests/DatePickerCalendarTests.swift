import Foundation
import Testing
@testable import TimeboxCore

struct DatePickerCalendarTests {
    @Test func recentPicksStayOnCivilDaysAcrossNewYear() {
        let picks = DatePickerCalendar.recentPicks(today: CalendarDay(year: 2027, month: 1, day: 2))
        #expect(picks.map(\.day) == [CalendarDay(year: 2027, month: 1, day: 2),
                                    CalendarDay(year: 2027, month: 1, day: 1),
                                    CalendarDay(year: 2026, month: 12, day: 31)])
        #expect(picks.last?.label == Calendar.current.weekdaySymbols[4])
    }

    @Test func weeksStartOnMondayWhateverTheMonth() {
        let weeks = DatePickerCalendar.weeks(CalendarMonth(year: 2026, month: 12))
        // 1 December 2026 is a Tuesday, so Monday's cell is empty and Sunday the 20th closes week three.
        #expect(weeks.first?[0] == nil)
        #expect(weeks.first?[1] == CalendarDay(year: 2026, month: 12, day: 1))
        #expect(weeks[2][6] == CalendarDay(year: 2026, month: 12, day: 20))
        for week in weeks {
            for (column, day) in week.enumerated() { if let day { #expect(day.isoWeekday == column + 1) } }
        }
        #expect(DatePickerCalendar.weeks(CalendarMonth(year: 2027, month: 2)).count == 4)
        let may = DatePickerCalendar.weeks(CalendarMonth(year: 2027, month: 5))
        #expect(may.count == 6)
        #expect(may.flatMap { $0 }.compactMap { $0 }.count == 31)
    }

    @Test func monthsWrapAcrossYears() {
        #expect(CalendarMonth(year: 2026, month: 12).adding(months: 1) == CalendarMonth(year: 2027, month: 1))
        #expect(CalendarMonth(year: 2027, month: 1).adding(months: -1) == CalendarMonth(year: 2026, month: 12))
        #expect(CalendarMonth(year: 2026, month: 2).adding(months: -14) == CalendarMonth(year: 2024, month: 12))
    }

    @Test func boundsDisableDaysAndMonthsAndClampTheStart() {
        let today = CalendarDay(year: 2026, month: 12, day: 20)
        #expect(DatePickerCalendar.allowed(today, min: nil, max: today))
        #expect(!DatePickerCalendar.allowed(today.adding(days: 1), min: nil, max: today))
        #expect(DatePickerCalendar.clamp(today.adding(days: 5), min: nil, max: today) == today)
        #expect(DatePickerCalendar.allowed(CalendarMonth(year: 2026, month: 12), min: nil, max: today))
        #expect(!DatePickerCalendar.allowed(CalendarMonth(year: 2027, month: 1), min: nil, max: today))
        #expect(!DatePickerCalendar.allowed(CalendarMonth(year: 2026, month: 11), min: today, max: nil))
    }

    @Test func picksLabelsAndDaysFollowTheReportingClock() throws {
        let sunday = CalendarDay(year: 2026, month: 12, day: 20)
        #expect(DatePickerCalendar.upcomingPicks(today: sunday).last?.day == CalendarDay(year: 2026, month: 12, day: 21))
        #expect(DatePickerCalendar.upcomingPicks(today: sunday.adding(days: 1)).last?.day == CalendarDay(year: 2026, month: 12, day: 28))
        #expect(DatePickerCalendar.relativeLabel(sunday.adding(days: 3), today: sunday) == "In 3 days")
        #expect(DatePickerCalendar.relativeLabel(sunday.adding(days: -2), today: sunday) == "2 days ago")

        let singapore = ReportingClock(timeZone: TimeZone(identifier: "Asia/Singapore")!)
        let instant = try Date("2026-12-20T16:30:00Z", strategy: .iso8601)
        let day = CalendarDay(instant, clock: singapore)
        #expect(day == CalendarDay(year: 2026, month: 12, day: 21))
        let moved = CalendarDay(year: 2026, month: 12, day: 24).keepingTime(of: instant, in: singapore)
        #expect(singapore.dateKey(for: moved) == "2026-12-24")
        #expect(singapore.calendar.component(.hour, from: moved) == 0)
        #expect(singapore.calendar.component(.minute, from: moved) == 30)
    }
}
