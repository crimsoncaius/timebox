import SwiftUI
import TimeboxCore

struct TrackingIntervalRow: View {
    let row: JSON
    var effect: String?

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            VStack(alignment: .leading, spacing: 4) {
                Text(TrackingLabel.title(row)).font(.timeboxBody(15, weight: .medium))
                if let start = TrackingTime.parse(row["start_at"]) {
                    HStack(spacing: 4) {
                        Text(start, format: .dateTime.day().month().hour().minute())
                        Text("–")
                        if let end = TrackingTime.parse(row["end_at"]) {
                            Text(end, format: .dateTime.day().month().hour().minute())
                        } else { Text("Running") }
                    }
                    .font(.timeboxBody(13)).foregroundStyle(Color.muted)
                }
                if let note = row["note"].string { Text(note).font(.timeboxBody(14)) }
            }
            Spacer(minLength: 0)
            if let effect { Text(effect).font(.timeboxBody(13, weight: .semibold)) }
        }
    }
}

struct TrackingRecording: View {
    let store: TrackingStore
    let plan: JSON
    @Environment(\.dismiss) private var dismiss
    @State private var preview: JSON?
    @State private var saving = false
    @State private var problem: String?

    private var planned: JSON { store.snapshot["plans"].array.first { $0.id == plan.id } ?? plan }

    var body: some View {
        Form {
            if let problem { Text(problem).foregroundStyle(.red) }
            if let preview, let range = TrackingTime.interval(preview) {
                if preview["stale"] == true {
                    Text("The plan or recording changed. Review the updated times before replacing anything.")
                        .foregroundStyle(Color.nowLine)
                }
                Section("Record this time") {
                    TrackingIntervalRow(row: preview["replacement"].merging(
                        ["start_at": preview["start_at"], "end_at": preview["end_at"], "task_title": planned["task_title"]]
                    ))
                }
                Section("Recorded time affected") {
                    ForEach(preview["conflicts"].array, id: \.id) { row in
                        TrackingIntervalRow(row: row, effect: TrackingPlan.effect(row, start: range.start, end: range.end))
                    }
                }
                Button("Replace recorded time", role: .destructive) { save() }
                    .accessibilityIdentifier("tracking.confirmRecording")
            } else {
                Section {
                    TrackingIntervalRow(row: planned).foregroundStyle(Color.planned)
                } footer: {
                    Text("Records the elapsed part of this plan and keeps the Task open. You can review any overlapping recordings first.")
                }
                Button("Record as planned") { save() }.accessibilityIdentifier("tracking.recordAsPlanned")
            }
            if saving { ProgressView() }
        }
        .navigationTitle("Record as planned").navigationBarTitleDisplayMode(.inline)
        .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } } }
        .disabled(saving)
        .interactiveDismissDisabled(saving)
    }

    private func save() {
        guard !saving else { return }
        problem = nil
        saving = true
        Task {
            defer { saving = false }
            do {
                let result = try await store.record(planID: plan.id, preview: preview)
                if result["status"] == "confirmation_required" { preview = result }
                else { dismiss() }
            } catch { problem = TrackingStore.message(error) }
        }
    }
}
