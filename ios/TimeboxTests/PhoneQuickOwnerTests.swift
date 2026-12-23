import Foundation
import Testing
import TimeboxCore
@testable import Timebox

struct PhoneQuickOwnerTests {
    @Test func bundledModelAndRetry() async throws {
        let owner = PhoneQuickOwner.shared
        try #require(await owner.warm())
        let url = Bundle.main.bundleURL.appendingPathComponent("QuickOwner/tokenizer.json")
        let bpe = try QuickByteBPE(data: Data(contentsOf: url))
        let ids = try #require(bpe.encode("What's on my calendar at 10:15?"))
        #expect(ids.count == 64)
        #expect(Array(ids.prefix(13)) == [50281, 1276, 434, 327, 619, 16832, 387, 884, 27, 1010, 32, 50282, 50283])
        #expect(bpe.encode(String(repeating: "go ", count: 24)) == nil)
        #expect(bpe.encode("[PAD]") == nil)
        let text = "Only for the next forty minutes"
        let result = await owner.predict(text, budget: .seconds(5))
        #expect(result["choice"] == "clarify")
        #expect((result["confidence"].double ?? 0) >= 0.99)
        var attempt = QuickAttempt(endpoint: "test", device: "test", date: .now, command: text)
        let first = attempt.prepare(current: nil, owner: result)
        #expect(first["quick_owner_v1"] == result)
        #expect(attempt.prepare(current: nil) == first)
        let track = await owner.predict("Track a run now", budget: .seconds(5))
        #expect(track["choice"] == "continue")
        #expect((track["confidence"].double ?? 0) >= 0.99)
        let unsupported = await owner.predict("Café")
        #expect(unsupported["reason"] == "unsupported")
        let late = await owner.predict(text, budget: .zero)
        #expect(late["reason"] == "timeout" && late["choice"].isNull)
        var active = QuickAttempt(endpoint: "test", device: "test", date: .now, command: "Stop")
        #expect(active.prepare(current: ["task_type_id": 1], owner: result)["quick_owner_v1"].isNull)
    }
}
