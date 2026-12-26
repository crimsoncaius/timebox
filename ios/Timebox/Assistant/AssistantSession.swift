import Foundation
import Observation
import TimeboxCore

extension Destination {
    var assistantPage: String {
        switch self {
        case .battlePlan: "battle_plan"
        case .types: "task_types"
        case .calendar: "chronicle"
        case .history: "change_history"
        case .conversation: "assistant"
        default: rawValue
        }
    }
}

@MainActor @Observable
final class AssistantSession {
    let planner: PlannerStore
    let tracking: TrackingStore
    let day: DayAssistant
    let decisions: ProposalDecisions
    let inbox = NotificationInbox()
    var draft = ""
    var expanded = false
    var issue: String?
    var history: [JSON] = []
    var archived = false
    private(set) var ambientHistory = false
    private(set) var askBefore = false
    private(set) var permissions: JSON = .null
    var preferenceIssue: String?
    var savingPreferences = false
    var permitsAutomatic: Bool {
        permissions["expanded"] == true && permissions["mode"] != "ask" && permissions["paused_until"].isNull
    }

    func syncPermissions(_ update: JSON? = nil) async {
        guard !savingPreferences else { return }
        savingPreferences = true
        defer { savingPreferences = false }
        do {
            var body = update
            if body != nil { body?["version"] = permissions["version"] }
            var row = try await request("preferences", body: body)
            let old = planner.account.reviewPreferences
            if row["version"] == 0 && (old.alwaysConfirmChanges || !old.ambientReviewLater) {
                row = try await request("preferences", body: ["version": 0, "mode": "ask"])
            }
            try Task.checkCancellation()
            permissions = row
            preferenceIssue = nil
        } catch {
            if !Task.isCancelled {
                preferenceIssue = "Could not save. Check the latest settings and try again."
                if let current = try? await request("preferences") { permissions = current }
            }
        }
    }

    func control(_ id: String, _ action: String, run: String? = nil) async {
        do {
            var body: JSON = ["action": .string(action)]
            if let run { body["run_id"] = .string(run) }
            if action == "delete" { body["confirmed"] = true }
            let result = try await request("conversations/\(id)/control", body: body)
            if action == "continue", let fresh = result["conversation_id"].string { await open(fresh); return }
            if action == "ask" || action == "inherit" {
                if id == conversation { askBefore = result["ask_before"] == true }
                return
            }
            if action == "delete" && conversation == id {
                receipts = receipts.filter { $0.value != id }
                conversation = nil
                exchanges = []
                await open(nil, new: true)
            }
            await loadHistory()
        } catch { issue = Self.message(error) }
    }
    var nextPage: String?
    private(set) var conversation: String?
    private(set) var exchanges: [AssistantExchange] = []
    private(set) var ambient = false
    private(set) var ended = false
    var historyRunning: Bool { exchanges.contains { $0.historical && $0.status == "running" } }
    private(set) var working = false
    private(set) var sending = false
    private(set) var context: JSON = ["page": "assistant"]
    private var task: Task<Void, Never>?
    private var generation = UUID()
    private var generationForHistory = UUID()
    private var waitingContext: JSON?
    private var submittingReply: String?
    private var retrySource: (run: String, screen: JSON, voice: Bool)?
    private var suspended: (String, [AssistantExchange], Bool, JSON?)?
    private var receipts: [String: String] = [:]
    private(set) var inlineHandoff = false
    @ObservationIgnored var navigate: ((String, String?) -> Void)?

    init(planner: PlannerStore, tracking: TrackingStore, day: DayAssistant) {
        self.planner = planner
        self.tracking = tracking
        self.day = day
        inbox.local = planner.localCommands
        decisions = ProposalDecisions(planner: planner, tracking: tracking)
        day.onReply = { [weak self] message, range in self?.send(message, selected: range) }
        day.onDismiss = { [weak self] in self?.send("Cancel request") }
        day.canSend = { [weak self] in
            guard let self, !sending, !working, !ended, !historyRunning, !decisions.busy, !decisions.pending,
                  waitingContext?["page"] == "day", let question = exchanges.last else { return false }
            return question.id == self.day.runID && question.status == "completed" && question.ask["kind"] == "time_range"
        }
        day.onResultChange = { [weak self] run, value in
            guard let self, let index = exchanges.firstIndex(where: { $0.id == run }) else { return }
            try? exchanges[index].recoverResult(value)
        }
    }

    private(set) var commands: [AssistantCommand] = []
    private var delivered = Set<String>()
    private var accepted = false
    private var queued = Set<String>()
    private(set) var slots: [AssistantCommand] = []
    private(set) var queueRevision = 0
    private var pageRevision = 0

    func observeCommands() async {
        await syncPermissions()
        while !Task.isCancelled {
            do {
                let list = try await request("commands").array.compactMap(AssistantCommand.init)
                try Task.checkCancellation()
                let previous = Set(commands.filter { !$0.pending }.map(\.id))
                commands = list.filter { !delivered.contains($0.id) }
                slots = slots.map { slot in commands.first(where: { $0.id == slot.id }) ?? slot }
                if !sending, !working, slots.contains(where: { !$0.pending }), let id = conversation,
                   let saved = try? await request("conversations/\(id)"), id == conversation, !working, !sending {
                    try restore(saved, id: id)
                }
                for item in commands where !item.pending {
                    if item.silent || (context["page"] == "day" && day.runID == item.id && day.result != nil) {
                        dismissCommand(item)
                    }
                    if item.canUndo && !previous.contains(item.id) { await planner.refresh(); await tracking.refresh() }
                    if item.data["conversation_id"].string != conversation { queued.remove(item.id) }
                    if !sending, !working, let id = conversation, item.data["conversation_id"].string == id,
                       queued.contains(item.id) || exchanges.contains(where: { $0.id == item.id && $0.status == "running" }) {
                        if let saved = try? await request("conversations/\(id)"), !sending, !working, id == conversation {
                            try restore(saved, id: id)
                            queued.remove(item.id)
                        }
                    }
                }
            } catch { if Task.isCancelled { return } }
            try? await Task.sleep(for: .milliseconds(sending || !queued.isEmpty || commands.contains(where: \.pending) ? 850 : 15000))
        }
    }

    func dismissCommand(_ item: AssistantCommand) {
        delivered.insert(item.id)
        commands.removeAll { $0.id == item.id }
        Task {
            do { _ = try await request("commands/\(item.id)/delivered", body: [:]) }
            catch { delivered.remove(item.id) }
        }
    }

    func undoCommand(_ item: AssistantCommand) async throws {
        guard item.canUndo else { throw AssistantFailure.invalid }
        _ = try await request("\(item.quick ? "quick-tracking" : "runs")/\(item.id)/undo", body: [:])
        if day.runID == item.id { day.cancel() }
        await planner.refresh()
        await tracking.refresh()
    }

    func stopCommand(_ item: AssistantCommand) async {
        do { _ = try await request("commands/\(item.id)/stop", body: [:]) }
        catch { issue = Self.message(error) }
    }

    func viewCommand(_ item: AssistantCommand) async {
        if let date = item.result["block_targets"].array.first?["date"].string {
            navigate?("day", date)
        } else if item.quick {
            navigate?("day", nil)
        } else if let id = item.data["conversation_id"].string {
            detach()
            if item.data["surface"] == "ambient" {
                do {
                    let data = try await request("conversations/\(id)")
                    try restore(data, id: id)
                    ambient = true
                    if waitingContext != nil, let page = item.data["page"].string { waitingContext = ["page": .string(page)] }
                    expanded = true
                } catch { issue = Self.message(error) }
            } else {
                await open(id)
                navigate?("assistant", nil)
            }
        }
    }

    func detach() {
        generation = UUID()
        submittingReply = nil
        task?.cancel()
        task = nil
        sending = false
    }

    private var local: LocalCommands { planner.localCommands }
    private var sendingID: String?
    private func stage(_ run: String, _ text: String, _ origin: JSON, _ voice: Bool, reply: String? = nil) {
        guard planner.account.phonePlan.selected == nil else { return }
        let useAmbient = origin["page"] != "assistant"
        var body: JSON = ["run_id": .string(run), "message": .string(text), "screen": origin,
            "tracking_mode": "confirm", "input_mode": voice ? "voice" : "text",
            "capabilities": .array(capabilities + [useAmbient ? "ambient_v1" : "internal_v1"])]
        if let reply { body["reply_to"] = .string(reply) }
        if ambient == useAmbient, let conversation { body["conversation_id"] = .string(conversation) }
        local.stage(run, body)
    }

    private func enqueue(_ text: String, voice: Bool, screen: JSON) {
        guard planner.account.phonePlan.selected == nil else {
            issue = "This model needs a connected phone. Try again when the current response finishes."
            return
        }
        let run = UUID().uuidString.lowercased()
        let useAmbient = screen["page"] != "assistant"
        let here = generation
        stage(run, text, screen, voice)
        queued.insert(run)
        if !useAmbient, let slot = AssistantCommand(["run_id": .string(run), "question": .string(text), "status": "queued"]) {
            slots.append(slot)
        }
        queueRevision += 1
        draft = ""
        expanded = false
        Task {
            do {
                // Submit in order even if the first turn is opening its conversation.
                while sending && generation == here && !accepted { try await Task.sleep(for: .milliseconds(40)) }
                try await planner.flush()
                try await tracking.flush()
                guard generation == here, !decisions.pending, planner.account.phonePlan.selected == nil else { throw AssistantFailure.busy }
                let flags = capabilities + [useAmbient ? JSON.string("ambient_v1") : "internal_v1"]
                var body: JSON = ["run_id": .string(run), "message": .string(text), "capabilities": .array(flags),
                                  "tracking_mode": "account", "screen": screen, "input_mode": voice ? "voice" : "text"]
                if useAmbient == ambient, let conversation { body["conversation_id"] = .string(conversation) }
                _ = try await request("commands", body: body)
                local.remove(run)
            } catch {
                slots.removeAll { $0.id == run }
                queued.remove(run)
                if error is AssistantFailure { local.remove(run) }
                if local.wait(run, error) { issue = LocalCommands.waiting }
                else { issue = Self.message(error); if draft.isEmpty { draft = text } }
            }
        }
    }

    private var capabilities: [JSON] { Self.baseCapabilities }
    static var baseCapabilities: [JSON] {
        ["account_policy_v1", "activity_cards_v1", "tracking_proposal_v1", "tracking_proposal_v2", "tracking_boundary_v1",
         "questions_v1", "planning_proposal_v1", "domain_proposals_v1", "answer_reset_v1"]
    }

    func updateScreen(_ page: Destination, date: Date, extras: JSON) {
        // Screen Time stays on device. Don't forward local report dates or rows.
        if page == .appActivity {
            context = ["page": "assistant"]
            return
        }
        var screen: JSON = ["page": .string(page.assistantPage)]
        if [.day, .habits, .calendar, .trends, .goals].contains(page) {
            screen["date"] = .string(planner.clock.dateKey(for: date))
        }
        func items(_ rows: [JSON], key: String) -> JSON {
            .array(rows.filter { $0.id > 0 }.prefix(200).map {
                ["id": .string(String($0.id)), "label": .string(String(($0[key].string ?? "").prefix(500)))]
            })
        }
        // Only the visible view knows which Tasks are filtered out or already drafted.
        if page == .battlePlan || page == .day { screen["tasks"] = [] }
        if page == .battlePlan { screen["rows"] = items(planner.projects, key: "name") }
        if page == .types { screen["rows"] = items(planner.types, key: "name") }
        if context["page"] != screen["page"] || context["date"] != screen["date"] { pageRevision += 1 }
        context = screen.merging(extras)
    }

    func loadHistory(more: Bool = false) async {
        let token = UUID()
        generationForHistory = token
        do {
            let query = more ? nextPage.map { [URLQueryItem(name: "before", value: $0)] } ?? [] : []
            let page = try await request("conversations", query: query + [
                URLQueryItem(name: "include_ambient", value: "true"),
                URLQueryItem(name: "archived", value: archived ? "true" : "false")
            ])
            guard generationForHistory == token else { return }
            history = (more ? history : []) + page["items"].array
            nextPage = page["next_before"].string
        } catch { if !Task.isCancelled { issue = Self.message(error) } }
    }

    func current() async {
        guard !working, !sending else { return }
        if ambient, let suspended {
            if day.range != nil { day.cancel() }
            (conversation, exchanges, ended, waitingContext) = suspended
            self.suspended = nil
            ambient = false
        }
        if inlineHandoff, let conversation { await open(conversation); return }
        if conversation != nil && !ambient { return }
        await open(nil)
    }

    func open(_ requested: String?, new: Bool = false, resume: Bool = false) async {
        if new && sending { detach() }
        guard !working, !sending else { return }
        working = true
        defer { working = false }
        issue = nil
        do {
            var target = requested
            if target == nil {
                var options: JSON = ["capabilities": .array(capabilities)]
                if new, let conversation, !ambient { options["previous_conversation_id"] = .string(conversation) }
                let created = try await request(new ? "conversations" : "current", body: options)
                target = created["conversation_id"].string ?? created["id"].string
            }
            guard let target, UUID(uuidString: target) != nil else { throw AssistantFailure.invalid }
            let path = "conversations/\(target)"
            let transcript = try await request(resume ? path + "/resume" : path, body: resume ? [:] : nil)
            try restore(transcript, id: target)
            if day.range != nil { day.cancel() }
            ambient = false
            inlineHandoff = false
            suspended = nil
            for row in transcript["attempts"].array where row["status"] == "completed" && row["acknowledged"] == false {
                if let id = row["run_id"].string { receipts[id] = target }
            }
            try await acknowledgePending(target)
        } catch { if !Task.isCancelled { issue = Self.message(error) } }
    }

    private func restore(_ transcript: JSON, id: String) throws {
        guard transcript["conversation_id"].string == id else { throw AssistantFailure.invalid }
        let rows = (transcript["attempts"].array + transcript["handoffs"].array).sorted {
            ($0["created_at"].string ?? "") < ($1["created_at"].string ?? "")
        }
        let restored = try rows.map { try AssistantExchange(saved: $0, conversation: id) }
        guard Set(restored.map(\.id)).count == restored.count else { throw AssistantFailure.invalid }
        if conversation != id {
            slots = []
            queued = []
        }
        let savedIDs = Set(restored.map(\.id))
        slots.removeAll { savedIDs.contains($0.id) }
        queued.subtract(restored.filter { $0.status != "running" }.map(\.id))
        ambientHistory = transcript["surface"] == "ambient"
        askBefore = transcript["ask_before"] == true
        decisions.restore(restored)
        exchanges = restored
        conversation = id
        ended = !transcript["closed_at"].isNull
        waitingContext = restored.last?.ask.isNull == false ? ["page": "assistant"] : nil
    }

    func close(_ id: String) async {
        guard !sending, !working, !decisions.pending, !decisions.busy, UUID(uuidString: id) != nil else { return }
        working = true
        defer { working = false }
        do {
            _ = try await request("conversations/\(id)", method: .delete)
            receipts = receipts.filter { $0.value != id }
            if suspended?.0 == id { suspended = nil }
            if conversation == id { ended = true; waitingContext = nil }
            await loadHistory()
        } catch { issue = Self.message(error) }
    }

    func request(_ path: String, body: JSON? = nil, method: TimeboxRequest.Method? = nil,
                         query: [URLQueryItem] = []) async throws -> JSON {
        let data = try await planner.account.data(TimeboxRequest(method ?? (body == nil ? .get : .post),
            "assistant/" + path, query: query, body: try body.map { try JSONEncoder().encode($0) }))
        return data.isEmpty ? .null : try JSONDecoder().decode(JSON.self, from: data)
    }

    // Receipts can be retried without repeating the message or its side effects.
    private func acknowledgePending(_ owner: String) async throws {
        for (id, target) in receipts where target == owner {
            do {
                _ = try await request("conversations/\(owner)/runs/\(id)/ack", body: [:])
                receipts[id] = nil
            } catch {
                throw AssistantFailure.receipt
            }
        }
    }

    func canRetry(_ exchange: AssistantExchange) -> Bool {
        exchange.canRetryResponse && exchange.id == retrySource?.run && exchanges.last?.id == exchange.id &&
            !ended && !historyRunning && waitingContext == nil
    }

    func retry(_ exchange: AssistantExchange) {
        guard canRetry(exchange), let retrySource, draft.isEmpty else { return }
        send(exchange.question, voice: retrySource.voice, retryScreen: retrySource.screen)
    }

    func send(_ value: String, voice: Bool = false, selected: JSON? = nil, quick: JSON? = nil, retryScreen: JSON? = nil) {
        let text = value.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty, !working, !decisions.busy, !decisions.pending else { return }
        guard !ended || quick != nil else { issue = AssistantFailure.expired.localizedDescription; return }
        guard text.unicodeScalars.count <= 4000 else { issue = "Use 4,000 characters or fewer."; return }
        let screen: JSON = retryScreen ?? (inlineHandoff ? ["page": "assistant"] : context)
        if sending || historyRunning || !queued.isEmpty {
            if sending && text == submittingReply { return }
            if quick == nil && selected == nil { enqueue(text, voice: voice, screen: screen) }
            return
        }
        let visit = pageRevision
        let origin = quick == nil ? (waitingContext ?? screen) : ["page": "quick"]
        let useAmbient = origin["page"] != "assistant"
        let question = waitingContext == nil || quick != nil ? nil : exchanges.last
        let reply = question?.id
        let dayRun = origin["page"] == "day"
        let selection = selected == nil ? nil : day.range
        if let selected {
            guard dayRun, day.canReply, let reply, day.runID == reply, selection?.payload == selected,
                  day.conflict == nil else { issue = "Reopen the current time question before scheduling."; return }
        }
        if dayRun, reply != nil, selected == nil { day.cancel() }
        let preferences = planner.account.reviewPreferences
        let allowedAtSend = useAmbient ? preferences.allowAmbientTracking : (preferences.allowInternalTracking || permitsAutomatic)
        let dayReply = dayRun && question?.reviewLater == true && text != "Cancel request"
        let directDayOption = dayReply && question?.ask["direct_actions"] == true
        let run = quick?["run_id"].string ?? UUID().uuidString.lowercased()
        let token = UUID()
        if quick == nil && selected == nil && !dayReply { stage(run, text, origin, voice, reply: reply) }
        sendingID = run
        generation = token
        day.answerVisit = nil
        submittingReply = reply == nil ? nil : text
        sending = true
        accepted = false
        issue = nil
        draft = ""
        expanded = false
        task = Task { [self] in
            defer { local.wait(run); if generation == token { sendingID = nil; sending = false; submittingReply = nil; task = nil } }
            do {
                try await tracking.flush()
                try await planner.flush()
                guard !decisions.pending, !Task.isCancelled else { throw AssistantFailure.busy }
                if quick != nil || useAmbient != ambient || conversation == nil || ended {
                    let options: JSON = ["capabilities": .array(capabilities + (useAmbient ? ["ambient_v1"] : [])),
                                         "surface": useAmbient ? "ambient" : "internal"]
                    let created = try await request(useAmbient ? "conversations" : "current", body: options)
                    guard generation == token, let id = created["conversation_id"].string, UUID(uuidString: id) != nil,
                          !useAmbient || created["capabilities"].array.contains("ambient_v1") else { throw AssistantFailure.invalid }
                    if useAmbient && !ambient, let conversation { suspended = (conversation, exchanges, ended, waitingContext) }
                    conversation = id
                    exchanges = []
                    ambient = useAmbient
                    inlineHandoff = false
                    ended = false
                }
                guard let conversation, generation == token else { return }
                local.thread(run, conversation)
                try await acknowledgePending(conversation)
                guard generation == token else { return }
                // A stricter preference takes effect while the queues drain.
                // A more permissive one applies only to the next request.
                let stillAllowed = useAmbient ? preferences.allowAmbientTracking : (preferences.allowInternalTracking || permitsAutomatic)
                let auto = retryScreen == nil && allowedAtSend && stillAllowed && (reply == nil || dayReply)
                waitingContext = nil
                retrySource = reply == nil && quick == nil && selected == nil ? (run, origin, voice) : nil
                exchanges.append(AssistantExchange(id: run, conversation: conversation, question: text, reviewLater: auto))
                var requested = capabilities + [useAmbient ? JSON.string("ambient_v1") : .string("internal_v1")]
                if dayRun { requested += ["day_actions_v1", "day_ranges_v1", "day_option_actions_v1"] }
                var body: JSON = ["message": .string(text), "run_id": .string(run), "capabilities": .array(requested),
                    "tracking_mode": auto && reply == nil ? "review_later" : "confirm", "screen": origin,
                    "input_mode": voice ? "voice" : "text"]
                if let reply { body["reply_to"] = .string(reply) }
                if let selected { body["selected_range"] = selected }
                if dayReply && auto { body["continue_day_scheduling"] = true }
                if let quick { body = body.merging(.object(quick.object.filter { ["direct_internal", "quick_request_id", "input_mode"].contains($0.key) })) }
                let receive: @Sendable (String, JSON) async throws -> Void = { [weak self] kind, data in
                    try await self?.receive(kind, data, run: run, token: token, origin: origin, directDayOption: directDayOption)
                }
                let handled = try await planner.account.phonePlan.turn(body: body, conversation: conversation, onEvent: receive)
                if !handled {
                    body["background_v1"] = true
                    let request = try TimeboxRequest(.post, "assistant/conversations/\(conversation)/messages",
                                                     body: JSONEncoder().encode(body))
                    try await planner.account.stream(request) { event in
                        try await receive(event.name, JSONDecoder().decode(JSON.self, from: Data(event.data.utf8)))
                    }
                }
                guard generation == token, let last = exchanges.last, last.id == run, last.status == "completed" else {
                    throw AssistantFailure.interrupted
                }
                do { try await acknowledgePending(last.owner) }
                catch { if generation == token { issue = Self.message(error) } }
                if generation != token { return }
                if visit == pageRevision, ambient, !last.ask.isNull, day.range == nil, draft.isEmpty { expanded = true }
                if dayRun, ambient, expanded, issue == nil, day.range == nil, day.result == nil,
                   let answer = DayAnswer(last, axis: day.axis) {
                    day.answerVisit = DayAnswerVisit(answer)
                }
                if !last.result.isNull { await planner.refresh(); await tracking.refresh() }
                if pageRevision == visit, draft.isEmpty, let page = last.navigation["page"].string { navigate?(page, last.navigation["date"].string) }
                if last.handoff != nil, pageRevision == visit, draft.isEmpty { expanded = true }
            } catch {
                guard generation == token else { return }
                if let response = error as? HTTPFailure, response.status == 410 { ended = true }
                if error is AssistantFailure { local.remove(run) }
                if local.wait(run, error) {
                    retrySource = nil
                    if exchanges.last?.id == run { exchanges[exchanges.count - 1].interrupt(LocalCommands.waiting) }
                    issue = LocalCommands.waiting
                    return
                }
                let reason = Self.message(error)
                if dayRun, day.runID == run, day.result == nil { day.cancel() }
                if exchanges.last?.id == run {
                    // A connection loss before the first event does not establish
                    // that the server rejected a reversible scheduling reply.
                    let rejected = (error as? HTTPFailure).map { [400, 401, 403, 409, 410, 422].contains($0.status) } == true
                    let mayHaveSaved = dayRun && exchanges.last?.reviewLater == true && !rejected
                    if let reply, exchanges.last?.sequence == 0, !mayHaveSaved {
                        exchanges.removeLast()
                        waitingContext = origin
                        if let selection, !ended { day.restore(selection, for: reply) }
                        else { draft = text }
                        issue = reason
                        return
                    }
                    exchanges[exchanges.count - 1].interrupt(reason, rejected: rejected)
                    if mayHaveSaved, let saved = try? await day.recover(runID: run),
                       generation == token, exchanges.last?.id == run {
                        try? exchanges[exchanges.count - 1].recoverResult(saved)
                        if directDayOption, saved["action"] == "day", saved["status"] == "recorded" { expanded = false }
                        if saved["status"] == "recorded" || saved["status"] == "undone" {
                            issue = nil
                            return
                        }
                    }
                } else if let selection, let reply, !ended {
                    // The queue or the prior acknowledgement failed before a
                    // new run was created. Keep the user's edited times.
                    day.restore(selection, for: reply)
                } else { draft = text }
                guard generation == token else { return }
                issue = exchanges.last?.id == run ? (exchanges.last?.problem ?? reason) : reason
            }
        }
    }

    private func receive(_ kind: String, _ data: JSON, run: String, token: UUID, origin: JSON, directDayOption: Bool) throws {
        guard generation == token, exchanges.last?.id == run else { throw CancellationError() }
        guard data["run_id"].string == run else { return }
        if !accepted { local.remove(run) }
        accepted = true
        if kind == "handoff" && !ambient { throw AssistantFailure.invalid }
        try exchanges[exchanges.count - 1].receive(kind: kind, data: data)
        decisions.receive(kind, data: data, exchanges: exchanges)
        if kind == "handoff", let moved = exchanges.last {
            exchanges = (suspended?.0 == moved.owner ? suspended?.1 ?? [] : []) + [moved]
            suspended = nil
            conversation = moved.owner
            ambient = false
            inlineHandoff = true
        }
        if origin["page"] == "day" && ambient {
            day.receive(kind: kind, data: data, runID: run)
            if kind == "tracking_result", day.trackingArrival != nil ||
                (directDayOption && data["action"] == "day" && data["status"] == "recorded") { expanded = false }
        }
        guard kind == "completed", let last = exchanges.last else { return }
        receipts[run] = last.owner
        if !last.ask.isNull {
            waitingContext = ambient ? origin : ["page": "assistant"]
            if ambient, origin["page"] == "day", last.ask["kind"] == "time_range" { expanded = false }
        }
    }

    func stop() {
        if let sendingID { local.remove(sendingID) }
        task?.cancel()
        generation = UUID()
        sending = false
        task = nil
        guard let last = exchanges.last, !last.historical, last.status == "running" else { return }
        if day.runID == last.id && day.result == nil { day.cancel() }
        exchanges[exchanges.count - 1].interrupt(nil, stopped: true)
        Task { _ = try? await request("conversations/\(last.owner)/runs/\(last.id)/stop", body: [:]) }
    }

    func checkResult(_ run: String) async {
        guard !working, !sending, UUID(uuidString: run) != nil,
              let index = exchanges.firstIndex(where: { $0.id == run && $0.reviewLater }) else { return }
        working = true
        defer { working = false }
        do {
            let value = try await request("tracking-results/\(run)")
            if value["status"] == "pending" {
                issue = "The result is still pending. Check again before requesting another change."
                return
            }
            try exchanges[index].recoverResult(value)
            issue = nil
            if value["action"] == "day", day.runID == run || (day.range == nil && exchanges.last?.id == run) {
                day.receive(kind: "tracking_result", data: value, runID: run)
            }
            if value["status"] != "not_recorded" { await planner.refresh(); await tracking.refresh() }
        } catch { issue = Self.message(error) }
    }

    func undo(_ run: String) async {
        do {
            let result = try await planner.request(.post, "assistant/runs/\(run)/undo", body: [:])
            guard result["status"] == "undone" else { throw AssistantFailure.invalid }
            await tracking.refresh()
            if let conversation { await open(conversation) }
        } catch { issue = Self.message(error) }
    }

    static func message(_ error: Error) -> String {
        (error as? HTTPFailure)?.detail ?? (error is HTTPFailure ? "Assistant unavailable. Please retry." : error.localizedDescription)
    }
}
