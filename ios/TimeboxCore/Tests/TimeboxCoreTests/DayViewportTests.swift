import Foundation
import Testing
@testable import TimeboxCore

struct DayViewportTests {
    private let singapore = DayAxis(clock: ReportingClock(timeZone: TimeZone(identifier: "Asia/Singapore")!))
    private let newYork = DayAxis(clock: ReportingClock(timeZone: TimeZone(identifier: "America/New_York")!))

    @Test func reportingMidnightAndMondayAlwaysUseTheAccountClock() throws {
        let before = try Date("2026-12-20T15:59:59Z", strategy: .iso8601)
        let after = before.addingTimeInterval(1)
        #expect(singapore.clock.dateKey(for: before) == "2026-12-20")
        #expect(singapore.clock.dateKey(for: after) == "2026-12-21")
        #expect(newYork.clock.dateKey(for: after) == "2026-12-20")
        #expect(singapore.week(before).last == singapore.day(before))
        #expect(singapore.week(after).first == after)
        #expect(singapore.week(after).count == 7)
    }

    @Test func retainedTimelineAndListStayLocalToOneAccountAndZone() throws {
        var memory = DayScrollMemory()
        let selected = try #require(newYork.calendarDate("2026-11-01"))
        let repeated = try #require(newYork.clock.candidates(on: selected, hour: 1, minute: 30).last)
        let next = newYork.shift(selected, by: 1)
        let earlier = repeated.addingTimeInterval(-3600)
        memory.remember(top: earlier, on: selected, axis: newYork)
        memory.remember(listID: "actual.2", on: selected, axis: newYork)
        memory.remember(top: repeated, on: selected, axis: newYork)
        memory.remember(top: next, on: next, axis: newYork)
        #expect(memory.top(on: selected, axis: newYork) == repeated)
        #expect(memory.listID(on: selected, axis: newYork) == "actual.2")
        #expect(memory.top(on: selected, axis: singapore) == nil)
        #expect(DayScrollMemory().top(on: selected, axis: newYork) == nil)
        memory.clear(on: selected, axis: newYork)
        #expect(memory.top(on: selected, axis: newYork) == nil)
        #expect(memory.listID(on: selected, axis: newYork) == nil)
        #expect(memory.top(on: next, axis: newYork) == next)
    }

    @Test func pinchKeepsTheExactInstantUnderTheFingersAcrossClockChanges() throws {
        let second = try Date("2026-11-01T06:30:17Z", strategy: .iso8601)
        let finger = 132.0
        for scale in [0.5, 1.0, 2.5, 12.0] {
            let viewport = DayViewport(axis: newYork, selected: second, scale: scale, height: 440)
            let top = viewport.top(showing: second, at: finger)
            let held = viewport.instant(viewport.y(top) + finger)
            #expect(abs(held.timeIntervalSince(second)) < 0.001)
            #expect(newYork.label(held) == "01:30²")
            let oneMinute = DateInterval(start: held, duration: 60)
            #expect(newYork.spokenRange(oneMinute, on: held).contains("second occurrence"))
        }
        #expect(DayViewport.zoom(.infinity) == 1)
        #expect(DayViewport.zoom(0) == 0.5)
        #expect(DayViewport.zoom(99) == 12)
    }

    @Test func standardScaleMatchesAndroidHalfHourAndOpeningPosition() throws {
        let start = try #require(singapore.calendarDate("2026-12-20"))
        let now = start.addingTimeInterval(45000)
        for scale in [0.5, 1, 1.5, 12] {
            let viewport = DayViewport(axis: singapore, selected: start, scale: scale, height: 510)
            #expect(viewport.y(now) - viewport.y(now.addingTimeInterval(-1800)) == 48 * scale)
            #expect(viewport.y(now) - viewport.y(viewport.opening(now: now, items: [])) == 170)
        }
    }

    @Test func swipesPreserveClockTimeAndExplainTransitions() throws {
        let spring = try Date("2026-03-07T07:30:00Z", strategy: .iso8601)
        let fall = try Date("2026-10-31T05:30:00Z", strategy: .iso8601)
        let viewport = DayViewport(axis: newYork, selected: spring, scale: 1, height: 440)
        let gap = viewport.adjacent(from: spring, by: 1)
        #expect(newYork.label(gap.instant) == "03:30")
        #expect(gap.hint?.contains("skipped") == true)
        let repeated = viewport.adjacent(from: fall, by: 1)
        #expect(newYork.label(repeated.instant) == "01:30")
        #expect(repeated.hint?.contains("twice") == true)
        #expect(viewport.adjacent(from: spring, by: -1).hint == nil)
        #expect(DayViewport.swipe(horizontal: -55, vertical: 5, editing: false) == 1)
        #expect(DayViewport.swipe(horizontal: 65, vertical: 5, editing: false) == -1)
        #expect(DayViewport.swipe(horizontal: -65, vertical: 55, editing: false) == nil)
        #expect(DayViewport.swipe(horizontal: -70, vertical: 4, editing: true) == nil)
        #expect(DayViewport.swipe(horizontal: 48, vertical: 0, editing: false) == nil)
    }

    @Test func lateOpeningAndAdjacentOvernightCardKeepSelectionInsideReportingDate() throws {
        let today = try #require(singapore.calendarDate("2026-12-21"))
        let tomorrow = singapore.shift(today, by: 1)
        let next = singapore.shift(tomorrow, by: 1)
        let viewport = DayViewport(axis: singapore, selected: tomorrow, scale: 0.5, height: 640)
        let short = DayItem(kind: .plan, record: ["id": 4], sourceDate: "2026-12-22",
                            interval: DateInterval(start: next.addingTimeInterval(-60), duration: 60))
        let overnight = DayItem(kind: .plan, record: ["id": 3], sourceDate: "2026-12-21",
                                interval: DateInterval(start: tomorrow.addingTimeInterval(-600), duration: 1200))
        for items in [[short], [overnight], [short, overnight]] {
            let top = viewport.opening(now: today, items: items)
            let focus = viewport.instant(viewport.y(top) + viewport.readingLine)
            #expect(singapore.day(focus) == tomorrow)
        }
        #expect(viewport.opening(now: today, items: [short, overnight]) < tomorrow)
        let now = tomorrow.addingTimeInterval(600)
        #expect(viewport.opening(now: now, items: []) == viewport.top(showing: now))
    }

    @Test func minuteAdjustmentPreservesExactEdgesAndCannotInvertADuration() throws {
        let start = try Date("2026-11-01T05:59:40Z", strategy: .iso8601)
        let item = DayItem(kind: .plan, record: ["id": 1], sourceDate: "2026-11-01",
                           interval: DateInterval(start: start, duration: 60))
        #expect(item.adjusted(.move, by: 5) == item.dragged(.move, seconds: 310))
        #expect(item.adjusted(.end, by: -1) == item.interval)
        #expect(item.adjusted(.start, by: 1) == item.interval)
        #expect(item.adjusted(.start, by: -1).duration == 120)
        #expect(newYork.label(item.adjusted(.move, by: 1).start) == "01:00²")
    }
}
