import Foundation
import Security
import Synchronization
import Testing
import TimeboxCore
@testable import Timebox

@MainActor
private final class FakePhoneStorage: PhonePlanStorage {
    var slots = [String: Data]()
    var data: Data? {
        get { slots["chatgpt.v1"] }
        set { slots["chatgpt.v1"] = newValue }
    }
    var writes = 0
    func read(_ slot: String) throws -> Data? { slots[slot] }
    func write(_ data: Data, for slot: String) throws { writes += 1; slots[slot] = data }
    func remove(_ slot: String) throws { slots[slot] = nil }
}

private class FakeProvider: URLProtocol, @unchecked Sendable {
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        guard let url = request.url, url.host == "auth.openai.com", request.httpMethod == "POST",
              request.value(forHTTPHeaderField: "Authorization") == nil,
              ["/api/accounts/oauth/token", "/api/accounts/oauth/revoke"].contains(url.path) else {
            client?.urlProtocol(self, didFailWithError: URLError(.badURL))
            return
        }
        let response = HTTPURLResponse(url: url, statusCode: 200, httpVersion: nil, headerFields: nil)!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(#"{"access_token":"new","refresh_token":"rotated","expires_in":3600}"#.utf8))
        client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}

private final class ReturningProvider: FakeProvider, @unchecked Sendable {
    static let replies = Mutex([URL: JSON]())

    override func startLoading() {
        guard let url = request.url, let reply = Self.replies.withLock({ $0[url] }),
              let body = try? JSONEncoder().encode(reply) else {
            client?.urlProtocol(self, didFailWithError: URLError(.badURL))
            return
        }
        let response = HTTPURLResponse(url: url, statusCode: 200, httpVersion: nil, headerFields: nil)!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: body)
        client?.urlProtocolDidFinishLoading(self)
    }
}

private final class RotatingProvider: FakeProvider, @unchecked Sendable {
    static let pending = AsyncStream<Void>.makeStream()
    static let resume = DispatchSemaphore(value: 0)

    override func startLoading() {
        if request.url?.lastPathComponent == "token" {
            Self.pending.continuation.yield(())
            guard Self.resume.wait(timeout: .now() + 5) == .success else {
                client?.urlProtocol(self, didFailWithError: URLError(.timedOut))
                return
            }
            super.startLoading()
            return
        }
        var body = request.httpBody ?? Data()
        if let stream = request.httpBodyStream {
            stream.open()
            defer { stream.close() }
            var buffer = [UInt8](repeating: 0, count: 256)
            while stream.hasBytesAvailable {
                let count = stream.read(&buffer, maxLength: buffer.count)
                if count <= 0 { break }
                body.append(contentsOf: buffer.prefix(count))
            }
        }
        guard String(decoding: body, as: UTF8.self).split(separator: "&").contains("token=rotated") else {
            client?.urlProtocol(self, didFailWithError: URLError(.badServerResponse))
            return
        }
        super.startLoading()
    }
}

struct IntegrationPhonePlanTests {
    @Test @MainActor func providerRequiresExplicitHostedBuildAndUsesPerAccountHostIdentity() async throws {
        let session = await syntheticAccountSession()
        let alice = try #require(session.active)
        let hosted = URL(string: "https://api.example.test")!
        #expect(!PhonePlan.allowsConnection(origin: alice.origin, setting: "YES"))
        #expect(!PhonePlan.allowsConnection(origin: hosted, setting: nil))
        #expect(!PhonePlan.allowsConnection(origin: hosted, setting: "true"))
        #expect(PhonePlan.allowsConnection(origin: hosted, setting: "YES"))
        let aliceStorage = FakePhoneStorage()
        let previous = alice.phonePlan
        previous.attach(aliceStorage)
        let id = try previous.hostID()
        #expect(try previous.hostID() == id)
        #expect(aliceStorage.writes == 1)
        session.signOut()
        #expect(throws: PhonePlanError.storage) { try previous.hostID() }
        await session.signIn(.bob)
        let next = try #require(session.active?.phonePlan)
        let bobStorage = FakePhoneStorage()
        next.attach(bobStorage)
        #expect(try next.hostID() != id)
    }

    @Test func gatewayRejectsCredentialMixupsBeforeSending() async {
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [FakeProvider.self]
        let gateway = PhoneGateway(configuration: config)
        await #expect(throws: PhonePlanError.invalid) {
            try await gateway.send(.exchange, fields: ["client_id": "client"], bearer: "secret")
        }
        await #expect(throws: PhonePlanError.invalid) { try await gateway.send(.keys, bearer: "secret") }
        await #expect(throws: PhonePlanError.invalid) { try await gateway.send(.models) }
        await #expect(throws: PhonePlanError.invalid) {
            try await gateway.send(.models, fields: ["refresh_token": "secret"], bearer: "access")
        }
        await #expect(throws: PhonePlanError.invalid) { try await gateway.send(.models, bearer: "bad\nheader") }
    }

    @Test func exactLoopbackReturnVerifiesStateClientAndExpiry() throws {
        let now = Date()
        let request = try PhoneAuthorization(port: 18888, now: now)
        #expect(request.redirect == "http://127.0.0.1:18888/auth/callback")
        let url = request.url(host: "urn:uuid:\(UUID())")
        #expect(url.host == "auth.openai.com")
        #expect(!url.absoluteString.contains(request.proof.verifier))
        let callback = "/auth/callback?state=\(request.state)&code=synthetic&client_id=approved"
        #expect(try request.receive(callback, now: now)?.client == "approved")
        func read(_ headers: String) throws -> PhoneAuthorization.Grant? {
            try request.receiveHTTP(Data("GET \(callback) HTTP/1.1\r\n\(headers)".utf8), now: now)
        }
        #expect(try read("Host: 127.0.0.1:18888")?.client == "approved")
        #expect(try read("Host: localhost:18888") == nil)
        #expect(try read("Host: 127.0.0.1:18889") == nil)
        #expect(try read("Host: 127.0.0.1:18888\r\nHost: another.test") == nil)
        #expect(try request.receive(callback + "&state=other", now: now) == nil)
        #expect(try request.receive(callback.replacingOccurrences(of: request.state, with: "wrong"), now: now) == nil)
        #expect(throws: PhonePlanError.expired) { try request.receive(callback, now: now.addingTimeInterval(300)) }
        #expect(throws: PhonePlanError.denied) { try request.receive(callback + "&error=denied", now: now) }
        #expect(throws: PhonePlanError.denied) {
            try request.receive(callback.replacingOccurrences(of: "approved", with: "dynamic_agent_client"), now: now)
        }
    }

    @Test @MainActor func loopbackListenerConsumesOneBrowserReturn() async throws {
        let listener = try PhoneLoopback()
        let timeout = Task {
            try await Task.sleep(for: .seconds(10))
            listener.cancel(PhonePlanError.expired)
        }
        defer { timeout.cancel(); listener.cancel() }
        var steps = listener.start().makeAsyncIterator()
        guard case .ready(let attempt) = try await steps.next() else {
            Issue.record("The callback listener never opened")
            return
        }
        let callback = try #require(URL(string: attempt.redirect))
        try #require(callback.host == "127.0.0.1")
        let url = callback.appending(queryItems: [
            .init(name: "code", value: "local-test"),
            .init(name: "client_id", value: "test-client"),
            .init(name: "state", value: attempt.state)
        ])
        let browser = URLSession(configuration: .ephemeral)
        defer { browser.invalidateAndCancel() }
        let (body, reply) = try await browser.data(for: URLRequest(url: url, timeoutInterval: 5))
        let response = try #require(reply as? HTTPURLResponse)
        #expect(response.statusCode == 200)
        #expect(response.value(forHTTPHeaderField: "Cache-Control") == "no-store")
        #expect(String(decoding: body, as: UTF8.self) == "Return to Timebox to finish connecting.")
        guard case .authorized(let accepted, let grant) = try await steps.next() else {
            Issue.record("The listener never delivered the callback")
            return
        }
        #expect(accepted.state == attempt.state)
        #expect(grant == PhoneAuthorization.Grant(client: "test-client", code: "local-test"))
        #expect(try await steps.next() == nil)
    }

    private func syntheticProvider() throws -> (keys: JSON, sign: (String, Date) throws -> String) {
        let attributes: [String: Any] = [kSecAttrKeyType as String: kSecAttrKeyTypeRSA, kSecAttrKeySizeInBits as String: 2048]
        let privateKey = try #require(SecKeyCreateRandomKey(attributes as CFDictionary, nil))
        let publicKey = try #require(SecKeyCopyPublicKey(privateKey))
        let der = try #require(SecKeyCopyExternalRepresentation(publicKey, nil)) as Data
        try #require(der.suffix(5) == Data([2, 3, 1, 0, 1]))
        func encoded(_ data: Data) -> String {
            data.base64EncodedString().replacingOccurrences(of: "+", with: "-")
                .replacingOccurrences(of: "/", with: "_").replacingOccurrences(of: "=", with: "")
        }
        let modulus = encoded(der.dropLast(5).suffix(256))
        let keys: JSON = ["keys": [["kid": "one", "kty": "RSA", "n": .string(modulus), "e": "AQAB"]]]
        let header = encoded(Data(#"{"alg":"RS256","kid":"one"}"#.utf8))
        return (keys, { nonce, now in
            let claims: JSON = ["iss": "https://auth.openai.com", "aud": "issued", "nonce": .string(nonce),
                                "sub": "subject", "exp": .int(Int(now.timeIntervalSince1970) + 60)]
            let signed = try header + "." + encoded(JSONEncoder().encode(claims))
            let signature = try #require(SecKeyCreateSignature(privateKey, .rsaSignatureMessagePKCS1v15SHA256,
                                                               Data(signed.utf8) as CFData, nil))
            return signed + "." + encoded(signature as Data)
        })
    }

    @Test func verifiesSyntheticProviderSignatureAndBindsAudienceAndNonce() throws {
        let now = Date()
        let request = try PhoneAuthorization(port: 18000, now: now)
        let (keys, sign) = try syntheticProvider()
        let jwt = try sign(request.proof.nonce, now)
        #expect(try request.validate(jwt, client: "issued", keys: keys, now: now) == "subject")
        #expect(throws: PhonePlanError.invalid) { try request.validate(jwt, client: "other", keys: keys, now: now) }
        let next = try PhoneAuthorization(port: 18000, now: now)
        #expect(throws: PhonePlanError.invalid) { try next.validate(jwt, client: "issued", keys: keys, now: now) }
        #expect(throws: PhonePlanError.invalid) {
            try request.validate(jwt, client: "issued", keys: keys, now: now.addingTimeInterval(61))
        }
    }

    @Test(.timeLimit(.minutes(1))) @MainActor func reconnectBindsRegistrationAndKeepsModelUntilIdentityMatches() async throws {
        let session = await syntheticAccountSession()
        let account = try #require(session.active)
        let storage = FakePhoneStorage()
        let (keys, sign) = try syntheticProvider()
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [ReturningProvider.self]
        let plan = PhonePlan(account: account, enabled: true, service: PhoneGateway(configuration: config))
        let tokens = try PhoneCredential.Tokens(["scope": .string(PhoneAuthorization.scope), "access_token": "old",
                                                 "refresh_token": "saved", "expires_in": 30], refreshing: false, now: .now)
        let choices: JSON = ["models": [
            ["visibility": "list", "slug": "first", "display_name": "First"],
            ["visibility": "list", "slug": "chosen", "display_name": "Chosen"]
        ]]
        ReturningProvider.replies.withLock {
            $0 = [PhoneGateway.Endpoint.keys.url: keys, PhoneGateway.Endpoint.models.url: choices]
        }
        defer { ReturningProvider.replies.withLock { $0.removeAll() } }
        let models = try PhoneModel.visible(choices)
        for subject in ["other", "subject"] {
            let saved = try JSONEncoder().encode(PhoneCredential(client: "issued", subject: subject, models: models,
                                                                selected: "chosen", tokens: tokens))
            storage.data = saved
            plan.attach(storage)
            let host = try plan.hostID()
            plan.connect()
            while plan.connecting && plan.browser == nil { try await Task.sleep(for: .milliseconds(10)) }
            let url = try #require(plan.browser?.url)
            let items = try #require(URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems)
            func query(_ name: String) -> String? { items.first { $0.name == name }?.value }
            #expect(query("client_id") == "issued")
            #expect(query("agent_name_hint") == nil)
            #expect(query("ext_agent_host_id") == host)
            let nonce = try #require(query("nonce"))
            let jwt = try sign(nonce, .now)
            ReturningProvider.replies.withLock {
                $0[PhoneGateway.Endpoint.exchange.url] = [
                    "scope": .string(PhoneAuthorization.scope), "access_token": "next", "expires_in": 3600,
                    "refresh_token": "next-rotation", "id_token": .string(jwt)
                ]
            }
            let redirect = try #require(query("redirect_uri").flatMap { URL(string: $0) })
            try #require(redirect.host == "127.0.0.1")
            let callback = redirect.appending(queryItems: [
                .init(name: "code", value: "synthetic"), .init(name: "state", value: query("state"))
            ])
            let browser = URLSession(configuration: .ephemeral)
            defer { browser.invalidateAndCancel() }
            _ = try await browser.data(for: URLRequest(url: callback, timeoutInterval: 5))
            while plan.connecting { try await Task.sleep(for: .milliseconds(10)) }
            #expect(plan.selected == "chosen")
            if subject == "other" {
                #expect(plan.error == PhonePlanError.invalid.localizedDescription)
                #expect(storage.data == saved)
            } else {
                #expect(plan.error == nil)
                #expect(try await plan.accessToken() == "next")
            }
        }
    }

    @Test func returningCallbackCannotChooseADifferentClient() throws {
        let attempt = try PhoneAuthorization(port: 18000, now: .now, returning: .init(client: "issued", subject: "subject"))
        let reply = "/auth/callback?code=synthetic&state=\(attempt.state)"
        #expect(try attempt.receive(reply + "&client_id=issued", now: .now)?.client == "issued")
        #expect(throws: PhonePlanError.invalid) { try attempt.receive(reply + "&client_id=another", now: .now) }
        #expect(throws: PhonePlanError.denied) { try attempt.receive(reply + "&error=access_denied", now: .now) }
    }

    @Test func onlyOmittedScopeInheritsTheGrantOnRotation() throws {
        var reply: JSON = ["access_token": "new", "refresh_token": "rotated", "expires_in": 3600]
        _ = try PhoneCredential.Tokens(reply, refreshing: true, now: .now)
        #expect(throws: PhonePlanError.reconnect) { try PhoneCredential.Tokens(reply, refreshing: false, now: .now) }
        reply["scope"] = .null
        #expect(throws: PhonePlanError.reconnect) { try PhoneCredential.Tokens(reply, refreshing: true, now: .now) }
        reply["scope"] = .string(PhoneAuthorization.scope)
        reply["refresh_token"] = " \n"
        #expect(throws: PhonePlanError.reconnect) { try PhoneCredential.Tokens(reply, refreshing: true, now: .now) }
    }

    @Test(.timeLimit(.minutes(1))) @MainActor func disconnectRevokesTheJustRotatedGrant() async throws {
        let session = await syntheticAccountSession()
        let account = try #require(session.active)
        let storage = FakePhoneStorage()
        let tokens = try PhoneCredential.Tokens(["scope": "chatgpt.tokens.use.direct", "access_token": "old",
                                                "refresh_token": "saved", "expires_in": 30], refreshing: false, now: .now)
        storage.data = try JSONEncoder().encode(PhoneCredential(client: "client", subject: "subject", models: [],
                                                               selected: "demo", tokens: tokens))
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [RotatingProvider.self]
        let plan = PhonePlan(account: account, enabled: true, service: PhoneGateway(configuration: config))
        plan.attach(storage)
        let rotation = Task { try await plan.accessToken() }
        var requests = RotatingProvider.pending.stream.makeAsyncIterator()
        try #require(await requests.next() != nil)
        rotation.cancel()
        await #expect(throws: CancellationError.self) { try await rotation.value }
        let stop = Task { await plan.disconnect() }
        while !plan.disconnecting && plan.selected != nil { try Task.checkCancellation(); await Task.yield() }
        #expect(plan.disconnecting)
        #expect(storage.data != nil)
        await #expect(throws: CancellationError.self) { try await plan.accessToken() }
        RotatingProvider.resume.signal()
        await stop.value
        #expect(storage.writes == 1)
        #expect(storage.data == nil)
        #expect(plan.selected == nil)
        #expect(plan.error == nil)
        #expect(!plan.busy)
    }

    @Test @MainActor func rotatesOnceAndFallsBackOnlyAfterExplicitDisconnection() async throws {
        let session = await syntheticAccountSession()
        let account = try #require(session.active)
        let storage = FakePhoneStorage()
        let models = try PhoneModel.visible(["models": [
            ["visibility": "list", "slug": "demo", "display_name": "Demo"],
            ["visibility": "hidden", "slug": "test", "display_name": "Test"]
        ]])
        #expect(models.map(\.id) == ["demo"])
        let tokens = try PhoneCredential.Tokens(["scope": "chatgpt.tokens.use.direct", "access_token": "old",
                                                 "refresh_token": "saved", "expires_in": 30], refreshing: false, now: .now)
        storage.data = try JSONEncoder().encode(PhoneCredential(client: "client", subject: "subject", models: models,
                                                               selected: "demo", tokens: tokens))
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [FakeProvider.self]
        let plan = PhonePlan(account: account, enabled: true, service: PhoneGateway(configuration: config))
        plan.attach(storage)
        plan.select("other")
        #expect(plan.selected == "demo")
        async let first = plan.accessToken()
        async let second = plan.accessToken()
        let result = try await [first, second]
        #expect(result == ["new", "new"])
        #expect(storage.writes == 1)
        let gated = PhonePlan(account: account, enabled: false)
        gated.attach(storage)
        await #expect(throws: PhonePlanError.unavailable) { try await gated.turn(body: [:], conversation: nil) { _, _ in } }
        await plan.disconnect()
        #expect(storage.data == nil)
        let used = try await plan.turn(body: [:], conversation: nil) { _, _ in }
        #expect(!used)
    }

    @Test func relayAllowsOnlyTimeboxFunctionsAndNecessaryOutputFields() throws {
        let raw: JSON = ["input": [], "tools": [["type": "namespace", "name": "timebox",
                                                 "tools": [["type": "function", "name": "read"]]]],
                         "model": "override", "store": true, "authorization": "other", "tool_choice": "required"]
        let value = try PhoneInference.payload(raw, model: "chosen")
        #expect(value["model"] == "chosen")
        #expect(value["store"] == false)
        #expect(value["authorization"].isNull)
        #expect(throws: PhonePlanError.invalid) {
            try PhoneInference.payload(["input": [], "tools": [["type": "hosted"]]], model: "chosen")
        }
        let result = try PhoneInference.normalized(["type": "response.output_item.done",
            "item": ["type": "function_call", "name": "read", "arguments": "{}", "call_id": "2", "extra": "unused"]], call: "1")
        #expect(result?["item"]["extra"].isNull == true)
        #expect(result?["call"] == "1")
    }

    @Test func quickAndAssistantEventsUseTheSameAuthenticatedTurnFormat() async throws {
        actor Script {
            var frames: [JSON] = [["kind": "infer", "call": "1"], ["kind": "quick", "data": ["action": "start"]],
                                  ["kind": "answer", "data": ["text": "Ready"]], ["kind": "end"]]
            var events = [String]()
            func read() -> JSON { frames.removeFirst() }
            func record(_ name: String) { events.append(name) }
        }
        let script = Script()
        let initial = PhoneInference.initial(model: "demo", body: ["text": "start"], conversation: nil)
        #expect(initial["conversation"].isNull)
        try await PhoneInference.consume { await script.read() } infer: { _ in
            await script.record("infer")
        } onEvent: { kind, _ in await script.record(kind) }
        let order = await script.events
        #expect(order == ["infer", "quick", "answer"])
        for (message, failure) in [("ChatGPT usage limit reached. Check usage in Settings.", PhonePlanError.limit),
                                   ("Reconnect ChatGPT in Settings.", .reconnect), ("Unexpected provider error", .failed)] {
            await #expect(throws: failure) {
                try await PhoneInference.consume {
                    ["kind": "error", "message": .string(message)]
                } infer: { _ in Issue.record("Unexpected inference") } onEvent: { _, _ in
                    Issue.record("Unexpected turn event")
                }
            }
        }
    }
}
