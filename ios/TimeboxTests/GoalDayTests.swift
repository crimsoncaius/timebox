import Foundation
import Testing
import TimeboxCore
@testable import Timebox

struct GoalDayTests {
    @Test func openingGoalRevealsOnlyTheObscuredPartAndKeepsChartVisible() {
        let viewport = CGRect(x: 0, y: -300, width: 390, height: 600)
        #expect(GoalDay.revealOffset(top: 400, height: 190, viewport: viewport) == nil)
        #expect(GoalDay.revealOffset(top: 400, height: 270, viewport: viewport) == 170)
        #expect(GoalDay.revealOffset(top: 400, height: 720, viewport: viewport) == 400)
    }

    @Test func overnightRecordingSplitsAtReportingMidnight() throws {
        let day = Date(timeIntervalSince1970: 86400)
        let next = day.addingTimeInterval(86400)
        let block: JSON = ["start_at": TrackingTime.stamp(day.addingTimeInterval(-600)),
                           "end_at": TrackingTime.stamp(day.addingTimeInterval(300))]
        let part = try #require(GoalDay.slice(block, from: day, until: next, captured: next))
        #expect(part["credited_seconds"].double == 300)
        #expect(TrackingTime.parse(part["start_at"]) == day)
        #expect(GoalDay.slice(block, from: next, until: next.addingTimeInterval(86400), captured: next) == nil)
    }

    @Test func runningBlockStopsAtSnapshotOrNextReportingDay() throws {
        let day = Date(timeIntervalSince1970: 86400)
        let next = day.addingTimeInterval(82800)
        let block: JSON = ["start_at": TrackingTime.stamp(day), "end_at": .null]
        let live = try #require(GoalDay.slice(block, from: day, until: next, captured: day.addingTimeInterval(90)))
        #expect(live["end_at"].isNull)
        #expect(live["credited_seconds"].double == 90)
        let past = try #require(GoalDay.slice(block, from: day, until: next, captured: next.addingTimeInterval(60)))
        #expect(TrackingTime.parse(past["end_at"]) == next)
        #expect(past["credited_seconds"].double == 82800)
    }
}
