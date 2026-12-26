import Foundation
import Testing
import TimeboxCore
@testable import Timebox

@MainActor
private final class DayFixtureCredentials: AccountCredentialStore {
    private var value: StoredAccount?
    func read() -> StoredAccount? { value }
    func write(_ value: StoredAccount?) { self.value = value }
}

/// New User belongs to this test. Bob can use the Day dock independently.
@MainActor
struct DayAssistantFixtureTests {
    private func waitForStream(_ assistant: AssistantSession) async throws {
        let limit = ContinuousClock.now.advanced(by: .seconds(30))
        while assistant.sending && ContinuousClock.now < limit {
            try await Task.sleep(for: .milliseconds(25))
        }
        try #require(!assistant.sending)
    }

    private func waitForAnswer(_ assistant: AssistantSession) async throws {
        try await waitForStream(assistant)
        try #require(assistant.issue == nil)
        try #require(assistant.exchanges.last?.status == "completed")
    }

    private func resumeInterruptedQuestion(planner: PlannerStore, tracking: TrackingStore) async throws {
        func session() -> AssistantSession {
            AssistantSession(planner: planner, tracking: tracking, day: DayAssistant(planner: planner))
        }
        let assistant = session()
        await assistant.current()
        let owner = try #require(assistant.conversation)
        let path = "assistant/conversations/\(owner)"
        assistant.send("Ask about drinks")
        try await waitForStream(assistant)
        let interrupted = try #require(assistant.exchanges.last)
        try #require(interrupted.status == "interrupted" && assistant.issue != nil)
        #expect(interrupted.ask["prompt"] == "Tea or coffee?")
        let saved = try await planner.request(.get, path)["attempts"].array
        try #require(saved.count == 1 && saved[0]["run_id"].string == interrupted.id)
        #expect(saved[0]["status"] == "completed" && saved[0]["acknowledged"] == false)

        await assistant.control(owner, "archive")
        try #require(assistant.history.allSatisfy { $0["conversation_id"].string != owner })
        let reopened = session()
        reopened.archived = true
        await reopened.loadHistory()
        let item = try #require(reopened.history.first { $0["conversation_id"].string == owner })
        #expect(item["archived"] == true && item["closed_at"].isNull)
        await reopened.control(owner, "restore")
        try #require(reopened.history.allSatisfy { $0["conversation_id"].string != owner })
        await reopened.open(owner, resume: true)
        try #require(reopened.issue == nil && !reopened.ended && reopened.conversation == owner)
        let question = try #require(reopened.exchanges.last)
        try #require(question.historical && question.id == interrupted.id && question.status == "completed")
        #expect(question.ask["options"].array == ["Tea", "Coffee"])
        let acknowledged = try await planner.request(.get, path)["attempts"].array
        #expect(acknowledged.first?["acknowledged"] == true)
        reopened.send("Tea")
        reopened.send("Tea")
        try await waitForAnswer(reopened)
        let reply = try #require(reopened.exchanges.last)
        #expect(reply.owner == owner && reply.answer == "Tea selected.")
        let restored = session()
        await restored.current()
        try #require(restored.issue == nil && restored.conversation == owner)
        #expect(restored.exchanges.map(\.id) == [interrupted.id, reply.id])
        #expect(restored.exchanges.map(\.question) == ["Ask about drinks", "Tea"])
        #expect(restored.exchanges.last?.answer == "Tea selected.")
    }

    @Test(.enabled(if: ProcessInfo.processInfo.environment["TIMEBOX_DAY_ASSISTANT_FIXTURE"] == "1"),
          .timeLimit(.minutes(2)))
    func scheduleRecoverUndoAndReviewAgainstFastAPI() async throws {
        let deployment = AccountDeployment(port: 18419)
        let api = try TimeboxAPI(baseURL: deployment.origin)
        let marker = try await api.send(.init(.get, "ios-day-assistant-fixture"), as: JSON.self)
        try #require(marker == ["script": "day-range-v1"])

        let login = AccountSession(deployment: deployment, storage: DayFixtureCredentials())
        await login.restore()
        await login.signIn(.new)
        let account = try #require(login.active)
        let partition = UUID()
        defer {
            try? AccountStorage.erase(origin: account.origin, id: partition)
            login.signOut()
        }
        let storage = try AccountStorage(origin: account.origin, id: partition)
        let planner = try PlannerStore(account: account, storage: storage)
        let tracking = TrackingStore(account: account, storage: storage)
        planner.tracking = tracking
        tracking.planner = planner
        defer { planner.close() }
        await planner.refresh()
        await tracking.refresh()
        try #require(planner.writesEnabled && tracking.ready)
        let day = DayAssistant(planner: planner)
        let assistant = AssistantSession(planner: planner, tracking: tracking, day: day)
        let today = day.axis.clock.now
        let key = planner.clock.dateKey(for: today)
        let tomorrow = planner.clock.dateKey(for: day.axis.shift(today, by: 1))

        func plans(_ date: String) async throws -> [JSON] {
            let saved = try await planner.request(.get, "days/\(date)")
            return saved["time_blocks"].array.filter { $0["lane"] == "planned" }
        }

        func ask(_ text: String) async throws -> DayAssistantRange {
            assistant.updateScreen(.day, date: today, extras: [:])
            assistant.send(text)
            try await waitForAnswer(assistant)
            await day.load()
            try #require(day.canRespond && !assistant.expanded)
            return try #require(day.range)
        }

        try #require(try await plans(key).isEmpty, "Restart the disposable Day fixture before this journey.")
        let preview = try await ask("Plan lunch tomorrow")
        #expect(preview.key == tomorrow)
        day.change(preview.shift(.move, by: 25))
        #expect(try await plans(tomorrow).isEmpty)
        day.dismissQuestion()
        try await waitForAnswer(assistant)
        #expect(day.range == nil && day.result == nil)
        #expect(assistant.exchanges.last?.answer == "Request cancelled.")
        #expect(try await plans(tomorrow).isEmpty)

        var undone = [String]()
        for lost in [false, true] {
            let draft = try await ask(lost ? "Plan lunch recovery" : "Plan lunch")
            try #require(draft.key == key && draft.start == 720 && draft.end == 780)
            let selected = draft.shift(.move, by: 7).shift(.end, by: -30)
            day.change(selected)
            let count = assistant.exchanges.count
            // The pending Day question still owns the reply after a screen change.
            assistant.updateScreen(.battlePlan, date: today, extras: [:])
            day.schedule()
            day.schedule()
            try await waitForAnswer(assistant)
            try #require(assistant.exchanges.count == count + 1)
            let run = try #require(assistant.exchanges.last)
            try #require(run.id == day.runID && run.result["action"] == "day")
            #expect(run.question == selected.answer)
            #expect((run.sequence == 0) == lost)
            #expect(day.result?["undo_available"] == true && day.range == nil)
            let receipt = try await planner.request(.get, "assistant/tracking-results/\(run.id)")
            try #require(receipt["status"] == "recorded")
            let created = try await plans(key)
            try #require(created.count == 1)
            let block = created[0]
            #expect(block["name"].string == selected.name)
            #expect(block["start_minute"].int == 727 && block["end_minute"].int == 757)
            #expect(receipt["planned_block_ids"].array == [block["id"]])
            #expect(day.arrivals.map(\.id) == ["plan.\(block.id)"])

            await day.undo()
            try #require(day.result?["status"] == "undone" && day.problem == nil)
            #expect(assistant.exchanges.last?.result["status"] == "undone")
            let duplicate = try await planner.request(.post, "assistant/runs/\(run.id)/undo", body: [:])
            #expect(duplicate["status"] == "undone")
            #expect(try await plans(key).isEmpty)
            undone.append(run.id)
        }

        // A manual edit invalidates the inverse. Neither Undo nor a later
        // scheduling suggestion may overwrite the newly edited block.
        _ = try await ask("Plan lunch")
        day.schedule()
        try await waitForAnswer(assistant)
        let original = try #require(try await plans(key).first)
        let path = "days/\(key)/blocks/\(original.id)"
        try await planner.request(.patch, path, body: ["note": "Later manual edit"])
        await day.undo()
        try #require(day.problem != nil && day.result?["undo_available"] == false)
        let overlapping = try await ask("Plan lunch")
        try #require(day.conflict?.record.id == original.id)
        let alternative = try #require(day.alternative)
        #expect(alternative.start == overlapping.end && alternative.minutes == overlapping.minutes)
        day.change(alternative)
        account.reviewPreferences.alwaysConfirmChanges = true
        day.schedule()
        try await waitForAnswer(assistant)
        let review = try #require(assistant.exchanges.last)
        #expect(review.reviews.first?.family == .planning)
        #expect(review.result.isNull && day.result == nil)
        let after = try await plans(key)
        #expect(after.map(\.id) == [original.id])
        #expect(after.first?["note"] == "Later manual edit")

        let declined = try #require(review.reviews.first)
        await assistant.decisions.perform("dismiss", declined, historical: false)
        #expect(assistant.decisions.results[declined.id]?["status"] == "dismissed")
        #expect(try await plans(key).map(\.id) == [original.id])

        _ = try await ask("Plan lunch tomorrow")
        day.schedule()
        try await waitForAnswer(assistant)
        let proposal = try #require(assistant.exchanges.last?.reviews.first)
        try #require(proposal.family == .planning && proposal.id != declined.id)
        #expect(try await plans(tomorrow).isEmpty)
        // The server commits and drops the first confirmation. Recover the
        // receipt from the proposal ID, even after reopening the local store.
        await assistant.decisions.perform("confirm", proposal, historical: false)
        try #require(assistant.decisions.pending && assistant.decisions.issue != nil)
        let recovered = ProposalDecisions(planner: planner, tracking: tracking)
        try #require(recovered.pending)
        await recovered.recover()
        let receipt = try #require(recovered.results[proposal.id])
        try #require(receipt["status"] == "applied" && !recovered.pending)
        await assistant.decisions.recover()
        #expect(assistant.decisions.results[proposal.id] == receipt)
        let repeated = try await planner.request(.post, "assistant/planning-proposals/\(proposal.id)/confirm", body: [:])
        #expect(repeated == receipt)
        let confirmed = try await plans(tomorrow)
        try #require(confirmed.count == 1)
        #expect(confirmed[0]["start_minute"] == 720 && confirmed[0]["end_minute"] == 780)

        await assistant.open(review.owner)
        try #require(assistant.issue == nil)
        for id in undone {
            let saved = try #require(assistant.exchanges.first { $0.id == id })
            #expect(saved.historical && saved.result["status"] == "undone")
        }
        #expect(assistant.exchanges.last?.reviews.first?.id == proposal.id)
        try await resumeInterruptedQuestion(planner: planner, tracking: tracking)
        #expect(try await plans(key).map(\.id) == [original.id])
    }
}
