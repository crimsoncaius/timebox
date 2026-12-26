import Foundation
import Testing
import TimeboxCore
@testable import Timebox

@MainActor
struct LocalCommandTests {
    @Test func savedTimeUsesOriginalReportingDay() {
        let label = capturedTime(["captured_at": "2026-12-25T19:04:20.494743Z",
                                  "anchor": ["timezone": "Asia/Singapore"]])
        #expect(label.contains("26") && !label.contains("25") && label.hasSuffix(" · Asia/Singapore"))
    }

    @Test func restoresEditedTextAndDeletesTranscribedAudio() throws {
        let origin = try #require(URL(string: "https://example.test"))
        let id = UUID(), second = UUID()
        let store = try AccountStorage(origin: origin, id: id)
        let other = try AccountStorage(origin: origin, id: second)
        defer {
            store.close()
            other.close()
            try? AccountStorage.erase(origin: origin, id: id)
            try? AccountStorage.erase(origin: origin, id: second)
        }
        let queue = LocalCommands(store)
        let run = UUID().uuidString
        queue.stage(run, ["run_id": .string(run), "message": "Test"])
        #expect(queue.rows.isEmpty)
        #expect(queue.wait(run))
        let capture = queue.rows[run]?["capture"]
        queue.edit(run, "Updated")
        let restored = LocalCommands(store)
        #expect(restored.rows[run]?["capture"] == capture)
        #expect(restored.rows[run]?["body"]["message"] == "Updated")
        #expect(!LocalCommands(other).pending)
        restored.remove(run)
        #expect(restored.audio(Data([1, 2, 3])))
        let key = try #require(restored.rows.keys.first)
        restored.edit(key, "Transcribed", transcript: true)
        let transcript = try #require(LocalCommands(store).rows[key])
        #expect(transcript["audio"].isNull)
        #expect(transcript["body"]["message"] == "Transcribed")
        #expect(restored.discard())
        #expect(!LocalCommands(store).pending)
    }
}
