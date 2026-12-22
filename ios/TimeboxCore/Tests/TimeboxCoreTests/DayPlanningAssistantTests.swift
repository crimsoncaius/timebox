import Foundation
import Testing
@testable import TimeboxCore

struct DayPlanningAssistantTests {
    private let axis = DayAxis(clock: ReportingClock(timeZone: TimeZone(identifier: "Asia/Singapore")!))
    private let question: JSON = [
        "name": "Gym", "start_minute": 540, "end_minute": 600, "date": "2026-12-21"
    ]

    @Test func onlySelectedFourFieldsAreSubmitted() throws {
        var question = question
        question["id"] = 23
        question["task_id"] = 4
        let original = try #require(DayAssistantRange(question, axis: axis))
        let changed = original.shift(.move, by: 5).shift(.end, by: -10)
        #expect(changed.payload == ["name": "Gym", "date": "2026-12-21", "start_minute": 545, "end_minute": 595])
        #expect(original.payload == self.question)
        #expect(changed.answer.contains("09:05"))
        #expect(changed.answer.contains("09:55"))
        #expect(changed.shift(.end, by: -999).minutes == 1)
        #expect(changed.shift(.start, by: 999).minutes == 1)
        #expect(changed.shift(.move, by: 1400).end == 1440)
        #expect(changed.shift(.move, by: -1400).start == 0)
    }

    @Test func startFieldMovesTheDraftAndEndFieldResizesIt() throws {
        let original = try #require(DayAssistantRange(question, axis: axis))
        let later = original.adjust(.start, by: 120)
        #expect((later.start, later.end) == (660, 720))
        #expect(later.adjust(.start, by: -120) == original)
        #expect(original.adjust(.start, by: 1400).end == 1440)
        #expect(original.adjust(.start, by: 1400).minutes == 60)
        let longer = original.adjust(.end, by: 30)
        #expect((longer.start, longer.end) == (540, 630))
    }

    @Test func questionNamesTheDayRelativeToToday() throws {
        let draft = try #require(DayAssistantRange(question, axis: axis))
        func label(_ days: Int) -> String {
            draft.dayLabel(now: axis.shift(draft.date, by: days).addingTimeInterval(23 * 3600), axis: axis)
        }
        #expect(label(0) == "today")
        #expect(label(-1) == "tomorrow")
        #expect(label(1) == "Mon 21 Dec")
        #expect(label(-2) == "Mon 21 Dec")
    }

    @Test func invalidDatesAndRangesNeverBecomeCards() {
        for (field, value) in [("start_minute", JSON.int(-1)), ("end_minute", 1441), ("end_minute", 540),
                               ("date", "2026-02-30"), ("name", " "), ("start_minute", "540")] {
            var bad = question
            bad[field] = value
            #expect(DayAssistantRange(bad, axis: axis) == nil)
        }
    }

    @Test func alternativesSkipAllConflictsAndDoNotWrap() throws {
        let original = try #require(DayAssistantRange(question, axis: axis))
        func obstacle(_ start: Int, _ end: Int) throws -> DayItem {
            let row: JSON = ["start_minute": .int(start), "end_minute": .int(end), "id": .int(start), "name": "Other"]
            return try #require(DayItem.planned(row, on: original.date, axis: axis, grid: true))
        }
        let items = try [obstacle(620, 642), obstacle(520, 570), obstacle(702, 735)]
        let next = try #require(original.nextFree(items, axis: axis))
        #expect(next.start == 642)
        #expect(next.end == 702)
        #expect(next.conflict(items, axis: axis) == nil)
        let full = try obstacle(540, 1440)
        #expect(original.nextFree([full], axis: axis) == nil)
    }

    @Test func alternativeSkipsInvalidWallTimeAfterAConflict() throws {
        let zone = try #require(TimeZone(identifier: "America/New_York"))
        let axis = DayAxis(clock: ReportingClock(timeZone: zone))
        let question: JSON = ["date": "2026-03-08", "name": "Gym", "start_minute": 75, "end_minute": 105]
        let draft = try #require(DayAssistantRange(question, axis: axis))
        let row: JSON = ["id": 8, "start_minute": 75, "end_minute": 105]
        let other = try #require(DayItem.planned(row, on: draft.date, axis: axis, grid: true))
        #expect(draft.isValid(on: axis))
        #expect(!draft.shift(.move, by: 30).isValid(on: axis))
        let free = try #require(draft.nextFree([other], axis: axis))
        #expect(free.isValid(on: axis))
        #expect(free.start == 180)
        #expect(free.minutes == 30)
    }

    @Test func arrivalTargetsKeepActualAndPlannedIDsDistinct() throws {
        var target = question
        target["id"] = 9
        #expect(DayArrival(target, axis: axis) == nil)
        target["lane"] = "planned"
        #expect(DayArrival(target, axis: axis)?.id == "plan.9")
        target["lane"] = "actual"
        target["end_minute"] = .null
        let actual = try #require(DayArrival(target, axis: axis))
        #expect(actual.id == "actual.9")
        #expect(actual.end == nil)
    }

    @Test func savedMoveDisplaysBothLabelsFromTheReceipt() throws {
        let labels: JSON = ["title": "Lunch", "previous": "Mon 21 Dec, 12:00–12:30", "current": "Mon 21 Dec, 13:00–13:30"]
        var receipt: JSON = ["action": "day", "status": "recorded", "reschedule": labels]
        let move = try #require(DayReschedule(receipt))
        #expect(move.previous == "Mon 21 Dec, 12:00–12:30")
        #expect(move.current == "Mon 21 Dec, 13:00–13:30")
        receipt["status"] = "undone"
        #expect(DayReschedule(receipt) == nil)
        receipt["status"] = "recorded"
        receipt["reschedule"]["current"] = " "
        #expect(DayReschedule(receipt) == nil)
    }

    @Test func holdingAnArrivalPausesOnlyItsRemainingTime() {
        let start = ContinuousClock.now
        var timer = DayArrivalTimer(now: start)
        #expect(timer.expiry == start.advanced(by: .seconds(4)))
        timer.hold(true, now: start.advanced(by: .seconds(3)))
        timer.hold(true, now: start.advanced(by: .seconds(5)))
        #expect(timer.expiry == nil)
        timer.hold(false, now: start.advanced(by: .seconds(11)))
        timer.hold(false, now: start.advanced(by: .seconds(11.5)))
        #expect(timer.expiry == start.advanced(by: .seconds(12)))
    }

    @Test func interruptedDayRunUsesOnlyItsOwnReceiptAndUndoIsTerminal() throws {
        let run = UUID().uuidString
        var exchange = AssistantExchange(id: run, conversation: UUID().uuidString, question: "Plan lunch", reviewLater: true)
        exchange.interrupt("Connection lost")
        let receipt: JSON = ["action": "day", "status": "recorded", "undo_available": true]
        let wrong = receipt.merging(["run_id": .string(UUID().uuidString)])
        #expect(throws: AssistantFailure.self) { try exchange.recoverResult(wrong) }
        #expect(exchange.status == "interrupted" && exchange.result.isNull)
        try exchange.recoverResult(receipt)
        #expect(exchange.status == "completed" && exchange.problem == nil)
        #expect(exchange.result["undo_available"] == true)
        try exchange.recoverResult(["action": "day", "status": "undone"])
        #expect(throws: AssistantFailure.self) { try exchange.recoverResult(receipt) }
        #expect(exchange.result["status"] == "undone")
    }
}
