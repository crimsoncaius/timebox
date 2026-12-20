import SwiftUI
import TimeboxCore

struct RecordingReview: View {
    let planner: PlannerStore
    let tracking: TrackingStore
    let row: JSON
    let openDay: (Date) -> Void
    let saved: () async -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var editing = false
    @State private var name = ""
    @State private var type: Int?
    @State private var at = Date()
    @State private var problem: String?
    @State private var busy = false
    @State private var serverUndo = false
    @State private var confirmUndo = false
    @State private var confirmDiscard = false
    @State private var pending: JSON?

    private var original: JSON { row["receipt"]["record"] }
    private var current: JSON { row["record"].isNull ? original : row["record"] }
    private var stop: Bool { row["receipt"]["action"] == "stop" }
    private var eventTime: Date? { TrackingTime.parse(current[stop ? "end_at" : "start_at"]) }
    private var localUndo: Bool { tracking.undoID != nil && tracking.undoID == row["run_id"].string }
    private var dirty: Bool {
        guard editing && pending == nil else { return false }
        if at != eventTime { return true }
        return !stop && (name != (current["name"].string ?? "") || type != current["task_type_id"].int)
    }

    var body: some View {
        Form {
            if let problem { Text(problem).foregroundStyle(.red) }
            Section("Recording") {
                if let question = row["receipt"]["question"].string { Text("“\(question)”") }
                TrackingIntervalRow(row: current)
                if row["changed_since_review"] == true { Text("Changed since review").foregroundStyle(Color.nowLine) }
                if let eventTime { Button("Open Day") { dismiss(); openDay(eventTime) }.disabled(dirty) }
                DisclosureGroup("Originally recorded") { TrackingIntervalRow(row: original) }
            }
            if editing {
                Section {
                    TrackingDatePicker(title: stop ? "Stopped" : "Started", value: $at, zone: tracking.timeZone)
                    if !stop {
                        TextField("Activity name", text: $name)
                        TaskTypeField(planner: planner, selection: $type, suggestionFor: name)
                    }
                }.disabled(pending != nil)
                Button(pending == nil ? "Save correction" : "Retry this save") { perform { try await correct() } }
                    .disabled((!dirty && pending == nil) || planner.hasPendingChanges || tracking.hasPendingChanges || tracking.needsReview)
                if planner.hasPendingChanges || tracking.hasPendingChanges || tracking.needsReview {
                    Text("Sync or review pending changes before saving a correction.").font(.footnote)
                }
                if pending != nil {
                    Text("Closing keeps this submitted correction on your phone. Retry to check whether it saved.")
                        .font(.footnote)
                }
            } else {
                if row["correction_available"] == true && eventTime != nil {
                    Button(stop ? "Adjust stop" : "Adjust activity") { editing = true }
                } else { Text("This event no longer has one editable record. Check Day.") }
                if row["reviewed"] != true || row["changed_since_review"] == true {
                    Button("Looks right") {
                        perform {
                            let item = row.fields(["id", "revision"])
                            try await planner.request(.post, "assistant/reviews/acknowledge", body: ["items": [item]])
                        }
                    }
                }
                if localUndo || serverUndo {
                    Button("Undo recording", role: .destructive) { confirmUndo = true }
                }
            }
            if busy { ProgressView() }
        }
        .task { await load() }
        .navigationTitle("Recording review").navigationBarTitleDisplayMode(.inline)
        .toolbar {
            Button("Close") { if dirty { confirmDiscard = true } else { dismiss() } }
                .disabled(busy)
        }
        .disabled(busy)
        .interactiveDismissDisabled(busy || dirty)
        .confirmationDialog("Discard unsaved changes?", isPresented: $confirmDiscard, titleVisibility: .visible) {
            Button("Discard changes", role: .destructive) { dismiss() }
            Button("Keep editing", role: .cancel) {}
        }
        .confirmationDialog("Undo this recording?", isPresented: $confirmUndo, titleVisibility: .visible) {
            Button("Undo", role: .destructive) {
                perform {
                    if localUndo, let run = row["run_id"].string {
                        await tracking.undo(.activity(run))
                        if tracking.undoID == row["run_id"].string { throw TrackingError("The activity changed. Review Day first.") }
                        try await tracking.flush()
                    } else if serverUndo, let run = row["run_id"].string {
                        try await planner.request(.post, "assistant/runs/\(run)/undo")
                    } else { throw TrackingError("Undo is no longer available.") }
                }
            }
        }
    }

    private func load() async {
        do { pending = try planner.pendingCorrection(row.id) }
        catch { problem = error.localizedDescription; return }
        let fields = pending.map { current.merging($0) } ?? current
        name = fields["name"].string ?? ""
        type = fields["task_type_id"].int
        at = pending.flatMap { TrackingTime.parse($0["effective_at"]) } ?? eventTime ?? tracking.now
        if pending != nil { editing = true }
        if !localUndo, let run = row["run_id"].string, UUID(uuidString: run) != nil {
            let result = try? await planner.request(.get, "assistant/tracking-results/\(run)")
            serverUndo = result?["status"] == "recorded" && result?["undo_available"] == true
        }
    }

    private func perform(_ action: @escaping () async throws -> Void) {
        guard !busy else { return }
        busy = true
        problem = nil
        Task {
            defer { busy = false }
            do {
                try await action()
                await tracking.refresh()
                await saved()
                dismiss()
            } catch { problem = TrackingStore.message(error) }
        }
    }

    private func correct() async throws {
        var body: JSON = ["operation_id": .string(UUID().uuidString.lowercased()), "revision": row["revision"],
                          "effective_at": TrackingTime.stamp(at)]
        if let pending { body = pending }
        else {
            guard at <= tracking.now else { throw TrackingError("Choose a past time.") }
            if !stop {
                guard let type, planner.resolved(type) > 0 else { throw TrackingError("Choose a synced Task Type.") }
                let text = name.trimmingCharacters(in: .whitespacesAndNewlines)
                body["name"] = text.isEmpty ? .null : .string(text)
                body["task_type_id"] = .int(planner.resolved(type))
            }
        }
        defer { pending = try? planner.pendingCorrection(row.id) }
        try await planner.correctRecording(row.id, body: body)
    }
}
