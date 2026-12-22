import Foundation
import Testing
@testable import TimeboxCore

private final class Fixture: URLProtocol, @unchecked Sendable {
    static let held = AsyncStream<Void>.makeStream()
    static let stopped = AsyncStream<Void>.makeStream()
    static let streaming = AsyncStream<Void>.makeStream()
    static let streamStopped = AsyncStream<Void>.makeStream()

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        guard let url = request.url else { return }
        let header = request.value(forHTTPHeaderField:)
        func reply(_ status: Int, _ body: String, type: String = "application/json", finish: Bool = true) {
            let response = HTTPURLResponse(url: url, statusCode: status, httpVersion: nil,
                                           headerFields: ["Content-Type": type])!
            client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: Data(body.utf8))
            if finish { client?.urlProtocolDidFinishLoading(self) }
        }

        switch url.path {
        case "/api/auth/session":
            guard request.httpMethod == "POST", url.query == nil,
                  header("Authorization") == "Bearer synthetic",
                  header("Content-Type") == "application/json", header("X-API-Key") == nil,
                  header("X-Timebox-Platform") == "ios",
                  header("X-Timebox-Protocol") == "activity-online-v1" else {
                return reply(400, "{}")
            }
            reply(200, #"{"account_id":"a8fc2d9d-cf91-437d-9308-4588250df38a","other":1}"#)
        case "/api/assistant":
            guard header("Accept") == "text/event-stream" else { return reply(400, "{}") }
            reply(200, "event: answer_reset\ndata: {}\n\n", type: "text/event-stream; charset=utf-8")
        case "/api/html":
            reply(200, "<html/>", type: "text/html")
        case "/api/truncated":
            reply(200, "data: {}\n\ndata: incomplete", type: "text/event-stream")
        case "/api/stream":
            reply(200, "data: {}\n\n", type: "text/event-stream", finish: false)
        case "/api/offline":
            client?.urlProtocol(self, didFailWithError: URLError(.notConnectedToInternet))
        case "/api/hold":
            Self.held.continuation.yield()
        default:
            reply(Int(url.lastPathComponent) ?? 400, #"{"detail":{"message":"Review the change"}}"#)
        }
    }

    override func stopLoading() {
        if request.url?.lastPathComponent == "hold" { Self.stopped.continuation.yield() }
        if request.url?.lastPathComponent == "stream" { Self.streamStopped.continuation.yield() }
    }
}

private func fixtureAPI() throws -> TimeboxAPI {
    let config = URLSessionConfiguration.ephemeral
    config.protocolClasses = [Fixture.self]
    return try TimeboxAPI(baseURL: URL(string: "https://example.test/api")!, configuration: config)
}

@Test func accountRequestUsesBearerProtocolAndTypedJSON() async throws {
    struct Session: Decodable { let account_id: AccountID }
    let request = TimeboxRequest(.post, "auth/session", body: Data(#"{"timezone":"Asia/Singapore"}"#.utf8))
    let session = try await fixtureAPI().send(request, bearer: "synthetic", as: Session.self)
    #expect(session.account_id.rawValue.uuidString.lowercased() == "a8fc2d9d-cf91-437d-9308-4588250df38a")
}

@Test func remoteCleartextAndEmbeddedCredentialsAreRejected() throws {
    for url in ["http://example.test", "https://user:pass@example.test", "https://example.test?token=bad"] {
        #expect(throws: URLError.self) { try TimeboxAPI(baseURL: URL(string: url)!) }
    }
    _ = try TimeboxAPI(baseURL: URL(string: "http://127.0.0.1:18054")!)
}

@Test func failedRequestsPreserveStatusAndSeparateOfflineFromServerProblems() async throws {
    let api = try fixtureAPI()
    let codes: [Int: HTTPFailure.Kind] = [401: .unauthorized, 403: .forbidden, 409: .conflict,
                                          422: .validation, 426: .upgradeRequired, 503: .serverProblem]
    for (code, kind) in codes {
        do {
            _ = try await api.data(for: .init(.get, String(code)))
            Issue.record("HTTP \(code) returned success")
        } catch let failure as HTTPFailure {
            #expect(failure.status == code)
            #expect(failure.kind == kind)
            #expect(failure.detail == "Review the change")
        }
    }
    await #expect(throws: URLError.self) { try await api.data(for: .init(.get, "offline")) }
}

@Test(.timeLimit(.minutes(1))) func cancellationStopsTheUnderlyingRequest() async throws {
    let api = try fixtureAPI()
    let task = Task { try await api.data(for: .init(.get, "hold")) }
    for await _ in Fixture.held.stream { break }
    task.cancel()
    do {
        _ = try await task.value
        Issue.record("A cancelled request returned data")
    } catch let error as URLError {
        #expect(error.code == .cancelled)
    } catch is CancellationError {}
    for await _ in Fixture.stopped.stream { break }
}

@Test func eventStreamDeliversCompleteEvents() async throws {
    actor Log {
        var entries = [ServerEvent]()
        func record(_ event: ServerEvent) { entries.append(event) }
    }
    let log = Log()
    try await fixtureAPI().stream(.init(.post, "assistant"), bearer: "synthetic") {
        await log.record($0)
    }
    #expect(await log.entries == [ServerEvent(name: "answer_reset", data: "{}")])
}

@Test func streamSurfacesHTTPDetailsAndRejectsUnexpectedResponses() async throws {
    let api = try fixtureAPI()
    do {
        try await api.stream(.init(.post, "409"), bearer: "synthetic") { _ in Issue.record("Unexpected data") }
        Issue.record("A conflict must be returned to the caller")
    } catch let failure as HTTPFailure {
        #expect(failure.kind == .conflict)
        #expect(failure.detail == "Review the change")
    }
    for path in ["html", "truncated"] {
        await #expect(throws: URLError.self) {
            try await api.stream(.init(.post, path), bearer: "synthetic") { _ in }
        }
    }
}

@Test(.timeLimit(.minutes(1))) func cancellationStopsAnOpenStream() async throws {
    let api = try fixtureAPI()
    let task = Task {
        try await api.stream(.init(.post, "stream"), bearer: "synthetic") { _ in
            Fixture.streaming.continuation.yield()
        }
    }
    for await _ in Fixture.streaming.stream { break }
    task.cancel()
    do {
        try await task.value
        Issue.record("Cancelled stream reported success")
    } catch let error as URLError {
        #expect(error.code == .cancelled)
    } catch is CancellationError {}
    for await _ in Fixture.streamStopped.stream { break }
}
