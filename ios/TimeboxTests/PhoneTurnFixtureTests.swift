import Foundation
import Testing
import TimeboxCore
@testable import Timebox

/// Use the disposable API directly. The HTTP fault proxy on 18290 does not
/// proxy WebSockets. Only the model response is synthetic and no credentials
/// for a model provider are required.
@MainActor
struct PhoneTurnFixtureTests {
    private actor Received {
        var events = [String: JSON]()
        var calls = 0
        func called() { calls += 1 }
        func record(_ kind: String, _ event: JSON) { events[kind] = event }
    }

    private func exchange(_ account: ActiveAccount, body: JSON, conversation: String?,
                          limit: Bool = false) async throws -> Received {
        let received = Received()
        let gateway = PhoneGateway()
        let model = "fixture-phone"
        let initial = PhoneInference.initial(model: model, body: body, conversation: conversation)
        try await account.deviceTurn { request in
            let socket = gateway.socket(for: request)
            try await PhoneInference.exchange(socket, initial: initial) { frame in
                let call = try #require(frame["call"].string)
                let payload = try PhoneInference.payload(frame["payload"], model: model)
                #expect(frame["payload"]["model"].string == model)
                #expect(payload["store"] == false && payload["stream"] == true)
                await received.called()
                if limit {
                    try await PhoneInference.send(["call": .string(call), "type": "limit"], to: socket)
                    return
                }
                let output: JSON
                if conversation != nil {
                    output = ["type": "response.output_text.delta", "delta": "Hello from the phone"]
                } else {
                    let args = #"{"outcome":"stop","task_type":null,"effective_time":null,"question":null}"#
                    output = ["type": "response.output_item.done", "item": [
                        "type": "function_call", "name": "TrackingDecision",
                        "call_id": "call_fixture", "arguments": .string(args)
                    ]]
                }
                for event: JSON in [output, ["type": "response.completed"]] {
                    let normalized = try #require(try PhoneInference.normalized(event, call: call))
                    try await PhoneInference.send(normalized, to: socket)
                }
            } onEvent: { kind, event in
                await received.record(kind, event)
            }
        }
        return received
    }

    @Test(.enabled(if: ProcessInfo.processInfo.environment["TIMEBOX_ACCOUNT_FIXTURE"] == "1"),
          .timeLimit(.minutes(1)))
    func assistantAndQuickTrackingUseAuthenticatedSockets() async throws {
        let session = AccountSession(deployment: AccountDeployment(port: 18291), storage: DisposableCredential())
        await session.restore()
        await session.signIn(.alice)
        defer { session.signOut() }
        let account = try #require(session.active)
        let created = try await account.data(.init(.post, "assistant/conversations", body: Data("{}".utf8)))
        let conversation = try #require(try JSONDecoder().decode(JSON.self, from: created)["conversation_id"].string)
        let body: JSON = ["message": "Hello", "run_id": .string(UUID().uuidString.lowercased())]
        let assistant = try await exchange(account, body: body, conversation: conversation)
        let events = await assistant.events
        #expect(await assistant.calls == 1)
        #expect(events["started"] != nil && events["completed"] != nil)
        #expect(events["text_delta"]?["text"] == "Hello from the phone")

        var attempt = QuickAttempt(endpoint: account.origin.absoluteString, device: UUID().uuidString.lowercased(),
                                   date: .now, command: "Stop tracking")
        let request = attempt.prepare(current: nil)
        let first = try await exchange(account, body: request, conversation: nil)
        let result = try #require(await first.events["quick"])
        #expect(result["action"] == "stop")
        #expect(await first.calls == 1)
        let replay = try await exchange(account, body: request, conversation: nil)
        #expect(await replay.calls == 0)
        #expect(await replay.events["quick"] == result)

        var limited = QuickAttempt(endpoint: account.origin.absoluteString, device: UUID().uuidString.lowercased(),
                                   date: .now, command: "Stop tracking")
        do {
            _ = try await exchange(account, body: limited.prepare(current: nil), conversation: nil, limit: true)
            Issue.record("Expected the phone model usage limit")
        } catch let error as PhonePlanError {
            #expect(error == .limit)
        }
        #expect(session.active === account)
    }
}
