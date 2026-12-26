import Foundation
import Observation
import TimeboxCore

/// An Assistant confirmation has different replay rules from a planner command.
/// Save its identity before sending, then query the server after an interrupted request.
@MainActor @Observable
final class ProposalDecisions {
    let planner: PlannerStore
    let tracking: TrackingStore
    @ObservationIgnored weak var workouts: WorkoutStore?
    private(set) var busy = false
    private(set) var pointer: JSON = .null
    private(set) var results: [String: JSON] = [:]
    private(set) var replacements: [String: AssistantReview] = [:]
    private(set) var details: [String: JSON] = [:]
    private var pausedCreations = Set<String>()
    private var storageError = false
    var issue: String?
    var pending: Bool { !pointer.isNull || storageError }
    private let slot = "assistant-confirmation.v1"

    init(planner: PlannerStore, tracking: TrackingStore) {
        self.planner = planner
        self.tracking = tracking
        // A SwiftUI view can construct a temporary initial value for an existing @State.
        if planner.decisions == nil { planner.decisions = self }
        do {
            if let saved = try planner.storage.read(slot) { pointer = try JSONDecoder().decode(JSON.self, from: saved) }
        } catch {
            storageError = true
            issue = "Couldn’t read the previous confirmation. Unlock this iPhone and reopen the app."
        }
    }

    func restore(_ transcript: [AssistantExchange]) {
        pausedCreations.removeAll()
        for review in transcript.flatMap(\.reviews) {
            replacements[review.id] = nil
            details[review.id] = nil
            if review.proposal["applier"] != "device" {
                results[review.id] = review.result.isNull ? nil : review.result
            }
        }
    }

    func current(_ review: AssistantReview) -> AssistantReview {
        var item = review
        var seen = Set<String>()
        while let next = replacements[item.id], seen.insert(item.id).inserted { item = next }
        return item
    }

    private func status(_ review: AssistantReview) -> String? {
        let result = results[review.id] ?? review.result
        if let status = result["status"].string { return status }
        // A streamed Task draft becomes pending only when its source completes.
        return review.proposal["status"] == "draft" ? "pending" : review.proposal["status"].string
    }

    /// Called after stream identity and sequence checks. Only completed earlier
    /// turns owned by this conversation can have an actionable review.
    func receive(_ kind: String, data: JSON, exchanges: [AssistantExchange]) {
        guard let last = exchanges.last else { return }
        func previous(_ family: ReviewFamily) -> [AssistantReview] {
            exchanges.dropLast().filter { $0.owner == last.owner && $0.status == "completed" }
                .flatMap(\.reviews).filter { $0.family == family }.map { current($0) }
        }
        switch kind {
        case "started":
            // begin() suspends creation-only Task reviews. For Ambient the
            // server reports an exception once it has routed the request.
            pausedCreations.removeAll()
            for review in previous(.task) where status(review) == "pending" {
                let targets = review.proposal["review_targets"].array
                guard targets.contains(where: { $0["kind"] == "ordinary" }),
                      targets.allSatisfy({ $0["before"].isNull && $0["transitions"].array.isEmpty }) else { continue }
                results[review.id, default: review.result]["status"] = "suspended"
                pausedCreations.insert(review.id)
            }
        case "text_delta":
            guard let id = data["dismissed_proposal_id"].string,
                  let review = previous(.domain).first(where: { $0.id == id }),
                  review.proposal["applier"] == "server", status(review) == "pending" else { return }
            results[id, default: review.result]["status"] = "dismissed"
        case "completed", "handoff":
            if kind == "handoff" || data["preserve_task_drafts"] == true {
                // A proposal already suspended before this run still needs Keep.
                for id in pausedCreations where results[id]?["status"] == "suspended" {
                    results[id]?["status"] = "pending"
                }
            }
            pausedCreations.removeAll()
            if kind == "completed", last.reviews.contains(where: { $0.family == .task }) {
                for review in previous(.task) where ["pending", "suspended"].contains(status(review) ?? "") {
                    results[review.id, default: review.result]["status"] = "replaced"
                }
            }
        default: break
        }
    }

    private func save(_ record: JSON) throws {
        if record.isNull { try planner.storage.remove(slot) }
        else { try planner.storage.write(JSONEncoder().encode(record), for: slot) }
        pointer = record
    }

    private func call(_ path: String, _ body: JSON? = nil) async throws -> JSON {
        let request = try TimeboxRequest(body == nil ? .get : .post, "assistant/" + path,
                                         body: body.map { try JSONEncoder().encode($0) })
        let data = try await planner.account.data(request)
        guard data.count <= 256 * 1024 else { throw AssistantFailure.invalid }
        return try JSONDecoder().decode(JSON.self, from: data)
    }

    private func taskStatus(id: String, operation: String, submission: JSON = .null) async throws -> JSON {
        let query: JSON = ["operations": [["operation_id": .string(operation), "submission_id": submission]]]
        let response = try await call("task-operations/status", query)
        guard let item = response["operations"].array.first, response["operations"].array.count == 1,
              item["operation_id"].string == operation, item["proposal_id"].string == id,
              submission.isNull || item["submission"]["submission_id"] == submission else { throw AssistantFailure.interrupted }
        return item
    }

    func recover() async { await recover(retry: false) }
    func repeatSubmission() async { await recover(retry: true) }

    private func recover(retry: Bool) async {
        guard !busy, !pointer.isNull else { return }
        busy = true
        defer { busy = false }
        do {
            guard let id = pointer["proposal_id"].string, UUID(uuidString: id) != nil,
                  let family = ReviewFamily(rawValue: pointer["family"].string ?? "") else { throw AssistantFailure.invalid }
            let response: JSON
            if family == .task {
                guard let op = pointer["operation_id"].string else { throw AssistantFailure.invalid }
                response = try await taskStatus(id: id, operation: op, submission: pointer["submission_id"])
                if !pointer["submission_id"].isNull && !terminal(response) {
                    guard retry, response["submission"]["state"] == "not_seen" else {
                        issue = "The server hasn’t confirmed this submission. Check again before repeating it."
                        return
                    }
                    let review = try await call("task-proposals/" + id)
                    let original = pointer["original"].string ?? op
                    guard review["proposal_id"].string == id, review["operation_id"].string == original,
                          !pointer["original"].isNull || (review["status"] == "pending" &&
                              !review["source_completed_at"].isNull &&
                              (pointer["content_hash"].isNull || pointer["content_hash"] == review["content_hash"]))
                    else { throw AssistantFailure.invalid }
                    try await submitSaved(id)
                    return
                }
            } else { response = try await call(family.path + "/" + id) }
            if retry, response["proposal_id"].string == id, response["status"] == "pending",
               pointer["submission_id"].isNull {
                try await submitSaved(id)
                return
            }
            try await finish(response, id: id)
        } catch { issue = AssistantSession.message(error) }
    }

    private func terminal(_ response: JSON) -> Bool {
        if !response["receipt"].isNull { return true }
        if ["rolled_back", "rejected"].contains(response["submission"]["state"].string ?? "") { return true }
        return pointer["original"].isNull &&
            ["cancelled", "expired", "stale", "replaced", "invalid"].contains(response["status"].string ?? "")
    }

    private func submitSaved(_ id: String) async throws {
        guard let path = pointer["path"].string else { throw AssistantFailure.invalid }
        let response: JSON
        do {
            response = try await planner.request(.post, "assistant/" + path, body: pointer["body"], allowPendingDecision: true)
        } catch let failure as HTTPFailure {
            guard let refusal = refusal(in: failure, id: id) else { throw failure }
            try await finish(refusal, id: id)
            return
        }
        try await finish(response, id: id)
    }

    /// The server answers a refused Task submission with its saved result. Accept
    /// it only for this exact submission. Any other failure is still uncertain.
    private func refusal(in failure: HTTPFailure, id: String) -> JSON? {
        guard let body = failure.body, body.count <= 256 * 1024,
              let response = try? JSONDecoder().decode(JSON.self, from: body),
              let submission = pointer["submission_id"].string, let operation = pointer["operation_id"].string,
              response["proposal_id"].string == id, response["operation_id"].string == operation,
              response["submission"]["submission_id"].string == submission,
              response["submission"]["operation_id"].string == operation, terminal(response) else { return nil }
        return response
    }

    private func finish(_ response: JSON, id: String) async throws {
        guard response["status"] != "checking", response["proposal_id"].string == id,
              response["status"].string != nil else { throw AssistantFailure.interrupted }
        if let op = pointer["operation_id"].string {
            guard response["operation_id"].string == op else { throw AssistantFailure.invalid }
            if !pointer["submission_id"].isNull {
                guard terminal(response), response["submission"].isNull ||
                        response["submission"]["submission_id"] == pointer["submission_id"] else {
                    throw AssistantFailure.interrupted
                }
            }
        }
        if response["status"] == "applied" || !response["receipt"].isNull {
            // A receipt alone doesn't refresh either durable snapshot. Keep the
            // barrier if the server disappears between confirmation and replay.
            await planner.refresh()
            await tracking.refresh()
            guard planner.ready, planner.issue == nil, !tracking.snapshot.isNull, tracking.issue == nil else {
                throw PlannerFailure.waiting
            }
        }
        if pointer["kind"] == "workout" &&
            (response["status"] == "applied" || response["status"] == "undone" || !response["receipt"].isNull) {
            await workouts?.refresh()
        }
        if let original = pointer["original"].string {
            do { results[id] = try await taskStatus(id: id, operation: original) }
            catch {
                // A refusal is already final. Losing this read must not pause the planner again.
                guard response["receipt"].isNull else { throw error }
                if response["submission"]["reason"] == "undo_conflict" {
                    results[id]?["undo_result"]["status"] = "conflict"
                }
            }
        } else { results[id] = response }
        let refused = response["receipt"].isNull && ["rejected", "rolled_back"].contains(response["submission"]["state"].string ?? "")
        let undoing = !pointer["original"].isNull
        try save(.null)
        // The card explains a refused Undo or a stale review. Otherwise nothing else would.
        if refused, undoing ? results[id]?["undo_result"]["status"] != "conflict" : response["status"] == "pending" {
            issue = undoing ? "Timebox couldn’t undo these changes. Nothing was changed."
                : "Timebox couldn’t save these changes. Nothing was changed."
        } else { issue = nil }
    }

    func perform(_ action: String, _ review: AssistantReview, historical: Bool) async {
        guard !busy, !pending else { return }
        guard review.proposal["applier"] != "device" else {
            issue = "Device settings are read-only in Assistant for signed-in accounts."
            return
        }
        if action == "confirm", let state = status(review), state != "pending" { return }
        busy = true
        defer { busy = false }
        let id = review.id
        let base = review.family.path + "/" + id
        issue = nil
        do {
            if action == "check" {
                results[id] = if let op = review.operation {
                    try await taskStatus(id: id, operation: op)
                } else { try await call(base) }
                return
            }
            if action == "details" {
                try await tracking.flush()
                try await planner.flush()
                let full = try await call(base)
                guard full["content_hash"] == review.proposal["content_hash"],
                      full["proposal_id"].string == id else { throw AssistantFailure.invalid }
                details[id] = full
                if full["status"] != "pending" { results[id] = full }
                return
            }
            try await tracking.flush()
            try await planner.flush()
            if action == "refresh" {
                let fresh = try await call(base + "/refresh", [:])
                guard fresh["supersedes_proposal_id"].string == id, let owner = review.proposal["conversation_id"].string,
                      let run = fresh["originating_run_id"].string else { throw AssistantFailure.invalid }
                replacements[id] = try AssistantReview(family: .task, proposal: fresh, conversation: owner, run: run)
                results[id] = ["status": "replaced"]
                return
            }
            var path = base + "/" + action
            var body: JSON = [:]
            var record: JSON = ["family": .string(review.family.rawValue), "proposal_id": .string(id)]
            if review.proposal["kind"] == "workout" {
                guard workouts?.pending.isEmpty != false else { throw PlannerFailure.waiting }
                record["kind"] = "workout"
            }
            if review.family == .task, let op = review.operation {
                if action == "confirm" {
                    let checked = try await call(base)
                    guard checked["content_hash"] == review.proposal["content_hash"], checked["proposal_id"].string == id,
                          checked["operation_id"].string == op, checked["status"] == "pending",
                          !checked["source_completed_at"].isNull else {
                        results[id] = checked
                        return
                    }
                    let submission = JSON.string(UUID().uuidString.lowercased())
                    record["content_hash"] = checked["content_hash"]
                    body = ["revision": 1, "operation_id": .string(op), "submission_id": submission]
                    record = record.merging(body)
                } else if action == "undo" {
                    let current = try await taskStatus(id: id, operation: op)
                    guard current["undo_result"]["status"] == "available",
                          let undo = current["undo_result"]["operation_id"].string, UUID(uuidString: undo) != nil else {
                        results[id] = current
                        return
                    }
                    path = "task-operations/\(op)/undo"
                    let submission = JSON.string(UUID().uuidString.lowercased())
                    body = ["undo_operation_id": .string(undo), "submission_id": submission]
                    record = record.merging(["operation_id": .string(undo), "original": .string(op), "submission_id": submission])
                } else { record["operation_id"] = .string(op) }
            }
            guard !planner.hasPendingChanges, !tracking.hasPendingChanges else { throw PlannerFailure.waiting }
            record["path"] = .string(path)
            record["body"] = body
            try save(record)
            try await submitSaved(id)
        } catch { issue = AssistantSession.message(error) }
    }
}
