import Foundation
import Observation
import TimeboxCore

/// One instance per admission. Holding a reference after sign-out never gives
/// callers access to a later session, even if the same person signs back in.
@MainActor
final class ActiveAccount {
    fileprivate(set) var analytics = false
    let id: UUID
    let api: TimeboxAPI
    let origin: URL
    private(set) var timeZone: TimeZone
    private weak var session: AccountSession?
    private var calls = [UUID: () -> Void]()
    let reviewPreferences = AssistantReviewPreferences()
    private(set) lazy var phonePlan = PhonePlan(account: self)
    var onDeviceClosed: (() -> Void)?

    // A view or permission callback can outlive this particular admission.
    var canCapture: Bool {
        guard let session else { return false }
        return session.active === self && !session.endingAccount
    }

    func updateTimeZone(_ zone: TimeZone) {
        guard session?.active === self else { return }
        timeZone = zone
    }

    fileprivate init(id: UUID, api: TimeboxAPI, origin: URL, timeZone: TimeZone, session: AccountSession) {
        self.id = id
        self.api = api
        self.origin = origin
        self.timeZone = timeZone
        self.session = session
    }

    func screenViewed(_ screen: String) async {
        guard analytics else { return }
        let page = URLQueryItem(name: "page", value: screen)
        _ = try? await data(TimeboxRequest(.post, "analytics/screen", query: [page]))
    }

    func data(_ request: TimeboxRequest) async throws -> Data {
        try await authenticated { [api] bearer in
            try await api.data(for: request, bearer: bearer)
        }
    }

    func stream(_ request: TimeboxRequest,
                onEvent: @escaping @Sendable (ServerEvent) async throws -> Void) async throws {
        try await authenticated { [api] bearer in
            try await api.stream(request, bearer: bearer) { event in
                try await self.checkActive()
                try await onEvent(event)
            }
        }
    }

    fileprivate func close() {
        session = nil
        onDeviceClosed?()
        onDeviceClosed = nil
        phonePlan.close()
        for cancel in calls.values { cancel() }
        calls.removeAll()
    }

    func deviceTurn(_ operation: @escaping @Sendable (URLRequest) async throws -> Void) async throws {
        guard var url = URLComponents(url: origin.appending(path: "assistant/device-turn"),
                                     resolvingAgainstBaseURL: false) else { throw URLError(.badURL) }
        url.scheme = origin.scheme == "https" ? "wss" : "ws"
        guard let endpoint = url.url else { throw URLError(.badURL) }
        try await authenticated { token in
            var request = URLRequest(url: endpoint, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 140)
            request.httpShouldHandleCookies = false
            request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
            request.setValue("ios", forHTTPHeaderField: "X-Timebox-Platform")
            request.setValue("activity-online-v1", forHTTPHeaderField: "X-Timebox-Protocol")
            try await operation(request)
        }
    }

    private func checkActive() throws {
        try Task.checkCancellation()
        guard session?.active === self else { throw CancellationError() }
    }

    fileprivate func authenticated<T: Sendable>(
        _ send: @escaping @MainActor @Sendable (String) async throws -> T
    ) async throws -> T {
        try checkActive()
        guard let session else { throw CancellationError() }
        let callID = UUID()
        let task = Task {
            var token = try await session.bearer(for: self)
            for attempt in 0...1 {
                try checkActive()
                do {
                    let result = try await send(token)
                    try checkActive()
                    return result
                } catch let error as HTTPFailure {
                    try checkActive()
                    if error.status == 401 && attempt == 0 {
                        token = try await session.bearer(for: self, rejected: token)
                    } else {
                        if error.status == 401 || error.status == 403 {
                            session.discard(message: "Your account is no longer available. Sign in again.")
                        }
                        throw error
                    }
                }
            }
            throw CancellationError()
        }
        calls[callID] = { task.cancel() }
        defer { calls[callID] = nil }
        return try await withTaskCancellationHandler {
            let result = try await task.value
            try checkActive()
            return result
        } onCancel: { task.cancel() }
    }
}

@MainActor @Observable
final class AccountSession {
    enum Phase: Equatable {
        case unconfigured, initial, signedOut, checking, browser, recovering
        case retry, eraseFailed, active
    }

    private(set) var active: ActiveAccount?
    private(set) var endingAccount = false
    private(set) var phase: Phase
    private(set) var message: String?
    var canPreview: Bool { phase == .signedOut }
    var canDiscardSavedSession: Bool { phase == .retry && refresh != nil }
    // A cold launch can wait for verification of an existing account.
    // A request arriving during a new sign-in must not start recording later.
    var canResumeQuickLaunch: Bool {
        phase == .initial || phase == .active || (phase == .checking && owner != nil)
    }
    @ObservationIgnored var onErase: ((URL, UUID) throws -> Void)?

    private let provider: AccountProvider?
    private let api: TimeboxAPI?
    private let store: (any AccountCredentialStore)?
    private var attempt: BrowserAttempt?
    @ObservationIgnored private var deferredBrowserReturn: URL?
    private var owner: UUID?
    private var refresh: String?
    private var token: AccountToken?
    private var admissionPending = false
    private var generation = UUID()
    private var renewing: Task<Void, Error>?

    init(deployment: AccountDeployment? = .configured, storage: (any AccountCredentialStore)? = nil,
         configuration: URLSessionConfiguration = .ephemeral) {
        let transport = configuration.copy() as! URLSessionConfiguration
        transport.httpAdditionalHeaders = (configuration.httpAdditionalHeaders ?? [:]).merging(
            ["X-Timebox-Installation": AssistantDelivery.shared.installation]) { _, new in new }
        guard let deployment,
              let api = try? TimeboxAPI(baseURL: deployment.origin, configuration: transport) else {
            self.api = nil
            provider = nil
            store = nil
            phase = .unconfigured
            return
        }
        self.api = api
        store = storage ?? AccountKeychain(deployment: deployment)
        provider = AccountProvider(deployment: deployment, session: URLSession(configuration: configuration))
        phase = .initial
    }

    func restore() async {
        guard phase == .initial, let store else { return }
        phase = .checking
        do {
            let saved = try store.read()
            if try store.erasureMarker?.pending() == true {
                // Read the owner from Keychain solely for cleanup. Never try
                // the old refresh token, even when the provider would accept it.
                switch saved {
                case .credential(_, let id): owner = id
                case .erasing(let id): owner = id
                default: owner = nil
                }
                discard()
                return
            }
            let browserReturn = deferredBrowserReturn
            deferredBrowserReturn = nil
            switch saved {
            case nil: phase = .signedOut
            case .browser(let saved):
                if saved.expired(now: .now) {
                    discard(message: "Google sign-in expired. Try again.")
                } else {
                    attempt = saved
                    phase = .browser
                    if let browserReturn { await finishBrowserReturn(browserReturn) }
                }
            case .erasing(let id):
                owner = id
                discard()
            case .credential(let saved, let id):
                owner = id
                refresh = saved
                await verify()
            }
        } catch {
            phase = .retry
            message = "Couldn’t read the saved sign-in. Unlock your iPhone and try again."
        }
    }

    func retry() async {
        if phase == .eraseFailed { discard(); return }
        guard phase == .retry else { return }
        message = nil
        if admissionPending, let token {
            admissionPending = false
            if token.expiry <= .now { await verify(); return }
            let run = generation
            phase = .checking
            do { try await admit(token, run: run) }
            catch { if generation == run { failed(error) } }
            return
        }
        phase = .initial
        await restore()
    }

    #if TIMEBOX_DEV
    enum Profile: String, CaseIterable {
        case alice, bob, new
        var name: String { self == .new ? "New User" : rawValue.capitalized }
    }

    func signIn(_ profile: Profile) async {
        guard phase == .signedOut, provider?.deployment.callbackHost == nil else { return }
        await verify(grant: "dev", fields: ["profile": profile.rawValue])
    }
    #endif

    func beginSignIn() -> URL? {
        guard phase == .signedOut, let provider, let store else { return nil }
        do {
            let pending = try BrowserAttempt(now: .now)
            guard let url = provider.deployment.authorize(pending) else { return nil }
            try store.write(.browser(pending))
            attempt = pending
            message = nil
            phase = .browser
            return url
        } catch {
            message = "Couldn’t save sign-in securely. Please try again."
            return nil
        }
    }

    func cancelBrowser(message: String? = nil) {
        if phase == .browser { discard(message: message) }
    }

    func browserUnavailable(for authorization: URL) {
        guard let attempt, provider?.deployment.authorize(attempt) == authorization else { return }
        cancelBrowser(message: "Couldn’t open Google sign-in.")
    }

    /// A browser may close without a redirect. Expire the abandoned verifier
    /// on return to the foreground, including when the clock has moved back.
    func waitForBrowserExpiry(now: Date = .now) async {
        guard phase == .browser, let pending = attempt else { return }
        if !pending.expired(now: now) {
            do { try await Task.sleep(for: .seconds(pending.expiry.timeIntervalSince(now))) }
            catch { return }
        }
        guard !Task.isCancelled, attempt?.nonce == pending.nonce else { return }
        cancelBrowser(message: "Google sign-in expired. Try again.")
    }

    func receive(_ url: URL) async {
        await restore()
        // A cold launch can deliver the link before Keychain is readable.
        // Retain one candidate in memory only. Retry still needs the saved
        // verifier and must validate the exact callback and its lifetime.
        if phase == .retry, refresh == nil, let host = provider?.deployment.callbackHost,
           url.absoluteString.utf8.count <= 4096, url.absoluteString.hasPrefix("https://\(host)/callback/") {
            deferredBrowserReturn = url
            return
        }
        await finishBrowserReturn(url)
    }

    private func finishBrowserReturn(_ url: URL) async {
        guard phase == .browser, let attempt, let host = provider?.deployment.callbackHost else { return }
        switch attempt.reply(url, host: host, now: .now) {
        case .ignore: return
        case .expired: cancelBrowser(message: "Google sign-in expired. Try again.")
        case .cancelled: cancelBrowser(message: "Google sign-in was cancelled.")
        case .code(let code):
            // Consume the verifier before any suspension or network call.
            do { try store?.write(nil) } catch { discard(); return }
            self.attempt = nil
            await verify(grant: "pkce", fields: ["auth_code": code, "code_verifier": attempt.verifier])
        }
    }

    func recover() async {
        guard phase == .recovering, let token, let api else { return }
        let run = generation
        phase = .checking
        do {
            _ = try await api.data(for: TimeboxRequest(.post, "account/recover"), bearer: token.bearer)
            guard generation == run else { return }
            try await admit(token, run: run)
        } catch {
            if generation == run { failed(error) }
        }
    }

    func apply(_ change: AccountChange, to account: ActiveAccount,
               hasPendingChanges: @autoclosure @escaping @MainActor () -> Bool) async throws {
        guard active === account, !endingAccount else { throw CancellationError() }
        guard !change.endsSession || !hasPendingChanges() else { throw AccountChange.PendingChanges() }
        if change.endsSession { endingAccount = true }
        defer { if change.endsSession && active === account { endingAccount = false } }
        _ = try await account.authenticated { token in
            // Recheck after token rotation and on every retry. Work can arrive
            // while an account confirmation is open or credentials are renewed.
            let request = try change.request(hasPendingChanges: hasPendingChanges())
            return try await account.api.data(for: request, bearer: token)
        }
        guard active === account else { throw CancellationError() }
        if change.endsSession { signOut() }
    }

    func signOut() {
        guard phase != .retry || canDiscardSavedSession else { return }
        let bearer = token?.bearer
        discard()
        if let bearer, let provider { Task { await provider.logout(bearer) } }
    }

    // A rejected cold restore can have a saved owner but no active planner yet.
    private func clearDelivery() {
        guard let provider, let owner else { return }
        AssistantDelivery.shared.clear(origin: provider.deployment.origin, id: owner, api: api, bearer: token?.bearer)
    }

    fileprivate func discard(message: String? = nil) {
        clearDelivery()
        close()
        token = nil
        refresh = nil
        admissionPending = false
        attempt = nil
        deferredBrowserReturn = nil
        do {
            if let owner, let provider {
                do { try store?.write(.erasing(owner)) }
                catch {
                    // Attempt both cleanup steps even if neither persistence
                    // mechanism is available during the lock transition.
                    try? store?.erasureMarker?.mark()
                }
                try onErase?(provider.deployment.origin, owner)
            }
            try store?.write(nil)
            try store?.erasureMarker?.clear()
            owner = nil
            phase = .signedOut
            self.message = message
        } catch {
            try? store?.erasureMarker?.mark()
            phase = .eraseFailed
            self.message = "Couldn’t finish clearing this account. Unlock your iPhone and retry."
        }
    }

    private func close() {
        generation = UUID()
        endingAccount = false
        active?.close()
        active = nil
        renewing?.cancel()
        renewing = nil
    }

    private func verify(grant: String = "refresh_token", fields: [String: String]? = nil) async {
        guard let provider else { return }
        phase = .checking
        message = nil
        let run = generation
        do {
            let value = try await provider.token(grant, fields ?? ["refresh_token": refresh ?? ""])
            try await admit(value, run: run)
        } catch {
            if generation == run { failed(error) }
        }
    }

    /// All callers rejected on the same bearer share one rotation. No request
    /// can use its replacement until the planner confirms the expected owner.
    fileprivate func bearer(for account: ActiveAccount, rejected: String? = nil) async throws -> String {
        try Task.checkCancellation()
        guard active === account, let token, let provider else { throw CancellationError() }
        if let renewing {
            try await renewing.value
        } else if token.expiry <= .now || token.bearer == rejected {
            let run = generation
            let operation = Task {
                defer { if generation == run { renewing = nil } }
                do {
                    let value = try await provider.token("refresh_token", ["refresh_token": token.refresh])
                    try await admit(value, run: run)
                } catch {
                    if generation == run { failed(error) }
                    throw error
                }
            }
            renewing = operation
            try await operation.value
        }
        try Task.checkCancellation()
        guard active === account, let current = self.token else { throw CancellationError() }
        return current.bearer
    }

    private func admit(_ value: AccountToken, run: UUID) async throws {
        guard generation == run, let api, let store, let provider else { throw CancellationError() }
        // Rotation invalidates the previous token even if admission loses connectivity.
        refresh = value.refresh
        token = value
        // Retry can reuse a fresh grant while saving or admitting it. A bearer
        // already admitted and later rejected never takes this path.
        admissionPending = true
        try store.write(.credential(refresh: value.refresh, id: owner))
        struct Admission: Decodable { let account_id: UUID; let timezone: String; let analytics: Bool? }
        let body = try JSONEncoder().encode(["timezone": TimeZone.current.identifier])
        let result = try await api.send(TimeboxRequest(.post, "auth/session", body: body),
                                        bearer: value.bearer, as: Admission.self)
        guard generation == run else { throw CancellationError() }
        guard (owner == nil || result.account_id == owner),
              result.account_id.uuidString != "00000000-0000-0000-0000-000000000000" else {
            throw AccountError.mismatched
        }
        guard let zone = TimeZone(identifier: result.timezone) else { throw AccountError.unavailable }
        if owner == nil {
            owner = result.account_id
            try store.write(.credential(refresh: value.refresh, id: owner))
        }
        if active == nil {
            active = ActiveAccount(id: result.account_id, api: api, origin: provider.deployment.origin,
                                   timeZone: zone, session: self)
        } else {
            active?.updateTimeZone(zone)
        }
        active?.analytics = result.analytics == true
        admissionPending = false
        phase = .active
        message = nil
    }

    private func failed(_ error: Error) {
        let response = error as? HTTPFailure
        switch error {
        case AccountError.expired, AccountError.mismatched:
            discard(message: "Your session changed or expired. Sign in again.")
        case AccountError.providerRejected:
            discard(message: "Google sign-in didn’t complete. Try again.")
        case AccountError.storage:
            // A refresh can finish while the device is locking. Hold the rotated
            // credential in memory until it can be saved, preserving pending edits.
            close()
            phase = .retry
            message = "Couldn’t save sign-in securely. Unlock this iPhone and retry."
        case AccountError.serverProblem:
            close()
            phase = refresh == nil ? .signedOut : .retry
            message = "The sign-in server is having a problem. Try again shortly."
        default:
            switch response?.status {
            case 403 where response?.detail == "Account pending deletion":
                clearDelivery()
                close()
                admissionPending = false
                if let owner, let provider {
                    do { try onErase?(provider.deployment.origin, owner) }
                    catch { discard(); return }
                }
                phase = .recovering
            case 401, 428: discard(message: "Sign in again to confirm your account.")
            case 403: discard(message: "This account doesn’t have access. Sign in with an invited account.")
            default:
                close()
                phase = refresh == nil ? .signedOut : .retry
                message = (response?.kind == .serverProblem)
                    ? "Timebox is having a server problem. Try again shortly."
                    : "Couldn’t reach Timebox. Check your connection and try again."
            }
        }
    }
}
