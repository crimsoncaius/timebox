import Foundation
import Testing
import TimeboxCore

@Test func pickerOpensAtPreferredStepUnlessOffGrid() {
    #expect(TimePicking.initialStep(minute: 10 * 60 + 30, preferred: 5) == 5)
    #expect(TimePicking.initialStep(minute: 10 * 60 + 7, preferred: 5) == 1)
    #expect(TimePicking.initialStep(minute: 9 * 60 + 45, preferred: 15) == 15)
    #expect(TimePicking.initialStep(minute: 9 * 60 + 50, preferred: 15) == 1)
}

@Test func minuteWheelListsOneHourAtTheStep() {
    #expect(TimePicking.minuteOptions(step: 1).count == 60)
    #expect(TimePicking.minuteOptions(step: 5) == [0, 5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55])
    #expect(TimePicking.minuteOptions(step: 15) == [0, 15, 30, 45])
}

@Test func changingStepSnapsWithinTheHour() {
    #expect(TimePicking.snap(10 * 60 + 7, step: 5) == 10 * 60 + 5)
    #expect(TimePicking.snap(10 * 60 + 8, step: 15) == 10 * 60 + 15)
    #expect(TimePicking.snap(10 * 60 + 58, step: 5) == 10 * 60 + 55)
    #expect(TimePicking.snap(10 * 60 + 59, step: 15) == 10 * 60 + 45)
}

@Test func pickerLabelsAreTwentyFourHour() {
    #expect(TimePicking.label(5) == "00:05")
    #expect(TimePicking.label(17 * 60 + 45) == "17:45")
    #expect(TimePicking.label(1440) == "00:00")
}

@Test func chipDurationsMatchAndroid() {
    #expect([0, 5, 30, 60, 90, 120].map(TimePicking.shortDuration) == ["0m", "5m", "30m", "1h", "1h 30m", "2h"])
    #expect(TimePicking.plannedLengths(after: 9 * 60) == [30, 45, 60, 90, 120])
    #expect(TimePicking.plannedLengths(after: 23 * 60) == [30, 45, 60])
}

private func selection(_ stamp: String, _ zone: String = "America/New_York") throws -> TimeSelection {
    let zone = try #require(TimeZone(identifier: zone))
    return TimeSelection(try Date(stamp, strategy: .iso8601), clock: ReportingClock(timeZone: zone))
}

@Test func changingAMinuteKeepsTheChosenRepeatedHour() throws {
    // 01:05 second occurrence, from a block that began at 00:30.
    var end = try selection("2026-11-01T06:05:00Z")
    end.minute = 66
    #expect(end.instant == (try Date("2026-11-01T06:06:00Z", strategy: .iso8601)))
    #expect(end.instant.timeIntervalSince(try Date("2026-11-01T04:30:00Z", strategy: .iso8601)) == 96 * 60)
    var start = try selection("2026-11-01T06:15:00Z")
    start.minute = 76
    #expect(start.instant == (try Date("2026-11-01T06:16:00Z", strategy: .iso8601)))
    var first = try selection("2026-11-01T05:05:00Z")
    first.minute = 66
    #expect(first.instant == (try Date("2026-11-01T05:06:00Z", strategy: .iso8601)))
    // Entering the repeated hour from elsewhere starts at its first occurrence.
    var outside = try selection("2026-11-01T08:05:00Z")
    outside.minute = 65
    #expect(outside.instant == (try Date("2026-11-01T05:05:00Z", strategy: .iso8601)))
}

@Test func halfHourClockChangeKeepsTheChosenOccurrence() throws {
    // Lord Howe repeats 01:30–02:00 on 5 April 2026.
    var value = try selection("2026-04-04T15:15:00Z", "Australia/Lord_Howe")
    #expect(value.minute == 105)
    value.minute = 106
    #expect(value.instant == (try Date("2026-04-04T15:16:00Z", strategy: .iso8601)))
}

@Test func skippedTimeStaysOnTheWheelUntilAValidChoice() throws {
    let original = try Date("2026-03-08T07:21:00Z", strategy: .iso8601)
    var value = try selection("2026-03-08T07:21:00Z")
    value.minute = 2 * 60 + 21
    #expect(value.minute == 2 * 60 + 21)
    #expect(value.isSkipped)
    #expect(value.instant == original)
    value.minute = 2 * 60 + 22
    #expect(value.minute == 2 * 60 + 22)
    #expect(value.isSkipped)
    value.minute = 60 + 22
    #expect(!value.isSkipped)
    #expect(value.instant == (try Date("2026-03-08T06:22:00Z", strategy: .iso8601)))
    value.minute = 2 * 60 + 22
    value.instant = original
    #expect(!value.isSkipped)
    #expect(value.minute == 3 * 60 + 21)
}

@Test func changingTheDateKeepsTheWallTime() throws {
    var value = try selection("2026-03-07T07:21:00Z")
    let spring = try Date("2026-03-08T07:21:00Z", strategy: .iso8601)
    value.day = spring
    #expect(value.isSkipped)
    #expect(value.minute == 2 * 60 + 21)
    value.day = try Date("2026-03-09T07:21:00Z", strategy: .iso8601)
    #expect(!value.isSkipped)
    #expect(value.instant == (try Date("2026-03-09T06:21:00Z", strategy: .iso8601)))
}

@Test func untouchedTimeKeepsItsSeconds() throws {
    var value = try selection("2026-10-03T08:03:12Z")
    let original = value.instant
    value.minute = value.minute
    #expect(value.instant == original)
}

@Test func recentPresetsUseTheMinuteOfTheTap() throws {
    let zone = try #require(TimeZone(identifier: "Asia/Singapore"))
    var now = try Date("2026-10-03T00:13:40Z", strategy: .iso8601)
    var chosen: Date?
    let chips = TimeChip.recent(calendar: ReportingClock(timeZone: zone).calendar, now: { now }) { chosen = $0 }
    #expect(chips.map(\.label) == ["Now", "−5m", "−15m", "−30m"])
    now = try Date("2026-10-03T00:14:05Z", strategy: .iso8601)
    chips[0].choose()
    #expect(chosen == (try Date("2026-10-03T00:14:00Z", strategy: .iso8601)))
    chips[1].choose()
    #expect(chosen == (try Date("2026-10-03T00:09:00Z", strategy: .iso8601)))
}
