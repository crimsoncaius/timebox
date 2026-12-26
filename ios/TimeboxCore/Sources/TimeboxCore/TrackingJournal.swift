import Foundation

/// Scoped to a single account, installation and API origin. Persist a candidate journal
/// before publishing it. Full snapshots are session-only, matching signed-in Android.
public struct TrackingJournal: Codable, Sendable {
    struct Restore: Codable, Sendable {
        let start: Date
        let end: Date
        let records: [JSON]
        let sources: [String: JSON]
    }
    struct Entry: Codable, Sendable {
        let body: JSON
        let task: JSON?
        let restore: Restore?
    }
    struct Undo: Codable, Sendable {
        let id: String
        let restore: Restore
        let fingerprint: [JSON]
    }
    public enum PlanChange: Codable, Sendable {
        case save(JSON), undo(String)
        public var request: TimeboxRequest {
            get throws {
                switch self {
                case .save(let body):
                    return try TimeboxRequest(.post, "activity/plan-now", body: JSONEncoder().encode(body))
                case .undo(let id):
                    return TimeboxRequest(.post, "activity/plan-now/\(id)/undo")
                }
            }
        }
    }
    public enum OnlineUndo: Codable, Equatable, Sendable {
        case plan(String)
        case recording(Int, JSON)
    }
    public enum UndoTarget: Equatable, Sendable {
        case activity(String)
        case online(OnlineUndo)
    }

    public let account: UUID
    public let origin: URL
    public let device: String
    private var sequence = 0
    private var lastAction: Date?
    // The server returns every operation outcome on each refresh. Remember only
    // this installation's superseded IDs so a relaunch doesn't repeat old alerts.
    private var superseded: Set<String>?
    public private(set) var pendingCorrection: String?
    private var pending: [Entry] = []
    private var undo: Undo?
    /// An empty list is an explicit dismissal. Otherwise the operation IDs identify
    /// every journal entry, including both halves of an Assistant split.
    public internal(set) var proposals: [String: [String]]?
    public private(set) var rejected: [JSON] = []
    public var reviewed = false
    public var planChange: PlanChange?
    public var onlineUndo: OnlineUndo?
    public var focusing = false
    public var keepAwake = true

    private enum CodingKeys: CodingKey {
        case account, origin, device, sequence, lastAction, pending, undo, rejected, reviewed
        case planChange, onlineUndo, focusing, keepAwake, proposals, superseded, pendingCorrection
    }
    public private(set) var snapshot: JSON = .null
    public private(set) var timeline = TrackingTimeline(snapshot: .null, pending: [])
    private var calibration: JSON = .null
    public var first: JSON? { pending.first?.body }
    public var hasPending: Bool { planChange != nil || !pending.isEmpty }
    public func hasOperation(_ id: String) -> Bool {
        pending.contains { $0.body["operation_id"].string == id }
            || rejected.contains { $0["operation_id"].string == id }
            || !snapshot["operation_outcomes"][id].isNull
    }
    public mutating func dismissProposal(_ id: String) {
        if proposals == nil { proposals = [:] }
        if proposals?[id] == nil { proposals?[id] = [] }
    }
    public var ready: Bool { snapshot["offline_ready"].bool == true && !calibration.isNull && planChange == nil }
    public var undoID: String? {
        guard let undo, !snapshot.isNull, planChange == nil, onlineUndo == nil,
              snapshot["operation_outcomes"][undo.id]["outcome"] != "superseded",
              timeline.fingerprint(from: undo.restore.start, until: undo.restore.end, matching: undo.fingerprint) == undo.fingerprint
        else { return nil }
        return undo.id
    }
    public var undoTarget: UndoTarget? {
        guard ready else { return nil }
        if let onlineUndo { return .online(onlineUndo) }
        return undoID.map(UndoTarget.activity)
    }

    /// A menu or alert may outlive the operation it offered to undo.
    public func validateUndo(_ expected: UndoTarget) throws {
        guard undoTarget == expected else { throw TrackingError("Activity changed. Undo is no longer available.") }
    }

    public init(account: UUID, origin: URL) {
        self.account = account
        self.origin = origin
        device = UUID().uuidString.lowercased()
    }

    // Only a closed range can be independent of a later Stop. A bounded
    // Quick Tracking Undo carries the original open block's server ID.
    private func independentStop(against latest: JSON) -> Entry? {
        guard let index = pending.firstIndex(where: { $0.body["kind"] == "stop" }), index > 0 else { return nil }
        let stop = pending[index].body
        let before = pending[..<index]
        let undo = before.last { $0.body["kind"] == "undo_switch" }
        let target = (undo?.body ?? stop)["target_id"]
        guard stop["device_id"].string == device, let sequence = stop["sequence"].int,
              stop["effective"]["mode"] == "instant", let at = TrackingTime.parse(stop["effective"]["at"]),
              stop["predecessor_id"] == (undo?.body["operation_id"] ?? .null), undo == nil || stop["target_id"].isNull,
              let id = target.int, id > 0, latest.isNull || latest["current"].id == id,
              snapshot.isNull || TrackingNotesDraft.sameRecording(latest["current"], snapshot["current"])
        else { return nil }
        for entry in before {
            let command = entry.body
            guard command["device_id"].string == device, let prior = command["sequence"].int, prior < sequence
            else { return nil }
            if command["kind"] == "undo_switch" {
                guard let restore = entry.restore, restore.end <= at, command["target_id"] == target,
                      command["base_cursor"] == stop["base_cursor"] else { return nil }
            } else {
                guard let kind = Action(rawValue: command["kind"].string ?? ""), kind.range,
                      command["target_id"] != target, command["effective"]["mode"] == "range",
                      let end = TrackingTime.parse(command["effective"]["end"]), end <= at else { return nil }
            }
        }
        var fields = stop.object
        fields["predecessor_id"] = nil
        fields["target_id"] = target
        fields["stop_if_unchanged"] = true
        return Entry(body: .object(fields), task: pending[index].task, restore: nil)
    }

    public mutating func rejectPending(against latest: JSON? = nil) {
        let stop = independentStop(against: latest ?? snapshot)
        rejected.append(contentsOf: pending.map(\.body).filter { $0["operation_id"] != stop?.body["operation_id"] })
        reviewed = false
        pending = stop.map { [$0] } ?? []
        undo = nil
        timeline = TrackingTimeline(snapshot: snapshot, pending: pending)
    }

    /// Accept only a matching receipt. Network errors, absent receipts and out-of-order
    /// responses must not accidentally remove a later entry or roll back confirmed state.
    @discardableResult
    public mutating func accept(_ value: JSON, acknowledging id: String? = nil, wall: Date = .now) throws -> Bool {
        guard value["protocol"] == "activity-online-v1", value["full_snapshot"] == true,
              let cursor = value["cursor"].int, let server = TrackingTime.parse(value["server_at"]),
              case .array = value["records"] else { throw TrackingError("Incompatible Activity Tracking server.") }
        let newer = cursor > (snapshot["cursor"].int ?? -1) ||
            (cursor == snapshot["cursor"].int && server >= (TrackingTime.parse(snapshot["server_at"]) ?? .distantPast))
        if let id {
            let ack = value["acknowledgement"]
            guard ack["operation_id"].string == id, first?["operation_id"].string == id,
                  let result = ack["outcome"].string else { throw TrackingError("Missing activity acknowledgement.") }
            switch result {
            case "applied", "superseded":
                pending.removeFirst()
                if result == "superseded", undo?.id == id { undo = nil }
            case "conflict": rejectPending(against: newer ? value : snapshot)
            default: throw TrackingError("Unknown activity acknowledgement. Saved changes will retry.")
            }
        }
        if newer {
            snapshot = value
            calibration = ["server_at": value["server_at"], "offset_ms": .int(Int((1000 * server.timeIntervalSince(wall)).rounded()))]
        }
        timeline = TrackingTimeline(snapshot: snapshot, pending: pending)
        if timeline.current == nil { focusing = false }
        if undoID == nil { undo = nil }
        let latest = Set(snapshot["operation_outcomes"].object.compactMap { id, result in
            result["device_id"].string == device && result["outcome"] == "superseded" &&
                result["superseded_by"].string != "assistant" ? id : nil
        })
        let newCorrection = latest.subtracting(superseded ?? []).min()
        if let newCorrection { pendingCorrection = newCorrection }
        else if let pendingCorrection, !latest.contains(pendingCorrection) { self.pendingCorrection = nil }
        superseded = latest
        return newCorrection != nil
    }

    /// An older notice may still be on screen when a newer correction arrives.
    public mutating func dismissCorrection(_ id: String) {
        if pendingCorrection == id { pendingCorrection = nil }
    }

    public enum Action: String, Sendable {
        case start, `switch`, stop, add, edit, delete, undoSwitch = "undo_switch", moveBoundary = "move_boundary"
        var live: Bool { self == .start || self == .switch || self == .stop }
        var range: Bool { self == .add || self == .edit || self == .delete }
    }

    /// Reserve the sequence before sending. A lost reply cannot reuse it for
    /// another command, and an unconfirmed note never enters the offline queue.
    public mutating func currentNoteCommand(activity: JSON, text: String, now: Date) throws -> JSON {
        guard ready, !hasPending, let current = timeline.current, current.id > 0,
              current["task_id"].isNull, TrackingNotesDraft.sameRecording(current, activity) else {
            throw TrackingError(TrackingNotesDraft.Conflict.changed.message)
        }
        let action = max(now, lastAction?.addingTimeInterval(0.001) ?? .distantPast)
        var command = envelope(.edit, id: UUID().uuidString.lowercased(), action: action,
                               effective: ["mode": "range", "at": current["start_at"]])
        command["current_note_only"] = true
        command["target_id"] = current["id"]
        command["target_source"] = timeline.source(current)
        command["target_start_at"] = current["start_at"]
        if text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            command["clear_fields"] = ["note"]
        } else { command["note"] = .string(text) }
        sequence += 1
        lastAction = action
        return command
    }

    public static func noteApplied(_ command: JSON, response: JSON) -> Bool {
        let ack = response["acknowledgement"]
        let current = response["current"]
        return ack["operation_id"] == command["operation_id"] && ack["outcome"] == "applied" &&
            current["id"] == command["target_id"] && current["end_at"].isNull &&
            current["start_at"] == command["target_start_at"] && current["task_id"].isNull &&
            current["note"] == command["note"]
    }

    private func envelope(_ kind: Action, id: String, action: Date, effective: JSON) -> JSON {
        ["operation_id": .string(id), "sequence": .int(sequence + 1), "device_id": .string(device),
         "kind": .string(kind.rawValue), "base_cursor": snapshot["cursor"], "calibration": calibration,
         "action_at": TrackingTime.stamp(action), "effective": effective]
    }

    /// Fields are the captured selection. Never resolve a delayed "start" against a
    /// potentially different plan when the phone later reconnects.
    @discardableResult
    public mutating func append(_ action: Action, now: Date, target: JSON? = nil, start: Date? = nil,
                                end: Date? = nil, fields: JSON = [:], task: JSON? = nil,
                                operation: UUID = UUID()) throws -> String {
        guard ready else { throw TrackingError("Connect and sync Activity Tracking first.") }
        try TrackingSelection.validate(fields)
        let current = timeline.current
        let quick = !fields["quick_tracking_id"].isNull
        let quickStop = quick && action == .stop
        guard !action.live || (((action == .start) == (current == nil) || quickStop) && target == current),
              (action != .edit && action != .delete && action != .moveBoundary) ||
                (target.map { timeline.records.contains($0) } == true)
        else { throw TrackingError("Activity changed. Review the updated record.") }
        guard fields["name"].string?.count ?? 0 <= 500 else { throw TrackingError("Use at most 500 characters for the name.") }
        for key in ["task_type_id", "task_id", "planned_block_id"] {
            if let id = fields[key].int, id <= 0 { throw TrackingError("Sync the selected item before tracking it.") }
        }
        if action == .switch, fields["task_type_id"].isNull, fields["task_type_path"].isNull,
           fields["task_id"].isNull, (fields["name"].string ?? "").isEmpty {
            throw TrackingError("Choose a Task Type or enter an activity name.")
        }

        let op = operation.uuidString.lowercased()
        guard !hasOperation(op) else { throw TrackingError("This change was already recorded. Check Change History.") }
        let latest = action.live ? timeline.records.compactMap {
            TrackingTime.parse($0["end_at"]) ?? TrackingTime.parse($0["start_at"])
        }.max() : nil
        let prior = max(lastAction ?? .distantPast, latest ?? .distantPast)
        let requested = quick ? max(now, TrackingTime.parse(fields["quick_received_at"]) ?? now) : now
        let authorTime = max(requested, prior.addingTimeInterval(0.001))
        let effective = start ?? authorTime
        let oldStart = target.flatMap { TrackingTime.parse($0["start_at"]) }
        let oldEnd = target.flatMap { TrackingTime.parse($0["end_at"]) }
        guard start == nil || effective <= requested else { throw TrackingError("Choose a time no later than now.") }
        if action == .start, start != nil, snapshot["start_history_ready"] != true {
            throw TrackingError("Update the server to start tracking from an earlier time.")
        }
        if (action == .stop && !quickStop) || (action == .switch && snapshot["switch_history_ready"] != true) {
            guard let oldStart, effective >= oldStart else { throw TrackingError("Choose a time after tracking started.") }
        }
        if action.range {
            let runningEdit = action == .edit && target == current && end == nil
            if !runningEdit {
                guard let end, effective < end, end <= requested,
                      action == .add || oldEnd != nil else { throw TrackingError("Choose a past interval with a positive duration.") }
            }
            if action == .delete {
                guard start == oldStart, end == oldEnd else { throw TrackingError("Delete the complete recorded interval.") }
            } else if timeline.records.contains(where: {
                $0.id != target?.id && TrackingTime.overlaps($0, start: effective, end: end ?? .distantFuture)
            }) {
                throw TrackingError("This overlaps recorded time. Adjust the other record first.")
            }
        }

        var time: JSON = ["mode": action.range ? "range" : "instant",
                          "at": oldStart == effective ? target?["start_at"] ?? .null : TrackingTime.stamp(effective)]
        if let end {
            time["end"] = end == oldEnd ? target?["end_at"] ?? .null : TrackingTime.stamp(end)
        }
        var command = envelope(action, id: op, action: authorTime, effective: time)
        for key in ["task_type_id", "task_type_path", "task_id", "planned_block_id", "name", "note",
                    "clear_fields", "assistant_proposal_id", "quick_tracking_id"] {
            if let value = fields.object[key] { command[key] = value }
        }
        if action.live || quick { command["selection_snapshot"] = true }
        if action.live, let predecessor = pending.last(where: {
            guard let kind = $0.body["kind"].string, let action = Action(rawValue: kind) else { return false }
            return action.live || action == .undoSwitch
        }) {
            command["predecessor_id"] = predecessor.body["operation_id"]
        } else if let target {
            // Temporary fragment IDs are local. A correction to pending time is
            // identified by its source operation and observed start on the server.
            if !action.range || target.id > 0 { command["target_id"] = target["id"] }
            if action.range {
                command["target_source"] = timeline.source(target)
                command["target_start_at"] = target["start_at"]
            }
        }

        var restore: Restore?
        if action == .undoSwitch {
            guard let id = undoID, let undo else { throw TrackingError("Activity changed. Undo is no longer available.") }
            command["undo_operation_id"] = .string(id)
            restore = undo.restore
        }
        let before = timeline
        sequence += 1
        lastAction = authorTime
        pending.append(Entry(body: command, task: task, restore: restore))
        timeline = TrackingTimeline(snapshot: snapshot, pending: pending)
        if action.live || action == .undoSwitch { undo = nil }
        if action == .stop { focusing = false }
        onlineUndo = nil
        if (action == .switch && snapshot["switch_history_ready"] == true)
            || (action == .start && start != nil) || !fields["quick_tracking_id"].isNull {
            let from = min(oldStart ?? effective, effective)
            let until = end ?? Date.distantFuture
            let affected = before.records.filter { TrackingTime.overlaps($0, start: from, end: until) }
            let lower = min(from, affected.compactMap { TrackingTime.parse($0["start_at"]) }.min() ?? from)
            let sources = Dictionary(affected.map { (String($0.id), before.source($0)) }, uniquingKeysWith: { first, _ in first })
            undo = Undo(id: op, restore: Restore(start: lower, end: until, records: affected, sources: sources),
                        fingerprint: timeline.fingerprint(from: lower, until: until))
        }
        return op
    }
}
