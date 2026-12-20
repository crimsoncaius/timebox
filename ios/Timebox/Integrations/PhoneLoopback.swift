import Foundation
import Network

/// Listen only on the phone's IPv4 loopback address. Safari runs while this
/// view is foregrounded. No reusable callback URL or credentials are stored.
@MainActor
final class PhoneLoopback {
    private let listener: NWListener
    private let actions = AsyncThrowingStream<Action, Error>.makeStream()
    private var proof: PhoneAuthorization?
    private var finished = false
    private var clients: [ObjectIdentifier: NWConnection] = [:]

    enum Action: Sendable {
        case ready(PhoneAuthorization)
        case authorized(PhoneAuthorization, PhoneAuthorization.Grant)
    }

    init() throws {
        let parameters = NWParameters.tcp
        parameters.requiredLocalEndpoint = .hostPort(host: .ipv4(.loopback), port: .any)
        listener = try NWListener(using: parameters)
    }

    func start(returning: PhoneAuthorization.Registration? = nil) -> AsyncThrowingStream<Action, Error> {
        listener.stateUpdateHandler = { [weak self] state in
            Task { @MainActor in
                guard let self, !self.finished else { return }
                switch state {
                case .ready:
                    do {
                        guard let port = self.listener.port?.rawValue else { throw PhonePlanError.unavailable }
                        let auth = try PhoneAuthorization(port: port, now: .now, returning: returning)
                        self.proof = auth
                        self.actions.continuation.yield(.ready(auth))
                    } catch { self.cancel(error) }
                case .failed: self.cancel(PhonePlanError.unavailable)
                default: break
                }
            }
        }
        listener.newConnectionHandler = { [weak self] connection in
            Task { @MainActor in
                guard let self, self.clients.count < 4, !self.finished else { connection.cancel(); return }
                self.clients[ObjectIdentifier(connection)] = connection
                connection.start(queue: .main)
                self.read(connection, previous: Data())
                Task { @MainActor [weak self] in
                    try? await Task.sleep(for: .seconds(3))
                    self?.remove(connection)
                }
            }
        }
        listener.start(queue: .main)
        return actions.stream
    }

    func cancel(_ error: Error? = nil) {
        finished = true
        listener.cancel()
        for connection in clients.values { connection.cancel() }
        clients.removeAll()
        actions.continuation.finish(throwing: error)
    }

    private func remove(_ connection: NWConnection) {
        clients[ObjectIdentifier(connection)] = nil
        connection.cancel()
    }

    private func read(_ connection: NWConnection, previous: Data) {
        connection.receive(minimumIncompleteLength: 1, maximumLength: 16_384 - previous.count) { [weak self] part, _, done, error in
            Task { @MainActor in
                guard let self, let proof = self.proof, !self.finished, error == nil, let part,
                      self.clients[ObjectIdentifier(connection)] != nil else {
                    connection.cancel()
                    return
                }
                let data = previous + part
                guard let end = data.range(of: Data("\r\n\r\n".utf8)) else {
                    if done || data.count >= 16_384 { self.remove(connection) }
                    else { self.read(connection, previous: data) }
                    return
                }
                do {
                    guard let grant = try proof.receiveHTTP(data[..<end.lowerBound], now: .now) else {
                        self.remove(connection)
                        return
                    }
                    self.finished = true
                    self.clients[ObjectIdentifier(connection)] = nil
                    let body = "Return to Timebox to finish connecting."
                    let reply = "HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nCache-Control: no-store\r\nReferrer-Policy: no-referrer\r\nContent-Length: \(body.utf8.count)\r\nConnection: close\r\n\r\n\(body)"
                    connection.send(content: Data(reply.utf8), completion: .contentProcessed { _ in connection.cancel() })
                    self.actions.continuation.yield(.authorized(proof, grant))
                    self.cancel()
                } catch { self.cancel(error) }
            }
        }
    }
}
