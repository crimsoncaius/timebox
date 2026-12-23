import Foundation
import TimeboxCore

struct QuickAttempt: Codable {
    let id: String
    let endpoint: String
    var report: JSON
    var request: JSON?
    var result: JSON?
    var uploaded = 0
    var window = 900
    // Local delivery state stays outside the strict FailureReport wire format.
    var dismissed: Bool?

    init(endpoint: String, device: String, date: Date, command: String?) {
        id = UUID().uuidString.lowercased()
        self.endpoint = endpoint
        report = ["id": .string(id), "device_id": .string(device), "revision": 1,
                  "occurred_at": TrackingTime.stamp(date), "command": command.map(JSON.string) ?? .null,
                  "stage": "capture", "status": "uncertain", "retryable": false, "request_ids": [],
                  "reason": "Checking this command.", "history": []]
    }

    var revision: Int { report["revision"].int ?? 0 }
    var requestIDs: [String] { report["request_ids"].array.compactMap(\.string) }
    var pending: Bool { report["status"] == "failed" || report["status"] == "uncertain" }

    /// A new utterance has its own clock and interpretation. Keep earlier
    /// request IDs so a late receipt still prevents recording twice.
    mutating func replace(command: String?, at date: Date) {
        var history = report["history"].array
        if history.last?["command"] != report["command"] || history.last?["reason"] != report["reason"] {
            history.append(["at": report["occurred_at"], "command": report["command"], "reason": report["reason"]])
            report["history"] = .array(history)
        }
        report["command"] = command.map(JSON.string) ?? .null
        report["occurred_at"] = TrackingTime.stamp(date)
        request = nil
        result = nil
        mark("uncertain", reason: "Checking this command.", stage: "capture")
    }

    mutating func dismiss() {
        dismissed = true
        report["revision"] = .int(revision + 1)
        report["retryable"] = false
    }

    /// A second installation may have dismissed the command or the server
    /// may have found a receipt after the first connection was interrupted.
    func matchesRetry(_ shared: JSON) -> Bool {
        shared["id"].string == id && shared["device_id"] == report["device_id"] &&
            shared["revision"].int == revision && shared["request_ids"] == report["request_ids"] &&
            shared["command"] == report["command"] && shared["status"] == "failed" &&
            shared["retryable"] == true && shared["dismissed"] == false &&
            (shared["retry_window_seconds"].int ?? 0) > 0
    }

    mutating func noChange(_ result: JSON) {
        let reason = result["message"].string ?? "No tracking change requested."
        let information = result["assistant"] == true || result["clarification"] == true ||
            result["habit_result"]["status"] == "noop" || reason == "No tracking change requested."
        mark(information ? "information" : "failed", reason: reason, stage: "interpretation")
    }

    mutating func mark(_ status: String, reason: String, stage: String, retryable: Bool = false,
                       history: Bool = false) {
        let message = String(reason.unicodeScalars.prefix(1000))
        if !history, report["status"].string == status, report["stage"].string == stage,
           report["reason"].string == message, report["retryable"].bool == retryable { return }
        report["revision"] = .int(revision + 1)
        report["stage"] = .string(stage)
        report["status"] = .string(status)
        report["retryable"] = .bool(retryable)
        report["reason"] = .string(message)
        if history {
            let event: JSON = ["at": TrackingTime.stamp(.now), "command": report["command"], "reason": report["reason"]]
            report["history"] = .array(report["history"].array + [event])
        }
    }

    mutating func prepare(current: JSON?, quickHabits: Bool = false, owner: JSON? = nil) -> JSON {
        if let request { return request }
        let key = UUID().uuidString.lowercased()
        var body: JSON = ["request_id": .string(key), "attempt_id": .string(id),
                          "device_id": report["device_id"], "reference_at": report["occurred_at"],
                          "message": report["command"], "source": "app", "ambient_v1": true, "allow_assistant": true]
        if current == nil, let owner { body["quick_owner_v1"] = owner }
        if quickHabits { body["quick_habits_v1"] = true }
        if let current {
            body["current"] = ["task_type_id": current["task_type_id"], "name": current["name"]]
        }
        request = body
        report["request_ids"] = .array(report["request_ids"].array + [.string(key)])
        return body
    }

    func eligible(origin: String, device: String, now: Date, zone: TimeZone,
                  hasOperation: (String) -> Bool) -> Bool {
        guard dismissed != true, endpoint == origin, report["device_id"].string == device, report["status"] == "failed",
              report["retryable"] == true, report["command"].string?.isEmpty == false,
              let date = TrackingTime.parse(report["occurred_at"]),
              !requestIDs.contains(where: hasOperation) else { return false }
        return QuickDecision.withinWindow(date, now: now, timeZone: zone, seconds: window)
    }
}

struct QuickPreview {
    let attempt: String
    let decision: QuickDecision
    let result: JSON
    let records: [JSON]
    let zone: TimeZone
    var retry = false
}

actor QuickReply {
    private var value: JSON?
    func accept(_ kind: String, _ data: JSON) throws {
        guard kind == "quick", value == nil else { throw PhonePlanError.invalid }
        value = data
    }
    func result() throws -> JSON {
        guard let value else { throw PhonePlanError.failed }
        return value
    }
}
