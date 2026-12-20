import Testing
import TimeboxCore
@testable import Timebox

@MainActor
struct HabitActionTests {
    let met: JSON = ["date": "2026-01-01", "state": "met", "tickable": true, "count": 2]

    @Test func habitLabelsDistinguishSessionCountsDailyTargetsAndScheduledChecks() {
        func label(_ state: JSON, _ count: Int, target: Int? = nil) -> String {
            let day: JSON = ["date": "2026-01-01", "state": state, "count": .int(count)]
            return HabitsView.cellLabel(["title": "Stock"], day: day, dailyTarget: target)
        }
        #expect(label("empty", 0) == "Stock, 2026-01-01, no sessions")
        #expect(label("count", 1) == "Stock, 2026-01-01, 1 session")
        #expect(label("count", 2) == "Stock, 2026-01-01, 2 sessions")
        #expect(label("open", 0, target: 2) == "Stock, 2026-01-01, open, 0 of 2")
        #expect(label("partial", 1, target: 2) == "Stock, 2026-01-01, missed, 1 of 2")
        #expect(label("met", 2, target: 2) == "Stock, 2026-01-01, met, 2 of 2")
        #expect(label("met", 1) == "Stock, 2026-01-01, done")
    }

    @Test func backdatedTickAndItemUntickUseDifferentResources() throws {
        let series: JSON = ["template_id": 34, "mode": "scheduled"]
        let item: JSON = ["item_id": 8]
        let tick = try #require(HabitAction(series: series, day: [
            "state": "missed", "date": "2025-12-31", "tickable": true
        ]))
        #expect(tick.path == "habits/34/days/2025-12-31")
        #expect(!tick.remove)
        let untick = try #require(HabitAction(series: series, item: item, day: met))
        #expect(untick.path == "habits/34/items/8/days/2026-01-01")
        #expect(untick.remove)
        #expect(HabitAction(series: series, day: ["date": "2026-01-02", "tickable": false]) == nil)
    }

    @Test func tapAddsExtraQuotaSessionsAndRemovalIsExplicit() throws {
        let series: JSON = ["template_id": 34, "mode": "quota"]
        let tick = try #require(HabitAction(series: series, day: met))
        #expect(!tick.remove)
        let remove = try #require(HabitAction(series: series, day: met, removeSession: true))
        #expect(remove.remove)
        #expect(HabitAction(series: series, day: ["date": "2026-01-01", "tickable": true, "count": 0],
                            removeSession: true) == nil)
    }

    private let monday = "2026-01-05"
    private let prior = "2025-12-29"

    private func grid(_ date: String, mode: JSON = "scheduled", frequency: JSON = "daily") -> JSON {
        let day: JSON = ["date": .string(date), "state": "open", "tickable": true, "count": 0, "target": 2]
        let total: JSON = ["done": 0, "target": 1, "tone": "open"]
        return ["week_start": .string(date), "today": .string(date), "habits": [[
            "template_id": 34, "mode": mode, "frequency": frequency, "days": [day], "total": total,
            "items": [["item_id": 8, "days": [day], "total": total]]
        ]]]
    }

    private func waitFor(_ ready: () -> Bool) async throws {
        let limit = ContinuousClock.now.advanced(by: .seconds(3))
        while !ready() && ContinuousClock.now < limit { try await Task.sleep(for: .milliseconds(5)) }
        try #require(ready())
    }

    @Test func rapidTapsPublishAtOnceAndReachTheServiceOneAtATime() async throws {
        let base = grid(monday)
        var requests = [HabitAction]()
        var replies = [CheckedContinuation<JSON, Never>]()
        let model = HabitWeekModel(fetch: { _ in base }, save: { action in
            requests.append(action)
            return await withCheckedContinuation { replies.append($0) }
        })
        await model.load(monday)
        model.record(34, date: monday, selection: monday)
        let checked = model.shown
        #expect(checked["habits"].array.first?["total"]["done"] == 1)
        model.record(34, date: monday, selection: monday)
        model.record(34, item: 8, date: monday, selection: monday)
        let final = model.shown
        #expect(final["habits"].array.first?["total"]["done"] == 0)
        #expect(final["habits"].array.first?["items"].array.first?["total"]["done"] == 1)
        #expect(model.pending.count == 2)
        for (index, value) in [checked, base, final].enumerated() {
            try await waitFor { !replies.isEmpty }
            #expect(requests.count == index + 1)
            #expect(model.shown == final)
            replies.removeFirst().resume(returning: value)
        }
        try await waitFor { model.pending.isEmpty }
        #expect(model.shown == final)
        #expect(requests.map(\.remove) == [false, true, false])
        #expect(requests.last?.path == "habits/34/items/8/days/2026-01-05")
    }

    @Test(arguments: [true, false])
    func aLateTickCannotChangeTheNewWeek(tickFinishesFirst: Bool) async throws {
        let original = grid(monday), previous = grid(prior)
        var read: CheckedContinuation<JSON, Never>?
        var save: CheckedContinuation<JSON, Never>?
        let model = HabitWeekModel(fetch: { key in
            if key == self.monday { return original }
            return await withCheckedContinuation { read = $0 }
        }, save: { _ in await withCheckedContinuation { save = $0 } })
        await model.load(monday)
        model.record(34, date: monday, selection: monday)
        let edited = model.shown
        try await waitFor { save != nil }
        let request = Task { await model.load(prior) }
        try await waitFor { read != nil }
        #expect(model.shown.isNull && model.read.showsProgress)
        model.record(34, item: 8, date: monday, selection: monday)
        model.record(34, item: 8, date: monday, selection: prior)
        #expect(model.pending.count == 1)
        if tickFinishesFirst {
            save?.resume(returning: edited)
            try await waitFor { model.pending.isEmpty }
            #expect(model.shown.isNull && model.read.loading)
        }
        read?.resume(returning: previous)
        await request.value
        if !tickFinishesFirst {
            save?.resume(returning: edited)
            try await waitFor { model.pending.isEmpty }
        }
        #expect(model.shown == previous && model.selection == prior)
    }

    @Test func aFailedTickRemovesOnlyItsOwnOptimisticChange() async throws {
        var base = grid(monday)
        var release: CheckedContinuation<Void, Never>?
        let model = HabitWeekModel(fetch: { _ in base }, save: { action in
            if action.path.contains("/items/") {
                await withCheckedContinuation { release = $0 }
                return base
            }
            throw DayIssue("This Habit changed.")
        })
        await model.load(monday)
        model.record(34, date: monday, selection: monday)
        model.record(34, item: 8, date: monday, selection: monday)
        try await waitFor { release != nil }
        let row = try #require(model.shown["habits"].array.first)
        #expect(row["total"]["done"] == 0)
        #expect(row["items"].array.first?["total"]["done"] == 1)
        #expect(model.pending == ["habits/34/items/8/days/2026-01-05"])
        base = model.shown
        release?.resume()
        try await waitFor { model.pending.isEmpty }
        #expect(model.message != nil && model.shown == base)
    }

    @Test func aSlowRefreshCannotReplaceANewerTickForTheSameWeek() async throws {
        let base = grid(monday)
        var loads = 0
        var late: CheckedContinuation<JSON, Never>?
        let met = try #require(HabitEdit(base, template: 34, item: nil, date: monday, removing: false)).applying(to: base)
        let model = HabitWeekModel(fetch: { _ in
            loads += 1
            if loads > 1 { return await withCheckedContinuation { late = $0 } }
            return base
        }, save: { _ in met })
        await model.load(nil)
        let pendingRefresh = Task { await model.load(nil) }
        try await waitFor { late != nil }
        model.record(34, date: monday, selection: nil)
        try await waitFor { model.pending.isEmpty }
        late?.resume(returning: base)
        await pendingRefresh.value
        #expect(model.shown == met && !model.read.loading)
    }

    @Test func optimisticQuotaCountsRespectDailyTargetsAndMonthlyBoundaries() throws {
        func tick(_ week: JSON, _ date: String, removing: Bool = false) throws -> JSON {
            let edit = try #require(HabitEdit(week, template: 34, item: nil, date: date, removing: removing))
            return edit.applying(to: week)
        }
        let first = try tick(grid(monday, mode: "quota"), monday)
        #expect(first["habits"].array.first?["total"]["done"] == 0)
        let second = try tick(first, monday)
        #expect(second["habits"].array.first?["total"]["done"] == 1)
        #expect(second["habits"].array.first?["days"].array.first?["count"] == 2)
        #expect(try tick(second, monday, removing: true) == first)

        var month = grid(prior, mode: "quota", frequency: "monthly")
        var row = try #require(month["habits"].array.first)
        row["total"]["month"] = "2026-01-01"
        month["habits"] = [row]
        let december = try tick(month, prior)
        #expect(december["habits"].array.first?["days"].array.first?["count"] == 1)
        #expect(december["habits"].array.first?["total"]["done"] == 0)
    }
}
