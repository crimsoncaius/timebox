import Foundation
import Observation
import TimeboxCore

@MainActor @Observable
final class DayAssistant {
    var answerVisit: DayAnswerVisit?
    let planner: PlannerStore
    var onReply: ((String, JSON) -> Void)?
    var onDismiss: (() -> Void)?
    var canSend: (() -> Bool)?
    var onResultChange: ((String, JSON) -> Void)?
    private(set) var range: DayAssistantRange?
    private(set) var runID: String?
    private(set) var result: JSON?
    private(set) var loading = false
    private(set) var questionReady = false
    private(set) var undoing = false
    private(set) var problem: String?
    private(set) var preview: JSON?
    private(set) var landing: Landing?
    private(set) var trackingArrival: (id: String, started: Date)?
    private(set) var highlights = Set<String>()
    @ObservationIgnored private var highlightTimer: DayArrivalTimer?
    private var highlightTask: Task<Void, Never>?

    struct Landing: Equatable {
        let id = UUID()
        let instant: Date
    }

    init(planner: PlannerStore) { self.planner = planner }

    var axis: DayAxis { DayAxis(clock: planner.clock) }
    var arrivals: [DayArrival] {
        guard let result, result["status"] == "recorded" else { return [] }
        return result["block_targets"].array.compactMap { DayArrival($0, axis: axis) }
    }

    private var cached: JSON? {
        guard let range else { return nil }
        return planner.days.first { $0["date"].string == range.key }
    }

    var plans: [DayItem] {
        guard let range else { return [] }
        let rows = (cached ?? preview)?["time_blocks"].array ?? []
        return rows.compactMap { row in
            guard row["lane"] == "planned" else { return nil }
            return DayItem.planned(row, on: range.date, axis: axis,
                                   grid: cached != nil && !planner.onlineBlocks.contains(row.id))
        }
    }

    var conflict: DayItem? { range?.conflict(plans, axis: axis) }
    var alternative: DayAssistantRange? { range?.nextFree(plans, axis: axis) }

    var valid: Bool { range?.isValid(on: axis) == true }

    var canRespond: Bool { questionReady && (canSend?() ?? true) }
    var canReply: Bool { canRespond && !loading && valid && onReply != nil && (cached != nil || preview != nil) }

    func receive(kind: String, data: JSON, runID: String) {
        guard UUID(uuidString: runID) != nil,
              data["run_id"].isNull || data["run_id"].string == runID else { return }
        switch kind {
        case "text_delta", "ask_user":
            let question = kind == "ask_user" ? data : data["ask_user"]
            guard question["kind"] == "time_range", let draft = DayAssistantRange(question["draft"], axis: axis) else { return }
            if self.runID == runID && range != nil { return }
            cancel()
            self.runID = runID
            range = draft
            questionReady = kind == "ask_user"
        case "completed":
            if self.runID == runID && range != nil { questionReady = true }
        case "answer_reset", "cancelled", "canceled", "error", "failed", "stopped":
            if self.runID == runID && result == nil { cancel() }
        case "tracking_result":
            guard ["recorded", "not_recorded", "undone"].contains(data["status"].string) else { return }
            if self.runID == runID, result?["status"] == "undone" { return }
            cancel()
            self.runID = runID
            result = data
            if data["status"] != "not_recorded" {
                let targets = arrivals
                if data["status"] == "recorded", data["action"] == "start" || data["action"] == "switch",
                   let target = targets.first {
                    trackingArrival = (target.id, Date())
                }
                Task {
                    await planner.refresh()
                    await planner.tracking?.refresh()
                    if self.runID == runID && result == data {
                        highlight(Set(targets.map(\.id)))
                    }
                }
            }
        default: break
        }
    }

    func load() async {
        guard let range, let runID, cached == nil else { return }
        loading = true
        problem = nil
        defer { if self.runID == runID { loading = false } }
        do {
            let day = try await planner.request(.get, "days/\(range.key)")
            guard self.runID == runID, !Task.isCancelled else { return }
            preview = day
        } catch {
            if self.runID == runID && !Task.isCancelled { problem = DayIssue.explain(error) }
        }
    }

    func change(_ draft: DayAssistantRange) {
        guard range?.key == draft.key, range?.name == draft.name else { return }
        range = draft
    }

    func schedule() {
        guard let range, canReply, conflict == nil, let onReply else { return }
        onReply(range.answer, range.payload)
        guard self.range == range else { return }
        self.range = nil
        preview = nil
        landing = nil
    }

    /// Only restore after a definite failure before the server admitted this reply.
    func restore(_ draft: DayAssistantRange, for question: String) {
        guard runID == question, range == nil, result == nil else { return }
        range = draft
        questionReady = true
    }

    func dismissQuestion() {
        guard range != nil else { return }
        if !canRespond { cancel(); return }
        onDismiss?()
        cancel()
    }

    func cancel() {
        runID = nil
        range = nil
        result = nil
        preview = nil
        problem = nil
        loading = false
        questionReady = false
        landing = nil
        trackingArrival = nil
        highlights = []
        highlightTimer = nil
        highlightTask?.cancel()
    }

    func visit(_ date: Date, target: String? = nil) {
        landing = Landing(instant: date)
        if let target { highlight([target]) }
    }

    func consume(_ arrival: Landing) {
        if landing == arrival { landing = nil }
    }

    private func highlight(_ ids: Set<String>) {
        highlights = ids
        highlightTimer = ids.isEmpty ? nil : DayArrivalTimer()
        scheduleExpiry()
    }

    func holdArrival(_ pressed: Bool) {
        guard highlightTimer != nil else { return }
        highlightTimer?.hold(pressed)
        scheduleExpiry()
    }

    private func scheduleExpiry() {
        highlightTask?.cancel()
        guard let expiry = highlightTimer?.expiry else { return }
        highlightTask = Task { [weak self] in
            do { try await Task.sleep(until: expiry, clock: .continuous) } catch { return }
            guard !Task.isCancelled else { return }
            self?.trackingArrival = nil
            self?.highlights = []
            self?.highlightTimer = nil
        }
    }

    /// A lost reply is resolved by querying the original run, never by resubmitting its instruction.
    @discardableResult
    func recover(runID: String) async throws -> JSON? {
        guard UUID(uuidString: runID) != nil else { throw DayIssue("This run is unavailable.") }
        let before = self.runID
        let value = try await planner.request(.get, "assistant/tracking-results/\(runID)")
        guard !Task.isCancelled, self.runID == before, value["status"] != "pending" else { return nil }
        guard value["run_id"].isNull || value["run_id"].string == runID,
              ["recorded", "not_recorded", "undone"].contains(value["status"].string) else {
            throw AssistantFailure.invalid
        }
        if before == runID, result?["status"] == "undone" { return result }
        // An interrupted read can return the generic "not_recorded" probe.
        // It authorizes a retry but is not a Day change to announce.
        if value["status"] != "not_recorded" || value["action"] == "day" {
            receive(kind: "tracking_result", data: value, runID: runID)
        }
        return value
    }

    func undo() async {
        guard let runID, let result, result["status"] == "recorded",
              result["undo_available"] == true, !undoing else { return }
        undoing = true
        problem = nil
        defer { undoing = false }
        do {
            // Only the server can validate the inverse against current plans, Task versions
            // and the Activity journal. There is no local reconstruction on failure.
            let answer = try await planner.request(.post, "assistant/runs/\(runID)/undo", body: [:])
            guard self.runID == runID else { return }
            guard answer["status"] == "undone", answer["run_id"].isNull || answer["run_id"].string == runID else {
                throw DayIssue("Undo could not be verified.")
            }
            receive(kind: "tracking_result", data: answer, runID: runID)
            onResultChange?(runID, answer)
        } catch {
            guard self.runID == runID else { return }
            if (error as? HTTPFailure)?.status == 409 {
                self.result?["undo_available"] = false
                if let updated = self.result { onResultChange?(runID, updated) }
            } else if let recovered = try? await recover(runID: runID), recovered["status"] == "undone" {
                onResultChange?(runID, recovered)
                return
            }
            if self.runID == runID { problem = DayIssue.explain(error) }
        }
    }
}
