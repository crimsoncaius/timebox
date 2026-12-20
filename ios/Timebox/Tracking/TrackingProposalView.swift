import SwiftUI
import TimeboxCore

struct TrackingProposalView: View {
    let planner: PlannerStore
    let tracking: TrackingStore
    let proposal: JSON
    let runID: String
    let enabled: Bool

    @Environment(\.openPlannerDay) private var openDay
    @State private var chosen: Int?
    @State private var busy = false
    @State private var problem: String?
    @State private var confirmation: TrackingProposal?

    private var id: String { proposal["proposal_id"].string ?? "" }
    private var types: [JSON] { proposal["task_types"].array }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Label("Activity Tracking", systemImage: "clock").foregroundStyle(Color.actual)
                .font(.timeboxBody(14, weight: .semibold))
            if let operations = tracking.decision(id) {
                applied(operations)
            } else {
                if types.count > 1 {
                    Picker("Task Type", selection: $chosen) {
                        Text("Choose a Task Type").tag(nil as Int?)
                        ForEach(types, id: \.id) { type in Text(type["path"].string ?? "").tag(Optional(type.id)) }
                    }
                    .disabled(!enabled || busy)
                }
                TimelineView(.periodic(from: .now, by: 10)) { _ in
                    let result = Result { try tracking.preview(proposal, choice: chosen) }
                    switch result {
                    case .success(let preview): previewCard(preview)
                    case .failure(let error): Text(TrackingStore.message(error)).foregroundStyle(Color.muted)
                    }
                }
                if enabled && !id.isEmpty {
                    Button("Dismiss") {
                        do { try tracking.dismissProposal(id) }
                        catch { problem = TrackingStore.message(error) }
                    }.disabled(busy)
                }
            }
            if busy { ProgressView() }
            if let problem { Text(problem).foregroundStyle(Color.nowLine) }
        }
        .font(.timeboxBody(15))
        .tint(Color.actual)
        .padding()
        .background(Color.actualSurface, in: .rect(cornerRadius: 16))
        .confirmationDialog("Apply this change to recorded time?", isPresented: Binding(
            get: { confirmation != nil }, set: { if !$0 { confirmation = nil } }
        ), titleVisibility: .visible, presenting: confirmation) { preview in
            Button(preview.label, role: .destructive) { submit(preview) }
        }
        .id(runID + id)
    }

    @ViewBuilder private func previewCard(_ preview: TrackingProposal) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(preview.label).font(.timeboxBody(18, weight: .semibold))
            if !preview.affected.isEmpty {
                Text("Current").font(.footnote).foregroundStyle(Color.muted)
                ForEach(preview.affected, id: \.id) { TrackingIntervalRow(row: $0) }
            }
            if !proposal["planned_block"].isNull {
                Text("Counts toward the Planned Block").font(.footnote).foregroundStyle(Color.planned)
                TrackingIntervalRow(row: proposal["planned_block"])
            }
            if proposal["infer_task_type"] == true {
                Text("Timebox can suggest a Task Type after this save.").font(.footnote)
            }
            ForEach(Array(preview.steps.enumerated()), id: \.offset) { _, step in
                stepDescription(step)
            }
            if enabled {
                Button(preview.label) {
                    if proposal["action"] == "delete" || (proposal["action"] == "track" &&
                        !proposal["at"].isNull && !preview.affected.isEmpty) {
                        confirmation = preview
                    } else { submit(preview) }
                }
                .buttonStyle(.borderedProminent).disabled(busy || tracking.hasPendingChanges)
            }
        }
    }

    @ViewBuilder private func stepDescription(_ step: TrackingProposal.Step) -> some View {
        if step.action == .delete {
            Text("The whole interval becomes unrecorded.")
        } else if step.action == .moveBoundary || step.action == .stop {
            if let at = step.start {
                LabeledContent(step.action == .stop ? "Stop at" : "New boundary") {
                    Text(at, format: .dateTime.month().day().hour().minute())
                }
            } else { Text("Stop when confirmed") }
        } else {
            let fields = step.fields
            let type = tracking.snapshot["task_types"].array.first { $0.id == fields["task_type_id"].int }
            let task = planner.tasks.first { $0.id == fields["task_id"].int }
            let name = fields["name"].string ?? task?["title"].string ?? type?["name"].string ?? "Activity"
            Text(name).font(.timeboxBody(16, weight: .medium))
            if let typeName = type?["name"].string, name != typeName { Text(typeName).foregroundStyle(Color.muted) }
            if let title = task?["title"].string ?? proposal["task"]["title"].string, name != title {
                Label(title, systemImage: "checklist")
            }
            if let start = step.start {
                LabeledContent("Start") { Text(start, format: .dateTime.month().day().hour().minute()) }
            } else { Text("Starts when confirmed") }
            if let end = step.end {
                LabeledContent("End") { Text(end, format: .dateTime.month().day().hour().minute()) }
            }
            if let note = fields["note"].string { Text(note).foregroundStyle(Color.muted) }
            if fields["clear_fields"].array.contains("note") { Text("Remove note") }
            if fields["clear_fields"].array.contains("name") { Text("Remove activity name") }
        }
    }

    @ViewBuilder private func applied(_ ids: [String]) -> some View {
        let rejected = ids.filter { id in tracking.rejected.contains { $0["operation_id"].string == id } }
        let outcomes = ids.map { tracking.snapshot["operation_outcomes"][$0]["outcome"] }
        if ids.isEmpty { Text("Dismissed") }
        else if !rejected.isEmpty {
            Text(ids.count > rejected.count ? "Only part of this change synced. Check Day." : "Couldn’t sync. Check Day.")
            Button("Review rejected changes") { tracking.showReview() }
        } else if outcomes.contains("superseded") {
            Text("Newer activity changed this time.")
        } else if outcomes.contains(.null) {
            Text("Saved on iPhone. Waiting for confirmation.")
            Button("Retry sync") { Task { await tracking.refresh() } }
        } else {
            Text("Activity updated")
            if let id = tracking.undoID, ids.contains(id) {
                Button("Undo") { Task { await tracking.undo(.activity(id)) } }.disabled(busy)
            }
        }
        if !ids.isEmpty {
            let date = TrackingTime.parse(proposal["start"]) ?? TrackingTime.parse(proposal["at"])
                ?? TrackingTime.parse(proposal["target"]["start_at"]) ?? tracking.now
            Button("Open Day") { openDay(date) }
        }
    }

    private func submit(_ preview: TrackingProposal) {
        guard enabled, !busy else { return }
        busy = true
        problem = nil
        Task {
            defer { busy = false }
            do { try await tracking.confirm(proposal, choice: chosen, expected: preview) }
            catch { problem = TrackingStore.message(error) }
        }
    }
}
