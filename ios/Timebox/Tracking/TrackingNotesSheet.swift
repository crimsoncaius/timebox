import SwiftUI
import TimeboxCore

/// A linked activity edits its Task Description. A standalone activity edits
/// only its Supporting Note, even when it counts toward a Planned Block.
struct TrackingNotesSheet: View {
    let store: TrackingStore
    let planner: PlannerStore
    let activity: JSON
    @Environment(\.dismiss) private var dismiss
    @Environment(\.dynamicTypeSize) private var textSize
    @State private var task: JSON?
    @State private var draft: String?
    @State private var saving = false
    @State private var discard = false
    @State private var problem: String?
    private static let compactHeight = PresentationDetent.height(396)
    @State private var height = compactHeight
    @FocusState private var focused: Bool

    init(store: TrackingStore, planner: PlannerStore, activity: JSON, baseline: JSON? = nil) {
        self.store = store
        self.planner = planner
        self.activity = activity
        _task = State(initialValue: baseline)
    }

    private var linked: Bool { activity["task_id"].int != nil }
    private var field: String { linked ? "Task description" : "Supporting note" }
    private var original: String { linked ? (task?["description"].string ?? "") : (activity["note"].string ?? "") }
    private var changed: Bool { (draft ?? original) != original }
    private var online: Bool { store.ready && store.issue == nil }
    private var readOnly: String? {
        guard let task else { return nil }
        if !task["deleted_at"].isNull { return "in Trash" }
        if !task["archived_at"].isNull { return "archived" }
        if task["status"] == "completed" { return "completed" }
        return nil
    }

    private var disabledReason: String? {
        if linked && task == nil { return problem == nil ? "Loading…" : "Unavailable" }
        if readOnly != nil { return "Read-only" }
        if !online { return "Connect to save" }
        if !changed { return "No changes" }
        return nil
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                header
                if linked && task == nil {
                    if problem == nil { ProgressView("Loading Task Description…") }
                    else { Button("Retry") { Task { await loadTask() } }.frame(minHeight: 44) }
                } else if let readOnly {
                    Text(field).fontWeight(.medium)
                    Text(original.isEmpty ? "No Task Description." : original).textSelection(.enabled)
                    Text("This linked Task is \(readOnly), so its Task Description is read-only.")
                        .font(.timeboxBody(12)).foregroundStyle(Color.muted)
                } else {
                    input
                    Text(linked ? "Replaces this task's whole description." : "Replaces the running block's whole note.")
                        .font(.timeboxBody(12)).foregroundStyle(Color.outline)
                    if !online {
                        Text("Connect to save notes.").font(.timeboxBody(12)).foregroundStyle(Color.nowLine)
                    }
                }
                if let problem {
                    Text(problem).font(.timeboxBody(12)).foregroundStyle(Color.nowLine)
                }
            }
            .font(.timeboxBody(13.5)).foregroundStyle(Color.ink)
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.horizontal, 22).padding(.top, 26).padding(.bottom, 12)
        }
        .scrollDismissesKeyboard(.interactively)
        .safeAreaInset(edge: .bottom, spacing: 0) {
            BlockEditorActions(actual: true, title: disabledReason ?? (linked ? "Save description" : "Save note"),
                               enabled: disabledReason == nil, busy: saving,
                               cancel: { if changed { discard = true } else { dismiss() } },
                               save: { Task { await save() } },
                               saveID: linked ? "tracking.saveDescription" : "tracking.saveNote")
        }
        .background(Color.field.ignoresSafeArea())
        .toolbar(.hidden, for: .navigationBar)
        // Let the system lift the sheet with the keyboard. A simultaneous
        // programmatic resize can interrupt the keyboard transition.
        .presentationDetents(textSize > .xLarge ? [.large] : [Self.compactHeight, .large],
                             selection: textSize > .xLarge ? .constant(.large) : $height)
        .interactiveDismissDisabled(saving || changed)
        .disabled(saving)
        .confirmationDialog(linked ? "Discard Task Description changes?" : "Discard Supporting Note changes?",
                            isPresented: $discard, titleVisibility: .visible) {
            Button("Discard changes", role: .destructive) { dismiss() }
            Button("Keep editing", role: .cancel) {}
        }
        .task { if linked && task == nil { await loadTask() } }
    }

    private var header: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 7) {
                Circle().fill(Color.actual).frame(width: 7, height: 7).accessibilityHidden(true)
                Text("CURRENT ACTIVITY").font(.timeboxBody(11.5, weight: .semibold))
                    .tracking(1.6).foregroundStyle(Color.actual)
            }
            Text(TrackingLabel.title(activity)).font(.heading(29)).tracking(-0.87)
                .accessibilityAddTraits(.isHeader)
            if let start = TrackingTime.parse(activity["start_at"]) {
                TimelineView(.periodic(from: .now, by: 30)) { _ in
                    let minutes = max(0, Int(store.now.timeIntervalSince(start)) / 60)
                    let duration = minutes == 0 ? "0 mins" : TrackingLabel.elapsed(minutes * 60)
                    let subtitle = [TrackingLabel.secondary(activity), "running \(duration)"].compactMap { $0 }
                    Text(subtitle.joined(separator: " · ")).font(.timeboxBody(12)).foregroundStyle(Color.muted)
                }
            }
        }
    }

    private var input: some View {
        let placeholder = linked ? "Add context for this task" : "What are you working on?"
        let binding = Binding(get: { draft ?? original }, set: { draft = $0; problem = nil })
        return VStack(alignment: .leading, spacing: 6) {
            Text(field).fontWeight(.medium).accessibilityHidden(true)
            TextEditor(text: binding)
                .focused($focused)
                .scrollContentBackground(.hidden)
                .overlay(alignment: .topLeading) {
                    if binding.wrappedValue.isEmpty {
                        Text(placeholder).foregroundStyle(Color.outline)
                            .padding(.horizontal, 5).padding(.top, 8)
                            .allowsHitTesting(false).accessibilityHidden(true)
                    }
                }
                .padding(.horizontal, 11).padding(.vertical, 8)
                .frame(minHeight: textSize.isAccessibilitySize ? 240 : 128)
                .overlay(RoundedRectangle(cornerRadius: 12)
                    .strokeBorder(focused ? Color.outline : .outlineVariant, lineWidth: focused ? 2 : 1)
                    .allowsHitTesting(false))
                .accessibilityLabel(field).accessibilityHint(placeholder)
                .accessibilityIdentifier(linked ? "tracking.description" : "tracking.note")
        }
    }

    private func loadTask() async {
        problem = nil
        do { task = try await TrackingLinks.task(for: activity, planner: planner) }
        catch { problem = DayIssue.explain(error) }
    }

    private func save() async {
        guard !saving, disabledReason == nil, let draft else { return }
        saving = true
        defer { saving = false }
        do {
            if linked {
                guard let task else { return }
                try await TrackingLinks.saveDescription(draft, activity: activity, baseline: task,
                                                        store: store, planner: planner)
            } else {
                guard let current = store.current, current.id == activity.id, current["task_id"].isNull,
                      current["note"] == activity["note"], current["start_at"] == activity["start_at"],
                      let start = TrackingTime.parse(current["start_at"]) else {
                    throw TrackingError("The Current Activity changed. Reopen it to review its latest note.")
                }
                // The journal needs the existing identity for its local projection.
                // An unchanged selection retains the original plan link on both clients.
                var fields = current.fields(["task_type_id", "name"])
                if draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                    fields["clear_fields"] = ["note"]
                } else {
                    fields["note"] = .string(draft)
                }
                try store.submit(.edit, target: current, start: start, fields: fields)
            }
            dismiss()
        } catch { problem = TrackingStore.message(error) }
    }
}
