import Foundation

/// The Task and running Actual Block the person saw when they tapped Complete.
public struct FocusTask: Sendable {
    public let task: JSON
    public let canComplete: Bool
    private let recordingID: Int
    private let source: JSON
    private let start: Date

    public init?(timeline: TrackingTimeline, planner: PlannerProjection) {
        guard let activity = timeline.current, activity.id != 0,
              let start = TrackingTime.parse(activity["start_at"]),
              let id = activity["task_id"].int, id > 0,
              let task = planner.linkedTask(id),
              task["recurrence_kind"] != "quota_parent",
              task["parent_id"].isNull || task["recurrence_kind"] == "quota_session",
              task["archived_at"].isNull, task["deleted_at"].isNull else { return nil }
        let link = activity["task"]
        guard link.isNull || link.id == id, link["archived_at"].isNull, link["deleted_at"].isNull else { return nil }
        self.task = task
        canComplete = (task["status"] == "open" || task["status"] == "in_progress") && link["status"] != "completed"
        recordingID = activity.id
        source = timeline.source(activity)
        self.start = start
    }

    public func matches(_ latest: FocusTask?) -> Bool {
        guard let latest, canComplete, latest.canComplete, start == latest.start,
              task.id == latest.task.id, task["title"] == latest.task["title"],
              task.completionExpectation == latest.task.completionExpectation,
              task["parent_id"] == latest.task["parent_id"],
              task["recurrence_kind"] == latest.task["recurrence_kind"],
              task["recurring_template_id"] == latest.task["recurring_template_id"] else { return false }
        // A locally started recording can gain its server ID while the journal drains.
        return recordingID == latest.recordingID ||
            (recordingID < 0 && latest.recordingID > 0 && source == latest.source)
    }
}
