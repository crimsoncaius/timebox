/// What a rejected Task change asked for and how the Task is now.
/// Android and web use the same wording.
public struct PlannerReview: Equatable, Sendable {
    public let title: String
    public let action: String
    public let saved: String
    public let current: String

    init(title: String, action: String, saved: String, current: String) {
        self.title = title
        self.action = action
        self.saved = saved
        self.current = current
    }

    /// Returns nil for changes that have their own field-by-field review.
    public init?(_ operation: PlannerOperation, target: Int, tasks: [JSON]) {
        func status(_ value: JSON) -> String {
            value == "completed" ? "Done" : value == "in_progress" ? "Active" : "To Do"
        }
        func checked(_ value: JSON) -> String { value == true ? "Checked" : "Unchecked" }

        let values = operation.action["values"]
        let before = operation.action["expected"]["status"]
        let from = before.isNull ? "" : status(before) + " → "
        switch operation.action["kind"].string {
        case "complete": (action, saved) = ("Complete Task", from + "Done")
        case "reopen": (action, saved) = ("Reopen Task", from + "To Do")
        case "undo": (action, saved) = ("Undo completion", "Done → " + status(values["previous"]))
        case "check": (action, saved) = (values["checked"] == true ? "Check Subtask" : "Uncheck Subtask", checked(values["checked"]))
        case "trash": (action, saved) = ("Move to Trash", "In Trash")
        case "undo_trash": (action, saved) = ("Restore from Trash", "In Tasks")
        default: return nil
        }
        let task = tasks.first { $0.id == target }
        let child = tasks.lazy.flatMap { $0["subtasks"].array }.first { $0.id == target }
        title = (task ?? child)?["title"].string ?? operation.title ?? operation.action["expected"]["title"].string ?? "Task"
        if let task {
            let reason = task["blocking_reason"].string.flatMap { $0.isEmpty ? nil : ": " + $0 } ?? ""
            current = status(task["status"]) + (task["is_blocked"] == true ? " · Blocked" + reason : "")
        } else if let child { current = checked(child["checked"]) }
        else { current = "No longer in Tasks" }
    }
}
