import Foundation
import Testing
import TimeboxCore
@testable import Timebox

@MainActor
struct PlannerPagesTests {
    @Test func taskSearchMatchesDescriptionsWithoutBypassingFilters() {
        let trips: [JSON] = [
            ["title": "Train to Ipoh", "description": "Locker 42", "urgency": "high"],
            ["title": "Train to Ipoh", "description": "", "subtasks": [["title": "Pack"]]]
        ]
        let filter = TaskFilter()
        #expect(trips.filter { filter.includes($0, search: "locker") } == [trips[0]])
        #expect(trips.filter { filter.includes($0, search: "IPOH") } == trips)
        #expect(trips.filter { filter.includes($0, search: "pack") } == [trips[1]])
        #expect(!filter.includes(trips[0], search: "absent"))
        #expect(!TaskFilter(urgency: ["low"]).includes(trips[0], search: "locker"))
    }

    @Test func battleViewCountsFilterCategoriesAndPreservesManualPositions() {
        var filter = TaskFilter(urgency: ["high", "medium"], paths: ["work"])
        #expect(filter.activeCount == 2)
        filter.importance.insert("low")
        #expect(filter.activeCount == 3)
        #expect(TaskFilter().activeCount == 0)
        let rows: [JSON] = [
            ["id": 1, "position": 0, "urgency": "low", "importance": "high", "deadline_date": "2026-09-01"],
            ["id": 2, "position": 1, "urgency": "high", "deadline_at": "2026-09-01T15:00:00Z"],
            ["id": 3, "position": 2, "urgency": "high", "importance": "medium", "deadline_at": "2026-09-01T16:30:00Z"],
            ["id": 4, "position": 3]
        ]
        let clock = ReportingClock(timeZone: TimeZone(identifier: "Asia/Singapore")!)
        #expect(BattleSort.deadline.ordered(rows, clock: clock).map(\.id) == [2, 1, 3, 4])
        #expect(BattleSort.urgency.ordered(rows, clock: clock).map(\.id) == [2, 3, 1, 4])
        let sorted = BattleSort.importance.ordered(rows, clock: clock)
        #expect(sorted.map(\.id) == [1, 3, 2, 4])
        #expect(BattleSort.manual.ordered(sorted, clock: clock) == rows)
    }

    @Test func typeFilterCountsIncludeChildrenWithoutMatchingSiblingNames() {
        let tasks: [JSON] = [
            ["task_type": ["name": "work"]],
            ["task_type": ["name": "work/design"]],
            ["task_type": ["name": "work/design/mobile"]],
            ["task_type": ["name": "work-b"]],
            ["task_type": ["name": "unspecified"]],
            ["task_type": .null]
        ]
        #expect(TaskFilter.typeCounts(tasks) == ["work": 3, "work/design": 2, "work/design/mobile": 1, "work-b": 1])
    }

    @Test func typeUsageCountsEveryReferenceOnce() {
        let usage: JSON = [
            "usage_count": 3, "task_usage_count": 5, "active_task_usage_count": 2,
            "archived_task_usage_count": 1, "trashed_task_usage_count": 2,
            "recurring_template_usage_count": 2, "time_goal_usage_count": 1
        ]
        #expect(TaskTypeRules.totalUsage(usage) == 11)
        #expect(TaskTypeRules.totalUsage(["usage_count": 9]) == 9)
        #expect(TaskTypeRules.totalUsage([:]) == 0)
    }

    @Test func taskTypeOutlineAndFilterFollowBranches() throws {
        let types: [JSON] = [
            ["id": 2, "name": "work/design"], ["id": 4, "name": "work-b"],
            ["id": 3, "name": "work/design/research"], ["id": 1, "name": "work"]
        ]
        let outline = TypeOutlineRow.visible(types, search: "", collapsed: [2])
        #expect(outline.map(\.id) == [1, 2, 4])
        #expect(outline.map(\.depth) == [0, 1, 0])
        #expect(outline.map(\.branch) == [true, true, false])
        #expect(TypeOutlineRow.visible(types, search: "RESEARCH", collapsed: [1]).map(\.label) == ["work/design/research"])
        var filter = TaskFilter()
        filter.togglePath("work/design")
        filter.togglePath("work")
        filter.togglePath("work/design/research")
        #expect(filter.paths == ["work"])
        #expect(!filter.includes(["task_type": ["name": "work-b"]]))
        filter.followRenames(from: types, to: [["id": 1, "name": "office"]], resolve: { $0 })
        #expect(filter.includes(["task_type": ["name": "office/drawing"]]))
        #expect(!filter.includes(["task_type": ["name": "work"]]))
        filter.togglePath("office")
        #expect(filter.empty)
        #expect(try PlannerStore.normalizedTypePath("work / / drawing") == "work/drawing")
        #expect(throws: PlannerFailure.invalid) { try PlannerStore.normalizedTypePath(" / ") }
    }

    @Test func pastedPathsFindTheTypeThatAlreadyExists() throws {
        let types: [JSON] = [["id": 17, "name": "planning/next steps"], ["id": 8, "name": "editing/long  form"]]
        for query in ["planning / next steps", "Planning/next  steps", " planning//next steps / "] {
            #expect(TaskTypeRules.search(types, query).map(\.id) == [17])
            #expect(TypeOutlineRow.visible(types, search: query, collapsed: []).map(\.id) == [17])
            #expect(TaskTypeRules.named(try PlannerStore.normalizedTypePath(query), in: types)?.id == 17)
        }
        #expect(TaskTypeRules.search(types, "steps").map(\.id) == [17])
        #expect(TaskTypeRules.search(types, " ").map(\.id) == [8, 17])
        // An older version saved the repeated space. Offer that type, not a lookalike.
        #expect(TaskTypeRules.named("editing/long form", in: types)?.id == 8)
        #expect(TaskTypeRules.named("editing", in: types) == nil)
    }

    @Test func emptyTaskTypeSearchRanksSelectedThenLifetimeBlockUsageAndName() {
        let types: [JSON] = [
            ["id": 1, "name": "admin"],
            ["id": 2, "name": "storage", "usage_count": 1],
            ["id": 3, "name": "research", "usage_count": 2],
            ["id": 4, "name": "writing", "usage_count": 0],
            ["id": 5, "name": "unspecified", "usage_count": 99]
        ]
        let task = TaskTypeRules.choices(types, allowUnset: true)
        #expect(TaskTypeRules.search(task, "", selected: 4).map(\.id) == [4, 3, 2, 1])
        #expect(TaskTypeRules.search(types, "").map(\.id) == [3, 2, 1, 4, 5])
        #expect(TaskTypeRules.search(types, "research", selected: 4).map(\.id) == [3])
    }

    @Test func savingKeepsTheInferredTypeTheDraftShowed() throws {
        let types: [JSON] = [["id": 1, "name": "unspecified"], ["id": 4, "name": "writing"]]
        func shown(_ preview: JSON) -> InferredTaskType? {
            InferredTaskType(preview, name: "Write abstract", choices: TaskTypeRules.choices(types, allowUnset: true), allowUnset: true)
        }
        let existing = try #require(shown(["task_type_id": 4]))
        #expect(existing.fields(title: " Write  abstract ", types: types) == ["task_type_id": 4])
        #expect(existing.fields(title: "Write abstracts", types: types) == [:])
        #expect(existing.fields(title: "Write abstract", types: []) == [:])
        #expect(shown(["new_path": "work"])?.fields(title: "Write abstract", types: types) == ["task_type_path": "work"])
        #expect(shown(["task_type_id": 1]) == nil && shown(["new_path": "unspecified"]) == nil && shown([:]) == nil)
    }

    @Test func aDraftKeepsAnUnavailableChoiceForReview() {
        func problem(_ draft: JSON) -> String? {
            TaskDetail.unavailableChoice(draft, projects: [["id": 7]], types: [["id": 4]], resolve: { $0 == -1 ? 7 : $0 })
        }
        #expect(problem([:]) == nil)
        #expect(problem(["project_id": -1, "task_type_id": 4]) == nil)
        #expect(problem(["project_id": .null, "task_type_id": .null]) == nil)
        #expect(problem(["project_id": 9]) == "This Project is no longer available. Choose another before adding the Task.")
        #expect(problem(["project_id": 7, "task_type_id": 5]) == "This Task Type is no longer available. Choose another before adding the Task.")
    }

    @Test func battleFilterFollowsRenamedBranchAcrossDestinations() {
        let pages = PlannerPages()
        pages.selection = .battlePlan
        pages.battle.filter.togglePath("work")
        pages.battle.search = "design"
        pages.battle.column = .active

        pages.selection = .types
        pages.collapsedTypeIDs = [-1]
        pages.updateTaskTypes(
            from: [["id": -1, "name": "work"], ["id": -2, "name": "work/design"]],
            to: [["id": 7, "name": "office"], ["id": 8, "name": "office/design"], ["id": 9, "name": "work"]],
            resolve: { $0 == -1 ? 7 : 8 })
        #expect(pages.collapsedTypeIDs == [7])
        #expect(pages.selection == .types)

        pages.selection = .battlePlan
        #expect(pages.battle.filter.paths == ["office"])
        #expect(pages.battle.filter.includes(["task_type": ["id": 8, "name": "office/design"]]))
        #expect(!pages.battle.filter.includes(["task_type": ["id": 9, "name": "work"]]))
        #expect(pages.battle.search == "design" && pages.battle.column == .active)
    }

    @Test func unsetTaskTypesAndNeutralBlockTypeRemainDistinct() {
        let neutral: JSON = ["id": 1, "name": "unspecified"]
        let work: JSON = ["id": 2, "name": "work"]
        let design: JSON = ["id": 3, "name": "work/design"]
        let types = [neutral, work, design]
        #expect(TaskTypeRules.nestedPaths([work, ["name": "work/design/logo"], design, ["name": "workshop/task"]],
                                          source: "work", destination: "studio/art") ==
                ["studio/art/design", "studio/art/design/logo"])
        #expect(TaskTypeRules.choices(types, allowUnset: true) == [work, design])
        #expect(TaskTypeRules.choices(types, allowUnset: false) == types)
        #expect(!TaskTypeRules.canMerge(work, into: neutral))
        #expect(!TaskTypeRules.canMerge(neutral, into: work))
        #expect(!TaskTypeRules.canMerge(work, into: design))
        #expect(!TaskTypeRules.canMerge(design, into: work))
        #expect(TaskTypeRules.canMerge(work, into: ["id": 4, "name": "workshop"]))
    }

    @Test func removedTypeCannotTransferFilterToAReplacementDuringScreenSwitch() {
        let pages = PlannerPages()
        pages.selection = .battlePlan
        pages.battle.filter.togglePath("work")
        pages.battle.filter.togglePath("home")
        pages.battle.filter.urgency = ["high"]
        pages.selection = .types
        pages.collapsedTypeIDs = [1, 2]
        pages.updateTaskTypes(
            from: [["id": 1, "name": "work"], ["id": 2, "name": "home"]],
            to: [["id": 3, "name": "work"], ["id": 2, "name": "home"]],
            resolve: { $0 })
        pages.selection = .battlePlan
        #expect(pages.battle.filter.paths == ["home"])
        #expect(pages.battle.filter.urgency == ["high"])
        #expect(pages.collapsedTypeIDs == [2])
        #expect(!pages.battle.filter.includes(["urgency": "high", "task_type": ["id": 3, "name": "work"]]))
        pages.selection = .types
        pages.updateTaskTypes(from: [["id": 2, "name": "home"]], to: [], resolve: { $0 })
        pages.selection = .battlePlan
        #expect(pages.battle.filter.paths.isEmpty)
        #expect(pages.battle.filter.includes(["urgency": "high"]))
        let fresh = PlannerPages()
        #expect(fresh.selection == .day && fresh.battle.filter.empty)
    }

    @Test func destinationSelectionsNeverBleedIntoAnotherSessionOrTaskHistory() throws {
        let first = PlannerPages()
        first.battle.search = "Design"
        first.battle.column = .active
        first.battle.project = 7
        first.battle.filter.paths = ["Work"]
        first.recurringSearch = "Run"
        first.recurringStatus = "paused"
        first.typeQuery = "Exercise"
        first.history.status = "reviewed"
        first.history.source = "mcp"
        first.history.order = "oldest"
        first.history.expanded.insert(7)
        let taskOnly = PlannerPages.History()
        taskOnly.pending = true
        taskOnly.source = "manual"
        #expect(first.battle.filter.includes(["task_type": ["name": "Work/Research"]]))
        #expect(!first.battle.filter.includes(["task_type": ["name": "Home"]]))
        #expect(first.battle.project == 7)
        #expect(first.battle.column == .active)
        #expect(!first.history.pending)
        #expect(first.history.source == "mcp")
        #expect(first.history.expanded == [7])
        #expect(first.recurringSearch == "Run")
        #expect(first.typeQuery == "Exercise")
        #expect(first.battle.search == "Design")

        let other = PlannerPages()
        #expect(other.battle.project == nil)
        #expect(other.battle.search.isEmpty)
        #expect(other.battle.column == .todo)
        #expect(other.battle.filter.empty)
        #expect(other.recurringSearch.isEmpty)
        #expect(other.recurringStatus == "active")
        #expect(other.typeQuery.isEmpty)
        #expect(other.history.status.isEmpty)
        #expect(other.history.source.isEmpty)
        #expect(other.history.order == "newest")
        #expect(other.history.expanded.isEmpty)
    }

    @Test func projectRemapAndDeletionPreserveOtherFilters() {
        let pages = PlannerPages()
        pages.battle.project = -7
        pages.battle.column = .completed
        pages.battle.filter.importance = ["high"]
        pages.battle.reconcile(projects: [["id": 22]], resolve: { $0 == -7 ? 22 : $0 }, hideCompleted: false)
        #expect(pages.battle.project == 22)
        #expect(pages.battle.column == .completed)
        pages.battle.reconcile(projects: [], resolve: { $0 }, hideCompleted: true)
        #expect(pages.battle.project == nil)
        #expect(pages.battle.column == .todo)
        #expect(pages.battle.filter.importance == ["high"])
        pages.battle.project = 0
        pages.battle.reconcile(projects: [], resolve: { $0 }, hideCompleted: false)
        #expect(pages.battle.project == 0)
    }

    @Test func trashDetailsIdentifyProjectAndParentAndCountWholeDaysOnServer() {
        let deleted = Date(timeIntervalSince1970: 1_800_000_000)
        let task: JSON = ["project": ["name": "Design"], "parent_title": "Review",
                          "deleted_at": TrackingTime.stamp(deleted)]
        #expect(TaskCollection.details(task, serverNow: nil) == "Design · Review")
        #expect(TaskCollection.details([:], serverNow: deleted) == "No Project")
        for (age, label) in [(-1, "30 days"), (86_399, "30 days"), (86_400, "29 days"),
                             (29 * 86_400, "1 day"), (31 * 86_400, "0 days")] {
            let now = deleted.addingTimeInterval(Double(age))
            #expect(TaskCollection.details(task, serverNow: now) == "Design · Review · \(label) remaining")
        }
    }

    @Test func filteredReorderRepairsTiedPositionsWithoutMovingHiddenTasksPastOneAnother() throws {
        let rows: [JSON] = [
            ["id": 1, "status": "open", "position": 1, "is_blocked": false],
            ["id": 2, "status": "open", "position": 1, "is_blocked": true, "blocking_reason": "Awaiting approval"],
            ["id": 3, "status": "open", "position": 4, "is_blocked": false],
            ["id": 4, "status": "open", "position": 7, "is_blocked": false],
            ["id": 5, "status": "completed", "position": 1, "is_blocked": false]
        ]
        let command = try BattleOrder.command(tasks: rows, moving: [rows[0]], to: .todo, after: 3)
        let previous = command["expected"]["placements"].array
        let next = command["values"]["placements"].array
        #expect(previous.map { $0["task_id"] } == [2, 3, 1, 4])
        #expect(previous.map { $0["position"] } == [1, 4, 1, 7])
        #expect(previous.first?["is_blocked"] == true)
        #expect(next.map { $0["position"] } == [0, 1, 2, 3])
        #expect(next.allSatisfy { $0.object.count == 3 && $0["status"] == "open" })
        #expect(throws: PlannerFailure.inconsistent) {
            try BattleOrder.command(tasks: rows, moving: [rows[0].merging(["position": 8])], to: .active)
        }
        #expect(throws: PlannerFailure.invalid) {
            try BattleOrder.command(tasks: rows, moving: [rows[4]], to: .active)
        }
    }

    @Test func columnMoveReindexesBothColumnsAndLeavesUnrelatedFieldsIntact() throws {
        let rows: [JSON] = [
            ["id": 1, "status": "open", "position": 1, "is_blocked": true, "blocking_reason": "Review"],
            ["id": 2, "status": "open", "position": 2, "is_blocked": false],
            ["id": 3, "status": "in_progress", "position": 1, "is_blocked": false],
            ["id": 4, "status": "in_progress", "position": 2, "is_blocked": false]
        ]
        var journal = PlannerJournal()
        let order = try BattleOrder.command(tasks: rows, moving: [rows[0]], to: .active, after: 3)
        _ = try journal.append(order)
        var server = rows
        server[0]["title"] = "New title on another device"
        let projected = PlannerProjection(snapshot: ["tasks": ["items": .array(server)]], journal: journal)
        let active = projected.tasks.filter { $0["status"] == "in_progress" }.sorted(by: BattleColumn.ordered)
        #expect(active.map(\.id) == [3, 1, 4])
        #expect(active.map { $0["position"] } == [0, 1, 2])
        #expect(projected.tasks.first { $0.id == 2 }?["position"] == 0)
        let moved = try #require(active.first { $0.id == 1 })
        #expect(moved["title"] == "New title on another device")
        #expect(moved["is_blocked"] == true && moved["blocking_reason"] == "Review")
    }

    @Test func reportingZoneChangePreservesCivilDateAndSelectionScope() throws {
        let pages = PlannerPages()
        let east = DayAxis(clock: ReportingClock(timeZone: try #require(TimeZone(identifier: "Asia/Singapore"))))
        let west = DayAxis(clock: ReportingClock(timeZone: try #require(TimeZone(identifier: "America/New_York"))))
        pages.useReportingZone(east.zone)
        pages.day = try #require(east.calendarDate("2026-11-01")).addingTimeInterval(2 * 3600)
        pages.linkedDay = try #require(east.calendarDate("2026-11-03"))
        pages.assistantAnchor = east.calendarDate("2026-10-31")
        pages.calendarMonth = east.calendarDate("2026-11-01")
        pages.goalsWeek = east.calendarDate("2026-11-02")
        pages.habitsWeek = east.calendarDate("2026-10-26")
        pages.appActivity.date = east.calendarDate("2026-11-04")
        pages.appActivity.tab = .timeline
        pages.trends.period = "custom"
        pages.trends.start = east.calendarDate("2026-10-27")
        pages.trends.end = east.calendarDate("2026-11-02")
        pages.trends.expanded.insert("Study")
        pages.useReportingZone(west.zone)
        #expect(pages.day == west.calendarDate("2026-11-01"))
        #expect(pages.linkedDay == west.calendarDate("2026-11-03"))
        #expect(pages.assistantAnchor == west.calendarDate("2026-10-31"))
        #expect(pages.calendarMonth == west.calendarDate("2026-11-01"))
        #expect(pages.goalsWeek == west.calendarDate("2026-11-02"))
        #expect(pages.habitsWeek == west.calendarDate("2026-10-26"))
        #expect(pages.appActivity.date == west.calendarDate("2026-11-04"))
        #expect(pages.appActivity.tab == .timeline)
        #expect(pages.trends.period == "custom")
        #expect(pages.trends.anchor == nil)
        #expect(pages.trends.start == west.calendarDate("2026-10-27"))
        #expect(pages.trends.end == west.calendarDate("2026-11-02"))
        #expect(pages.trends.expanded == ["Study"])
    }
}

extension PlannerPagesTests {
    @Test func calendarShowsCompleteMondayWeeksAndAnOptionalSixthRow() throws {
        let dates = InsightDates(ReportingClock(timeZone: try #require(TimeZone(identifier: "Asia/Singapore"))))
        let fourWeeks = dates.monthCells(try #require(dates.date("2021-02-01")))
        #expect(fourWeeks.count == 35)
        #expect(fourWeeks.first.map(dates.key) == "2021-02-01")
        #expect(fourWeeks.last.map(dates.key) == "2021-03-07")
        let sixWeeks = dates.monthCells(try #require(dates.date("2026-03-01")))
        #expect(sixWeeks.count == 42)
        #expect(sixWeeks.first.map(dates.key) == "2026-02-23")
        #expect(sixWeeks.last.map(dates.key) == "2026-04-05")
    }

    @Test func trendsRespectReportingDaysAndPartialHours() throws {
        let dates = InsightDates(ReportingClock(timeZone: try #require(TimeZone(identifier: "America/Los_Angeles"))))
        let start = try #require(dates.date("2024-03-09"))
        let end = try #require(dates.date("2024-03-11"))
        #expect(dates.dayCount(start, start) == "1 day")
        #expect(dates.dayCount(start, end) == "3 days")
        let otherYear = try #require(dates.date("2025-01-02"))
        let label = dates.label(start, "d MMM yyyy") + " – " + dates.label(otherYear, "d MMM yyyy")
        #expect(dates.rangeTitle(start, otherYear, period: "custom") == label)
        #expect(InsightLabel.trendDuration(1) == "<1m")
        #expect(InsightLabel.trendDuration(60) == "0h 1m")
        #expect(InsightLabel.trendDuration(3_659) == "1h 0m")
    }
}
