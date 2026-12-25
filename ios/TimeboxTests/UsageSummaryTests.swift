import Foundation
import Testing
import TimeboxCore
@testable import Timebox

struct UsageSummaryTests {
    @Test func timeboxVariantsNeverContributeToReportsOrGapEvidence() {
        let start = Date(timeIntervalSince1970: 0)
        let hour = DateInterval(start: start, duration: 3600)
        var summary = UsageSummary<String>(window: hour, excludedTokens: ["known-token"])
        for id in ["com.timebox.ios", "com.timebox.ios.dev", "com.timebox.ios.review"] {
            summary.record("token-\(id)", bundleID: id, at: start, duration: 120, pickups: 2)
            summary.record("token-\(id)", at: start, duration: 60, pickups: 1)
        }
        summary.record("known-token", at: start, duration: 100, pickups: 1)
        #expect(summary.total == 0)
        #expect(summary.apps.isEmpty && summary.pickups.isEmpty && summary.buckets.isEmpty)
        #expect(summary.history == [[:]])

        // No name or prefix guessing, and opaque third-party apps remain visible.
        summary.record("Timebox", bundleID: "com.timebox.ios.other", at: start, duration: 40, pickups: 1)
        summary.record("unknown", at: start, duration: 20, pickups: 3)
        #expect(summary.apps == ["Timebox": 40, "unknown": 20])
        #expect(summary.total == 60)
        #expect(summary.pickups == ["Timebox": 1, "unknown": 3])
        #expect(summary.buckets[start] == summary.apps)
    }

    @Test func usefulAppleAppsAndSimilarNamesStillCount() {
        let start = Date(timeIntervalSince1970: 0)
        var summary = UsageSummary<String>(window: DateInterval(start: start, duration: 3600))
        let included = [
            "com.apple.camera", "com.apple.Maps", "com.apple.mobilephone", "com.apple.mobileslideshow",
            "com.apple.Preferences.extra", "com.apple.springboard.helper", "org.example.Spotlight"
        ]
        for id in included { summary.record(id, bundleID: id, at: start, duration: 60, pickups: 1) }
        summary.record("Settings", at: start, duration: 60, pickups: 1)
        #expect(Set(summary.apps.keys) == Set(included + ["Settings"]))
        #expect(summary.total == 480)
        #expect(summary.pickups.values.reduce(0, +) == 8)
        #expect(summary.buckets[start] == summary.apps)
    }

    @Test(arguments: [
        "com.timebox.ios", "com.apple.Preferences", "com.apple.springboard", "com.apple.Spotlight",
        "com.apple.SleepLockScreen", "com.apple.UIKit.OverlayUI"
    ])
    func excludedAppsAlsoLoseEarlierAndLaterOpaqueSegments(bundleID: String) {
        let calendar = ReportingClock(timeZone: .gmt).calendar
        let week = DateInterval(start: Date(timeIntervalSince1970: 0), duration: 7 * 86400)
        var summary = UsageSummary<String>(window: week, calendar: calendar)
        let today = summary.interval.start
        summary.record("excluded", at: week.start, duration: 400)
        summary.record("excluded", at: today, duration: 100, pickups: 1)
        summary.record("excluded", at: today.addingTimeInterval(3600), duration: 90)
        summary.record("other", at: today, duration: 300, pickups: 2)
        summary.record("excluded", bundleID: bundleID, at: today.addingTimeInterval(7200), duration: 90)
        summary.record("excluded", at: today.addingTimeInterval(10800), duration: 300, pickups: 3)
        #expect(summary.dailyTotals(for: nil) == [nil, nil, nil, nil, nil, nil, 300])
        #expect(summary.buckets == [today: ["other": 300]])
        #expect(summary.pickups == ["other": 2])
        #expect(summary.apps == ["other": 300])
    }

    @Test func reportSeparatesTheSelectedDayFromItsWeeklyHistory() throws {
        let zone = try #require(TimeZone(identifier: "America/New_York"))
        let clock = ReportingClock(timeZone: zone)
        let start = try #require(DayAxis(clock: clock).calendarDate("2026-11-01"))
        let day = clock.dayInterval(containing: start)
        let week = UsageWindow.reportWindow(day: day, calendar: clock.calendar)
        var summary = UsageSummary<String>(window: week, calendar: clock.calendar)
        #expect(summary.days.count == 7)
        #expect(summary.interval == day)
        #expect(summary.hourStarts.count == 25)
        summary.record("A", at: week.start, duration: 100)
        summary.record("A", at: start.addingTimeInterval(3600), duration: 30, pickups: 1)
        summary.record("A", at: start.addingTimeInterval(7200), duration: 150, pickups: 2)
        summary.record("B", at: start.addingTimeInterval(7200), duration: 45)
        summary.record("C", at: start, duration: 0)
        summary.record("D", at: day.end, duration: 90)
        #expect(summary.apps == ["A": 180, "B": 45])
        #expect(summary.pickups["A"] == 3)
        #expect(summary.history.first == ["A": 100])
        #expect(summary.history.last == summary.apps)
        #expect(summary.dailyTotals(for: nil) == [100, nil, nil, nil, nil, nil, 225])
        #expect(summary.dailyTotals(for: "B") == [0, nil, nil, nil, nil, nil, 45])
        #expect(summary.total == 225)
        #expect(summary.buckets[summary.hourStarts[1]] == ["A": 30])
        #expect(summary.buckets[summary.hourStarts[2]] == ["A": 150, "B": 45])
        let secondHour = UsageWindow.hour(at: start.addingTimeInterval(7500), in: day)
        #expect(secondHour.start == summary.hourStarts[2])
        #expect(secondHour.end == summary.hourStarts[3])
        #expect(UsageSummary<String>.duration(30) == "<1m")
        #expect(UsageSummary<String>.duration(3690) == "1h 1m")
    }

    @Test func reportingZoneAndClockChangesKeepTheDayAligned() throws {
        let zone = try #require(TimeZone(identifier: "America/New_York"))
        let clock = ReportingClock(timeZone: zone)
        let start = try #require(DayAxis(clock: clock).calendarDate("2026-03-08"))
        let day = clock.dayInterval(containing: start)
        let other = ReportingClock(timeZone: try #require(TimeZone(identifier: "Asia/Singapore")))
        #expect(UsageWindow.reportWindow(day: day, calendar: other.calendar) == day)
        let summary = UsageSummary<String>(window: day)
        #expect(summary.hourStarts.count == 23)
        #expect(summary.hourStarts.last == day.end.addingTimeInterval(-3600))
    }

    @Test func gapEvidenceUsesTheSurroundingHoursOnly() {
        let start = Date(timeIntervalSince1970: 0)
        let gap = DateInterval(start: start.addingTimeInterval(1800), duration: 1800)
        let utc = ReportingClock(timeZone: .gmt).calendar
        #expect(UsageWindow.surroundingHours(gap, calendar: utc) == DateInterval(start: start, duration: 3600))
        let extended = DateInterval(start: gap.start, duration: 1801)
        #expect(UsageWindow.surroundingHours(extended, calendar: utc) == DateInterval(start: start, duration: 7200))
    }

    @Test func overviewStartsOnTodayAndFutureDatesCannotBeSelected() {
        let clock = ReportingClock(timeZone: .gmt) { Date(timeIntervalSince1970: 86400) }
        var selection = AppActivitySelection()
        #expect(selection.tab == .overview)
        #expect(selection.date == nil)
        selection.select(Date(timeIntervalSince1970: 123), clock: clock)
        #expect(selection.date == Date(timeIntervalSince1970: 0))
        selection.select(Date(timeIntervalSince1970: 172800), clock: clock)
        #expect(selection.date == nil)
    }
}
