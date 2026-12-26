import Foundation
import Synchronization
import Testing
import TimeboxCore
@testable import Timebox

@MainActor
private final class TestCredentialStore: AccountCredentialStore {
    var saved: StoredAccount?
    var erasureMarker: AccountErasureMarker?
    var writes = 0
    var locked = false
    var lockAfterRead = false

    init(_ initial: StoredAccount? = nil) { saved = initial }
    func read() throws -> StoredAccount? {
        if locked { throw AccountError.storage }
        if lockAfterRead { locked = true }
        return saved
    }
    func write(_ value: StoredAccount?) throws {
        if locked { throw AccountError.storage }
        writes += 1
        saved = value
    }
}

private let aliceID = UUID(uuidString: "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")!
private let bobID = UUID(uuidString: "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb")!
private let newID = UUID(uuidString: "cccccccc-cccc-cccc-cccc-cccccccccccc")!
private let hostedInfo = [
    "TimeboxAPIOrigin": "https://api.example.test",
    "TimeboxSupabaseProject": "abcdefghijklmnopqrst",
    "TimeboxPublishableKey": "sb_publishable_synthetic",
    "TimeboxCallbackHost": "return.example.test"
]

/// No real accounts, network or credentials. Each fixture encodes its next
/// response in the token. This keeps concurrently running tests independent.
private final class AccountFixture: URLProtocol, @unchecked Sendable {
    static let recovered = Mutex(false)
    static let admissionAttempts = Mutex(0)
    static let held = AsyncStream<Void>.makeStream()
    static let stopped = AsyncStream<Void>.makeStream()
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    private var fields: [String: String] {
        var data = request.httpBody ?? Data()
        if let stream = request.httpBodyStream {
            stream.open()
            defer { stream.close() }
            var bytes = [UInt8](repeating: 0, count: 1024)
            while stream.hasBytesAvailable {
                let count = stream.read(&bytes, maxLength: bytes.count)
                if count <= 0 { break }
                data.append(contentsOf: bytes.prefix(count))
            }
        }
        return (try? JSONDecoder().decode([String: String].self, from: data)) ?? [:]
    }

    override func startLoading() {
        let url = request.url!
        let bearer = request.value(forHTTPHeaderField: "Authorization")
        let key = request.value(forHTTPHeaderField: "apikey")
        func send(_ status: Int, _ body: String = "{}") {
            let response = HTTPURLResponse(url: url, statusCode: status, httpVersion: nil, headerFields: nil)!
            client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: Data(body.utf8))
            client?.urlProtocolDidFinishLoading(self)
        }
        func token(_ access: String, _ refresh: String) {
            send(200, """
            {"access_token":"\(access)","refresh_token":"\(refresh)","token_type":"Bearer","expires_in":3600}
            """)
        }
        if url.path == "/auth/v1/token" {
            guard request.httpMethod == "POST", bearer == nil else { return send(400) }
            let body = fields
            switch url.query {
            case "grant_type=dev" where url.host == "127.0.0.1" && key == nil:
                guard let name = body["profile"] else { return send(400) }
                token(name, "\(name)-rotate")
            case "grant_type=pkce" where url.host == "abcdefghijklmnopqrst.supabase.co":
                guard key == "sb_publishable_synthetic", body["auth_code"] == "approved",
                      body["code_verifier"]?.count == 43 else { return send(400) }
                token("alice", "alice-rotate")
            case "grant_type=refresh_token":
                switch body["refresh_token"] {
                case "alice-rotate": token("renewed", "second")
                case "new-rotate": token("new-renewed", "next")
                case "wrong-owner": token("bob", "another")
                case "offline": token("unavailable", "alice-rotate")
                case "denied": token("denied", "another")
                case "deletion": token("deletion", "after-deletion")
                case "invalid": send(400, #"{"error_code":"refresh_token_not_found"}"#)
                default: send(500)
                }
            default: send(400)
            }
            return
        }
        if url.path == "/auth/v1/logout" { return send(204) }
        guard ["127.0.0.1", "api.example.test"].contains(url.host), key == nil, bearer != nil else {
            return send(400)
        }
        switch url.path {
        case "/analytics/screen":
            #expect(request.httpMethod == "POST")
            #expect(url.query == "page=day")
            #expect(request.value(forHTTPHeaderField: "X-Timebox-Platform") == "ios")
            #expect(bearer == "Bearer alice")
            return send(200)
        case "/auth/session":
            guard request.httpMethod == "POST", fields["timezone"] != nil else { return send(400) }
            if bearer == "Bearer unavailable" {
                let count = Self.admissionAttempts.withLock { $0 += 1; return $0 }
                if count == 1 { return send(503) }
            }
            if bearer == "Bearer denied" { return send(403) }
            if bearer == "Bearer deletion", !Self.recovered.withLock({ $0 }) {
                return send(403, #"{"detail":"Account pending deletion"}"#)
            }
            let id = bearer == "Bearer bob" ? bobID : (["Bearer new", "Bearer new-renewed"].contains(bearer) ? newID : aliceID)
            send(200, #"{"account_id":"\#(id.uuidString)","timezone":"Asia/Singapore","analytics":\#(id == aliceID)}"#)
        case "/expired": send(bearer == "Bearer renewed" ? 200 : 401)
        case "/rejected": send(401)
        case "/hold": Self.held.continuation.yield()
        case "/forbidden": send(403)
        case "/account/recover" where request.httpMethod == "POST" && bearer == "Bearer deletion":
            Self.recovered.withLock { $0 = true }
            send(200)
        case "/account":
            let name = bearer == "Bearer bob" ? "bob" : "alice"
            send(200, #"{"email":"\#(name)@example.invalid","status":"active","timezone":"Asia/Singapore","admin":false}"#)
        case "/account/export": send(200, #"{"version":1,"records":{"tasks":[]}}"#)
        case "/account/grants":
            send(200, """
            [{"id":"\(aliceID)","client":"Example","permissions":["read","write"],"assistant_id":"example","created_at":"2026-12-12"},
            {"id":"\(bobID)","client":"Reader","permissions":["read"],"created_at":"2026-12-13"},
            {"id":"\(newID)","client":"Example","permissions":["read"],"assistant_id":"example","created_at":"2026-12-14"}]
            """)
        case "/account/assistants/example" where request.httpMethod == "PATCH": send(204)
        case "/account/assistants/example" where request.httpMethod == "DELETE":
            // Only the two connections the fixture listed for this assistant.
            let listed = [aliceID, newID].map { "grant=\($0.uuidString.lowercased())" }.joined(separator: "&")
            send(url.query == listed ? 204 : 400)
        case "/account/grants/\(bobID.uuidString.lowercased())" where request.httpMethod == "DELETE": send(204)
        case "/account/delete", "/account/sign-out-all":
            if bearer == "Bearer new" { return send(401) }
            if bearer == "Bearer new-renewed" { return send(200) }
            send(bearer == "Bearer renewed" && request.httpMethod == "POST" ? 200 : 428)
        default: send(404)
        }
    }

    override func stopLoading() {
        if request.url?.path == "/hold" { Self.stopped.continuation.yield() }
    }
}

@MainActor
struct AccountSessionTests {
    private func session(_ store: TestCredentialStore, hosted: Bool = false) -> AccountSession {
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [AccountFixture.self]
        let deployment = hosted ? AccountDeployment(hosted: hostedInfo) : AccountDeployment(port: 18056)
        return AccountSession(deployment: deployment, storage: store, configuration: config)
    }

    @Test func profilesAdmitSeparateOwnersAndNeverReopenOldHandles() async throws {
        let store = TestCredentialStore()
        let app = session(store)
        var erased = [UUID]()
        app.onErase = { _, id in erased.append(id) }
        await app.restore()
        #expect(app.canPreview)
        for (profile, id) in [(AccountSession.Profile.alice, aliceID), (.bob, bobID), (.new, newID)] {
            await app.signIn(profile)
            let account = try #require(app.active)
            #expect(account.id == id)
            #expect(account.analytics == (id == aliceID))
            await account.screenViewed("day")
            #expect(account.origin.absoluteString == "http://127.0.0.1:18056")
            #expect(account.timeZone.identifier == "Asia/Singapore")
            #expect(!app.canPreview)
            app.signOut()
            #expect(store.saved == nil)
            await #expect(throws: CancellationError.self) { try await account.export() }
        }
        #expect(erased == [aliceID, bobID, newID])
    }

    @Test func admissionRetryUsesTheFreshGrantAfterRotationAnd503() async throws {
        AccountFixture.admissionAttempts.withLock { $0 = 0 }
        let store = TestCredentialStore(.credential(refresh: "offline", id: aliceID))
        let app = session(store, hosted: true)
        await app.restore()
        #expect(app.phase == .retry)
        #expect(app.active == nil)
        guard case .credential(let refresh, let id) = store.saved else {
            Issue.record("Transient failure discarded rotated credentials")
            return
        }
        #expect(refresh == "alice-rotate")
        #expect(id == aliceID)
        await app.retry()
        #expect(app.active?.id == aliceID)
        #expect(AccountFixture.admissionAttempts.withLock { $0 } == 2)
        guard case .credential(let saved, _) = store.saved else { Issue.record("Missing credential"); return }
        #expect(saved == refresh)
    }

    @Test func retryAfterRejectedBearerAndFailedRefreshCannotReuseTheBearer() async throws {
        let store = TestCredentialStore(.credential(refresh: "alice-rotate", id: aliceID))
        let app = session(store, hosted: true)
        await app.restore()
        let account = try #require(app.active)
        // The fixture rejects this bearer and its next token rotation returns 500.
        await #expect(throws: (any Error).self) { try await account.data(.init(.get, "rejected")) }
        try #require(app.phase == .retry && app.active == nil)
        await app.retry()
        #expect(app.phase == .retry && app.active == nil)
        #expect(store.saved != nil)
    }

    @Test func reviewChoicesSurviveRotationButNeverMoveToAnotherAdmission() async throws {
        let app = await syntheticAccountSession()
        let account = try #require(app.active)
        let settings = account.reviewPreferences
        #expect(settings.allowAmbientTracking)
        #expect(!settings.allowInternalTracking)
        settings.ambientReviewLater = false
        settings.internalReviewLater = true
        _ = try await account.data(.init(.get, "expired"))
        #expect(app.active?.reviewPreferences === settings)
        #expect(!settings.allowAmbientTracking)
        #expect(settings.allowInternalTracking)
        for profile in [AccountSession.Profile.bob, .alice] {
            app.signOut()
            await app.signIn(profile)
            let fresh = try #require(app.active?.reviewPreferences)
            #expect(fresh !== settings)
            #expect(fresh.allowAmbientTracking)
            #expect(!fresh.allowInternalTracking)
            #expect(!fresh.alwaysConfirmChanges)
            fresh.alwaysConfirmChanges = true
        }
    }

    @Test(arguments: ["invalid", "wrong-owner", "denied"])
    func rejectedRestoreErasesOnlyRememberedOwner(_ refresh: String) async {
        let store = TestCredentialStore(.credential(refresh: refresh, id: aliceID))
        let app = session(store)
        var erased = [UUID]()
        app.onErase = { _, id in erased.append(id) }
        await app.restore()
        #expect(app.phase == .signedOut)
        #expect(app.active == nil)
        #expect(store.saved == nil)
        #expect(erased == [aliceID])
    }

    @Test func concurrentReadFailuresShareOneRenewalThenRevocationPurges() async throws {
        let store = TestCredentialStore()
        let app = session(store)
        var erased = [UUID]()
        app.onErase = { _, id in erased.append(id) }
        await app.restore()
        await app.signIn(.alice)
        let account = try #require(app.active)
        let before = store.writes
        async let one = account.data(.init(.get, "expired"))
        async let two = account.data(.init(.get, "expired"))
        _ = try await (one, two)
        #expect(store.writes == before + 1)
        #expect(app.active === account)
        await #expect(throws: HTTPFailure.self) { try await account.data(.init(.get, "forbidden")) }
        #expect(app.active == nil)
        #expect(store.saved == nil)
        #expect(erased == [aliceID])
    }

    @Test(.timeLimit(.minutes(1))) func signOutCancelsPendingResponse() async throws {
        let app = session(TestCredentialStore())
        await app.restore()
        await app.signIn(.alice)
        let account = try #require(app.active)
        let request = Task { try await account.data(.init(.post, "hold", body: Data("{}".utf8))) }
        for await _ in AccountFixture.held.stream { break }
        app.signOut()
        await app.signIn(.bob)
        for await _ in AccountFixture.stopped.stream { break }
        await #expect(throws: (any Error).self) { try await request.value }
        #expect(app.active?.id == bobID)
    }

    @Test func failedPlannerCleanupBlocksSignInAndRetriesEvenAfterRestart() async {
        let store = TestCredentialStore()
        let app = session(store)
        await app.restore()
        await app.signIn(.alice)
        app.onErase = { _, _ in throw CocoaError(.fileWriteUnknown) }
        app.signOut()
        #expect(app.phase == .eraseFailed)
        await app.signIn(.bob)
        #expect(app.active == nil)
        let restarted = session(store)
        var erased = [UUID]()
        restarted.onErase = { _, id in erased.append(id) }
        await restarted.restore()
        #expect(erased == [aliceID])
        #expect(restarted.canPreview)
        #expect(store.saved == nil)
    }

    @Test func pendingDeletionClosesPlannerUntilExplicitRecovery() async {
        AccountFixture.recovered.withLock { $0 = false }
        let app = session(TestCredentialStore(.credential(refresh: "deletion", id: aliceID)))
        var erased = [UUID]()
        app.onErase = { _, id in erased.append(id) }
        await app.restore()
        #expect(app.active == nil)
        #expect(app.phase == .recovering)
        #expect(erased == [aliceID])
        await app.recover()
        #expect(app.active?.id == aliceID)
    }

    @Test func inaccessibleKeychainBlocksDiscardUntilOwnerIsKnown() async {
        let store = TestCredentialStore(.credential(refresh: "alice-rotate", id: aliceID))
        store.locked = true
        let app = session(store)
        await app.restore()
        #expect(app.phase == .retry)
        #expect(!app.canDiscardSavedSession)
        store.locked = false
        app.signOut()
        await app.retry()
        #expect(app.active?.id == aliceID)
    }

    @Test func lockDuringRotationKeepsPlannerClosedAndPreservesPendingChanges() async throws {
        let store = TestCredentialStore(.credential(refresh: "alice-rotate", id: aliceID))
        store.lockAfterRead = true
        let app = session(store)
        var erased = [UUID]()
        app.onErase = { _, id in erased.append(id) }
        await app.restore()
        #expect(app.phase == .retry)
        #expect(app.active == nil)
        #expect(erased.isEmpty)
        store.locked = false
        await app.retry()
        #expect(app.active?.id == aliceID)
        guard case .credential(let refresh, let owner) = store.saved else { Issue.record("Lost credential"); return }
        #expect(owner == aliceID)
        #expect(refresh == "second")
        #expect(erased.isEmpty)
    }

    @Test func revocationStillErasesPlannerWhenKeychainLocks() async throws {
        let store = TestCredentialStore()
        let app = session(store)
        var erased = [UUID]()
        app.onErase = { _, id in erased.append(id) }
        await app.restore()
        await app.signIn(.alice)
        let account = try #require(app.active)
        store.locked = true
        await #expect(throws: HTTPFailure.self) { try await account.data(.init(.get, "forbidden")) }
        #expect(app.phase == .eraseFailed)
        #expect(app.active == nil)
        #expect(erased == [aliceID])
        store.locked = false
        await app.retry()
        #expect(store.saved == nil)
        #expect(app.phase == .signedOut)
    }

    @Test(arguments: [true, false])
    func interruptedErasureNeverRestoresAStillValidTokenAfterUnlock(forced: Bool) async throws {
        let directory = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: directory) }
        let marker = AccountErasureMarker(url: directory.appending(path: "pending"))
        let store = TestCredentialStore()
        store.erasureMarker = marker
        let app = session(store)
        await app.restore()
        await app.signIn(.alice)
        let account = try #require(app.active)
        store.locked = true
        if forced {
            await #expect(throws: HTTPFailure.self) { try await account.data(.init(.get, "forbidden")) }
        } else { app.signOut() }
        #expect(app.phase == .eraseFailed)
        #expect(try Data(contentsOf: marker.url) == Data([1]))
        guard case .credential(let token, let owner) = store.saved else {
            Issue.record("Expected the locked store to retain the original credential")
            return
        }
        #expect(token == "alice-rotate")
        #expect(owner == aliceID)
        let relaunched = session(store)
        var erased: [UUID] = []
        relaunched.onErase = { _, id in erased.append(id) }
        await relaunched.restore()
        #expect(relaunched.phase == .retry)
        store.locked = false
        await relaunched.retry()
        #expect(erased == [aliceID])
        #expect(relaunched.phase == .signedOut)
        #expect(relaunched.active == nil)
        #expect(store.saved == nil)
        #expect(try !marker.pending())
        await relaunched.signIn(.bob)
        #expect(relaunched.active?.id == bobID)
        relaunched.signOut()
        #expect(relaunched.phase == .signedOut)
    }

    @Test func deviceTestRunsNeverUseOrdinaryDevStorage() {
        let plain = AccountNamespace(arguments: [], environment: [:])
        let a = UUID().uuidString, b = UUID().uuidString
        let arguments = ["-account-ui-tests"]
        func suffix(_ value: String) -> String {
            AccountNamespace(arguments: arguments, environment: ["TIMEBOX_TEST_RUN": value]).suffix
        }
        #expect(plain.suffix == "")
        #expect(suffix(a) == ".fixture." + a)
        #expect(suffix(a) != suffix(b))
        #expect(suffix("") != plain.suffix)
        #expect(suffix("invalid") != plain.suffix)
        #expect(AccountNamespace(arguments: ["-ui-tests"], environment: [:]).suffix != plain.suffix)
    }

    @Test func providerOutageDoesNotMasqueradeAsRevocation() async {
        let store = TestCredentialStore(.credential(refresh: "provider-outage", id: aliceID))
        let app = session(store)
        await app.restore()
        #expect(app.phase == .retry)
        #expect(app.message?.contains("server") == true)
        #expect(store.saved != nil)
        #expect(store.writes == 0)
    }

    @Test func abandonedBrowserAttemptExpiresOnForegroundWithoutCallback() async throws {
        let store = TestCredentialStore()
        let app = session(store, hosted: true)
        await app.restore()
        _ = try #require(app.beginSignIn())
        guard case .browser(let proof) = store.saved else { Issue.record("Missing verifier"); return }
        await app.waitForBrowserExpiry(now: proof.started.addingTimeInterval(600))
        #expect(store.saved == nil)
        #expect(app.phase == .signedOut)
        _ = try #require(app.beginSignIn())
        let late = proof.redirect(host: "return.example.test") + "?code=approved"
        await app.receive(URL(string: late)!)
        #expect(app.phase == .browser)
        #expect(app.active == nil)
    }

    @Test(arguments: [true, false])
    func lockedColdLaunchDefersTheReturnOnlyForItsMatchingAttempt(matches: Bool) async throws {
        let proof = try BrowserAttempt(now: .now)
        let store = TestCredentialStore(.browser(proof))
        store.locked = true
        let app = session(store, hosted: true)
        let incoming = matches ? proof : try BrowserAttempt(now: .now)
        let url = URL(string: incoming.redirect(host: "return.example.test") + "?code=approved")!
        await app.receive(url)
        await app.retry()
        try #require(app.phase == .retry && app.active == nil && store.writes == 0)
        store.locked = false
        await app.retry()
        if matches {
            #expect(app.active?.id == aliceID)
            app.signOut()
        } else {
            #expect(app.phase == .browser && app.active == nil && store.writes == 0)
            app.cancelBrowser()
        }
        await app.receive(url)
        #expect(app.phase == .signedOut && app.active == nil && store.saved == nil)
    }

    @Test func delayedBrowserLaunchFailureCannotCancelANewerAttempt() async throws {
        let store = TestCredentialStore()
        let app = session(store, hosted: true)
        await app.restore()
        let first = try #require(app.beginSignIn())
        app.cancelBrowser()
        let second = try #require(app.beginSignIn())
        app.browserUnavailable(for: first)
        #expect(app.phase == .browser && store.saved != nil)
        app.browserUnavailable(for: second)
        #expect(app.phase == .signedOut && store.saved == nil)
    }

    @Test(arguments: ["", "#error=denied"])
    func cancelConsumesAttemptAndIgnoresDelayedReturn(fragment: String) async throws {
        let store = TestCredentialStore()
        let app = session(store, hosted: true)
        await app.restore()
        _ = try #require(app.beginSignIn())
        guard case .browser(let pending) = store.saved else { Issue.record("Missing verifier"); return }
        let callback = pending.redirect(host: "return.example.test")
        await app.receive(URL(string: callback + "?error=denied" + fragment)!)
        #expect(app.phase == .signedOut)
        await app.receive(URL(string: callback + "?code=approved")!)
        #expect(app.active == nil)
        #expect(store.saved == nil)
    }

    @Test(arguments: [false, true])
    func workArrivingDuringRefreshPreventsDestructiveReplay(delete: Bool) async throws {
        let store = TestCredentialStore()
        let app = session(store)
        await app.restore()
        await app.signIn(.new)
        let account = try #require(app.active)
        let initial = store.writes
        let action: AccountChange = delete ? .delete : .signOutEverywhere
        await #expect(throws: AccountChange.PendingChanges.self) {
            try await app.apply(action, to: account, hasPendingChanges: store.writes > initial)
        }
        #expect(store.writes > initial)
        #expect(app.active === account)
        #expect(!app.endingAccount)
        try await app.apply(action, to: account, hasPendingChanges: false)
        #expect(app.active == nil)
        #expect(!app.endingAccount)
    }

    @Test func pendingWorkPreventsGlobalSignOutAndDeletionButNotGrantManagement() async throws {
        let app = session(TestCredentialStore())
        await app.restore()
        await app.signIn(.alice)
        let account = try #require(app.active)
        for change in [AccountChange.signOutEverywhere, .delete] {
            #expect(throws: AccountChange.PendingChanges.self) { try change.request(hasPendingChanges: true) }
            do {
                _ = try await account.data(change.request(hasPendingChanges: false))
                Issue.record("Missing recent sign-in should block destructive actions")
            } catch let error as HTTPFailure { #expect(error.status == 428) }
            #expect(app.active === account)
        }
        let groups = try await account.assistants()
        try #require(groups.count == 2)
        #expect(groups[0].grants.map(\.id) == [aliceID, newID])
        #expect(groups[0].canAdjust)
        #expect(!groups[1].canAdjust)
        #expect(throws: URLError.self) {
            try AccountChange.access(groups[1], true).request(hasPendingChanges: false)
        }
        for change in [AccountChange.access(groups[0], false), .disconnect(groups[0]), .revoke(groups[1].grants[0])] {
            _ = try await account.data(change.request(hasPendingChanges: true))
        }
        let file = try await account.export()
        #expect(file == Data(#"{"version":1,"records":{"tasks":[]}}"#.utf8))
    }

    @Test func connectionsApprovedInTheSameMinuteStayDistinguishable() throws {
        func grant(_ id: UUID, _ second: Int, assistant: String? = "example") -> AssistantGrant {
            AssistantGrant(id: id, client: "Example", permissions: ["read", "write"],
                           created_at: "2026-12-26T01:03:\(second).123456Z", assistant_id: assistant, write_paused: false)
        }
        let first = grant(aliceID, 36), second = grant(bobID, 50)
        #expect(first.connected == "2026-12-26 01:03:36 UTC")
        #expect(second.connected == "2026-12-26 01:03:50 UTC")
        #expect(second.revokeExplanation(in: [first, second])
            == "Remove only this connection for Example. Read and write, connected 2026-12-26 01:03:50 UTC.")

        let sameSecond = [first, grant(bobID, 36)]
        #expect(first.connectionLabel(in: sameSecond) != sameSecond[1].connectionLabel(in: sameSecond))
        #expect(first.revokeExplanation(in: sameSecond).contains(first.connectionLabel(in: sameSecond)))

        let listed = try #require(AssistantGroup.grouped([first]).first)
        let change = AccountChange.disconnect(listed)
        #expect(change.stillConnected(in: []) == nil)
        #expect(change.stillConnected(in: AssistantGroup.grouped([grant(newID, 51, assistant: "other")])) == nil)
        #expect(change.stillConnected(in: AssistantGroup.grouped([second]))
            == "Removed the listed connections. Example has a newer connection that still has access.")
        #expect(AccountChange.revoke(first).stillConnected(in: [listed]) == nil)
    }

    @Test func hostedConfigurationRejectsCleartextSecretsAndCallbackPaths() {
        for (key, value) in [("TimeboxAPIOrigin", "http://api.example.test"),
                             ("TimeboxAPIOrigin", "https://user@api.example.test"),
                             ("TimeboxAPIOrigin", "https://127.0.0.1:18056"),
                             ("TimeboxAPIOrigin", "https://localhost"),
                             ("TimeboxAPIOrigin", "https://dev.localhost"),
                             ("TimeboxAPIOrigin", "https://api.example.test:65536"),
                             ("TimeboxAPIOrigin", "https://api.example.test:0"),
                             ("TimeboxAPIOrigin", "https://api.example.test/path"),
                             ("TimeboxAPIOrigin", "https://api.example.test/?untrusted"),
                             ("TimeboxAPIOrigin", "https://api.example.test#fragment"),
                             ("TimeboxAPIOrigin", "https://api%2Eexample.test"),
                             ("TimeboxCallbackHost", "return.example.test/callback"),
                             ("TimeboxCallbackHost", "callback.localhost"),
                             ("TimeboxSupabaseProject", "bad.example.test"),
                             ("TimeboxPublishableKey", "sb_secret_invalid")] {
            var values = hostedInfo
            values[key] = value
            #expect(AccountDeployment(hosted: values) == nil)
        }
        var settings = hostedInfo
        settings["TimeboxAPIOrigin"] = "https://staging.example.test:8443/"
        #expect(AccountDeployment(hosted: settings)?.origin.host == "staging.example.test")
    }

    @Test(arguments: ["", "#"])
    func hostedPKCERequiresExactLiveCallbackAndConsumesVerifierBeforeExchange(fragment: String) async throws {
        let store = TestCredentialStore()
        let app = session(store, hosted: true)
        await app.restore()
        let authorization = try #require(app.beginSignIn())
        guard case .browser(let pending) = store.saved else { Issue.record("Missing verifier"); return }
        let callback = pending.redirect(host: "return.example.test")
        let query = try #require(URLComponents(url: authorization, resolvingAgainstBaseURL: false)?.queryItems)
        #expect(query.contains(.init(name: "code_challenge", value: pending.challenge)))
        #expect(query.contains(.init(name: "redirect_to", value: callback)))
        #expect(!authorization.absoluteString.contains(pending.verifier))
        let valid = URL(string: callback + "?code=approved" + fragment)!
        #expect(pending.reply(valid, host: "return.example.test", now: pending.started.addingTimeInterval(600)) == .expired)
        #expect(pending.reply(valid, host: "return.example.test", now: pending.started.addingTimeInterval(-1)) == .expired)
        let resumed = session(store, hosted: true)
        for invalid in [callback + "x?code=approved" + fragment, callback + "?code=approved&code=other" + fragment,
                        callback + "?code=approved#%20", callback + "?code=approved%23",
                        callback + "?code=approved#fragment", callback + "?code=approved&error=denied",
                        callback.replacingOccurrences(of: "https://", with: "https://bad@") + "?code=approved"] {
            await resumed.receive(URL(string: invalid)!)
            #expect(resumed.phase == .browser)
        }
        await resumed.receive(valid)
        #expect(resumed.active?.id == aliceID)
        resumed.signOut()
        await resumed.receive(valid)
        #expect(resumed.active == nil)
        #expect(store.saved == nil)
    }

    @Test(arguments: [false, true])
    func browserThroughRotatedSessionManagementAndTermination(delete: Bool) async throws {
        let store = TestCredentialStore()
        let app = session(store, hosted: true)
        await app.restore()
        _ = try #require(app.beginSignIn())
        guard case .browser(let proof) = store.saved else { Issue.record("Missing browser attempt"); return }
        let callback = URL(string: proof.redirect(host: "return.example.test") + "?code=approved")!
        await app.receive(callback)
        #expect(app.active?.id == aliceID)
        let resumed = session(store, hosted: true)
        var erased = [UUID]()
        resumed.onErase = { _, owner in erased.append(owner) }
        await resumed.restore()
        let account = try #require(resumed.active)
        let info = try await account.info()
        #expect(info.email == "alice@example.invalid")
        let groups = try await account.assistants()
        try #require(groups.count == 2)
        try await resumed.apply(.access(groups[0], false), to: account, hasPendingChanges: true)
        let file = try await account.export()
        #expect(!file.isEmpty)
        let action: AccountChange = delete ? .delete : .signOutEverywhere
        await #expect(throws: AccountChange.PendingChanges.self) {
            try await resumed.apply(action, to: account, hasPendingChanges: true)
        }
        #expect(resumed.active === account)
        try await resumed.apply(action, to: account, hasPendingChanges: false)
        #expect(erased == [aliceID])
        #expect(resumed.active == nil)
        #expect(store.saved == nil)
        await resumed.receive(callback)
        #expect(resumed.active == nil)
        await #expect(throws: CancellationError.self) { try await account.export() }
    }

    @Test(.timeLimit(.minutes(1)), arguments: [false, true])
    func closeCancelsDeviceTurnAndStopsRecordingBeforeAnotherAccount(forced: Bool) async throws {
        let app = await syntheticAccountSession()
        let account = try #require(app.active)
        let plan = account.phonePlan
        var stops = 0
        account.onDeviceClosed = { stops += 1 }
        let signal = AsyncStream<URLRequest>.makeStream()
        let turn = Task {
            try await account.deviceTurn { request in
                signal.continuation.yield(request)
                try await Task.sleep(for: .seconds(30))
            }
        }
        for await request in signal.stream {
            #expect(request.url?.absoluteString == "ws://127.0.0.1:18056/assistant/device-turn")
            #expect(request.value(forHTTPHeaderField: "Authorization") == "Bearer alice")
            #expect(request.value(forHTTPHeaderField: "apikey") == nil)
            break
        }
        if forced {
            await #expect(throws: HTTPFailure.self) { try await account.data(.init(.get, "forbidden")) }
        } else { app.signOut() }
        #expect(stops == 1)
        await app.signIn(.bob)
        #expect(app.active?.id == bobID)
        await #expect(throws: CancellationError.self) { try await turn.value }
        await #expect(throws: CancellationError.self) { try await plan.turn(body: [:], conversation: nil) { _, _ in } }
        await #expect(throws: CancellationError.self) { try await account.info() }
        let replacement = try #require(app.active)
        let profile = try await replacement.info()
        #expect(profile.email == "bob@example.invalid")
    }
}

@MainActor
func syntheticAccountSession(protocolClass: URLProtocol.Type = AccountFixture.self) async -> AccountSession {
    let config = URLSessionConfiguration.ephemeral
    config.protocolClasses = [protocolClass]
    let session = AccountSession(deployment: .init(port: 18056), storage: TestCredentialStore(), configuration: config)
    await session.restore()
    await session.signIn(.alice)
    return session
}

/// Intercept every request, assert authenticated headers and assign a fresh
/// synthetic owner so test suites cannot share a planner or journal.
class AuthenticatedAccountFixture: URLProtocol, @unchecked Sendable {
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    var input: JSON {
        var data = request.httpBody ?? Data()
        if let stream = request.httpBodyStream {
            stream.open()
            defer { stream.close() }
            var bytes = [UInt8](repeating: 0, count: 1024)
            while stream.hasBytesAvailable {
                let count = stream.read(&bytes, maxLength: bytes.count)
                if count <= 0 { break }
                data.append(contentsOf: bytes.prefix(count))
            }
        }
        return (try? JSONDecoder().decode(JSON.self, from: data)) ?? .null
    }

    func send(_ status: Int, _ bytes: Data, type: String = "application/json") {
        guard let url = request.url else { return }
        let response = HTTPURLResponse(url: url, statusCode: status, httpVersion: nil,
                                       headerFields: ["Content-Type": type])!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: bytes)
        client?.urlProtocolDidFinishLoading(self)
    }

    func respond(_ body: JSON, _ status: Int = 200) {
        send(status, (try? JSONEncoder().encode(body)) ?? Data())
    }

    final override func startLoading() {
        guard let url = request.url, url.host == "127.0.0.1", url.port == 18056 else {
            return respond(["detail": "Unexpected origin"], 403)
        }
        if url.path == "/auth/v1/token" {
            return respond(["access_token": "synthetic", "refresh_token": "only", "expires_in": 3600, "token_type": "bearer"])
        }
        guard request.value(forHTTPHeaderField: "Authorization") == "Bearer synthetic",
              request.value(forHTTPHeaderField: "X-Timebox-Protocol") == "activity-online-v1" else {
            return respond(["detail": "Sign in required"], 401)
        }
        if url.path == "/auth/session" {
            return respond(["account_id": .string(UUID().uuidString), "timezone": "Asia/Singapore"])
        }
        receive(url, body: input)
    }
    func receive(_ url: URL, body: JSON) { respond(["detail": "Missing stub"], 404) }
    override func stopLoading() {}
}
