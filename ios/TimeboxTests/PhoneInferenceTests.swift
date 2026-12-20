import Foundation
import Synchronization
import Testing
import TimeboxCore
@testable import Timebox

/// Intercept every URL so a regression cannot send a provider request.
private final class InferenceStream: URLProtocol, @unchecked Sendable {
    static let stopped = Mutex(false)

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        guard let url = request.url, url.absoluteString == "https://api.openai.com/v1/responses",
              request.httpMethod == "POST", request.value(forHTTPHeaderField: "Accept") == "text/event-stream"
        else {
            client?.urlProtocol(self, didFailWithError: URLError(.badURL))
            return
        }
        let response = HTTPURLResponse(url: url, statusCode: 200, httpVersion: nil,
                                       headerFields: ["Content-Type": "text/event-stream; charset=utf-8"])!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        let body: String
        switch request.value(forHTTPHeaderField: "Authorization") {
        case "Bearer split":
            body = ": keepalive\r\n\r\nevent: response.output_text.delta\r\n"
                + "data: {\"type\": \"response.output_text.delta\",\r\n"
                + "data:\"delta\": \"Café 🌳\"}\r\n\r\n"
                + "data: {\"type\":\"response.completed\"}\n\n"
                + "data: [DONE]\n\n"
        case "Bearer incomplete":
            body = "data: {\"type\":\"response.incomplete\"}\n\n"
                + "data: {\"type\":\"response.completed\"}\n\n"
        case "Bearer truncated":
            // The JSON is valid, but the stream ends before the event boundary.
            body = "data: {\"type\":\"response.completed\"}\n"
        case "Bearer hanging":
            client?.urlProtocol(self, didLoad: Data(": keepalive\n\n".utf8))
            return
        default:
            client?.urlProtocol(self, didFailWithError: URLError(.userAuthenticationRequired))
            return
        }
        // Deliberately fragment UTF-8 and CRLF across network chunks.
        for byte in body.utf8 { client?.urlProtocol(self, didLoad: Data([byte])) }
        client?.urlProtocolDidFinishLoading(self)
    }

    override func stopLoading() {
        if request.value(forHTTPHeaderField: "Authorization") == "Bearer hanging" {
            Self.stopped.withLock { $0 = true }
        }
    }
}

struct PhoneInferenceTests {
    private let gateway: PhoneGateway
    private let frame: JSON = ["kind": "infer", "call": "fixture", "payload": ["input": []]]

    init() {
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [InferenceStream.self]
        gateway = PhoneGateway(configuration: config)
    }

    @Test func completeEventsSpanMultipleDataFieldsAndSplitUTF8() async throws {
        let received = Mutex([JSON]())
        try await gateway.infer(frame, model: "local", bearer: "split") { event in
            received.withLock { $0.append(event) }
        }
        let frames = received.withLock { $0 }
        #expect(frames == [
            ["call": "fixture", "type": "response.output_text.delta", "delta": "Café 🌳"],
            ["call": "fixture", "type": "response.completed"]
        ])
    }

    @Test func incompleteResponseIsTerminalAndTruncatedCompletionIsRejected() async throws {
        let received = Mutex([JSON]())
        try await gateway.infer(frame, model: "local", bearer: "incomplete") { event in
            received.withLock { $0.append(event) }
        }
        let frames = received.withLock { $0 }
        #expect(frames == [["call": "fixture", "type": "failed"]])
        await #expect(throws: PhonePlanError.failed) {
            try await gateway.infer(frame, model: "local", bearer: "truncated") { _ in
                Issue.record("Delivered an unterminated provider event")
            }
        }
    }

    @Test(.timeLimit(.minutes(1))) func deadlineCancelsAnActiveProviderStream() async throws {
        InferenceStream.stopped.withLock { $0 = false }
        await #expect(throws: PhonePlanError.failed) {
            try await PhoneInference.withTurnDeadline(.milliseconds(300)) {
                try await PhoneInference.consume {
                    frame
                } infer: { call in
                    try await gateway.infer(call, model: "local", bearer: "hanging") { _ in
                        Issue.record("A heartbeat produced model output")
                    }
                } onEvent: { _, _ in Issue.record("Unexpected planner event") }
            }
        }
        // URLSession can dispatch URLProtocol.stopLoading after cancellation returns.
        let limit = ContinuousClock.now.advanced(by: .seconds(2))
        while !InferenceStream.stopped.withLock({ $0 }) && ContinuousClock.now < limit {
            try await Task.sleep(for: .milliseconds(10))
        }
        #expect(InferenceStream.stopped.withLock { $0 })
    }
}
