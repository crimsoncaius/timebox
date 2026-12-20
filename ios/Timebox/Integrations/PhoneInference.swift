import Foundation
import TimeboxCore

final class PhoneGateway: Sendable {
    private let http: URLSession
    private let planner: URLSession

    init(configuration: URLSessionConfiguration = .ephemeral) {
        http = URLSession(configuration: configuration, delegate: NoAuthRedirect(), delegateQueue: nil)
        planner = URLSession(configuration: configuration, delegate: NoAuthRedirect(), delegateQueue: nil)
    }

    deinit {
        http.invalidateAndCancel()
        planner.invalidateAndCancel()
    }

    enum Endpoint: String {
        case keys = "/.well-known/jwks.json"
        case exchange = "/api/accounts/oauth/token"
        case revoke = "/api/accounts/oauth/revoke"
        case models = "/models"
        case responses = "/responses"

        var url: URL {
            let base = self == .models || self == .responses ? PhoneAuthorization.resource : PhoneAuthorization.issuer
            return URL(string: base + rawValue)!
        }
    }

    private func request(_ endpoint: Endpoint, bearer: String? = nil) throws -> URLRequest {
        // OAuth form credentials stay with the issuer. Only inference and
        // model discovery use access tokens on the resource server.
        let needsToken = endpoint == .models || endpoint == .responses
        guard needsToken == (bearer != nil),
              bearer.map({ $0.wholeMatch(of: /[A-Za-z0-9._~-]+/) != nil }) ?? true else {
            throw PhonePlanError.invalid
        }
        var request = URLRequest(url: endpoint.url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 105)
        request.httpShouldHandleCookies = false
        if let bearer { request.setValue("Bearer \(bearer)", forHTTPHeaderField: "Authorization") }
        return request
    }

    func send(_ endpoint: Endpoint, fields: [String: String] = [:], bearer: String? = nil) async throws -> JSON {
        guard endpoint != .responses, !fields.isEmpty == (endpoint == .exchange || endpoint == .revoke) else {
            throw PhonePlanError.invalid
        }
        var request = try request(endpoint, bearer: bearer)
        if !fields.isEmpty {
            request.httpMethod = "POST"
            request.setValue("application/x-www-form-urlencoded", forHTTPHeaderField: "Content-Type")
            let safe = CharacterSet(charactersIn: "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-._~")
            let form = fields.map { key, value in "\(key)=\(value.addingPercentEncoding(withAllowedCharacters: safe) ?? "")" }
            request.httpBody = Data(form.joined(separator: "&").utf8)
        }
        let (body, response) = try await http.data(for: request)
        try Task.checkCancellation()
        if endpoint == .exchange, (response as? HTTPURLResponse)?.statusCode == 400,
           (try? JSONDecoder().decode(JSON.self, from: body))?["error"] == "invalid_grant" {
            throw PhonePlanError.reconnect
        }
        try Self.check(response)
        if endpoint == .revoke { return .null }
        return try JSONDecoder().decode(JSON.self, from: body)
    }

    private static func check(_ response: URLResponse) throws {
        switch (response as? HTTPURLResponse)?.statusCode ?? -1 {
        case 200..<300: break
        case 401, 403: throw PhonePlanError.reconnect
        case 402, 429: throw PhonePlanError.limit
        default: throw PhonePlanError.failed
        }
    }

    func socket(for request: URLRequest) -> URLSessionWebSocketTask {
        let socket = planner.webSocketTask(with: request)
        socket.maximumMessageSize = 4_000_000
        return socket
    }

    func infer(_ frame: JSON, model: String, bearer: String,
               emit: @escaping @Sendable (JSON) async throws -> Void) async throws {
        guard let call = frame["call"].string else { throw PhonePlanError.invalid }
        var request = try request(.responses, bearer: bearer)
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.setValue("text/event-stream", forHTTPHeaderField: "Accept")
        request.httpBody = try JSONEncoder().encode(PhoneInference.payload(frame["payload"], model: model))
        let (bytes, response) = try await http.bytes(for: request)
        let task = bytes.task
        defer { task.cancel() }
        try Self.check(response)
        guard response.mimeType == "text/event-stream" else { throw PhonePlanError.failed }
        try await withTaskCancellationHandler {
            var events = ServerEventDecoder()
            let decoder = JSONDecoder()
            for try await byte in bytes {
                try Task.checkCancellation()
                guard let message = try events.push(byte) else { continue }
                let event = try decoder.decode(JSON.self, from: Data(message.data.utf8))
                guard let result = try PhoneInference.normalized(event, call: call) else { continue }
                try await emit(result)
                if result["type"] == "response.completed" || result["type"] == "failed" { return }
            }
            throw PhonePlanError.failed
        } onCancel: { task.cancel() }
    }
}

enum PhoneInference {
    /// Never relay server-supplied destinations, credentials, model selection,
    /// persistence settings, hosted tools, or unrelated output metadata.
    static func payload(_ raw: JSON, model: String) throws -> JSON {
        guard case .array = raw["input"] else { throw PhonePlanError.invalid }
        var value: JSON = ["model": .string(model), "store": false, "stream": true, "input": raw["input"]]
        if !raw["tools"].isNull {
            guard case .array(let groups) = raw["tools"] else { throw PhonePlanError.invalid }
            for group in groups {
                guard group["type"] == "namespace", group["name"] == "timebox",
                      case .array(let tools) = group["tools"], tools.allSatisfy({ $0["type"] == "function" })
                else { throw PhonePlanError.invalid }
            }
            value["tools"] = raw["tools"]
        }
        if raw["tool_choice"] == "required" { value["tool_choice"] = "required" }
        return value
    }

    static func normalized(_ event: JSON, call: String) throws -> JSON? {
        var frame: JSON = ["call": .string(call), "type": event["type"]]
        switch event["type"].string {
        case "response.output_text.delta":
            guard event["delta"].string != nil else { throw PhonePlanError.invalid }
            frame["delta"] = event["delta"]
        case "response.output_item.done":
            let item = event["item"]
            guard item["type"] == "function_call" else { return nil }
            let keys = ["type", "name", "arguments", "call_id"]
            guard keys.allSatisfy({ item[$0].string != nil }) else { throw PhonePlanError.invalid }
            frame["item"] = .object(item.object.filter { keys.contains($0.key) })
        case "response.completed": break
        case "response.failed", "response.incomplete", "error": frame["type"] = "failed"
        default: return nil
        }
        return frame
    }

    static func initial(model: String, body: JSON, conversation: String?) -> JSON {
        var frame: JSON = ["model": .string(model), "body": body]
        if let conversation { frame["conversation"] = .string(conversation) }
        return frame
    }

    static func send(_ value: JSON, to socket: URLSessionWebSocketTask) async throws {
        let data = try JSONEncoder().encode(value)
        try await socket.send(.string(String(decoding: data, as: UTF8.self)))
    }

    static func exchange(_ socket: URLSessionWebSocketTask, initial: JSON,
                         infer: @escaping @Sendable (JSON) async throws -> Void,
                         onEvent: @escaping @Sendable (String, JSON) async throws -> Void) async throws {
        socket.resume()
        defer { socket.cancel(with: .normalClosure, reason: nil) }
        try await withTurnDeadline {
            try await withTaskCancellationHandler {
                try await send(initial, to: socket)
                try await consume {
                    guard case .string(let text) = try await socket.receive() else { throw PhonePlanError.invalid }
                    return try JSONDecoder().decode(JSON.self, from: Data(text.utf8))
                } infer: { try await infer($0) } onEvent: { try await onEvent($0, $1) }
            } onCancel: { socket.cancel(with: .goingAway, reason: nil) }
        }
    }

    // A provider can keep an HTTP stream alive with heartbeats while the
    // planner socket is idle. Cancel the entire turn, including active inference.
    static func withTurnDeadline(_ duration: Duration = .seconds(140),
                                 operation: @escaping @Sendable () async throws -> Void) async throws {
        try await withThrowingTaskGroup(of: Void.self) { group in
            defer { group.cancelAll() }
            group.addTask {
                try Task.checkCancellation()
                try await operation()
            }
            group.addTask {
                try await Task.sleep(for: duration)
                throw PhonePlanError.failed
            }
            try await group.next()
        }
    }

    static func consume(next: @Sendable () async throws -> JSON,
                        infer: @Sendable (JSON) async throws -> Void,
                        onEvent: @Sendable (String, JSON) async throws -> Void) async throws {
        var calls = 0
        while true {
            let frame = try await next()
            try Task.checkCancellation()
            guard let kind = frame["kind"].string else { throw PhonePlanError.invalid }
            switch kind {
            case "end": return
            case "error":
                // The device-turn route exposes these two public provider
                // errors through HTTPException.detail, without a status code.
                switch frame["message"].string {
                case "ChatGPT usage limit reached. Check usage in Settings.": throw PhonePlanError.limit
                case "Reconnect ChatGPT in Settings.": throw PhonePlanError.reconnect
                default: throw PhonePlanError.failed
                }
            case "infer":
                calls += 1
                guard calls <= 16 else { throw PhonePlanError.failed }
                try await infer(frame)
            default:
                guard case .object = frame["data"] else { throw PhonePlanError.invalid }
                try await onEvent(kind, frame["data"])
            }
        }
    }
}
