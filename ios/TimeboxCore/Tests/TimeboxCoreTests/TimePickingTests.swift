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
