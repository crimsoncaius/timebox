import Foundation
import Testing
import TimeboxCore

@Test func reportingZoneDeterminesTodayAndMondayWeekStart() throws {
    let instant = try Date("2026-12-20T16:00:00Z", strategy: .iso8601)
    let singapore = try #require(TimeZone(identifier: "Asia/Singapore"))
    let clock = ReportingClock(timeZone: singapore) { instant }
    #expect(clock.now == instant)
    #expect(clock.today == "2026-12-21")
    #expect(clock.dateKey(for: instant.addingTimeInterval(-1)) == "2026-12-20")
    #expect(clock.calendar.dateInterval(of: .weekOfYear, for: instant)?.start == instant)
    #expect(clock.candidates(on: instant, hour: 0, minute: 0) == [instant])
}

@Test func missingAndRepeatedHoursAreNotOrdinaryClockTimes() throws {
    let zone = try #require(TimeZone(identifier: "America/New_York"))
    let clock = ReportingClock(timeZone: zone)
    let spring = try Date("2026-03-08T15:00:00Z", strategy: .iso8601)
    let fall = try Date("2026-11-01T15:00:00Z", strategy: .iso8601)
    #expect(clock.dayInterval(containing: spring).duration == 23 * 3600)
    #expect(clock.dayInterval(containing: fall).duration == 25 * 3600)
    #expect(clock.candidates(on: spring, hour: 2, minute: 30).isEmpty)
    let before = try #require(clock.candidates(on: spring, hour: 1, minute: 30).first)
    let after = try #require(clock.candidates(on: spring, hour: 3, minute: 30).first)
    #expect(after.timeIntervalSince(before) == 3600)
    let repeated = clock.candidates(on: fall, hour: 1, minute: 30)
    try #require(repeated.count == 2)
    #expect(repeated[1].timeIntervalSince(repeated[0]) == 3600)
}
