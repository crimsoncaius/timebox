import Foundation
import Testing
@testable import TimeboxCore

@Test func assistantReportRollsUpPeriodsAndDoesNotDoubleCountNestedTypes() {
    let report = AssistantTypeReport(["lane": "both", "types": [
        ["task_type": "work", "period": "Mon", "planned_seconds": 1800, "actual_seconds": 2100],
        ["task_type": "work/review", "period": "Mon", "actual_seconds": 900],
        ["task_type": "work/review/docs", "period": "Mon", "actual_seconds": 600],
        ["task_type": "work", "period": "Tue", "planned_seconds": 600, "actual_seconds": 1800],
        ["task_type": "work/review", "period": "Tue", "actual_seconds": 800],
        ["task_type": "workout", "actual_seconds": 60]
    ]])
    #expect(report.planned == 2400)
    #expect(report.actual == 3960)
    #expect(report.maximum == 3900)
    #expect(report.visible(expanded: ["work/review"]).map(\.id) == ["work", "workout"])
    let children = report.visible(expanded: ["work"])
    #expect(children.map(\.name) == ["work", "review", "workout"])
    #expect(children[1].actual == 1700)
    #expect(children[1].planned == 0)
    #expect(report.visible(expanded: ["work", "work/review"]).map(\.depth) == [0, 1, 2, 0])
}

@Test func assistantFilteredRootsAndSingleLanesPreserveReadScope() throws {
    let planned = AssistantTypeReport(["lane": "planned", "types": [
        ["task_type": "work/review", "planned_seconds": 60],
        ["task_type": "work/review/docs/proofs", "planned_seconds": 40]
    ]])
    let rows = planned.visible(expanded: ["work/review"])
    #expect(rows.map(\.name) == ["work/review", "docs/proofs"])
    #expect(planned.planned == 60)
    #expect(rows.allSatisfy { $0.actual == nil })
    let actual = AssistantTypeReport(["lane": "actual", "types": [["task_type": "rest", "actual_seconds": 31.5]]])
    let row = try #require(actual.visible(expanded: []).first)
    #expect(row.actual == 31.5 && row.planned == nil)
}

@Test func assistantLinksOpenTheReadRangeInCurrentReportingZone() throws {
    let now = try #require(TrackingTime.parse("2026-03-09T06:30:00Z"))
    let zone = try #require(TimeZone(identifier: "America/Los_Angeles"))
    let dates = InsightDates(ReportingClock(timeZone: zone, now: { now }))
    let day = try #require(dates.date("2026-03-06"))
    let card: JSON = ["schema_version": 3, "date": "2026-03-01", "start": "2026-03-06", "end": "2026-03-09",
                      "reporting_timezone": "Asia/Singapore"]
    #expect(AssistantSnapshotLink(card, dates: dates) == .trends(start: day, end: dates.today))
    #expect(AssistantSnapshotLink(card.merging(["end": "2026-03-05"]), dates: dates) == nil)
    #expect(AssistantSnapshotLink(card.merging(["schema_version": 2, "date": "2026-03-06"]), dates: dates) == .day(day))
    #expect(AssistantSnapshotLink(card.merging(["schema_version": 4]), dates: dates) == nil)
}

#if os(macOS)
@Test func assistantAndroidHistoryFixturePreservesSupportedCardsAndTaskIdentity() throws {
    // Q16 exercises the Android fixtures in place so both clients replay the same contract.
    let root = (0..<5).reduce(URL(fileURLWithPath: #filePath)) { url, _ in url.deletingLastPathComponent() }
    func fixture(_ name: String) throws -> JSON {
        let url = root.appending(path: "android/app/src/test/resources/\(name).json")
        return try JSONDecoder().decode(JSON.self, from: Data(contentsOf: url))
    }
    let events = try fixture("assistant-historical-response").array
    let tasks = try fixture("assistant-tasks")["card"]
    let run = UUID().uuidString.lowercased()
    var response = AssistantExchange(id: run, conversation: UUID().uuidString, question: "Read saved response", reviewLater: false)
    try response.receive(kind: "started", data: ["run_id": .string(run), "sequence": 1])
    for (offset, event) in events.enumerated() {
        let kind = try #require(event["kind"].string)
        let data = event["data"].merging(["run_id": .string(run), "sequence": .int(offset + 2)])
        try response.receive(kind: kind, data: data)
    }
    #expect(response.status == "completed")
    #expect(response.answer == "Your saved response is still readable.")
    #expect(response.cards.map { $0["schema_version"].int } == [2, 3, 4])
    let types = try #require(response.cards.first { $0["schema_version"] == 3 })
    let report = AssistantTypeReport(types)
    #expect(report.actual == 1800 && report.planned == 3600)
    let rows = try #require(response.cards.last?["rows"])
    #expect(rows == tasks["rows"])
    #expect(rows.array.filter { $0["title"] == "Report" }.map(\.id) == [2, 3])
}
#endif
