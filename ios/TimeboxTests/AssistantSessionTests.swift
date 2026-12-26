import Foundation
import Synchronization
import Testing
import TimeboxCore
@testable import Timebox

private let internalID = "10000000-0000-4000-a000-000000000001"
private let ambientID = "10000000-0000-4000-a000-000000000002"
private let archiveID = "10000000-0000-4000-a000-000000000003"
private let questionID = "20000000-0000-4000-a000-000000000001"
private let handoffID = "20000000-0000-4000-a000-000000000002"
private let lostAckID = "20000000-0000-4000-a000-000000000003"
private let retryOwner = "10000000-0000-4000-a000-000000000004"
private let proposalID = "30000000-0000-4000-a000-000000000001"
private let operationID = "40000000-0000-4000-a000-000000000001"
private let replacementID = "30000000-0000-4000-a000-000000000002"
private let replacementOperation = "40000000-0000-4000-a000-000000000002"

/// Models the public FastAPI routes, including the ownership change performed
/// by assistant_storage.select_owner and the reply_to checks in begin().
private final class AssistantFixture: AuthenticatedAccountFixture, @unchecked Sendable {
    static let acknowledgementCount = Mutex(0)
    static let dayRuns = Mutex([String: String]())

    override func receive(_ url: URL, body: JSON) {
        func stream(_ events: [(String, JSON)]) {
            var bytes = Data()
            for (index, event) in events.enumerated() {
                var payload = event.1
                payload["sequence"] = .int(index + 1)
                payload["run_id"] = body["run_id"]
                bytes.append(Data("event: \(event.0)\ndata: ".utf8))
                bytes.append((try? JSONEncoder().encode(payload)) ?? Data())
                bytes.append(Data("\n\n".utf8))
            }
            send(200, bytes, type: "text/event-stream")
        }
        let ask: JSON = ["kind": "single", "options": ["Tea", "Coffee"]]
        let dayResult: JSON = ["action": "day", "status": "recorded", "undo_available": true, "planned_block_ids": [8],
            "block_targets": [["id": 8, "lane": "planned", "name": "Lunch", "date": "2026-12-21",
                               "start_minute": 720, "end_minute": 750]]]
        let route = url.path
        switch route {
        case "/days/2026-12-21":
            respond(["date": "2026-12-21", "time_blocks": []])
        case let path where path.hasPrefix("/assistant/tracking-results/"):
            let run = url.lastPathComponent
            guard let state = Self.dayRuns.withLock({ $0[run] }) else { return respond([:], 404) }
            if state == "undone" { return respond(["action": "day", "status": "undone"]) }
            respond(dayResult)
        case let path where path.hasPrefix("/assistant/runs/") && path.hasSuffix("/undo"):
            let run = url.deletingLastPathComponent().lastPathComponent
            if Self.dayRuns.withLock({ $0[run] }) == "stale" {
                return respond(["detail": "The plan changed."], 409)
            }
            Self.dayRuns.withLock { $0[run] = "undone" }
            // The write committed, but its response was lost.
            respond([:], 502)
        case "/sync/battle-plan/snapshot":
            respond(["writes_enabled": true, "revision": 2, "tasks": ["items": []], "receipts": []])
        case "/sync/battle-plan/commands":
            respond(["detail": "The planner changed."], 409)
        case "/activity":
            respond(["protocol": "activity-online-v1", "full_snapshot": true, "cursor": 1,
                     "server_at": "2026-12-20T00:00:00Z", "records": []])
        case "/assistant/preferences":
            if request.httpMethod == "POST" {
                guard body["version"] == 0, body["mode"] == "ask" else { return respond([:], 409) }
                respond(["mode": "ask", "expanded": true, "version": 1, "categories": []])
            } else {
                respond(["mode": "automatic", "expanded": true, "version": 0, "categories": ["edit"]])
            }
        case "/assistant/current":
            respond(["conversation_id": .string(internalID), "capabilities": body["capabilities"]])
        case "/assistant/conversations" where request.httpMethod == "POST":
            guard body["surface"] == "ambient" && body["capabilities"].array.contains("ambient_v1")
            else { return respond(["detail": "Invalid Ambient options"], 422) }
            respond(["conversation_id": .string(ambientID), "capabilities": body["capabilities"]])
        case "/assistant/conversations":
            if url.query == "before=\(archiveID)&include_ambient=true&archived=false" {
                respond(["items": [["conversation_id": .string(internalID)]], "next_before": .null])
            } else {
                respond(["items": [["conversation_id": .string(archiveID)]], "next_before": .string(archiveID)])
            }
        case "/assistant/conversations/\(archiveID)/resume":
            let previous: JSON = ["run_id": .string(questionID), "question": "Plan a break", "answer": "Tea or coffee?",
                                  "ask_user": ask, "status": "completed", "acknowledged": false]
            respond(["conversation_id": .string(archiveID), "attempts": [previous]])
        case "/assistant/conversations/\(retryOwner)/resume":
            let pending: JSON = ["run_id": .string(lostAckID), "question": "Plan lunch", "answer": "Tea or coffee?",
                                 "ask_user": ask, "status": "completed", "acknowledged": false]
            respond(["conversation_id": .string(retryOwner), "attempts": [pending]])
        case "/assistant/conversations/\(retryOwner)/runs/\(lostAckID)/ack":
            let count = Self.acknowledgementCount.withLock { count -> Int in count += 1; return count }
            if count <= 2 { return respond(["detail": "Acknowledgement interrupted"], 503) }
            send(204, Data())
        case "/assistant/conversations/\(internalID)":
            respond(["conversation_id": .string(internalID), "attempts": []])
        case "/assistant/conversations/\(ambientID)/messages" where body["message"] == "Ask me":
            guard body["screen"]["page"] == "quick", body["direct_internal"] == true,
                  body["tracking_mode"] == "review_later" else {
                return respond(["detail": "Quick Assistant requires one handoff source."], 422)
            }
            stream([("started", [:]), ("handoff", ["conversation_id": .string(internalID)]),
                    ("confirmation_required", [:]),
                    ("text_delta", ["text": "Tea or coffee?", "ask_user": ask]), ("completed", [:])])
        case let path where path.hasSuffix("/messages"):
            if let selected = body.object["selected_range"] {
                let expected: JSON = ["name": "Lunch", "date": "2026-12-21", "start_minute": 720, "end_minute": 750]
                guard selected == expected, body["tracking_mode"] == "confirm", body["continue_day_scheduling"] == true,
                      let question = body["reply_to"].string, let run = body["run_id"].string,
                      let mode = Self.dayRuns.withLock({ $0[question] }) else {
                    return respond(["detail": "Unexpected range reply"], 422)
                }
                Self.dayRuns.withLock { $0[run] = mode }
                // No event arrived at the client, even though this run saved the plan.
                return send(200, Data(), type: "text/event-stream")
            }
            switch body["message"] {
            case "Plan lunch", "Plan lunch stale", "Plan lunch offline", "Plan lunch interrupted":
                guard let run = body["run_id"].string, body["screen"]["page"] == "day",
                      body["capabilities"].array.contains("day_ranges_v1") else { return respond([:], 422) }
                let mode = body["message"].string?.split(separator: " ").last.map(String.init) ?? ""
                Self.dayRuns.withLock { $0[run] = mode }
                let range: JSON = ["name": "Lunch", "date": "2026-12-21", "start_minute": 720, "end_minute": 780]
                let prompt: JSON = ["text": "When?", "ask_user": ["kind": "time_range", "draft": range]]
                var events: [(String, JSON)] = [("started", [:]), ("text_delta", prompt)]
                if mode != "interrupted" { events.append(("completed", [:])) }
                else { Self.dayRuns.withLock { $0[run] = nil } }
                stream(events)
            case "Cancel request":
                guard body["selected_range"].isNull, body["continue_day_scheduling"].isNull,
                      body["reply_to"].string != nil, body["tracking_mode"] == "confirm" else { return respond([:], 422) }
                stream([("started", [:]), ("text_delta", ["text": "Request cancelled."]), ("completed", [:])])
            case "Create a Task", "Edit a Task", "Replace a Task":
                let owner = url.deletingLastPathComponent().lastPathComponent
                let replacing = body["message"] == "Replace a Task"
                let before: JSON = body["message"] == "Edit a Task" ? ["title": "Old"] : .null
                let target: JSON = ["kind": "ordinary", "title": "Draft", "before": before,
                                    "after": ["title": "Draft"], "transitions": []]
                let proposal: JSON = ["schema_version": 1, "revision": 1, "status": "draft",
                    "proposal_id": .string(replacing ? replacementID : proposalID),
                    "operation_id": .string(replacing ? replacementOperation : operationID),
                    "conversation_id": .string(owner), "originating_run_id": body["run_id"],
                    "content_hash": "verified", "review_targets": [target],
                    "expires_at": TrackingTime.stamp(.now.addingTimeInterval(900))]
                stream([("started", [:]), ("task_proposal", proposal), ("completed", [:])])
            case "Check Habits":
                stream([("started", [:]), ("text_delta", ["text": "Your Habits"]),
                        ("completed", ["preserve_task_drafts": true])])
            case "Tick a Habit", "Change the tick":
                let replacing = body["message"] == "Change the tick"
                let proposal: JSON = ["schema_version": 1, "kind": "habit_ticks", "applier": "server",
                    "proposal_id": .string(replacing ? replacementID : proposalID),
                    "conversation_id": .string(ambientID), "status": "pending", "title": "Habit review",
                    "proposed_at": TrackingTime.stamp(.now), "expires_at": TrackingTime.stamp(.now.addingTimeInterval(900)),
                    "changes": [["summary": "Tick reading"]], "receipt": .null]
                var events: [(String, JSON)] = [("started", [:]), ("domain_proposal", proposal)]
                if replacing { events.append(("text_delta", ["text": "", "dismissed_proposal_id": .string(proposalID)])) }
                events.append(("completed", ["preserve_task_drafts": true]))
                stream(events)
            case "Dismiss the tick":
                stream([("started", [:]), ("text_delta", ["text": "Habit review dismissed.",
                        "dismissed_proposal_id": .string(replacementID)]), ("completed", ["preserve_task_drafts": true])])
            case "Change Focus":
                guard body.object["device_settings"] == nil,
                      body["capabilities"].array.contains("domain_proposals_v1") else {
                    return respond(["detail": "Account sessions do not send device settings"], 422)
                }
                let change: JSON = ["setting": "focus_keep_awake", "scope": "this device",
                                    "before": .null, "after": ["enabled": false],
                                    "summary": "Keep display awake in Focus: Off"]
                let proposal: JSON = ["proposal_id": .string(proposalID), "conversation_id": .string(internalID),
                    "schema_version": 1, "kind": "setting", "applier": "device", "status": "pending",
                    "proposed_at": TrackingTime.stamp(.now), "expires_at": TrackingTime.stamp(.now.addingTimeInterval(900)),
                    "title": "Change Keep display awake in Focus", "changes": [change], "notes": [],
                    "device_change": ["setting": "focus_keep_awake", "enabled": false]]
                stream([("started", [:]), ("domain_proposal", proposal), ("completed", [:])])
            case "Check settings":
                stream([("started", [:]), ("text_delta", ["text": body["tracking_mode"]]), ("completed", [:])])
            case "Check capabilities":
                let reported = body["capabilities"].array.compactMap(\.string).joined(separator: ",")
                stream([("started", [:]), ("text_delta", ["text": .string(reported)]), ("completed", [:])])
            case "Schedule my break":
                stream([("started", [:]), ("text_delta", ["text": "Tea or coffee?", "ask_user": ask]), ("completed", [:])])
            case "Offer lunch times", "Offer lunch times with lost reply":
                guard let run = body["run_id"].string, body["screen"]["page"] == "day",
                      body["tracking_mode"] == "review_later",
                      body["capabilities"].array.contains("day_option_actions_v1") else {
                    return respond(["detail": "Direct options require a Day request"], 422)
                }
                Self.dayRuns.withLock { $0[run] = body["message"] == "Offer lunch times" ? "direct" : "direct-lost" }
                let question: JSON = ["kind": "single", "options": ["Move lunch to noon", "Keep lunch unchanged"],
                                      "direct_actions": true]
                stream([("started", [:]), ("text_delta", ["text": "Which option?", "ask_user": question]), ("completed", [:])])
            case "Move lunch to noon":
                guard path == "/assistant/conversations/\(ambientID)/messages", body["screen"]["page"] == "day",
                      body["tracking_mode"] == "confirm", body["continue_day_scheduling"] == true,
                      body.object["selected_range"] == nil, body["capabilities"].array.contains("day_option_actions_v1"),
                      let question = body["reply_to"].string, let run = body["run_id"].string,
                      let mode = Self.dayRuns.withLock({ $0[question] }), mode == "direct" || mode == "direct-lost" else {
                    return respond(["detail": "Unexpected direct option reply"], 422)
                }
                if mode == "direct-lost" {
                    Self.dayRuns.withLock { $0[run] = mode }
                    return send(200, Data(), type: "text/event-stream")
                }
                stream([("started", [:]), ("tracking_result", dayResult), ("completed", [:])])
            case "Choose tea":
                guard body["reply_to"].string != nil, body["tracking_mode"] == "confirm" else {
                    return respond(["detail": "Question replies require confirmation"], 422)
                }
                let reply: JSON = body["continue_day_scheduling"] == true ? "continue" : "confirm"
                stream([("started", [:]), ("text_delta", ["text": reply]), ("completed", [:])])
            case "Retry choice":
                guard path == "/assistant/conversations/\(retryOwner)/messages",
                      body["reply_to"].string == lostAckID,
                      Self.acknowledgementCount.withLock({ $0 }) >= 3 else {
                    return respond(["detail": "This question is no longer current. Refresh the conversation."], 409)
                }
                stream([("started", [:]), ("text_delta", ["text": "Choice saved"]), ("completed", [:])])
            case "Tea", "Coffee":
                let archived = body["message"] == "Tea"
                let owner = archived ? archiveID : internalID
                guard path == "/assistant/conversations/\(owner)/messages",
                      body["reply_to"].string == (archived ? questionID : handoffID),
                      body["screen"]["page"] == "assistant",
                      body["capabilities"].array.contains("internal_v1"),
                      body["tracking_mode"] == "confirm" else {
                    return respond(["detail": "This question is no longer current. Refresh the conversation."], 409)
                }
                stream([("started", [:]), ("text_delta", ["text": "Choice saved"]), ("completed", [:])])
            case "Reset":
                stream([("started", [:]), ("text_delta", ["text": "Retracted"]), ("answer_reset", [:]),
                        ("text_delta", ["text": "Replacement"]), ("completed", [:])])
            case "Drop":
                stream([("started", [:]), ("text_delta", ["text": "Partial"])])
            default: respond(["detail": "Unexpected question"], 422)
            }
        case let path where path.hasSuffix("/ack"):
            let run = url.deletingLastPathComponent().lastPathComponent
            if Self.dayRuns.withLock({ $0[run] }) == "offline" { return respond([:], 503) }
            send(204, Data())
        case "/assistant/task-proposals/\(proposalID)":
            respond(["content_hash": "verified", "proposal_id": .string(proposalID),
                     "operation_id": .string(operationID), "status": "pending", "source_completed_at": "2026-01-01T00:00:00Z"])
        case "/assistant/task-proposals/\(proposalID)/keep":
            guard request.httpMethod == "POST" else { return respond([:], 405) }
            respond(["schema_version": 1, "proposal_id": .string(proposalID),
                     "operation_id": .string(operationID), "status": "pending", "receipt": .null])
        case "/assistant/task-proposals/\(proposalID)/confirm":
            guard body["operation_id"].string == operationID, body["revision"] == 1,
                  UUID(uuidString: body["submission_id"].string ?? "") != nil else {
                return respond(["detail": "Missing submission id"], 422)
            }
            respond(["status": "checking", "conclusive": false], 202)
        case "/assistant/task-operations/status":
            guard let pointer = body["operations"].array.first, pointer["operation_id"].string == operationID,
                  pointer["submission_id"].string != nil else { return respond(["detail": "Missing pointer"], 409) }
            respond(["operations": [["proposal_id": .string(proposalID), "operation_id": .string(operationID),
                                     "status": "applied", "receipt": ["changes": []], "submission": ["state": "committed",
                                         "submission_id": pointer["submission_id"]]]]])
        default: respond(["detail": "Offline fixture"], 503)
        }
    }
}

@MainActor
struct AssistantSessionTests {
    private func run(_ body: (AssistantSession) async throws -> Void) async throws {
        let session = await syntheticAccountSession(protocolClass: AssistantFixture.self)
        let account = try #require(session.active)
        let storage = try AccountStorage(origin: account.origin, id: account.id)
        defer {
            storage.close()
            try? AccountStorage.erase(origin: account.origin, id: account.id)
            withExtendedLifetime(session) {}
        }
        let planner = try PlannerStore(account: account, storage: storage)
        let tracking = TrackingStore(account: account, storage: storage)
        planner.tracking = tracking
        try await body(AssistantSession(planner: planner, tracking: tracking, day: DayAssistant(planner: planner)))
    }

    @Test func commandPrivacyAndGuardedUndo() throws {
        var row: JSON = ["run_id": .string(questionID), "status": "completed", "private": true,
                         "tracking_result": ["status": "recorded", "undo_available": true]]
        let saved = try #require(AssistantCommand(row))
        #expect(saved.canUndo && saved.silent && !saved.pending)
        row["tracking_result"] = ["status": "undone"]
        row["private"] = false
        let undone = try #require(AssistantCommand(row))
        #expect(!undone.canUndo && !undone.silent)
        row["status"] = "queued"
        #expect(AssistantCommand(row)?.pending == true)
    }

    @Test func inputIsAvailableBeforeNetworkAndLeavingDoesNotStopWork() async throws {
        try await run { session in
            session.draft = "Check capabilities"
            session.send(session.draft)
            #expect(session.draft.isEmpty && session.sending && !session.expanded)
            session.appendDictation("My next message")
            session.detach()
            #expect(session.draft == "My next message" && !session.sending)
        }
    }

    @Test func conversationDictationAppendsWithoutSending() async throws {
        try await run { session in
            session.draft = "Plan"
            session.appendDictation("tomorrow morning")
            #expect(session.draft == "Plan tomorrow morning")
            #expect(!session.sending && session.exchanges.isEmpty)
        }
    }

    @Test func appActivityDoesNotForwardReportContext() async throws {
        try await run { session in
            session.updateScreen(.day, date: .now, extras: ["selected": ["previous"]])
            session.updateScreen(.appActivity, date: .now, extras: ["rows": [["label": "Private app"]]])
            #expect(session.context == ["page": "assistant"])
        }
    }

    private func waitForSend(_ session: AssistantSession) async throws {
        let deadline = ContinuousClock.now.advanced(by: .seconds(8))
        while session.sending && ContinuousClock.now < deadline { try await Task.sleep(for: .milliseconds(10)) }
        try #require(!session.sending)
    }

    @Test func syncedConfirmationModeUsesTheServerVersion() async throws {
        try await run { session in
            await session.syncPermissions()
            #expect(session.permitsAutomatic)
            await session.syncPermissions(["mode": "ask"])
            #expect(!session.permitsAutomatic)
            #expect(session.permissions["version"] == 1)
        }
    }

    @Test func recoveredQuestionAndHistoryCursorKeepTheirIdentities() async throws {
        try await run { session in
            await session.loadHistory()
            #expect(session.nextPage == archiveID)
            await session.loadHistory(more: true)
            #expect(session.history.count == 2)
            #expect(session.nextPage == nil)
            await session.open(archiveID, resume: true)
            #expect(session.exchanges.last?.ask["kind"] == "single")
            session.send("Tea")
            session.send("Tea")
            #expect(session.slots.isEmpty)
            try await waitForSend(session)
            #expect(session.issue == nil)
            #expect(session.exchanges.last?.answer == "Choice saved")
        }
    }

    @Test func handoffReplyTargetsTheNewOwnerAndLeavesQuickContext() async throws {
        try await run { session in
            session.planner.account.reviewPreferences.internalReviewLater = true
            session.send("Ask me", quick: ["run_id": .string(handoffID), "direct_internal": true])
            try await waitForSend(session)
            try #require(session.exchanges.last?.owner == internalID)
            #expect(session.exchanges.last?.reviewLater == false)
            session.send("Coffee")
            try await waitForSend(session)
            #expect(session.issue == nil)
            #expect(session.exchanges.last?.answer == "Choice saved")
        }
    }

    @Test func independentAmbientAndInternalSettingsControlWireMode() async throws {
        try await run { session in
            let choices = session.planner.account.reviewPreferences
            @MainActor func check(_ destination: Destination, mode: String) async throws {
                session.updateScreen(destination, date: .now, extras: [:])
                session.send("Check settings")
                try await waitForSend(session)
                #expect(session.issue == nil)
                #expect(session.exchanges.last?.answer == mode)
            }
            try await check(.day, mode: "review_later")
            try await check(.conversation, mode: "confirm")
            choices.internalReviewLater = true
            choices.ambientReviewLater = false
            try await check(.conversation, mode: "review_later")
            try await check(.day, mode: "confirm")
            choices.ambientReviewLater = true
            choices.alwaysConfirmChanges = true
            try await check(.day, mode: "confirm")
            try await check(.conversation, mode: "confirm")
            choices.alwaysConfirmChanges = false
            try await check(.conversation, mode: "review_later")
        }
    }

    @Test(arguments: [true, false], [true, false])
    func changingConfirmationBeforeDispatchNeverGrantsPermission(ambient: Bool, originallyAllowed: Bool) async throws {
        try await run { session in
            let choices = session.planner.account.reviewPreferences
            choices.internalReviewLater = true
            choices.alwaysConfirmChanges = !originallyAllowed
            session.updateScreen(ambient ? .day : .conversation, date: .now, extras: [:])
            session.send("Check settings")
            choices.alwaysConfirmChanges.toggle()
            try await waitForSend(session)
            #expect(session.exchanges.last?.answer == "confirm")
            #expect(session.exchanges.last?.reviewLater == false)
        }
    }

    @Test(arguments: [true, false], [true, false])
    func dayPermissionMustBePresentForBothTheOriginalAndReply(initially: Bool, stillAllowed: Bool) async throws {
        try await run { session in
            let choices = session.planner.account.reviewPreferences
            choices.ambientReviewLater = initially
            session.updateScreen(.day, date: .now, extras: [:])
            session.send("Schedule my break")
            try await waitForSend(session)
            choices.ambientReviewLater = true
            choices.alwaysConfirmChanges = !stillAllowed
            session.send("Choose tea")
            try await waitForSend(session)
            #expect(session.issue == nil)
            #expect(session.exchanges.last?.answer == (initially && stillAllowed ? "continue" : "confirm"))
        }
    }

    @Test(arguments: [Destination.day, .habits, .conversation])
    func onlyDayTurnsSendDirectOptionCapability(_ destination: Destination) async throws {
        try await run { session in
            session.updateScreen(destination, date: .now, extras: [:])
            session.send("Check capabilities")
            try await waitForSend(session)
            try #require(session.issue == nil && session.exchanges.last?.status == "completed")
            let capabilities = try #require(session.exchanges.last?.answer).split(separator: ",")
            #expect(capabilities.contains("day_option_actions_v1") == (destination == .day))
            if destination == .day {
                #expect(capabilities.contains("day_actions_v1") && capabilities.contains("day_ranges_v1"))
            }
        }
    }

    @Test(arguments: [false, true])
    func directDayChoiceShowsSavedResultAndCollapses(lostReply: Bool) async throws {
        try await run { session in
            session.planner.account.reviewPreferences.ambientReviewLater = true
            session.updateScreen(.day, date: try #require(session.day.axis.calendarDate("2026-12-21")), extras: [:])
            session.send(lostReply ? "Offer lunch times with lost reply" : "Offer lunch times")
            try await waitForSend(session)
            let question = try #require(session.exchanges.last)
            try #require(question.ask["kind"] == "single" && question.ask["direct_actions"] == true)
            try #require(session.expanded && session.day.range == nil && session.day.result == nil)
            let option = try #require(question.ask["options"].array.first?.string)
            session.send(option)
            try await waitForSend(session)

            try #require(session.issue == nil && session.exchanges.count == 2)
            let saved = try #require(session.exchanges.last)
            let result = try #require(session.day.result)
            #expect(saved.status == "completed" && saved.answer.isEmpty)
            #expect(session.day.runID == saved.id && saved.id != question.id)
            #expect(saved.result == result && result["status"] == "recorded" && result["action"] == "day")
            #expect(result["undo_available"] == true && result["planned_block_ids"].array == [8])
            #expect(session.day.arrivals.map(\.id) == ["plan.8"])
            #expect(session.day.range == nil && !session.expanded)
        }
    }

    @Test func repeatedAcknowledgementFailurePreservesQuestionForExplicitRetry() async throws {
        AssistantFixture.acknowledgementCount.withLock { $0 = 0 }
        try await run { session in
            await session.open(retryOwner, resume: true)
            session.send("Retry choice")
            try await waitForSend(session)
            #expect(session.issue != nil)
            #expect(session.exchanges.last?.id == lostAckID)
            #expect(session.exchanges.last?.ask["kind"] == "single")
            session.send("Retry choice")
            try await waitForSend(session)
            #expect(session.issue == nil)
            #expect(session.exchanges.last?.answer == "Choice saved")
        }
    }

    @Test(arguments: ["Plan lunch", "Plan lunch stale", "Plan lunch offline", "Plan lunch interrupted"])
    func dayRangeHandlesUncertainSavesAndUndo(_ message: String) async throws {
        try await run { session in
            let day = session.day
            let date = try #require(day.axis.calendarDate("2026-12-21"))
            session.updateScreen(.day, date: date, extras: [:])
            session.send(message)
            try await waitForSend(session)
            if message.hasSuffix("interrupted") {
                #expect(day.range == nil && !day.canReply)
                #expect(session.exchanges.last?.status == "interrupted")
                return
            }
            let question = try #require(day.runID)
            await day.load()
            let original = try #require(day.range)
            let selection = original.shift(.end, by: -30)
            day.change(selection)
            try #require(day.canReply)
            day.schedule()
            day.schedule()
            try await waitForSend(session)
            if message.hasSuffix("offline") {
                #expect(session.issue != nil && session.exchanges.count == 1)
                #expect(day.runID == question && day.range == selection)
                #expect(session.draft.isEmpty)
                return
            }
            try #require(session.exchanges.count == 2 && session.issue == nil)
            let save = try #require(session.exchanges.last)
            #expect(save.id != question && save.id == day.runID)
            #expect(save.status == "completed" && save.problem == nil && save.result["status"] == "recorded")
            #expect(day.arrivals.map(\.id) == ["plan.8"])
            #expect(day.range == nil && session.draft.isEmpty)
            await day.undo()
            if message.hasSuffix("stale") {
                #expect(day.result?["status"] == "recorded" && day.problem != nil)
                #expect(session.exchanges.last?.result["undo_available"] == false)
            } else {
                #expect(day.result?["status"] == "undone" && day.problem == nil)
                #expect(session.exchanges.last?.result["status"] == "undone")
                #expect(day.arrivals.isEmpty)
            }
        }
    }

    @Test func dismissingTimeQuestionSendsCancellationWithoutASchedulingPayload() async throws {
        try await run { session in
            session.updateScreen(.day, date: .now, extras: [:])
            session.send("Plan lunch")
            try await waitForSend(session)
            try #require(session.day.canRespond)
            session.day.dismissQuestion()
            try await waitForSend(session)
            #expect(session.day.range == nil && session.day.result == nil)
            #expect(session.exchanges.last?.answer == "Request cancelled.")
            #expect(session.planner.operations.isEmpty)
        }
    }

    @Test func cancellingSingleChoiceQuestionEndsTheRequestWithoutContinuingScheduling() async throws {
        try await run { session in
            session.updateScreen(.day, date: .now, extras: [:])
            session.send("Schedule my break")
            try await waitForSend(session)
            try #require(session.exchanges.last?.ask["kind"] == "single")
            session.send("Cancel request")
            try await waitForSend(session)
            #expect(session.issue == nil)
            #expect(session.exchanges.last?.answer == "Request cancelled.")
            #expect(session.exchanges.last?.ask.isNull == true)
        }
    }

    @Test func streamedRetractionAndMissingCompletionRemainDistinct() async throws {
        try await run { session in
            await session.current()
            session.send("Reset")
            try await waitForSend(session)
            #expect(session.issue == nil)
            #expect(session.exchanges.last?.answer == "Replacement")
            session.send("Drop")
            try await waitForSend(session)
            #expect(session.issue != nil)
            #expect(session.exchanges.last?.status == "interrupted")
        }
    }

    @Test(arguments: [true, false])
    func taskDraftFollowsTheNextTurnAndCanBeKeptBeforeReplacement(ambient: Bool) async throws {
        try await run { session in
            session.updateScreen(ambient ? .battlePlan : .conversation, date: .now, extras: [:])
            session.send("Create a Task")
            try await waitForSend(session)
            let draft = try #require(session.exchanges.last?.reviews.first)
            if ambient {
                session.send("Check Habits")
                try await waitForSend(session)
                #expect(session.decisions.results[draft.id]?["status"] == "pending")
            }
            session.send("Check settings")
            try await waitForSend(session)
            try #require(session.decisions.results[draft.id]?["status"] == "suspended")
            if ambient {
                session.send("Check Habits")
                try await waitForSend(session)
                #expect(session.decisions.results[draft.id]?["status"] == "suspended")
            }
            await session.decisions.perform("confirm", draft, historical: false)
            #expect(!session.decisions.pending && session.decisions.issue == nil)
            await session.decisions.perform("keep", draft, historical: false)
            try #require(session.decisions.results[draft.id]?["status"] == "pending")

            session.send("Replace a Task")
            try await waitForSend(session)
            try #require(session.issue == nil && session.exchanges.last?.reviews.first?.id == replacementID)
            #expect(session.decisions.results[draft.id]?["status"] == "replaced")
            #expect(session.decisions.results[replacementID] == nil)
        }
    }

    @Test func editingAnExistingTaskDoesNotSuspendItAfterAnotherQuestion() async throws {
        try await run { session in
            session.send("Edit a Task")
            try await waitForSend(session)
            let review = try #require(session.exchanges.last?.reviews.first)
            session.send("Reset")
            try await waitForSend(session)
            #expect(session.issue == nil && session.decisions.results[review.id] == nil)
            session.send("Replace a Task")
            try await waitForSend(session)
            #expect(session.decisions.results[review.id]?["status"] == "replaced")
        }
    }

    @Test func interruptedTurnKeepsThePreviousTaskSuspended() async throws {
        try await run { session in
            session.send("Create a Task")
            try await waitForSend(session)
            let draft = try #require(session.exchanges.last?.reviews.first)
            session.send("Drop")
            try await waitForSend(session)
            #expect(session.exchanges.last?.status == "interrupted")
            #expect(session.decisions.results[draft.id]?["status"] == "suspended")
        }
    }

    @Test func replacingAndCancellingAHabitReviewDismissesOnlyTheNamedCard() async throws {
        try await run { session in
            session.updateScreen(.habits, date: .now, extras: [:])
            session.send("Tick a Habit")
            try await waitForSend(session)
            let original = try #require(session.exchanges.last?.reviews.first)
            session.send("Change the tick")
            try await waitForSend(session)
            let replacement = try #require(session.exchanges.last?.reviews.first)
            try #require(original.id != replacement.id && session.issue == nil)
            #expect(session.decisions.results[original.id]?["status"] == "dismissed")
            #expect(session.decisions.results[replacement.id] == nil)
            await session.decisions.perform("confirm", original, historical: false)
            #expect(!session.decisions.pending && session.decisions.issue == nil)
            session.send("Dismiss the tick")
            try await waitForSend(session)
            #expect(session.exchanges.last?.answer == "Habit review dismissed.")
            #expect(session.decisions.results[replacement.id]?["status"] == "dismissed")
        }
    }

    @Test(arguments: ["confirm", "dismiss", "historical"])
    func signedInAssistantOmitsDeviceSettingsAndLeavesFocusUnchanged(_ action: String) async throws {
        try await run { session in
            session.planner.account.reviewPreferences.internalReviewLater = true
            session.tracking.configureFocus(wake: true)
            session.send("Change Focus")
            try await waitForSend(session)
            let exchange = try #require(session.exchanges.last)
            try #require(exchange.status == "completed")
            let review = try #require(exchange.reviews.first)
            #expect(session.tracking.keepAwake)
            #expect(review.proposal["device_change"]["enabled"] == false)
            await session.decisions.perform(action == "dismiss" ? "dismiss" : "confirm", review,
                                            historical: action == "historical")
            let reopened = TrackingStore(account: session.planner.account, storage: session.planner.storage)
            #expect(reopened.keepAwake && session.tracking.keepAwake)
            #expect(session.decisions.results[proposalID] == nil && session.decisions.issue != nil)
            #expect(!session.decisions.pending)
        }
    }

    @Test func accountChecksIncludeRejectedRecordingsAndUnsyncedPlannerEdits() async throws {
        try await run { session in
            let planner = session.planner
            var journal = TrackingJournal(account: planner.account.id, origin: planner.account.origin)
            try journal.accept(["protocol": "activity-online-v1", "full_snapshot": true, "offline_ready": true,
                                "server_at": TrackingTime.stamp(.now), "cursor": 1, "records": []])
            try journal.append(.start, now: .now, fields: ["name": "Review"])
            journal.rejectPending()
            try planner.storage.write(JSONEncoder().encode(journal), for: "activity-v1")
            let tracking = TrackingStore(account: planner.account, storage: planner.storage)
            planner.tracking = tracking
            let assistant = AssistantSession(planner: planner, tracking: tracking, day: DayAssistant(planner: planner))
            let work = AccountWork(assistant: assistant, voice: VoiceCapture(planner: planner, tracking: tracking))
            #expect(!tracking.hasPendingChanges)
            #expect(work.pending)
            try tracking.markReviewed()
            #expect(!work.pending)
            await planner.refresh()
            try planner.createTask(["title": "Synthetic"], subtasks: [])
            #expect(work.pending)
            await planner.refresh()
            let queued = try #require(planner.operations.first)
            #expect(queued.rejection != nil)
            #expect(work.pending)
            try planner.discard(queued)
            #expect(!work.pending)
            planner.close()
        }
    }

    @Test func interruptedSubmissionIsRecoveredFromPersistedOperationWithoutResubmission() async throws {
        try await run { session in
            let work = AccountWork(assistant: session, voice: VoiceCapture(planner: session.planner, tracking: session.tracking))
            #expect(!work.pending)
            let proposal: JSON = ["proposal_id": .string(proposalID), "operation_id": .string(operationID),
                                  "schema_version": 1, "revision": 1, "content_hash": "verified",
                                  "conversation_id": .string(internalID), "originating_run_id": .string(questionID),
                                  "review_targets": [["title": "Example"]]]
            let review = try AssistantReview(family: .task, proposal: proposal, conversation: internalID, run: questionID)
            await session.decisions.perform("confirm", review, historical: false)
            try #require(session.decisions.pending)
            #expect(work.pending)
            let reloaded = ProposalDecisions(planner: session.planner, tracking: session.tracking)
            #expect(reloaded.pending)
            await reloaded.recover()
            #expect(!reloaded.pending)
            #expect(reloaded.results[proposalID]?["status"] == "applied")
        }
    }
}

@Test @MainActor func notificationStateRejectsLateResultsAndKeepsReadQuestions() {
    let store = NotificationInbox()
    let question: JSON = ["id": .string(internalID), "run_id": .string(questionID), "version": 3,
                          "section": "attention", "unread": false]
    store.receive(["enabled": true, "revision": 5, "items": [question]])
    store.receive(["enabled": true, "revision": 4, "items": []])
    #expect(store.items.first?.ref == ["id": .string(internalID), "version": 3])
    #expect(store.attention && store.unread.isEmpty)
    store.receive(["enabled": false, "revision": 0, "items": []])
    #expect(store.items.isEmpty && !store.enabled)
}

@Test @MainActor func notificationResponseFinishesOnMainAfterRoutingEvenWhenReceivedOffMain() async {
    let delivery = AssistantDelivery.shared
    let previous = delivery.pending
    defer { delivery.pending = previous }
    let id = UUID().uuidString.lowercased()
    for valid in [false, true] {
        delivery.pending = nil
        let completedOnMain = await Task.detached {
            await withCheckedContinuation { continuation in
                let info: [AnyHashable: Any] = valid ? ["binding": "alice", "id": id, "version": 4] : [:]
                AssistantAppDelegate.receiveTap(info, action: "view") {
                    continuation.resume(returning: Thread.isMainThread)
                }
            }
        }.value
        #expect(completedOnMain)
        #expect(delivery.pending == (valid ? AssistantTap(binding: "alice", id: id, version: 4, action: "view") : nil))
    }
}

@Test func systemActionsRequireOriginalBindingAndCurrentResult() throws {
    let id = UUID().uuidString.lowercased()
    let row = try #require(PlannerNotice(["id": .string(id), "run_id": .string(id), "version": 4,
                                          "unread": true, "actions": ["undo"]]))
    let tap = AssistantTap(binding: "alice", id: id, version: 4, action: "undo")
    #expect(tap.matches(row, binding: "alice"))
    #expect(!tap.matches(row, binding: "bob"))
    #expect(!AssistantTap(binding: "alice", id: id, version: 3, action: "undo").matches(row, binding: "alice"))
    #expect(!AssistantTap(binding: "alice", id: id, version: 4, action: "apply_group").matches(row, binding: "alice"))
}

@Test func backgroundAlertsRequirePermissionMatchingLoginAndFreshRevision() {
    let packet: JSON = ["binding": "alice", "revision": 4]
    #expect(acceptAlert(packet, binding: "alice", enabled: true, revision: 4, visible: false))
    #expect(!acceptAlert(packet, binding: "bob", enabled: true, revision: 4, visible: false))
    #expect(!acceptAlert(packet, binding: "alice", enabled: false, revision: 4, visible: false))
    #expect(!acceptAlert(packet, binding: "alice", enabled: true, revision: 5, visible: false))
    #expect(!acceptAlert(packet, binding: "alice", enabled: true, revision: 4, visible: true))
    let removal = packet.merging(["withdraw": true])
    #expect(acceptAlert(removal, binding: "alice", enabled: true, revision: 4, visible: true))
    #expect(!acceptAlert(removal, binding: "", enabled: true, revision: 4, visible: true))
}

@Test @MainActor func resolvingLastUnreadUpdateClearsStickySummary() {
    let store = NotificationInbox()
    let summary: JSON = ["id": .string(internalID), "run_id": .string(internalID), "version": 3,
                         "source": "digest", "unread": true]
    store.receive(["enabled": true, "revision": 3, "items": [summary], "alert": summary, "duration": 0])
    #expect(store.alert?.id == internalID)
    store.receive(["enabled": true, "revision": 4, "items": [], "duration": 0])
    #expect(store.alert == nil)
}
