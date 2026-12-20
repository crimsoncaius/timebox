import Foundation
import Testing
import TimeboxCore
@testable import Timebox

@MainActor
private final class DomainFixtureCredentials: AccountCredentialStore {
    private var value: StoredAccount?
    func read() -> StoredAccount? { value }
    func write(_ value: StoredAccount?) { self.value = value }
}

/// Alice is independent from the Day scheduling and conversation recovery tests.
@MainActor
struct AssistantDomainFixtureTests {
    @Test(.enabled(if: ProcessInfo.processInfo.environment["TIMEBOX_DAY_ASSISTANT_FIXTURE"] == "1"),
          .timeLimit(.minutes(2)))
    func dismissThenRecoverReportingTimeZoneAfterLostConfirmation() async throws {
        let deployment = AccountDeployment(port: 18419)
        let api = try TimeboxAPI(baseURL: deployment.origin)
        let marker = try await api.send(.init(.get, "ios-day-assistant-fixture"), as: JSON.self)
        try #require(marker == ["script": "day-range-v1"])
        func login() async throws -> AccountSession {
            let session = AccountSession(deployment: deployment, storage: DomainFixtureCredentials())
            await session.restore()
            await session.signIn(.alice)
            try #require(session.active != nil)
            return session
        }
        let session = try await login()
        let account = try #require(session.active)
        let partition = UUID()
        defer {
            session.signOut()
            try? AccountStorage.erase(origin: account.origin, id: partition)
        }
        func open() throws -> AssistantSession {
            let storage = try AccountStorage(origin: account.origin, id: partition)
            let planner = try PlannerStore(account: account, storage: storage)
            let tracking = TrackingStore(account: account, storage: storage)
            planner.tracking = tracking
            tracking.planner = planner
            return AssistantSession(planner: planner, tracking: tracking, day: DayAssistant(planner: planner))
        }
        func activity(_ reader: ActiveAccount) async throws -> JSON {
            let data = try await reader.data(.init(.get, "activity"))
            return try JSONDecoder().decode(JSON.self, from: data)
        }
        func ask(_ assistant: AssistantSession, for zone: String) async throws -> AssistantReview {
            let count = assistant.exchanges.count
            assistant.send("Set reporting time zone to \(zone)")
            let limit = ContinuousClock.now.advanced(by: .seconds(30))
            while assistant.sending && ContinuousClock.now < limit {
                try await Task.sleep(for: .milliseconds(25))
            }
            try #require(!assistant.sending && assistant.issue == nil)
            try #require(assistant.exchanges.count == count + 1)
            let turn = try #require(assistant.exchanges.last)
            try #require(turn.status == "completed" && turn.reviews.count == 1)
            let review = turn.reviews[0]
            try #require(review.family == .domain && review.proposal["kind"] == "setting")
            #expect(review.proposal["applier"] == "server" && review.proposal["status"] == "pending")
            let change = try #require(review.proposal["changes"].array.first)
            #expect(change["setting"] == "reporting_timezone" && change["scope"] == "all devices")
            #expect(change["before"] == assistant.tracking.snapshot["reporting_timezone"])
            #expect(change["after"].string == zone)
            return review
        }

        let assistant = try open()
        defer { assistant.planner.close() }
        await assistant.planner.refresh()
        await assistant.tracking.refresh()
        try #require(assistant.planner.writesEnabled && assistant.tracking.ready)
        let initial = try await activity(account)
        try #require(initial["reporting_timezone"] == "Asia/Singapore")
        let cursor = try #require(initial["cursor"].int)
        let declined = try await ask(assistant, for: "UTC")
        await assistant.decisions.perform("dismiss", declined, historical: false)
        #expect(assistant.decisions.results[declined.id]?["status"] == "dismissed")
        let proposal = try await ask(assistant, for: "UTC")
        try #require(proposal.id != declined.id)
        let unchanged = try await activity(account)
        #expect(unchanged["reporting_timezone"] == "Asia/Singapore" && unchanged["cursor"].int == cursor)

        // Only the reply is lost. Reopen the encrypted store and recover the
        // decision by ID before allowing any further change.
        await assistant.decisions.perform("confirm", proposal, historical: false)
        try #require(assistant.decisions.pending && assistant.decisions.issue != nil)
        assistant.planner.close()
        let reopened = try open()
        defer { reopened.planner.close() }
        let decisions = reopened.decisions
        try #require(decisions.pending && decisions.pointer["proposal_id"].string == proposal.id)
        #expect(decisions.pointer["family"] == "domain" && !reopened.planner.writesEnabled)
        await decisions.recover()
        let applied = try #require(decisions.results[proposal.id])
        try #require(applied["status"] == "applied" && !decisions.pending && decisions.issue == nil)
        #expect(applied["receipt"]["reporting_timezone"] == "UTC")
        #expect(reopened.tracking.snapshot["reporting_timezone"] == "UTC")
        #expect(reopened.planner.writesEnabled && reopened.tracking.ready)
        let path = "ios-day-assistant-fixture/domain/\(proposal.id)"
        let log = try await api.send(.init(.get, path), as: JSON.self)
        #expect(log["calls"] == ["confirm", "GET"])
        let repeated = try await reopened.planner.request(
            .post, "assistant/domain-proposals/\(proposal.id)/confirm", body: [:]
        )
        #expect(repeated == applied)

        let second = try await login()
        defer { second.signOut() }
        let reader = try #require(second.active)
        try #require(reader.id == account.id)
        let changed = try await activity(reader)
        #expect(changed["reporting_timezone"] == "UTC" && changed["cursor"].int == cursor + 1)
        let owner = try #require(assistant.conversation)
        await reopened.open(owner)
        try #require(reopened.issue == nil)
        #expect(reopened.decisions.results[declined.id]?["status"] == "dismissed")
        #expect(reopened.decisions.results[proposal.id]?["receipt"] == applied["receipt"])

        let restore = try await ask(reopened, for: "Asia/Singapore")
        #expect(try await activity(reader)["reporting_timezone"] == "UTC")
        await decisions.perform("confirm", restore, historical: false)
        #expect(decisions.results[restore.id]?["status"] == "applied")
        let restored = try await activity(reader)
        #expect(restored["reporting_timezone"] == "Asia/Singapore" && restored["cursor"].int == cursor + 2)
    }
}
