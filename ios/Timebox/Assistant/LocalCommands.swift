import SwiftUI
import TimeboxCore

/// The planner's encrypted storage binds this journal to one account and deployment.
@MainActor @Observable
final class LocalCommands {
    private let storage: AccountStorage
    private let slot = "assistant.submissions.v1"
    private var data = [String: JSON]()
    private var busy = Set<String>()
    private var locked = false
    var issue: String?
    var pending: Bool { locked || data.keys.contains { $0 != "anchor" } }
    var rows: [String: JSON] { data.filter { $0.key != "anchor" && !busy.contains($0.key) } }
    static let waiting = "Saved on this device · Waiting for connection. Open Notifications to edit or cancel."
    static let recording = "Saved on this device · Pending transcription. Open Notifications to retry."

    init(_ storage: AccountStorage) {
        self.storage = storage
        do {
            if let bytes = try storage.read(slot) { data = try JSONDecoder().decode([String: JSON].self, from: bytes) }
        } catch {
            locked = true
            issue = "Unlock this device to recover saved commands."
        }
    }

    @discardableResult private func write(_ id: String, _ value: JSON?) -> Bool {
        guard !locked else { return false }
        var next = data
        next[id] = value
        do {
            try storage.write(JSONEncoder().encode(next), for: slot)
            data = next
            return true
        } catch {
            issue = "Could not update protected storage. Check device space and try again."
            return false
        }
    }

    func discard() -> Bool {
        do {
            try storage.remove(slot)
            data.removeAll()
            busy.removeAll()
            return true
        } catch { issue = error.localizedDescription; return false }
    }

    private func capture(_ reviewed: Bool = false) -> JSON {
        ["version": 1, "anchor": data["anchor"] ?? .null, "captured_at": TrackingTime.stamp(.now),
         "reviewed": .bool(reviewed)]
    }

    func stage(_ id: String, _ body: JSON) {
        if write(id, ["body": body, "capture": capture()]) { busy.insert(id) }
    }
    func thread(_ id: String, _ conversation: String) {
        guard var row = data[id] else { return }
        row["body"]["conversation_id"] = .string(conversation)
        write(id, row)
    }
    func remove(_ id: String) {
        if data[id] != nil { write(id, nil) }
        busy.remove(id)
    }
    @discardableResult func wait(_ id: String, _ error: Error? = nil) -> Bool {
        if let failure = error as? HTTPFailure, (400...499).contains(failure.status) { remove(id) }
        return busy.remove(id) != nil && data[id] != nil
    }
    func quick(_ id: String, text: JSON, at: JSON) -> Bool {
        let body: JSON = ["run_id": .string(id), "message": text, "screen": ["page": "assistant"],
                          "tracking_mode": "confirm", "capabilities": .array(AssistantSession.baseCapabilities + ["internal_v1"])]
        return write(id, ["body": body, "capture": capture().merging(["quick": true, "captured_at": at])])
    }

    func audio(_ pcm: Data) -> Bool {
        let id = UUID().uuidString.lowercased()
        let body: JSON = ["run_id": .string(id), "message": "", "input_mode": "voice",
                          "screen": ["page": "assistant"], "tracking_mode": "confirm",
                          "capabilities": .array(AssistantSession.baseCapabilities + ["internal_v1"])]
        return write(id, ["body": body, "capture": capture(), "audio": .string(pcm.base64EncodedString())])
    }

    func transcribe(_ id: String, voice: VoiceCapture) async {
        guard let row = rows[id], let encoded = row["audio"].string,
              let pcm = Data(base64Encoded: encoded) else { return }
        busy.insert(id)
        defer { busy.remove(id) }
        do {
            guard voice.cloud, voice.planner.account.canCapture else { throw AssistantFailure.busy }
            let request = try VoicePolicy.transcription(pcm: pcm, hints: [], retained: true)
            let bytes = try await voice.planner.account.data(request)
            guard voice.cloud, data[id] == row,
                  let text = try JSONDecoder().decode(JSON.self, from: bytes)["text"].string,
                  !text.isEmpty, text.unicodeScalars.count <= 4000 else { throw AssistantFailure.invalid }
            edit(id, text, transcript: true)
        } catch { issue = "Check your connection and speech settings, or cancel and record again." }
    }

    func edit(_ id: String, _ text: String, transcript: Bool = false) {
        guard let row = data[id] else { return }
        var next: JSON = ["body": row["body"].merging(["message": .string(text)]),
                          "capture": row["state"].isNull ? row["capture"] : capture(true)]
        if transcript { next["reason"] = "Check the transcript before sending." }
        write(id, next)
    }

    func reconcile(_ anchor: JSON, session: AssistantSession) async throws {
        guard !anchor.isNull, session.planner.account.canCapture else { return }
        let old = data["anchor"] ?? .null
        if ["cursor", "provider", "owner", "timezone"].contains(where: { old[$0] != anchor[$0] }) {
            write("anchor", anchor)
        }
        guard session.planner.account.phonePlan.selected == nil else {
            if pending { issue = "Reconnect to the original AI provider before sending saved commands." }
            return
        }
        for (id, row) in rows.sorted(by: { ($0.value["capture"]["captured_at"].string ?? "") < ($1.value["capture"]["captured_at"].string ?? "") }) {
            guard row["reason"].isNull, row["audio"].isNull, rows[id] == row else { continue }
            busy.insert(id)
            defer { busy.remove(id) }
            let capture = row["capture"]
            guard capture["version"] == 1, !capture["anchor"].isNull else {
                write(id, row.merging(["state": "review", "reason": "Check the saved time and account before sending."]))
                continue
            }
            do {
                let response = try await session.request("commands/reconcile", body: [
                    "body": row["body"], "capture": capture.merging(["checked_at": TrackingTime.stamp(.now)])])
                guard data[id] == row else { continue }
                if response["state"] == "accepted" { remove(id) }
                else { write(id, row.merging(response)) }
            } catch let failure as HTTPFailure where failure.status == 422 {
                if data[id] == row {
                    write(id, row.merging(["state": "review", "reason": "This version needs review. Edit the command to continue."]))
                }
            }
        }
    }
}

func capturedTime(_ capture: JSON) -> String {
    guard let date = TrackingTime.parse(capture["captured_at"]) else {
        return capture["captured_at"].string ?? ""
    }
    let zone = TimeZone(identifier: capture["anchor"]["timezone"].string ?? "") ?? .current
    return date.formatted(Date.FormatStyle(date: .abbreviated, time: .shortened, timeZone: zone)) + " · " + zone.identifier
}

struct LocalCommandRows: View {
    let queue: LocalCommands
    let voice: VoiceCapture
    @State private var edits = [String: String]()
    var body: some View {
        if let issue = queue.issue { Text(issue) }
        if !queue.rows.isEmpty {
            Section("Saved on this device") {
                ForEach(queue.rows.keys.sorted(), id: \.self) { id in
                    if let row = queue.rows[id] {
                        let audio = !row["audio"].isNull
                        let original = row["body"]["message"].string ?? ""
                        let text = (edits[id] ?? original).trimmingCharacters(in: .whitespacesAndNewlines)
                        VStack(alignment: .leading, spacing: 8) {
                            Text(audio ? "Pending transcription" : row["state"] == "expired" ? "Expired" :
                                !row["reason"].isNull ? "Review" : "Waiting for connection").font(.headline)
                            if let reason = row["reason"].string { Text(reason) }
                            Text(capturedTime(row["capture"])).font(.footnote).foregroundStyle(Color.muted)
                            if !audio {
                                TextField("Command", text: Binding(get: { edits[id] ?? original }, set: { edits[id] = $0 }), axis: .vertical)
                                    .textFieldStyle(.roundedBorder)
                            }
                            HStack {
                                if audio {
                                    Button("Retry cloud transcription") { Task { await queue.transcribe(id, voice: voice) } }
                                } else {
                                    Button(row["reason"].isNull ? "Save edit" : "Review and send") {
                                        queue.edit(id, text)
                                        edits[id] = nil
                                    }.disabled(text.isEmpty || text.unicodeScalars.count > 4000)
                                }
                                Button("Cancel") { queue.remove(id) }
                            }.buttonStyle(.borderless).frame(minHeight: 44)
                        }
                    }
                }
            }
        }
    }
}
