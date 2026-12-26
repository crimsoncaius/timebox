import Foundation

public struct TimeboxRequest: Sendable {
    public enum Method: String, Sendable {
        case get = "GET", post = "POST", put = "PUT", patch = "PATCH", delete = "DELETE"
    }
    let method: Method
    let path: String
    let query: [URLQueryItem]
    let body: Data?
    let voiceAssistant: Bool

    public init(_ method: Method, _ path: String, query: [URLQueryItem] = [], body: Data? = nil, voiceAssistant: Bool = false) {
        self.method = method
        self.path = path
        self.query = query
        self.body = body
        self.voiceAssistant = voiceAssistant
    }
}

/// Transport failures remain URLError, so an unreachable server is distinct from a 503.
public struct HTTPFailure: Error, Equatable, Sendable {
    public enum Kind: Sendable {
        case unauthorized, forbidden, conflict, validation, upgradeRequired, serverProblem, other
    }

    public let status: Int
    public let detail: String?
    /// Some Assistant refusals carry the saved result of the submission.
    public let body: Data?
    public var kind: Kind {
        switch status {
        case 401: .unauthorized
        case 403: .forbidden
        case 409: .conflict
        case 422: .validation
        case 426: .upgradeRequired
        case 500...599: .serverProblem
        default: .other
        }
    }

    init(status: Int, body: Data?) {
        self.status = status
        self.body = body
        let json = body.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }
        let value = json?["detail"]
        detail = value as? String ?? (value as? [String: Any])?["message"] as? String ?? json?["message"] as? String
    }
}

/// A session belongs to one deployment. Its caller supplies the current bearer for each call
/// and owns refresh, conflict recovery and decisions about replaying writes.
public struct TimeboxAPI: Sendable {
    private let baseURL: URL
    private let session: URLSession

    public init(baseURL: URL, configuration: URLSessionConfiguration = .ephemeral) throws {
        let loopback = ["localhost", "127.0.0.1", "::1"].contains(baseURL.host() ?? "")
        guard let host = baseURL.host(), !host.isEmpty,
              baseURL.scheme == "https" || (loopback && baseURL.scheme == "http"),
              baseURL.user == nil, baseURL.password == nil,
              baseURL.query == nil, baseURL.fragment == nil else { throw URLError(.badURL) }
        self.baseURL = baseURL
        self.session = URLSession(configuration: configuration)
    }

    private func request(_ input: TimeboxRequest, bearer: String?, accept: String) throws -> URLRequest {
        try Task.checkCancellation()
        var url = baseURL.appending(path: input.path)
        if !input.query.isEmpty { url.append(queryItems: input.query) }
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData)
        request.httpMethod = input.method.rawValue
        request.httpShouldHandleCookies = false
        request.setValue("ios", forHTTPHeaderField: "X-Timebox-Platform")
        request.setValue("activity-online-v1", forHTTPHeaderField: "X-Timebox-Protocol")
        if input.voiceAssistant { request.setValue("true", forHTTPHeaderField: "X-Timebox-Voice-Assistant") }
        if input.path.hasPrefix("assistant/") { request.timeoutInterval = 130 }
        request.setValue(accept, forHTTPHeaderField: "Accept")
        if let bearer { request.setValue("Bearer \(bearer)", forHTTPHeaderField: "Authorization") }
        if let body = input.body {
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
            request.httpBody = body
        }
        return request
    }

    private func failureStatus(_ response: URLResponse) throws -> Int? {
        try Task.checkCancellation()
        guard let http = response as? HTTPURLResponse else { throw URLError(.badServerResponse) }
        return (200..<300).contains(http.statusCode) ? nil : http.statusCode
    }

    public func data(for input: TimeboxRequest, bearer: String? = nil) async throws -> Data {
        let request = try request(input, bearer: bearer, accept: "application/json")
        let (body, response) = try await session.data(for: request, delegate: RejectRedirects())
        if let status = try failureStatus(response) { throw HTTPFailure(status: status, body: body) }
        return body
    }

    public func send<Value: Decodable>(_ input: TimeboxRequest, bearer: String? = nil,
                                       as type: Value.Type) async throws -> Value {
        let body = try await data(for: input, bearer: bearer)
        return try JSONDecoder().decode(type, from: body)
    }

    public func stream(_ input: TimeboxRequest, bearer: String,
                       onEvent: @Sendable (ServerEvent) async throws -> Void) async throws {
        let request = try request(input, bearer: bearer, accept: "text/event-stream")
        let (bytes, response) = try await session.bytes(for: request, delegate: RejectRedirects())
        let task = bytes.task
        defer { task.cancel() }
        try await withTaskCancellationHandler {
            if let status = try failureStatus(response) {
                // The server sends JSON errors before it begins an event stream.
                var body = Data()
                for try await byte in bytes.prefix(64 * 1024) { body.append(byte) }
                throw HTTPFailure(status: status, body: body)
            }
            guard response.mimeType == "text/event-stream" else { throw URLError(.badServerResponse) }
            var decoder = ServerEventDecoder()
            var receivedEvent = false
            for try await byte in bytes {
                if let event = try decoder.push(byte) {
                    try Task.checkCancellation()
                    try await onEvent(event)
                    receivedEvent = true
                }
            }
            try Task.checkCancellation()
            guard receivedEvent, !decoder.hasPartialEvent else { throw URLError(.cannotParseResponse) }
        } onCancel: {
            task.cancel()
        }
    }
}

private final class RejectRedirects: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask,
                    willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest) async -> URLRequest? { nil }
}
