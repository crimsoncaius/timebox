import Foundation

public enum AssistantFailure: LocalizedError {
    case interrupted, expired, invalid, busy, receipt
    public var errorDescription: String? {
        switch self {
        case .interrupted: "The reply was interrupted. Reopen the saved conversation to check its status."
        case .expired: "This conversation has ended. Start a new one to continue."
        case .invalid: "Couldn’t verify this response. Check the saved conversation."
        case .busy: "Wait for your previous change to finish."
        case .receipt: "Couldn’t acknowledge the previous answer. Check your connection, then send your reply again."
        }
    }
}

public enum ReviewFamily: String, Sendable {
    case task, planning, domain
    public var path: String { rawValue + "-proposals" }
}

public struct AssistantReview: Identifiable, Sendable {
    public let family: ReviewFamily
    public let proposal: JSON
    public let result: JSON
    public var id: String { proposal["proposal_id"].string ?? "" }
    public var operation: String? { proposal["operation_id"].string }
    public init(family: ReviewFamily, proposal: JSON, result: JSON = .null, conversation: String, run: String) throws {
        self.family = family
        self.proposal = proposal
        self.result = result
        let key = family == .domain ? "run_id" : "originating_run_id"
        guard UUID(uuidString: id) != nil, proposal["schema_version"] == 1,
              proposal["conversation_id"].string == conversation, proposal[key].string == run,
              result.isNull || result["proposal_id"].string == id else { throw AssistantFailure.invalid }
        switch family {
        case .task:
            guard UUID(uuidString: operation ?? "") != nil, proposal["revision"] == 1,
                  (1...25).contains(proposal["review_targets"].array.count),
                  result.isNull || result["operation_id"].string == operation else { throw AssistantFailure.invalid }
        case .planning:
            guard proposal["title"].string != nil, !proposal["details"].array.isEmpty else { throw AssistantFailure.invalid }
        case .domain:
            guard ["setting", "habit_ticks", "time_goal", "workout"].contains(proposal["kind"].string ?? ""),
                  !proposal["changes"].array.isEmpty else { throw AssistantFailure.invalid }
        }
    }
}

public struct AssistantExchange: Identifiable, Sendable {
    public let id: String
    public let question: String
    public private(set) var owner: String
    public private(set) var answer = ""
    public private(set) var status = "running"
    public private(set) var problem: String?
    public private(set) var ask: JSON = .null
    public private(set) var cards: [JSON] = []
    public private(set) var reviews: [AssistantReview] = []
    public private(set) var steps: [JSON] = []
    public private(set) var savedSteps: [String] = []
    public private(set) var tracking: JSON = .null
    public private(set) var trackingStatus: String?
    public private(set) var result: JSON = .null
    public private(set) var navigation: JSON = .null
    public private(set) var handoff: String?
    public private(set) var reviewLater: Bool
    public private(set) var sequence = 0
    public private(set) var historical = false

    public init(id: String, conversation: String, question: String, reviewLater: Bool) {
        self.id = id
        owner = conversation
        self.question = question
        self.reviewLater = reviewLater
    }

    public init(saved row: JSON, conversation: String) throws {
        guard let id = row["run_id"].string, UUID(uuidString: id) != nil,
              let status = row["status"].string else { throw AssistantFailure.invalid }
        self.init(id: id, conversation: conversation, question: row["question"].string ?? "",
                  reviewLater: row["tracking_mode"] == "review_later")
        savedSteps = row["steps"].array.compactMap(\.string)
        historical = true
        self.status = status
        problem = row["error"].string
        answer = row["answer"].string ?? ""
        ask = row["ask_user"]
        handoff = row["conversation_id"].string
        cards = row["cards"].array.compactMap(Self.historyCard)
        tracking = row["tracking_proposal"]
        trackingStatus = row["tracking_proposal_status"].string
        result = row["tracking_result"]
        for item in row["task_proposals"].array {
            reviews.append(try AssistantReview(family: .task, proposal: item["review"], result: item["result"],
                                               conversation: conversation, run: id))
        }
        if !row["planning_proposal"].isNull {
            let item = row["planning_proposal"]
            reviews.append(try AssistantReview(family: .planning, proposal: item["review"], result: item["result"],
                                               conversation: conversation, run: id))
        }
        for item in row["domain_proposals"].array {
            reviews.append(try AssistantReview(family: .domain, proposal: item, result: item,
                                               conversation: conversation, run: id))
        }
    }

    /// The original plan cards used wall-clock minutes in the saved reporting
    /// zone. Reconstruct those instants without consulting today's planner.
    private static func historyCard(_ card: JSON) -> JSON? {
        guard card["schema_version"] == 1 else { return card }
        guard let zone = card["reporting_timezone"].string.flatMap(TimeZone.init(identifier:)),
              case let .array(rows) = card["planned_blocks"] else { return nil }
        let axis = DayAxis(clock: ReportingClock(timeZone: zone))
        guard let day = axis.calendarDate(card["date"].string) else { return nil }
        var blocks = [JSON]()
        for row in rows {
            guard let start = row["start_minute"].int, let end = row["end_minute"].int,
                  0 <= start, start < end, end <= 1440 else { return nil }
            blocks.append(row.merging(["lane": "planned", "running": false,
                                       "start_at": TrackingTime.stamp(axis.gridTime(start, on: day)),
                                       "end_at": TrackingTime.stamp(axis.gridTime(end, on: day)),
                                       "minutes_in_date": .int(end - start)]))
        }
        return card.merging(["blocks": .array(blocks)])
    }

    public mutating func interrupt(_ message: String?, stopped: Bool = false, rejected: Bool = false) {
        guard status == "running" else { return }
        if rejected && sequence == 0 { reviewLater = false }
        status = stopped ? "stopped" : "interrupted"
        problem = message
    }

    public mutating func recoverResult(_ value: JSON) throws {
        guard reviewLater, ["recorded", "not_recorded", "undone"].contains(value["status"].string ?? ""),
              value["run_id"].isNull || value["run_id"].string == id else { throw AssistantFailure.invalid }
        if result["status"] == "undone", value["status"] != "undone" { throw AssistantFailure.invalid }
        if value["action"] == "day" && (value["status"] == "recorded" || value["status"] == "undone") {
            // Day commits the attempt and its receipt together. A lost terminal
            // event must not leave a verified save displayed as interrupted.
            if status == "interrupted" || status == "stopped" { status = "completed"; problem = nil }
            if value["status"] == "undone" { answer = "" }
        }
        result = value
    }

    /// A missing sequence number may hide a retraction or tool result. Stop consuming the
    /// attempt and re-read its transcript instead of enabling an incomplete proposal.
    public mutating func receive(kind: String, data: JSON) throws {
        guard data["run_id"].string == id, data["sequence"].int == sequence + 1, status == "running",
              (kind == "started") == (sequence == 0) else { throw AssistantFailure.interrupted }
        sequence += 1
        switch kind {
        case "started": break
        case "text_delta":
            guard let delta = data["text"].string else { throw AssistantFailure.invalid }
            answer += delta
            if !data["ask_user"].isNull { ask = data["ask_user"] }
        case "answer_reset":
            answer = ""
            ask = .null
            cards = []
        case "tool_started": steps.append(data)
        case "tool_completed":
            if let index = steps.firstIndex(where: { $0["step_id"] == data["step_id"] && $0["ok"].isNull }) {
                if data["ok"].bool == nil { steps.remove(at: index) }
                else { steps[index]["ok"] = data["ok"] }
            }
        case "task_card", "plan_card":
            if data["schema_version"] == 1 { return }
            guard answer.isEmpty, cards.count < 3, let key = data["snapshot_id"].string,
                  !cards.contains(where: { $0["snapshot_id"].string == key }) else { throw AssistantFailure.invalid }
            cards.append(data)
        case "task_proposal", "planning_proposal", "domain_proposal":
            guard reviews.isEmpty, (tracking.isNull || kind == "task_proposal"), cards.isEmpty, answer.isEmpty,
                  let family = ReviewFamily(rawValue: String(kind.dropLast("_proposal".count))) else { throw AssistantFailure.invalid }
            reviews.append(try AssistantReview(family: family, proposal: data, conversation: owner, run: id))
        case "tracking_proposal":
            guard tracking.isNull, reviews.allSatisfy({ $0.family == .task }), cards.isEmpty, answer.isEmpty else {
                throw AssistantFailure.invalid
            }
            tracking = data
        case "tracking_result":
            guard reviewLater, result.isNull, data["status"] == "recorded" || data["status"] == "not_recorded" else {
                throw AssistantFailure.invalid
            }
            result = data
        case "navigation": navigation = data
        case "handoff":
            guard let target = data["conversation_id"].string, UUID(uuidString: target) != nil,
                  target != owner, handoff == nil else { throw AssistantFailure.invalid }
            handoff = target
            owner = target
        case "confirmation_required": reviewLater = false
        case "completed":
            guard !answer.isEmpty || !ask.isNull || !cards.isEmpty || !reviews.isEmpty || !tracking.isNull ||
                  !result.isNull || !navigation.isNull || handoff != nil else { throw AssistantFailure.interrupted }
            status = "completed"
        case "failed": interrupt(data["message"].string ?? "The Assistant couldn’t respond.")
        case "stopped": interrupt(nil, stopped: true)
        default: throw AssistantFailure.invalid
        }
    }
}
