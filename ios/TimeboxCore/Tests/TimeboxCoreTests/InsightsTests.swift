import Foundation
import Testing
@testable import TimeboxCore

@Test func insightsCalendarAndTargetsFollowReportingDays() throws {
    let zone = try #require(TimeZone(identifier: "America/Los_Angeles"))
    let dates = InsightDates(ReportingClock(timeZone: zone))
    let start = try #require(dates.date("2024-03-09"))
    #expect(dates.key(dates.shifted(start, by: 2)) == "2024-03-11")
    #expect(dates.shifted(start, by: 2).timeIntervalSince(start) == 47 * 3600)
    #expect(dates.key(dates.grid(containing: start)[0]) == "2024-02-26")
    #expect(dates.key(dates.periodEnd(from: start, every: 2, unit: "week")) == "2024-03-17")
    #expect(dates.key(dates.periodEnd(from: start, every: 2, unit: "month")) == "2024-04-30")
    #expect(dates.date("2024-02-30") == nil)
}

@Test func savedTrendsRangeStopsAtTodayAfterTheReportingZoneMovesBack() throws {
    let now = try Date.ISO8601FormatStyle().parse("2026-12-25T18:00:00Z")
    let dates = InsightDates(ReportingClock(timeZone: .gmt, now: { now }))
    func keys(_ start: String, _ end: String) throws -> [String] {
        let range = dates.throughToday(try #require(dates.date(start)), try #require(dates.date(end)))
        return [dates.key(range.start), dates.key(range.end)]
    }
    #expect(try keys("2026-12-23", "2026-12-26") == ["2026-12-23", "2026-12-25"])
    #expect(try keys("2026-12-26", "2026-12-26") == ["2026-12-25", "2026-12-25"])
    #expect(try keys("2026-12-20", "2026-12-24") == ["2026-12-20", "2026-12-24"])
}

@Test func calendarCallsADayEmptyOnlyInTheLoadedMonth() {
    func status(_ day: String, recorded: Bool = false, month: String? = "2026-08") -> String {
        InsightDates.recordingStatus(day, recorded: recorded, loadedMonth: month)
    }
    #expect(status("2026-07-31", recorded: true) == "Time recorded")
    #expect(status("2026-07-31") == "Recorded time not loaded")
    #expect(status("2026-08-01", recorded: true) == "Time recorded")
    #expect(status("2026-08-02") == "No time recorded")
    #expect(status("2026-08-02", month: nil) == "Recorded time not loaded")
}

@Test func goalPeriodsStopAtTheLastActiveReportingDay() throws {
    let zone = try #require(TimeZone(identifier: "Asia/Singapore"))
    let now = try Date.ISO8601FormatStyle().parse("2026-12-19T17:30:00Z")
    let dates = InsightDates(ReportingClock(timeZone: zone, now: { now }))
    let goal: JSON = ["start_date": "2026-12-19", "end_date": .null]
    let yesterday = dates.shifted(dates.today, by: -1)
    #expect(!dates.canSelectGoalDay(dates.shifted(yesterday, by: -1), goal: goal))
    #expect(dates.canSelectGoalDay(yesterday, goal: goal))
    #expect(dates.canSelectGoalDay(dates.today, goal: goal))
    #expect(!dates.canSelectGoalDay(dates.shifted(dates.today, by: 1), goal: goal))
    let ended = goal.merging(["end_date": "2026-12-19"])
    #expect(dates.canSelectGoalDay(yesterday, goal: ended))
    #expect(!dates.canSelectGoalDay(dates.today, goal: ended))
}

@Test func insightsTrendsSortDirectTimeWithChildren() {
    let root: JSON = ["path": "work", "duration_seconds": 100, "direct_seconds": 30, "direct_days": ["2026-01-01": 30],
                      "children": [["path": "work/b", "duration_seconds": 20],
                                   ["path": "work/a", "duration_seconds": 50]]]
    #expect(TrendRow.rows([root], expanded: []).map(\.id) == ["work"])
    let rows = TrendRow.rows([root], expanded: ["work"])
    #expect(rows.map(\.id) == ["work", "work/a", "work/", "work/b"])
    #expect(rows[2].item["days"] == root["direct_days"])
}

@Test func insightsGroupOnlyRecognizedAdjacentExternalPlans() {
    func entry(_ id: Int, _ seconds: Int, _ hour: String) -> JSON {
        ["id": .int(id), "occurred_at": TrackingTime.stamp(Date(timeIntervalSince1970: Double(seconds))),
         "source": "mcp", "summary": "Added Planned Block “New item”",
         "details": [.string("Time 2026-12-21 \(hour):00 to 12:00. Type: Work")], "needs_review": .bool(id != 2)]
    }
    var manual = entry(3, 5, "13")
    manual["source"] = "manual"
    let rows = [entry(1, 1, "10"), entry(2, 4, "09"), manual, entry(4, 7, "11"), entry(5, 62, "12")]
    let groups = HistoryGroup.group(rows)
    #expect(groups.map(\.id) == [1, 3, 4, 5])
    #expect(groups.first?.blocks.map(\.id) == [2, 1])
    #expect(groups.first?.pending == [1])
}

@Test func cachedReportRetryShowsProgressWithoutHidingThePreviousWeek() {
    var read = ReportRead()
    let first = read.begin(selection: "week one")
    #expect(read.showsProgress)
    let report: JSON = ["goals": [["id": 3]]]
    read.finish(first, result: report)
    let refresh = read.begin(selection: "week one")
    #expect(read.loading && !read.showsProgress)
    read.finish(refresh, issue: "Offline")
    #expect(read.issue == "Offline" && read.value == report)
    let retry = read.begin(selection: "week one")
    #expect(read.showsProgress && read.issue == nil && read.value == report)
    read.finish(retry)
    #expect(read.issue == "Offline" && !read.loading)
    let previous = read.begin(selection: "week one")
    let next = read.begin(selection: "week two")
    read.finish(previous, result: report)
    #expect(read.showsProgress && read.issue == nil && read.value.isNull)
    read.finish(next, result: ["goals": []])
    #expect(!read.showsProgress && read.value == ["goals": []])
}

@Test func olderRefreshOfTheSameRangeCannotReplaceANewerReport() {
    var read = ReportRead()
    let older = read.begin(selection: "custom")
    let newer = read.begin(selection: "custom")
    let recorded: JSON = ["duration_seconds": 5400]
    read.finish(newer, result: recorded)
    read.finish(older, result: ["duration_seconds": 0])
    #expect(read.value == recorded && !read.loading && read.issue == nil)
}

@Test func habitTickSupersedesAnOlderBackgroundRead() {
    var read = ReportRead()
    let initial = read.begin()
    let ticked: JSON = ["habits": [["id": 1, "state": "met"]]]
    read.replace(ticked)
    read.finish(initial, issue: "Offline")
    #expect(read.value == ticked && !read.loading && read.issue == nil)
    let check = read.begin()
    read.finish(check, issue: "No connection")
    let retry = read.begin()
    #expect(read.showsProgress && read.value == ticked && read.issue == nil)
    read.finish(retry, result: ticked)
    #expect(!read.loading && read.issue == nil && read.value == ticked)
}
