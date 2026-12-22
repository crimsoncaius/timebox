import Foundation
import Testing
@testable import TimeboxCore

struct DayAnswerTests {
    let axis = DayAxis(clock: ReportingClock(timeZone: TimeZone(identifier: "Asia/Singapore")!) {
        Date(timeIntervalSince1970: 1_767_225_600) // 2026-01-01 UTC
    })
    let plan: JSON = ["lane": "planned", "id": 7, "task_title": "Design review",
                      "start_at": "2026-01-01T02:00:00Z", "end_at": "2026-01-01T03:00:00Z",
                      "minutes_in_date": 60]

    func exchange(_ rows: [JSON], fields: JSON = [:], extra: [String] = []) throws -> AssistantExchange {
        let run = UUID().uuidString
        var result = AssistantExchange(id: run, conversation: "test", question: "Plan?", reviewLater: false)
        let card: JSON = ["schema_version": 2, "date": "2026-01-01", "lane": "both",
                          "reporting_timezone": "Asia/Singapore", "blocks": .array(rows)]
        for (index, kind) in (["started", "plan_card"] + extra + ["completed"]).enumerated() {
            let body: JSON = kind == "plan_card" ? card.merging(fields).merging(["snapshot_id": .string(UUID().uuidString)]) : kind == "text_delta" ? ["text": "Which one?"] : [:]
            try result.receive(kind: kind, data: body.merging(["run_id": .string(run), "sequence": .int(index + 1)]))
        }
        return result
    }

    @Test func morningAndOtherDay() throws {
        let answer = try #require(DayAnswer(exchange([plan]), axis: axis))
        #expect(answer.heading(selected: axis.clock.now, axis: axis) == "This morning")
        #expect(answer.heading(selected: axis.shift(answer.date, by: -1), axis: axis).contains("1 January"))
        let row = answer.rows[0]
        #expect(row.id == "plan.7" && row.title == "Design review")
        #expect(row.range == "10:00–11:00" && row.duration == "1h")
        let item = try #require(DayItem.planned(plan, on: answer.date, axis: axis, grid: false))
        #expect(row.matches(item))
        let moved = DayItem(kind: .plan, record: plan, sourceDate: item.sourceDate, interval: item.adjusted(.move, by: 5))
        #expect(!row.matches(moved))
    }

    @Test func recordedOvernightAndRunning() throws {
        let actual = plan.merging(["lane": "actual", "start_at": "2025-12-31T15:00:00Z",
                                   "minutes_in_date": 660, "running": true])
        let answer = try #require(DayAnswer(exchange([plan, actual]), axis: axis))
        let row = answer.rows[1]
        #expect(row.id == "actual.7" && row.destination == answer.date)
        #expect(row.range == "00:00–Now" && row.duration == "11h")
    }

    @Test func preservesFullViewWhenAmbiguous() throws {
        for rows in [[], [plan, plan], [plan.merging(["id": .null])]] {
            #expect(try DayAnswer(exchange(rows), axis: axis) == nil)
        }
        for fields: JSON in [["actual_unavailable_reason": "Offline"], ["reporting_timezone": "Europe/London"],
                             ["schema_version": 3], ["date": "2026-01-02"]] {
            #expect(try DayAnswer(exchange([plan], fields: fields), axis: axis) == nil)
        }
        for kind in ["plan_card", "text_delta"] {
            #expect(try DayAnswer(exchange([plan], extra: [kind]), axis: axis) == nil)
        }
    }

    @Test func surfacesFilterCaveatsAndOverflowCount() throws {
        let four = (1...4).map { plan.merging(["id": .int($0), "task_title": .string("Block \($0)")]) }
        let filtered = try #require(DayAnswer(
            exchange(four, fields: ["task_type": "Engineering/Backend", "recurring_not_materialized": true]),
            axis: axis
        ))
        #expect(filtered.notes == ["Task Type: Engineering/Backend", "Future recurring work isn’t included."])
        #expect(filtered.countLabel == "4 blocks")

        let three = Array(four.prefix(3))
        let plain = try #require(DayAnswer(exchange(three), axis: axis))
        #expect(plain.notes.isEmpty)
        #expect(plain.countLabel == nil)
    }
}
