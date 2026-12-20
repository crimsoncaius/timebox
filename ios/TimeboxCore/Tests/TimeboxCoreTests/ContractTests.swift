import Foundation
import Testing
@testable import TimeboxCore

@Test func patchDistinguishesOmissionFromExplicitClearing() throws {
    struct Patch: Encodable {
        enum Key: CodingKey { case unchanged, cleared, task }
        func encode(to encoder: any Encoder) throws {
            var fields = encoder.container(keyedBy: Key.self)
            try fields.encode(PatchField<String>.omitted, forKey: .unchanged)
            try fields.encode(PatchField<String>.null, forKey: .cleared)
            try fields.encode(PatchField.value(TaskID(rawValue: -3)), forKey: .task)
        }
    }
    let encoded = try JSONEncoder().encode(Patch())
    let object = try #require(JSONSerialization.jsonObject(with: encoded) as? [String: Any])
    #expect(object["unchanged"] == nil)
    #expect(object["cleared"] is NSNull)
    #expect(object["task"] as? Int == -3)
}

@Test func operationIDRoundTripsAsUUID() throws {
    let id = OperationID(rawValue: UUID())
    let data = try JSONEncoder().encode(id)
    #expect(try JSONDecoder().decode(UUID.self, from: data) == id.rawValue)
    #expect(try JSONDecoder().decode(OperationID.self, from: data) == id)
}

@Test func streamHandlesSplitUTF8CRLFMultilineAndReset() throws {
    var decoder = ServerEventDecoder()
    let wire = ": keepalive\r\nevent: text\r\ndata: 笔记\r\ndata:  next\r\n\r\nevent: answer_reset\ndata: {}\n\ndata: partial"
    let events = try wire.utf8.compactMap { try decoder.push($0) }
    #expect(events == [.init(name: "text", data: "笔记\n next"), .init(name: "answer_reset", data: "{}")])
}

@Test func malformedUTF8DoesNotProduceAnAssistantEvent() {
    var decoder = ServerEventDecoder()
    #expect(throws: URLError.self) {
        for byte: UInt8 in [0xff, 10] { _ = try decoder.push(byte) }
    }
}
