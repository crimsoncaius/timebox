import Foundation
import Observation
import TimeboxCore

@MainActor @Observable
final class VoiceCapture {
    let planner: PlannerStore
    let tracking: TrackingStore
    let recorder = SpeechRecorder()
    var cloud = true {
        didSet { if oldValue != cloud { observeClosure(); recorder.cancel(); personalHints = false } }
    }
    var personalHints = false {
        didSet { if oldValue != personalHints { observeClosure(); recorder.cancel() } }
    }
    struct Handoff: Identifiable {
        let id: String
        let message: String
        let body: JSON
    }
    private(set) var handoffs: [Handoff] = []
    private var attempts = [String: QuickAttempt]()
    private var remote = [JSON]()
    private var operation: Task<Void, Never>?
    private var generation = UUID()
    private var activeID: String?
    private var replacementID: String?
    private var stored = true
    private var refreshing = false
    private(set) var preview: QuickPreview?
    private(set) var steps = [String]()
    struct TypeOffer {
        let requestID: String
        let selected: JSON
        var label: String { selected["name"] == "unspecified" ? "Add type" : "Change type" }
    }
    private struct TypeAttempt {
        let requestID: String
        let type: Int?
        let operationID: String
        var unconfirmed = false
    }
    private var typeAttempt: TypeAttempt?
    private(set) var typeOffer: TypeOffer?
    private(set) var undoID: String?
    private(set) var habitUndoID: String?
    private(set) var status: String?
    private(set) var progress: String?
    private(set) var currentFailure: JSON?
    private(set) var showingRetry = false
    var busy: Bool { operation != nil }
    var hasPendingChanges: Bool {
        !stored || busy || attempts.values.contains { $0.uploaded < $0.revision }
    }
    var canUndo: Bool { (undoID != nil && undoID == tracking.undoID) || habitUndoID != nil }
    var undoLabel: String { habitUndoID != nil ? "Undo habit tick" : "Undo activity change" }
    private var endpoint: String { planner.account.origin.absoluteString }
    private let slot = "quick.attempts.v1"

    init(planner: PlannerStore, tracking: TrackingStore) {
        self.planner = planner
        self.tracking = tracking
        do {
            if let data = try planner.storage.read(slot) {
                attempts = try JSONDecoder().decode([String: QuickAttempt].self, from: data)
            }
        } catch {
            stored = false
            status = "Couldn’t read saved commands. Reopen the planner to retry."
        }
    }

    // Only the instance actually in use should own the close callback.
    // SwiftUI can construct and discard initial values for an existing @State.
    private func observeClosure() {
        planner.account.onDeviceClosed = { [weak self] in
            guard let self else { return }
            self.cancel()
            self.cloud = false
            self.personalHints = false
            self.attempts.removeAll()
            self.remote.removeAll()
            self.handoffs.removeAll()
        }
    }

    func record(automatic: Bool, screen: JSON = .null, onText: @escaping (String) -> Void) {
        observeClosure()
        let visible = (screen["tasks"].array + screen["habits"].array).map { row -> JSON in
            ["title": row["label"]]
        }
        let hints = VoicePolicy.hints(personal: personalHints, records: tracking.records,
                                     types: planner.types, tasks: visible)
        let checkCommand = VoicePolicy.checksCommand(automatic: automatic, screen: screen)
        let retain: ((Data) -> Bool)? = automatic && cloud ? { [weak self] pcm in
            guard let self, self.cloud, self.planner.account.canCapture else { return false }
            return self.planner.localCommands.audio(pcm)
        } : nil
        recorder.start(account: planner.account, cloud: cloud, hints: hints, checkCommand: checkCommand, retainAudio: retain) { [weak self] result in
            guard let self else { return }
            switch result {
            case .success(let text): onText(text)
            case .failure(let error):
                if error.localizedDescription == LocalCommands.recording { status = LocalCommands.recording }
                else if automatic { self.captureFailed(error) }
            }
        }
    }

    func captureFailed(_ error: TrackingError) {
        guard planner.account.canCapture else { return }
        do {
            var entry = try attempt(command: nil)
            entry.mark("failed", reason: error.localizedDescription, stage: "capture", history: true)
            try save(entry)
            currentFailure = entry.report
            replacementID = entry.id
            Task { try? await upload(entry.id) }
        } catch { status = error.localizedDescription }
    }

    func canReplace(_ failure: JSON) -> Bool {
        guard let id = failure["id"].string, let local = attempts[id], activeID != id,
              local.endpoint == endpoint, local.report["device_id"].string == tracking.deviceID,
              local.report["status"] == "failed", local.dismissed != true,
              local.revision == failure["revision"].int else { return false }
        return !local.requestIDs.contains(where: tracking.hasOperation)
    }

    func speakAgain(_ failure: JSON) -> Bool {
        guard !busy, canReplace(failure) else { return false }
        cancel()
        replacementID = failure["id"].string
        return true
    }

    private func attempt(command: String?) throws -> QuickAttempt {
        guard let id = replacementID else {
            return QuickAttempt(endpoint: endpoint, device: tracking.deviceID, date: tracking.now, command: command)
        }
        guard var entry = attempts[id], canReplace(entry.report) else {
            throw TrackingError("Check whether this command was recorded in Day before trying again.")
        }
        entry.replace(command: command, at: tracking.now)
        return entry
    }

    func cancelConfirmation() {
        if !busy, let preview, !preview.retry, var entry = attempts[preview.attempt] {
            entry.mark("information", reason: "Change cancelled.", stage: "recording")
            do {
                try save(entry)
                Task { try? await upload(entry.id) }
            } catch { status = error.localizedDescription; return }
        }
        cancel()
    }

    func cancel() {
        generation = UUID()
        recorder.cancel()
        operation?.cancel()
        operation = nil
        activeID = nil
        replacementID = nil
        progress = nil
        preview = nil
        showingRetry = false
        typeOffer = nil
        undoID = nil
        habitUndoID = nil
        steps = []
        currentFailure = nil
        if stored { status = nil }
    }

    private func save(_ record: QuickAttempt) throws {
        guard stored else { throw TrackingError("Couldn’t read saved commands.") }
        var next = attempts
        next[record.id] = record
        try persist(next)
    }

    private func persist(_ next: [String: QuickAttempt]) throws {
        try planner.storage.write(JSONEncoder().encode(next), for: slot)
        attempts = next
    }

    private func api(_ method: TimeboxRequest.Method, _ path: String, body: JSON? = nil,
                     query: [URLQueryItem] = []) async throws -> JSON {
        let bytes = try await planner.account.data(.init(method, "assistant/" + path, query: query,
            body: try body.map { try JSONEncoder().encode($0) }, voiceAssistant: path == "quick-tracking"))
        return try JSONDecoder().decode(JSON.self, from: bytes)
    }

    @discardableResult private func upload(_ id: String) async throws -> JSON {
        guard let local = attempts[id], local.endpoint == endpoint else { throw CancellationError() }
        let reply = try await api(.post, "quick-failures", body: local.report)
        guard reply["id"].string == id, reply["device_id"].string == tracking.deviceID else {
            throw TrackingError("Couldn’t verify the original command.")
        }
        guard var latest = attempts[id], latest.revision == local.revision else { return reply }
        latest.uploaded = local.revision
        latest.window = reply["retry_window_seconds"].int ?? latest.window
        if latest.dismissed == true, reply["dismissed"] != true {
            try await dismissShared(id)
            guard attempts[id]?.revision == local.revision else { return reply }
        }
        if latest.dismissed == true || reply["dismissed"] == true || reply["status"] == "recorded" || !latest.pending {
            var next = attempts
            next[id] = nil
            try persist(next)
            remote.removeAll { $0["id"].string == id }
        } else { try save(latest) }
        return reply
    }

    var failures: [JSON] {
        let local = attempts.values.filter { $0.pending && $0.dismissed != true && $0.id != activeID }.map(\.report)
        let rest = remote.filter { row in
            guard let id = row["id"].string else { return false }
            return attempts[id] == nil
        }
        return (local + rest).sorted {
            (TrackingTime.parse($0["occurred_at"]) ?? .distantPast) > (TrackingTime.parse($1["occurred_at"]) ?? .distantPast)
        }
    }

    var localHistory: [JSON] {
        attempts.values.compactMap { local -> JSON? in
            guard !local.pending || local.dismissed == true else { return nil }
            var row = local.report
            row["dismissed"] = .bool(local.dismissed == true)
            return row
        }.sorted { ($0["occurred_at"].string ?? "") > ($1["occurred_at"].string ?? "") }
    }

    var pendingRecordings: [JSON] {
        attempts.values.compactMap { local -> JSON? in
            guard local.pending, var result = local.result,
                  let id = result["request_id"].string, tracking.hasOperation(id) else { return nil }
            let outcome = tracking.snapshot["operation_outcomes"][id]["outcome"].string
            guard outcome != "applied" else { return nil }
            result["rejected"] = .bool(outcome == "superseded" ||
                tracking.rejected.contains { $0["operation_id"].string == id })
            return result
        }.sorted { ($0["received_at"].string ?? "") > ($1["received_at"].string ?? "") }
    }

    func refreshFailures() async {
        guard !refreshing else { return }
        refreshing = true
        defer { refreshing = false }
        if !attempts.isEmpty { await tracking.refresh() }
        for id in Array(attempts.keys) {
            guard activeID != id, var local = attempts[id], local.endpoint == endpoint,
                  local.report["device_id"].string == tracking.deviceID else { continue }
            if let key = local.requestIDs.first(where: tracking.hasOperation) {
                reconcile(&local, operation: key)
            } else if local.report["status"] == "uncertain", tracking.ready, tracking.issue == nil {
                local.mark("failed", reason: "The attempt stopped before recording.", stage: "recording",
                           retryable: local.request != nil && !local.report["command"].isNull)
            }
            do {
                if attempts[id]?.revision != local.revision { try save(local) }
                if local.uploaded < local.revision || local.pending || local.dismissed == true { try await upload(id) }
            } catch { continue }
        }
        do {
            var items: [JSON] = []
            var before: String?
            var seen = Set<String>()
            repeat {
                let query = before.map { [URLQueryItem(name: "before", value: $0)] } ?? []
                let response = try await api(.get, "quick-failures", query: query)
                items.append(contentsOf: response["items"].array)
                before = response["next_before"].string
            } while before.map({ seen.insert($0).inserted }) == true
            remote = items
        } catch {
            status = "Couldn’t refresh command history. Saved requests remain on this iPhone."
        }
    }

    func canRetry(_ failure: JSON) -> Bool {
        guard let id = failure["id"].string, let local = attempts[id], activeID != id,
              failure["status"] == "failed", failure["dismissed"] != true,
              failure["device_id"].string == tracking.deviceID else { return false }
        return local.eligible(origin: endpoint, device: tracking.deviceID, now: tracking.now,
                              zone: tracking.timeZone, hasOperation: tracking.hasOperation)
    }

    func dismissFailure(_ failure: JSON) async throws {
        guard let id = failure["id"].string, UUID(uuidString: id) != nil, id != activeID else {
            throw TrackingError("Couldn’t identify the command.")
        }
        if var local = attempts[id] {
            guard local.endpoint == endpoint, local.report["device_id"].string == tracking.deviceID else {
                throw TrackingError("Open this request on the original phone.")
            }
            local.dismiss()
            try save(local)
            // Reconcile a lost acknowledgement next time history refreshes.
            // No command interpretation or recording is retried here.
            _ = try? await upload(id)
        } else {
            try await dismissShared(id)
        }
        remote.removeAll { $0["id"].string == id }
    }

    private func dismissShared(_ id: String) async throws {
        let response = try await api(.post, "quick-failures/\(id)/dismiss")
        guard response["dismissed"] == true else { throw TrackingError("Couldn’t dismiss the command. Retry.") }
    }

    private func reconcile(_ local: inout QuickAttempt, operation id: String) {
        let result = tracking.snapshot["operation_outcomes"][id]["outcome"].string
        if result == "applied" {
            local.mark("recorded", reason: "Recorded. Check the activity in Day.", stage: "sync")
        } else if result == "superseded" || tracking.rejected.contains(where: { $0["operation_id"].string == id }) {
            local.mark("failed", reason: "The activity changed. Review it in Day before making corrections.", stage: "sync")
        } else {
            local.mark("uncertain", reason: "Saved on this iPhone. Waiting to check recording.", stage: "sync")
        }
    }

    func retry(failure: JSON) {
        guard !busy, canRetry(failure), let id = failure["id"].string, let local = attempts[id] else {
            status = "This request can’t be retried. Check the activity in Day."
            showingRetry = true
            return
        }
        showingRetry = true
        recorder.cancel()
        run(local, retry: true)
    }

    func submit(_ text: String, spoken: Bool = false) {
        let command = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard planner.account.canCapture, !busy, !command.isEmpty, stored else { return }
        guard command.unicodeScalars.count <= 4000 else {
            status = "Shorten your message to 4,000 characters."
            return
        }
        if let match = command.prefixMatch(of: /(?i)^ask (?:timebox|the assistant)\b[\s,:]*/) {
            let message = String(command[match.range.upperBound...])
            if message.isEmpty { status = "What would you like to ask Timebox?" }
            else { handoff(message, request: nil, spoken: spoken) }
            return
        }
        do {
            let local = try attempt(command: command)
            try save(local)
            replacementID = nil
            run(local, retry: false, spoken: spoken)
        } catch { status = error.localizedDescription }
    }

    private func run(_ initial: QuickAttempt, retry: Bool, spoken: Bool = false, confirming: QuickPreview? = nil) {
        guard planner.account.canCapture, !busy else { return }
        observeClosure()
        let run = generation
        let captured = ContinuousClock.now
        let allowedAtSend = planner.account.reviewPreferences.allowAmbientTracking
        activeID = initial.id
        status = nil
        currentFailure = nil
        typeOffer = nil
        undoID = nil
        habitUndoID = nil
        progress = retry ? "Checking the previous attempt…" : "Checking activity…"
        if confirming == nil { steps = [] }
        operation = Task { [self] in
            defer {
                if generation == run { operation = nil; activeID = nil; progress = nil }
            }
            do {
                if let confirming {
                    await tracking.refresh()
                    try Task.checkCancellation()
                    if confirming.retry, try await verifiedRetry(initial.id) == nil { return }
                    try await apply(initial, review: confirming)
                } else {
                    try await interpret(initial, captured: captured, retry: retry, spoken: spoken, allowedAtSend: allowedAtSend)
                }
            } catch is CancellationError {
                return
            } catch {
                guard !Task.isCancelled, var record = attempts[initial.id] else { return }
                let reason = (error as? HTTPFailure)?.detail ?? (error as? TrackingError)?.localizedDescription
                    ?? (error as? PhonePlanError)?.localizedDescription ?? "Couldn’t finish this request. Check your connection."
                if let id = record.requestIDs.first(where: tracking.hasOperation) { reconcile(&record, operation: id) }
                else if !retry, confirming == nil, record.result == nil, planner.account.phonePlan.selected == nil,
                        record.request == nil || (error as? URLError).map({ [.notConnectedToInternet, .cannotConnectToHost, .cannotFindHost].contains($0.code) }) == true,
                        planner.localCommands.quick(record.requestIDs.last ?? record.id, text: record.report["command"], at: record.report["occurred_at"]) {
                    record.mark("information", reason: LocalCommands.waiting, stage: "interpretation")
                } else {
                    record.mark("failed", reason: reason, stage: record.report["stage"].string ?? "interpretation",
                                retryable: record.request != nil, history: true)
                }
                preview = nil
                try? save(record)
                status = record.report["reason"].string
                currentFailure = record.report
            }
            if !Task.isCancelled { _ = try? await upload(initial.id) }
        }
    }

    /// Check both when opening a retry and when confirming it. A second
    /// installation may have dismissed the failure while this preview was open.
    private func verifiedRetry(_ id: String) async throws -> QuickAttempt? {
        guard tracking.ready, tracking.issue == nil, !tracking.hasPendingChanges, !tracking.needsReview else {
            throw TrackingError("Sync and review Activity Tracking before retrying.")
        }
        let shared = try await upload(id)
        try Task.checkCancellation()
        guard let local = attempts[id], local.matchesRetry(shared),
              local.eligible(origin: endpoint, device: tracking.deviceID, now: tracking.now,
                             zone: tracking.timeZone, hasOperation: tracking.hasOperation) else {
            preview = nil
            status = "This request was already handled or expired. Check Day."
            return nil
        }
        return local
    }

    private func interpret(_ initial: QuickAttempt, captured: ContinuousClock.Instant, retry: Bool, spoken: Bool, allowedAtSend: Bool) async throws {
        var local = initial
        if !tracking.hasServerTime || !tracking.ready || retry { await tracking.refresh() }
        try Task.checkCancellation()
        guard let reference = tracking.serverTime(at: captured) else {
            throw TrackingError("Connect to sync the time, then send the command again.")
        }
        guard tracking.ready else { throw TrackingError("Sync Activity Tracking before using Quick Tracking.") }
        if !retry {
            // Map capture time through the server clock, excluding any wait for initial sync.
            local.report["occurred_at"] = TrackingTime.stamp(reference)
        } else {
            guard let verified = try await verifiedRetry(local.id) else { return }
            local = verified
            if let result = local.result, result["timezone"].string != tracking.timeZone.identifier ||
                (result["action"] == "track" && !tracking.snapshot["task_types"].array.contains { $0["id"] == result["task_type_id"] }) {
                local.request = nil
                local.result = nil
            }
        }
        let records = tracking.records
        let zone = tracking.timeZone
        let allowQuickHabits = !retry && allowedAtSend && planner.account.reviewPreferences.allowAmbientTracking
        let current = tracking.current
        let owner: JSON?
        if local.request == nil, current == nil, let message = local.report["command"].string {
            owner = await PhoneQuickOwner.shared.predict(message)
            try Task.checkCancellation()
        } else {
            owner = nil
        }
        let request = local.prepare(current: current, quickHabits: allowQuickHabits, owner: owner)
        local.mark("uncertain", reason: "Checking command.", stage: "interpretation")
        try save(local)
        progress = "Interpreting request…"
        steps = ["Checked current activity"]
        if local.result == nil {
            let reply = QuickReply()
            if try await planner.account.phonePlan.turn(body: request, conversation: nil, onEvent: { kind, data in
                try await reply.accept(kind, data)
            }) {
                local.result = try await reply.result()
            } else {
                var body = request.merging(["background_v1": true])
                if retry { body["retry_revision"] = .int(initial.revision) }
                local.result = try await api(.post, "quick-tracking", body: body)
            }
        }
        try Task.checkCancellation()
        guard var result = local.result, result["request_id"] == request["request_id"],
              result["question"] == request["message"] else { throw TrackingError("Couldn’t verify this interpretation.") }
        if retry { result["retry_window_seconds"] = .int(local.window) }
        local.result = result
        try save(local)
        steps.append("Interpreted request")
        if result["action"].isNull {
            local.noChange(result)
            status = local.report["reason"].string
            try save(local)
            if result["assistant"] == true, let message = request["message"].string {
                handoff(message, request: result["request_id"].string, spoken: spoken)
            }
            return
        }
        if result["action"] == "habit_tick" {
            let message = result["message"].string ?? "Habit tick saved."
            local.mark("recorded", reason: message, stage: "recording")
            try save(local)
            status = message
            steps.append("Saved Habit tick")
            habitUndoID = result["habit_result"]["undo_available"] == true ? result["request_id"].string : nil
            return
        }
        guard records == tracking.records, zone == tracking.timeZone else { throw TrackingError("Activity changed. Review again.") }
        let decision = try decide(result)
        let review = QuickPreview(attempt: local.id, decision: decision, result: result, records: records,
                                  zone: zone, retry: retry)
        let allowLive = allowedAtSend && planner.account.reviewPreferences.allowAmbientTracking
        if decision.kind != nil && (retry || !allowLive || decision.requiresReview) {
            preview = review
            local.mark("failed", reason: "Waiting for confirmation. Review this change.", stage: "recording", retryable: true)
            try save(local)
        } else {
            try await apply(local, review: review)
        }
    }

    private func decide(_ result: JSON) throws -> QuickDecision {
        try QuickDecision(result: result, current: tracking.current, records: tracking.records,
                          types: tracking.snapshot["task_types"].array, now: tracking.now, zone: tracking.timeZone)
    }

    func confirm() {
        guard !busy, let preview, let record = attempts[preview.attempt] else { return }
        run(record, retry: false, confirming: preview)
    }

    private func apply(_ initial: QuickAttempt, review: QuickPreview) async throws {
        guard tracking.records == review.records, tracking.timeZone == review.zone else {
            throw TrackingError("Activity changed. Review a fresh preview before recording.")
        }
        let result = review.result
        let decision = try decide(result)
        var local = initial
        preview = nil
        guard let kind = decision.kind else {
            let reason = result["action"] == "stop" ? "Nothing was being tracked at that time." : "Already tracking this activity."
            status = reason
            local.mark("information", reason: reason, stage: "recording")
            try save(local)
            return
        }
        guard let rawID = result["request_id"].string, let id = UUID(uuidString: rawID),
              !tracking.hasOperation(rawID) else { throw TrackingError("Already recorded. Check Day.") }
        progress = "Recording activity…"
        local.mark("uncertain", reason: "Checking recording.", stage: "recording")
        try save(local)
        let target = kind == .add ? nil : tracking.current
        let fields = decision.fields(result: result, target: target)
        let operation = try tracking.submit(kind, target: target, start: decision.at, end: decision.end,
                                            fields: fields, task: result["task"].isNull ? nil : result["task"], operation: id)
        steps.append("Saved on this iPhone")
        try? await tracking.flush()
        try Task.checkCancellation()
        reconcile(&local, operation: operation)
        try save(local)
        status = local.report["reason"].string
        if local.report["status"] == "recorded" { steps.append("Synced activity") }
        if tracking.undoID == operation { undoID = operation }
        if (kind == .start || kind == .switch), local.report["status"] == "recorded",
           let selected = tracking.snapshot["task_types"].array.first(where: { $0["id"] == fields["task_type_id"] }) {
            status = Self.typeStatus(selected)
            typeOffer = TypeOffer(requestID: operation, selected: selected)
        }
    }

    static func typeStatus(_ type: JSON) -> String {
        let path = type["name"].string ?? "unspecified"
        return "Tracking · " + (path == "unspecified" ? "No Task Type" : path)
    }

    private func quickTypeSaved(_ request: String, type: Int?) -> Bool {
        guard let type, let current = tracking.current else { return false }
        return tracking.snapshot["provenance"]["\(current.id)"].string == request && current["task_type_id"].int == type
    }

    /// Reads the server's recording after a type change with no reply.
    private func checkType() async {
        await tracking.refresh()
        typeAttempt?.unconfirmed = tracking.issue != nil
    }

    private func finishType(_ choice: JSON) {
        typeAttempt = nil
        typeOffer = nil
        undoID = nil
        status = Self.typeStatus(choice)
    }

    func changeType(_ choice: JSON, offer: TypeOffer) async throws {
        guard !busy, typeOffer?.requestID == offer.requestID else {
            throw TrackingError("Sync and check this activity in Day.")
        }
        let run = generation
        if typeAttempt?.requestID != offer.requestID { typeAttempt = nil }
        if let earlier = typeAttempt, earlier.unconfirmed {
            await checkType()
            guard run == generation, typeOffer?.requestID == offer.requestID else { throw CancellationError() }
            if earlier.type == choice.id, quickTypeSaved(offer.requestID, type: choice.id) { return finishType(choice) }
            if typeAttempt?.unconfirmed == true, earlier.type != choice.id {
                throw TrackingError("Reconnect to check the earlier type change first.")
            }
        }
        guard !tracking.hasPendingChanges, !tracking.needsReview else {
            throw TrackingError("Sync and check this activity in Day.")
        }
        // A repeated choice reuses its operation. A different one is a new change.
        if typeAttempt?.type != choice.id {
            typeAttempt = TypeAttempt(requestID: offer.requestID, type: choice.id,
                                      operationID: UUID().uuidString.lowercased())
        }
        guard let attempt = typeAttempt else { return }
        let response: JSON
        do {
            response = try await api(.post, "quick-tracking/\(offer.requestID)/type", body: [
                "operation_id": .string(attempt.operationID),
                "task_type_id": choice["id"], "task_type_name": choice["name"]
            ])
        } catch {
            let rejected = (error as? HTTPFailure).map { [400, 404, 409, 422].contains($0.status) } ?? false
            await checkType()
            guard run == generation, typeOffer?.requestID == offer.requestID else { throw CancellationError() }
            if rejected { typeAttempt?.unconfirmed = false }
            else if quickTypeSaved(offer.requestID, type: choice.id) { return finishType(choice) }
            if typeAttempt?.unconfirmed == true {
                throw TrackingError("Could not confirm the type change. Reconnect and choose the same type to check it.")
            }
            throw error
        }
        await tracking.refresh()
        guard run == generation, typeOffer?.requestID == offer.requestID else { throw CancellationError() }
        guard response["record"]["task_type_id"] == choice["id"], response["record"]["end_at"].isNull else {
            throw TrackingError("This recording changed. Check the activity in Day.")
        }
        finishType(choice)
    }

    func undo() async {
        guard canUndo else { return }
        if let id = habitUndoID {
            habitUndoID = nil
            progress = "Undoing habit tick…"
            defer { progress = nil }
            do {
                let reply = try await api(.post, "quick-tracking/\(id)/undo", body: [:])
                status = reply["message"].string ?? "Habit tick undone."
            } catch {
                status = (error as? HTTPFailure)?.detail ?? (error as? TrackingError)?.localizedDescription
                    ?? "Could not undo this Habit tick. Check it in Habits."
            }
            return
        }
        progress = "Undoing activity change…"
        defer { progress = nil }
        if let attempt = typeAttempt, attempt.unconfirmed, attempt.requestID == undoID {
            await checkType()
            if typeAttempt?.unconfirmed == true {
                status = "Reconnect to check whether the type change saved, then try Undo again."
                return
            }
        }
        let available = canUndo
        typeAttempt = nil
        typeOffer = nil
        undoID = nil
        guard available else {
            let current = tracking.current
            let type = tracking.snapshot["task_types"].array.first { $0.id == current?["task_type_id"].int }
            let running = (current?["name"].string ?? type?["name"].string).map { " \($0) is running." } ?? ""
            status = "The affected activity changed. Undo is no longer available.\(running)"
            return
        }
        await tracking.undo()
        try? await tracking.flush()
        status = tracking.feedback ?? tracking.issue ?? "Check the updated activity in Day."
    }

    private func handoff(_ message: String, request: String?, spoken: Bool) {
        observeClosure()
        let id = UUID().uuidString.lowercased()
        var extras: JSON = ["run_id": .string(id), "screen": ["page": "quick"],
                            "input_mode": spoken ? "voice" : "text"]
        if let request { extras["quick_request_id"] = .string(request) }
        else { extras["direct_internal"] = true }
        handoffs.append(Handoff(id: id, message: message, body: extras))
    }

    // A Quick sheet can close while Assistant is still answering. Retain the
    // original run and input mode in this admission only, including while locked.
    func nextHandoff(to assistant: AssistantSession, active: Bool) -> Handoff? {
        guard active, planner.account.canCapture, let first = handoffs.first, !busy, assistant.planner === planner,
              !assistant.sending, !assistant.working, !assistant.historyRunning,
              !assistant.decisions.busy, !assistant.decisions.pending, !planner.account.phonePlan.busy
        else { return nil }
        return first
    }

    func sendHandoff(_ id: String, to assistant: AssistantSession, active: Bool) {
        guard let next = nextHandoff(to: assistant, active: active), next.id == id else { return }
        let draft = assistant.draft
        assistant.send(next.message, voice: next.body["input_mode"] == "voice", quick: next.body)
        guard assistant.sending else { return }
        assistant.draft = draft
        handoffs.removeFirst()
    }

    func discardHandoff(_ id: String) {
        handoffs.removeAll { $0.id == id }
    }
}
