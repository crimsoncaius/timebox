import Foundation
import Observation

/// Owned by the open panel, independent of whether Focus is still running.
@MainActor @Observable
public final class TrackingNotesDraft {
    public enum Conflict: String, Sendable {
        case ended = "Activity ended"
        case changed = "Activity changed"
        case description = "Description changed"

        public var message: String {
            switch self {
            case .ended: "This activity ended. You can still copy your text."
            case .changed: "The Current Activity changed. You can still copy your text."
            case .description: "The Task Description changed. You can still copy your text."
            }
        }
    }

    public nonisolated let activity: JSON
    public let inFocus: Bool
    public var task: JSON?
    public var draft: String?
    public var rejected: Conflict?

    public init(activity: JSON, inFocus: Bool) {
        self.activity = activity
        self.inFocus = inFocus
    }

    public var linked: Bool { activity["task_id"].int != nil }
    public var original: String { linked ? (task?["description"].string ?? "") : (activity["note"].string ?? "") }
    public var changed: Bool { (draft ?? original) != original }

    public func conflict(current: JSON?, latestTask: JSON?) -> Conflict? {
        guard let current, current.id == activity.id, current["end_at"].isNull else { return .ended }
        guard current["start_at"] == activity["start_at"], current["task_id"] == activity["task_id"] else {
            return .changed
        }
        if !linked {
            if !Self.sameRecording(current, activity) { return .changed }
        } else if let task {
            let latest = latestTask ?? task
            func inactive(_ row: JSON) -> Bool {
                !row["archived_at"].isNull || !row["deleted_at"].isNull || row["status"] == "completed"
            }
            if latest.id != task.id || latest["description"] != task["description"] ||
                (!inactive(task) && (inactive(latest) || inactive(current["task"]))) { return .description }
        }
        return rejected
    }

    nonisolated static func sameRecording(_ current: JSON, _ original: JSON) -> Bool {
        ["id", "start_at", "end_at", "updated_at", "name", "task_id", "task_type_id", "planned_block_id", "note"]
            .allSatisfy { current[$0] == original[$0] }
    }
}
