import Foundation
import Testing
@testable import TimeboxCore

/// The same disposable account and opt-in gate as DayFixtureTests. The fixture's
/// reporting date drives backfill, even when yesterday was in another week.
extension DayFixtureTests {
    private func today(token: String) async throws -> Date {
        let week = try await request(.get, "habits", token: token)
        return try #require(axis.calendarDate(week["today"].string))
    }

    private func habit(_ id: Int, on day: String, token: String) async throws -> JSON {
        let response = try await request(.get, "habits", token: token, query: [.init(name: "week", value: day)])
        return try #require(response["habits"].array.first { $0["template_id"].int == id })
    }

    private func cell(_ row: JSON, _ date: String) throws -> JSON {
        try #require(row["days"].array.first { $0["date"].string == date })
    }

    private func record(_ habit: JSON, day: String, item: JSON? = nil, removeSession: Bool = false,
                        token: String) async throws -> JSON {
        let selected = try cell(item ?? habit, day)
        let action = try #require(HabitAction(series: habit, item: item, day: selected, removeSession: removeSession))
        let result = try await request(action.remove ? .delete : .post, action.path, token: token)
        return try #require(result["habits"].array.first { $0["template_id"] == habit["template_id"] })
    }

    @Test func scheduledBackfillChecklistAndLifecycle() async throws {
        let token = try await session()
        let current = try await today(token: token)
        let date = axis.clock.dateKey(for: current)
        var draft = RecurringDraft(habit: true, axis: axis)
        draft.title = "Morning checklist"
        draft.start = axis.shift(current, by: -1)
        draft.keepOverdue = true
        draft.typeCleared = true
        draft.pendingTypePath = "routines/morning"
        draft.checklist = "Review\nPack"
        draft.destination = "planned_time"
        draft.slots = [RecurringSlot(["start_minute": 630, "end_minute": 660])]
        try draft.validate()
        let preview = try await request(.post, "recurring-templates/preview", token: token, body: draft.rule(axis))
        #expect(preview["past_cycles"] == 1)
        #expect(preview["past_tasks"] == 1)
        #expect(try await request(.get, "task-types", token: token).array.allSatisfy { $0["name"] != "routines/morning" })
        do {
            _ = try await request(.post, "recurring-templates", token: token, body: draft.create(axis, backfill: false))
            Issue.record("The series was created before backfill confirmation")
        } catch let error as HTTPFailure { #expect(error.status == 409) }
        let created = try await request(.post, "recurring-templates", token: token, body: draft.create(axis, backfill: true))
        let id = created.id
        let catalog = try await request(.get, "task-types", token: token)
        let savedType = try #require(catalog.array.first { $0["name"] == "routines/morning" })
        #expect(created["task_type_id"].int == savedType.id)
        let path = "recurring-templates/\(id)"
        let slot = try #require(created["preplanning_schedule"]["slots"].array.first)
        #expect(!slot["key"].isNull)
        let todayTask = try #require(created["current_tasks"].array.first { $0["deadline_date"].string == date })
        let day = try await request(.get, "days/\(date)", token: token)
        let plan = try #require(day["time_blocks"].array.first { $0["task_id"].int == todayTask.id })
        #expect(plan["start_minute"] == 630)
        #expect(plan["end_minute"] == 660)

        let yesterday = axis.clock.dateKey(for: draft.start)
        let first = try await habit(id, on: yesterday, token: token)
        let child = try #require(first["items"].array.first)
        let ticked = try await record(first, day: yesterday, item: child, token: token)
        let checked = try #require(ticked["items"].array.first { $0["item_id"] == child["item_id"] })
        #expect(try cell(checked, yesterday)["state"] == "met")
        #expect(try cell(ticked, yesterday)["state"] != "met")

        let original = RecurringDraft(created, axis: axis)
        var renamed = original
        renamed.checklist = "Review notes\nPack"
        let result = try await request(.patch, path, token: token, body: renamed.patch(axis, original: original))
        #expect(result["checklist_items"].array.first?["id"] == child["item_id"])
        #expect(result["preplanning_schedule"]["slots"].array.first?["key"] == slot["key"])
        let reader = try await session()
        let prior = try await habit(id, on: yesterday, token: reader)
        let renamedItem = try #require(prior["items"].array.first { $0["item_id"] == child["item_id"] })
        #expect(renamedItem["title"] == "Review notes")
        #expect(try cell(renamedItem, yesterday)["state"] == "met")

        let currentRow = try await habit(id, on: date, token: reader)
        let met = try await record(currentRow, day: date, token: reader)
        #expect(try cell(met, date)["state"] == "met")
        let calendar = try await request(.get, "\(path)/calendar", token: reader)
        #expect(calendar["completed"].array.contains { $0.id == todayTask.id && $0["date"].string == date })
        let undone = try await record(met, day: date, token: reader)
        #expect(try cell(undone, date)["state"] == "open")

        var disabled = renamed
        disabled.track = false
        _ = try await request(.patch, path, token: reader, body: disabled.patch(axis, original: renamed))
        let hidden = try await request(.get, "habits", token: token)
        #expect(hidden["habits"].array.allSatisfy { $0["template_id"].int != id })
        let retained = try await request(.get, path, token: token)
        #expect(retained["status"] == "active")
        for (action, status) in [("pause", "paused"), ("resume", "active"), ("end", "ended")] {
            _ = try await request(.post, "\(path)/\(action)", token: reader)
            let fresh = try await request(.get, path, token: token)
            #expect(fresh["status"].string == status)
        }
        _ = try await request(.delete, path, token: reader)
        do {
            _ = try await request(.get, path, token: token)
            Issue.record("The deleted recurring series is still readable")
        } catch let error as HTTPFailure { #expect(error.status == 404) }
    }

    @Test func occupiedPlannedTimeCanBecomeAReadyTask() async throws {
        let token = try await session()
        let current = try await today(token: token)
        let date = axis.clock.dateKey(for: current)
        let block: JSON = ["name": "Occupied", "task_type_id": .null, "lane": "planned",
                           "start_minute": 720, "end_minute": 765]
        _ = try await request(.post, "days/\(date)/blocks", token: token, body: block)
        var draft = RecurringDraft(axis: axis)
        draft.title = "Conflict resolution"
        draft.start = current
        draft.typeCleared = true
        draft.destination = "planned_time"
        draft.slots = [RecurringSlot(["start_minute": 720, "end_minute": 750])]
        let created = try await request(.post, "recurring-templates", token: token,
                                        body: draft.create(axis, backfill: false))
        let conflict = try #require(created["preplanning_schedule"]["unavailable_slots"].array.first)
        #expect(conflict["can_add_to_ready"] == true)
        let taskID = try #require(conflict["task_id"].int)
        _ = try await request(.patch, "tasks/\(taskID)", token: token, body: ["ready_to_plan": true])
        let reader = try await session()
        let after = try await request(.get, "recurring-templates/\(created.id)", token: reader)
        #expect(after["preplanning_schedule"]["unavailable_slots"].array.first?["can_add_to_ready"] == false)
        let plans = try await request(.get, "days/\(date)", token: reader)
        #expect(plans["time_blocks"].array.allSatisfy { $0["task_id"].int != taskID })
        let snapshot = try await request(.post, "sync/battle-plan/snapshot", token: reader,
                                         body: ["revision": .null, "window": true, "operations": []])
        let available = DayPlanning.candidates(snapshot["recurring"][date].array, search: "")
        #expect(available.contains { $0.id == taskID })
    }

    @Test func extraQuotaSessionAndTaskUndo() async throws {
        let token = try await session()
        var quota = RecurringDraft(habit: true, axis: axis)
        quota.title = "Read twice"
        quota.start = try await today(token: token)
        quota.typeCleared = true
        quota.quota = true
        quota.quotaCount = 2
        let date = axis.clock.dateKey(for: quota.start)
        let daily = try await request(.post, "recurring-templates", token: token,
                                      body: quota.create(axis, backfill: false))
        var progress = try await habit(daily.id, on: date, token: token)
        for count in 1...3 {
            progress = try await record(progress, day: date, token: token)
            #expect(try cell(progress, date)["count"].int == count)
        }
        #expect(try cell(progress, date)["state"] == "met")
        _ = try await record(progress, day: date, removeSession: true, token: token)
        let reader = try await session()
        let saved = try await habit(daily.id, on: date, token: reader)
        #expect(try cell(saved, date)["count"] == 2)
        #expect(try cell(saved, date)["state"] == "met")

        quota.title = "Weekly practice"
        quota.frequency = "weekly"
        let weekly = try await request(.post, "recurring-templates", token: token,
                                       body: quota.create(axis, backfill: false))
        let tracker = try #require(weekly["current_tasks"].array.first)
        let path = "tasks/\(tracker.id)"
        let task = try await request(.get, path, token: reader)
        #expect(task["recurrence_kind"] == "quota_parent")
        #expect(task["session_tasks"].array.count == 2)
        let sessionTask = try #require(task["session_tasks"].array.first)
        let childPath = "tasks/\(sessionTask.id)"
        let complete = try await request(.post, "\(childPath)/complete", token: token)
        let changed = try await request(.get, path, token: reader)
        #expect(changed["quota_completed"] == 1)
        _ = try await request(.post, "\(childPath)/undo-completion", token: token,
                              body: ["undo_token": complete["undo_token"]])
        let reverted = try await request(.get, path, token: reader)
        #expect(reverted["quota_completed"] == 0)
        let original = RecurringDraft(weekly, axis: axis)
        var updated = original
        updated.frequency = "monthly"
        let template = "recurring-templates/\(weekly.id)"
        _ = try await request(.patch, template, token: token, body: updated.patch(axis, original: original))
        let monthly = try await request(.get, template, token: reader)
        #expect(monthly["frequency"] == "monthly")
    }
}
