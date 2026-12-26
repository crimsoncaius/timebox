import SwiftUI
import TimeboxCore

struct AssistantCommand: Identifiable, Equatable {
    let id: String
    let data: JSON

    init?(_ data: JSON) {
        guard let id = data["run_id"].string, UUID(uuidString: id) != nil else { return nil }
        self.id = id
        self.data = data
    }

    var pending: Bool { data["status"] == "running" || data["status"] == "queued" }
    var quick: Bool { data["surface"] == "quick" }
    var result: JSON { data["tracking_result"] }
    var canUndo: Bool { result["status"] == "recorded" && result["undo_available"] == true }
    var silent: Bool { data["private"] == true || data["status"] == "stopped" || (quick && !canUndo) }
    var summary: String { data["summary"].string ?? "Open Assistant to review the result." }
    var label: String { data["private"] == true ? "Private command" : data["question"].string ?? "Assistant" }
    var step: String { data["step"].string ?? "Working…" }
}

struct CommandActivity: View {
    let session: AssistantSession
    let deferred: Bool
    let view: (AssistantCommand) -> Void
    @Environment(\.accessibilityVoiceOverEnabled) private var voiceOver
    @Environment(\.accessibilityReduceMotion) private var reducedMotion
    @State private var details = false
    @State private var confirmStop = false
    @State private var pressing = false
    @State private var changing = false
    @State private var failure: String?
    private var active: [AssistantCommand] { session.commands.filter(\.pending) }
    private var results: [AssistantCommand] {
        var rows = session.commands.filter { !$0.pending && !$0.silent && $0.data["suppress_banner"] != true }
        if let row = session.inbox.alert, let alert = AssistantCommand(row.value.merging(["surface":"notification","summary":row.value["detail"]])) {
            rows.append(alert)
        }
        return rows
    }

    var body: some View {
        VStack(alignment: .trailing, spacing: 4) {
            if !deferred, let command = results.first {
                VStack(alignment: .leading, spacing: 4) {
                    HStack {
                        Text(command.data["title"].string ?? (results.count > 1 ? "Assistant · \(results.count) results" : "Assistant"))
                            .font(.subheadline.weight(.semibold))
                        Spacer()
                        Button("Dismiss result", systemImage: "xmark") { session.markRead(command.id); dismiss(command) }
                            .labelStyle(.iconOnly).frame(minWidth: 44, minHeight: 44)
                    }
                    Text(failure ?? command.summary).font(.subheadline).lineLimit(4)
                    HStack(spacing: 20) {
                        Button(command.data["source"] == "digest" ? "Review" : command.summary.count > 160 ? "Read more" : "View") {
                            session.markRead(command.id)
                            dismiss(command)
                            if command.data["surface"] == "notification" {
                                if command.data["source"] == "reminder" { session.inbox.pendingVisit = PlannerNotice(command.data) }
                                session.inbox.highlight = command.id
                                session.inbox.presented = true
                            } else { view(command) }
                        }
                        if command.canUndo && failure == nil {
                            Button("Undo") {
                                changing = true
                                Task {
                                    defer { changing = false }
                                    do { try await session.undoCommand(command); dismiss(command) }
                                    catch { failure = "Could not undo. View the latest result before making another change." }
                                }
                            }
                        }
                    }.font(.subheadline.weight(.semibold)).frame(minHeight: 44)
                }
                .disabled(changing)
                .padding(.horizontal, 16).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 20))
                .overlay(RoundedRectangle(cornerRadius: 20).strokeBorder(Color.hairline))
                .simultaneousGesture(DragGesture(minimumDistance: 0).onChanged { _ in pressing = true }.onEnded { _ in pressing = false })
                .task(id: command.id) {
                    if let row = session.inbox.alert, row.id == command.id, session.inbox.displayed.insert(row.id).inserted {
                        await AssistantDelivery.shared.change("display",row.ref)
                    }
                }
                .task(id: pressing || changing || details || failure != nil || voiceOver ? nil : command.id) {
                    guard session.inbox.duration > 0, !pressing, !changing, !details, failure == nil, !voiceOver else { return }
                    do { try await Task.sleep(for: .seconds(reducedMotion ? 10 : session.inbox.duration)); dismiss(command) } catch {}
                }
            }
            if let first = active.first {
                Button { details = true } label: {
                    HStack {
                        if (first.data["elapsed_seconds"].int ?? 0) >= 10 { Text(first.step).font(.footnote) }
                        ZStack {
                            Circle().trim(from: 0.08, to: 0.92).stroke(Color.planned, lineWidth: 2).frame(width: 26, height: 26)
                            Text("\(active.count)").font(.caption.weight(.semibold))
                        }.frame(width: 44, height: 44)
                    }
                    .padding(.leading, (first.data["elapsed_seconds"].int ?? 0) >= 10 ? 14 : 0)
                    .background(.regularMaterial, in: Capsule())
                }.accessibilityLabel("Assistant progress, \(active.count) active")
            }
        }
        .padding(.horizontal, 16)
        .sheet(isPresented: $details) {
            NavigationStack {
                List {
                    ForEach(active) { command in
                        HStack {
                            VStack(alignment: .leading) {
                                Text(command.label).lineLimit(2)
                                Text(command.step).font(.footnote).foregroundStyle(.secondary)
                            }
                            Spacer()
                            Button("Stop", role: .destructive) { Task { await session.stopCommand(command) } }
                                .disabled(command.data["stop_requested"] == true)
                        }
                    }
                    if active.count > 1 {
                        Button("Stop all", role: .destructive) { confirmStop = true }
                            .confirmationDialog("Stop all running and queued commands?", isPresented: $confirmStop, titleVisibility: .visible) {
                                Button("Stop all", role: .destructive) {
                                    let selected = active
                                    Task { for command in selected { await session.stopCommand(command) } }
                                }
                            }
                    }
                }
                .navigationTitle("Assistant activity").navigationBarTitleDisplayMode(.inline)
                .toolbar { Button("Done") { details = false } }
            }.presentationDetents([.medium, .large])
        }
        .onChange(of: active.isEmpty) { _, empty in if empty { details = false } }
    }

    private func dismiss(_ item: AssistantCommand) {
        failure = nil
        if session.inbox.alert?.id == item.id { session.inbox.alert = nil }
        else { session.dismissCommand(item) }
    }
}
