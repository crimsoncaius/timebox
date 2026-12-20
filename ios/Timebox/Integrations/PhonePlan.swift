import Foundation
import Observation
import TimeboxCore

@MainActor
protocol PhonePlanStorage: AnyObject {
    func read(_ slot: String) throws -> Data?
    func write(_ data: Data, for slot: String) throws
    func remove(_ slot: String) throws
}

@MainActor @Observable
final class PhonePlan {
    struct Browser: Identifiable {
        let id = UUID()
        let url: URL
    }

    let enabled: Bool
    private weak var account: ActiveAccount?
    private weak var storage: (any PhonePlanStorage)?
    private let service: PhoneGateway
    private let slot = "chatgpt.v1"
    private var credential: PhoneCredential?
    private var generation = UUID()
    private var connection: Task<Void, Never>?
    private var refreshing: Task<String, Error>?
    private var running: Task<Void, Error>?
    private(set) var browser: Browser?
    private(set) var error: String?
    private(set) var locked = false
    private(set) var disconnecting = false
    var selected: String? { credential?.selected }
    var models: [PhoneModel] { credential?.models ?? [] }
    var connecting: Bool { connection != nil }
    var busy: Bool { connecting || running != nil || disconnecting }

    static func allowsConnection(origin: URL, setting: String?) -> Bool {
        origin.scheme == "https" && setting == "YES"
    }

    init(account: ActiveAccount, enabled: Bool? = nil, service: PhoneGateway = PhoneGateway()) {
        self.account = account
        self.enabled = enabled ?? Self.allowsConnection(
            origin: account.origin, setting: Bundle.main.object(forInfoDictionaryKey: "TimeboxPhonePlanEnabled") as? String)
        self.service = service
    }

    func attach(_ storage: any PhonePlanStorage) {
        guard account != nil else { return }
        self.storage = storage
        reload()
    }

    func reload() {
        guard let storage else { return }
        do {
            credential = try storage.read(slot).map { try JSONDecoder().decode(PhoneCredential.self, from: $0) }
            locked = false
            error = nil
        } catch {
            locked = true
            self.error = PhonePlanError.storage.localizedDescription
        }
    }

    private func store(_ value: PhoneCredential?) throws {
        guard let storage, account != nil else { throw PhonePlanError.storage }
        if let value { try storage.write(JSONEncoder().encode(value), for: slot) }
        else { try storage.remove(slot) }
        credential = value
    }

    func close() {
        account = nil
        storage = nil
        credential = nil
        invalidate()
    }

    private func invalidate() {
        generation = UUID()
        connection?.cancel()
        refreshing?.cancel()
        running?.cancel()
        connection = nil
        refreshing = nil
        running = nil
        browser = nil
    }

    func cancel() {
        guard connecting else { return }
        invalidate()
    }

    func select(_ model: String) {
        guard var record = credential, !busy, record.models.contains(where: { $0.id == model }) else { return }
        record.selected = model
        do { try store(record); error = nil }
        catch { self.error = PhonePlanError.storage.localizedDescription }
    }

    func disconnect() async {
        guard credential != nil, !disconnecting else { return }
        disconnecting = true
        defer { disconnecting = false }
        running?.cancel()
        // The provider can invalidate the previous token as soon as it rotates.
        // Let an outstanding exchange finish before choosing the token to revoke.
        if let refreshing { _ = await refreshing.result }
        guard let record = credential else { return }
        invalidate()
        error = nil
        do { try store(nil) }
        catch { self.error = PhonePlanError.storage.localizedDescription; return }
        guard enabled else { return }
        let run = generation
        do {
            _ = try await service.send(.revoke, fields: [
                "client_id": record.client, "token": record.tokens.refresh, "token_type_hint": "refresh_token"
            ])
        } catch {
            if run == generation { self.error = "Disconnected on this phone. Review the grant in ChatGPT settings." }
        }
    }

    func connect() {
        guard enabled, !busy, !locked, storage != nil, refreshing == nil else { return }
        let returning = credential.map { PhoneAuthorization.Registration(client: $0.client, subject: $0.subject) }
        error = nil
        let run = generation
        connection = Task {
            defer { if generation == run { connection = nil; browser = nil } }
            do {
                let host = try hostID()
                let keys = try await service.send(.keys)
                let listener = try PhoneLoopback()
                let timeout = Task {
                    try await Task.sleep(for: .seconds(300))
                    listener.cancel(PhonePlanError.expired)
                }
                defer { timeout.cancel(); listener.cancel() }
                for try await action in listener.start(returning: returning) {
                    try Task.checkCancellation()
                    guard generation == run else { return }
                    switch action {
                    case .ready(let proof):
                        browser = Browser(url: proof.url(host: host))
                    case .authorized(let proof, let grant):
                        browser = nil
                        timeout.cancel()
                        let value = try await exchange(proof: proof, grant: grant, keys: keys)
                        try Task.checkCancellation()
                        guard generation == run else { return }
                        try store(value)
                        return
                    }
                }
            } catch is CancellationError {
            } catch {
                if generation == run {
                    self.error = (error as? PhonePlanError ?? .failed).localizedDescription
                }
            }
        }
    }

    /// Keep the same identifier when reconnecting this account on this iPhone.
    /// The next account must not inherit the previous person's provider identity.
    func hostID() throws -> String {
        guard let storage, account != nil else { throw PhonePlanError.storage }
        let key = "chatgpt.host.v1"
        do {
            let id: UUID
            if let saved = try storage.read(key) {
                id = try JSONDecoder().decode(UUID.self, from: saved)
            } else {
                id = UUID()
                try storage.write(JSONEncoder().encode(id), for: key)
            }
            return "urn:uuid:" + id.uuidString.lowercased()
        } catch { throw PhonePlanError.storage }
    }

    private func exchange(proof: PhoneAuthorization, grant: PhoneAuthorization.Grant,
                          keys: JSON) async throws -> PhoneCredential {
        let reply = try await service.send(.exchange, fields: [
            "client_id": grant.client, "resource": PhoneAuthorization.resource,
            "grant_type": "authorization_code", "code": grant.code,
            "code_verifier": proof.proof.verifier, "redirect_uri": proof.redirect
        ])
        let tokens = try PhoneCredential.Tokens(reply, refreshing: false, now: .now)
        let subject = try proof.validate(reply["id_token"].string ?? "", client: grant.client, keys: keys, now: .now)
        let catalog = try await service.send(.models, bearer: tokens.access)
        let visible = try PhoneModel.visible(catalog)
        let selection = visible.first { $0.id == selected } ?? visible[0]
        return PhoneCredential(client: grant.client, subject: subject, models: visible,
                               selected: selection.id, tokens: tokens)
    }

    func accessToken() async throws -> String {
        guard !disconnecting else { throw CancellationError() }
        guard enabled, let current = credential else { throw PhonePlanError.reconnect }
        if current.tokens.expires > Date.now.addingTimeInterval(90) { return current.tokens.access }
        if let refreshing { return try await waitForRotation(refreshing) }
        let run = generation
        let task = Task {
            defer { if run == generation { refreshing = nil } }
            let response = try await service.send(.exchange, fields: [
                "client_id": current.client, "resource": PhoneAuthorization.resource,
                "grant_type": "refresh_token", "refresh_token": current.tokens.refresh
            ])
            guard run == generation, var next = credential else { throw CancellationError() }
            next.tokens = try PhoneCredential.Tokens(response, refreshing: true, now: .now)
            try store(next)
            return next.tokens.access
        }
        refreshing = task
        return try await waitForRotation(task)
    }

    // A cancelled turn must stop waiting without abandoning a token rotation
    // the provider may already have committed. Other callers still share it.
    private func waitForRotation(_ rotation: Task<String, Error>) async throws -> String {
        let (stream, continuation) = AsyncStream<Result<String, Error>>.makeStream()
        Task {
            continuation.yield(await rotation.result)
            continuation.finish()
        }
        var iterator = stream.makeAsyncIterator()
        guard let result = await iterator.next() else { throw CancellationError() }
        try Task.checkCancellation()
        return try result.get()
    }

    /// A failure after selecting a personal plan must never switch billing to a
    /// different provider. Only an explicit absence of a connection falls back.
    func turn(body: JSON, conversation: String?,
              onEvent: @escaping @Sendable (String, JSON) async throws -> Void) async throws -> Bool {
        guard let account, !disconnecting else { throw CancellationError() }
        guard !locked else { throw PhonePlanError.storage }
        guard let model = selected else { return false }
        guard enabled, !busy else { throw PhonePlanError.unavailable }
        let initial = PhoneInference.initial(model: model, body: body, conversation: conversation)
        let run = generation
        let turn = Task {
            defer { if run == generation { running = nil } }
            try await account.deviceTurn { [self, service] request in
                let socket = service.socket(for: request)
                try await PhoneInference.exchange(socket, initial: initial) { frame in
                    try await self.infer(frame, model: model, socket: socket)
                } onEvent: { kind, event in
                    try Task.checkCancellation()
                    try await onEvent(kind, event)
                }
            }
        }
        running = turn
        try await withTaskCancellationHandler {
            try await turn.value
        } onCancel: { turn.cancel() }
        return true
    }

    private func infer(_ frame: JSON, model: String, socket: URLSessionWebSocketTask) async throws {
        guard let call = frame["call"].string else { throw PhonePlanError.invalid }
        do {
            let token = try await accessToken()
            try Task.checkCancellation()
            try await service.infer(frame, model: model, bearer: token) { result in
                try await PhoneInference.send(result, to: socket)
            }
        } catch {
            try Task.checkCancellation()
            let failure = (error as? PhonePlanError) ?? .failed
            let status: String = failure == .limit ? "limit" : failure == .reconnect ? "reconnect" : "failed"
            try await PhoneInference.send(["call": .string(call), "type": .string(status)], to: socket)
            self.error = failure.localizedDescription
        }
    }
}
