import Foundation

public extension JSON {
    /// Older servers let quotas store items. Keep them out of editors and Habit choices.
    var scheduledChecklistItems: [JSON] {
        self["mode"] == "quota" ? [] : self["checklist_items"].array
    }
}

public struct RecurringSlot: Identifiable, Equatable, Sendable {
    public let id = UUID()
    public var key: String?
    public var weekday: Int
    public var start: Int
    public var end: Int

    public init(_ row: JSON = .null, weekday: Int = 0) {
        key = row["key"].string
        self.weekday = row["weekday"].int ?? weekday
        start = row["start_minute"].int ?? 540
        end = row["end_minute"].int ?? 600
    }

    public func value(weekly: Bool) -> JSON {
        var fields: JSON = ["start_minute": .int(start), "end_minute": .int(end)]
        if weekly { fields["weekday"] = .int(weekday) }
        if let key { fields["key"] = .string(key) }
        return fields
    }
}

public struct RecurringDraft: Equatable, Sendable {
    public enum Ending: String, CaseIterable, Sendable { case never = "Never", date = "On a date", count = "After cycles" }
    public var title: String
    public var details: String
    public var taskTypeID: Int?
    public var pendingTypePath: String?
    public var typeCleared = false
    public var urgency: String?
    public var importance: String?
    public var quota: Bool {
        didSet {
            if quota && !oldValue && titles.isEmpty {
                interval = 1
                keepOverdue = false
                destination = "none"
                slots = []
            }
        }
    }
    public var frequency: String
    public var interval: Int
    public var quotaCount: Int
    public var weekdays: Set<Int>
    public var monthDay: Int
    public var start: Date
    private let calendar: Calendar
    private var chosenEnd: Date?
    public var end: Date {
        get { chosenEnd ?? calendar.date(byAdding: .month, value: 3, to: start) ?? start }
        set { chosenEnd = newValue }
    }
    public var cycles: Int
    public var ending: Ending {
        didSet {
            // Freeze the suggested date on first selection, after any edits to Starts.
            if ending != .never, chosenEnd == nil { chosenEnd = end }
        }
    }
    public var keepOverdue: Bool
    private let savedTrack: Bool
    private let savedItems: [JSON]
    public var track: Bool {
        didSet {
            if track != oldValue { trackedItems = defaultTrackedItems }
        }
    }
    public var trackedItems: Set<Int>
    public var checklist: String
    public var destination: String {
        didSet {
            if planned && slots.isEmpty { addSlot() }
        }
    }
    public var slots: [RecurringSlot]

    public init(_ row: JSON = .null, habit: Bool = false, axis: DayAxis) {
        title = row["title"].string ?? ""
        details = row["description"].string ?? ""
        taskTypeID = row["task_type_id"].int
        pendingTypePath = row["task_type_path"].string
        urgency = row["urgency"].string
        importance = row["importance"].string
        quota = row["mode"] == "quota"
        frequency = row["frequency"].string ?? "daily"
        interval = row["interval"].int ?? 1
        quotaCount = row["quota_count"].int ?? 1
        let day = axis.calendarDate(row["start_date"].string) ?? axis.day(axis.clock.now)
        start = day
        calendar = axis.calendar
        chosenEnd = axis.calendarDate(row["end_date"].string)
        cycles = row["cycle_limit"].int ?? 12
        ending = !row["end_date"].isNull ? .date : !row["cycle_limit"].isNull ? .count : .never
        weekdays = Set(row["weekdays"].array.compactMap(\.int))
        monthDay = row["month_day"].int ?? 1
        keepOverdue = row["keep_unfinished_overdue"].bool ?? false
        savedTrack = row["track_as_habit"].bool ?? habit
        track = savedTrack
        let items = row.id > 0 ? row.scheduledChecklistItems : row["checklist_items"].array
        savedItems = items
        trackedItems = Set(items.filter { $0["track_as_habit"] == true }.map(\.id))
        checklist = items.compactMap { $0["title"].string }.joined(separator: "\n")
        destination = row["preplanning_mode"].string ?? "none"
        slots = row["preplanning_schedule"]["slots"].array.map { RecurringSlot($0) }
    }

    public var weekly: Bool { !quota && frequency == "weekly" }
    /// The server applies a changed series switch to every saved item before
    /// applying any explicit exceptions. Reverting the switch restores the draft.
    private var defaultTrackedItems: Set<Int> {
        Set(savedItems.filter { track == savedTrack ? $0["track_as_habit"] == true : track }.map(\.id))
    }
    public var monthly: Bool { !quota && frequency == "monthly" }
    public var planned: Bool { !quota && destination == "planned_time" }
    public mutating func addSlot() {
        slots.append(RecurringSlot(weekday: weekdays.min() ?? 0))
    }
    public var titles: [String] {
        checklist.split(whereSeparator: \.isNewline).map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
    }
    public var quotaUnavailableReason: String? {
        titles.isEmpty ? nil : "Subtasks need a schedule. To use a quota, remove them in More details."
    }

    public func rule(_ axis: DayAxis) -> JSON {
        ["mode": quota ? "quota" : "scheduled", "interval": .int(quota ? 1 : interval),
         "frequency": .string(frequency), "weekdays": .array(weekly ? weekdays.sorted().map(JSON.int) : []),
         "month_day": monthly ? .int(monthDay) : .null, "quota_count": quota ? .int(quotaCount) : .null,
         "start_date": .string(axis.clock.dateKey(for: start)),
         "end_date": ending == .date ? .string(axis.clock.dateKey(for: end)) : .null,
         "cycle_limit": ending == .count ? .int(cycles) : .null]
    }

    public func validateRule() throws {
        if quota, let quotaUnavailableReason { throw DayIssue(quotaUnavailableReason) }
        if weekly && weekdays.isEmpty { throw DayIssue("Choose at least one weekday.") }
        if ending == .date && end < start { throw DayIssue("Choose an end date on or after the start date.") }
    }

    public func validate() throws {
        guard !title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            throw DayIssue("Enter a title for this recurring task.")
        }
        try validateSchedule()
    }

    public func validateSchedule() throws {
        try validateRule()
        guard planned else { return }
        if slots.isEmpty { throw DayIssue("Add a planned time.") }
        for (index, slot) in slots.enumerated() {
            if weekly && !weekdays.contains(slot.weekday) { throw DayIssue("Use selected weekdays for all planned times.") }
            if slot.end - slot.start < 30 { throw DayIssue("Each recurring time slot must last at least 30 minutes.") }
            if slots.prefix(index).contains(where: { other in
                (!weekly || slot.weekday == other.weekday) && slot.start < other.end && other.start < slot.end
            }) { throw DayIssue("Planned times overlap. Change one of the slots.") }
        }
    }

    private func payload(_ axis: DayAxis) -> JSON {
        var body = rule(axis)
        body["title"] = .string(title.trimmingCharacters(in: .whitespacesAndNewlines))
        body["description"] = .string(details)
        body["task_type_id"] = taskTypeID.map(JSON.int) ?? .null
        body["urgency"] = urgency.map(JSON.string) ?? .null
        body["importance"] = importance.map(JSON.string) ?? .null
        body["track_as_habit"] = .bool(track)
        body["checklist_titles"] = .array(titles.map(JSON.string))
        body["keep_unfinished_overdue"] = .bool(!quota && keepOverdue)
        body["preplanning_mode"] = quota ? "none" : .string(destination)
        body["preplanning_schedule"] = planned ? ["slots": .array(slots.map { $0.value(weekly: weekly) })] : .null
        return body
    }

    public func create(_ axis: DayAxis, backfill: Bool, creationID: UUID? = nil) -> JSON {
        var body = payload(axis)
        if let creationID { body["creation_id"] = .string(creationID.uuidString.lowercased()) }
        body["confirm_backfill"] = .bool(backfill)
        if taskTypeID == nil && (pendingTypePath != nil || !typeCleared) {
            body = .object(body.object.filter { $0.key != "task_type_id" })
            if let pendingTypePath { body["task_type_path"] = .string(pendingTypePath) }
        }
        return body
    }

    public static func trackChecklistItem(_ id: Int) -> JSON {
        ["track_checklist_item_id": .int(id)]
    }

    public func patch(_ axis: DayAxis, original: RecurringDraft) -> JSON {
        let old = original.payload(axis)
        var body = JSON.object(payload(axis).object.filter { (key, value) in key != "mode" && old[key] != value })
        if trackedItems != defaultTrackedItems {
            body["habit_checklist_item_ids"] = .array(trackedItems.sorted().map(JSON.int))
            if !body["checklist_titles"].isNull {
                body["inherit_new_item_tracking"] = true
            }
        }
        return body
    }
}

public struct HabitAction: Equatable, Sendable {
    public let path: String
    public let remove: Bool

    public init?(series: JSON, item: JSON? = nil, day: JSON, removeSession: Bool = false) {
        guard let id = series["template_id"].int, let date = day["date"].string, day["tickable"] == true else { return nil }
        let suffix: String
        if let item {
            guard let itemID = item["item_id"].int else { return nil }
            suffix = "/items/\(itemID)"
        } else { suffix = "" }
        path = "habits/\(id)\(suffix)/days/\(date)"
        if item == nil && series["mode"] == "quota" {
            if removeSession && (day["count"].int ?? 0) <= 0 { return nil }
            remove = removeSession
        } else {
            remove = day["state"] == "met"
        }
    }
}
