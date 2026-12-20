import SwiftUI
import TimeboxCore

/// A recording owns its Supporting Note. Only an explicit Task edit may
/// replace a Description, and only while the same Task is still running.
enum TrackingLinks {
    static func inactive(_ task: JSON) -> Bool {
        !task["archived_at"].isNull || !task["deleted_at"].isNull
    }

    @MainActor
    static func task(for activity: JSON, planner: PlannerStore) async throws -> JSON {
        guard let id = activity["task_id"].int, id > 0 else { throw TrackingError("Sync this Task first.") }
        if let local = planner.tasks.first(where: { $0.id == id }), !inactive(activity["task"]) { return local }
        let saved = try await planner.request(.get, "tasks/\(id)")
        guard saved.id == id else { throw TrackingError("The linked Task changed.") }
        return saved
    }

    @MainActor
    static func plannedBlock(_ plan: JSON, model: DayModel) async throws -> DayItem {
        guard let start = TrackingTime.parse(plan["start_at"]) else {
            throw TrackingError("This plan has no start time.")
        }
        if !model.loaded(start) { await model.load(start) }
        let items = model.items(start, now: model.tracking.now)
        guard let item = items.first(where: { $0.kind == .plan && $0.record.id == plan.id }) else {
            throw TrackingError(model.loadProblem ?? "The linked plan changed. Reopen this recording.")
        }
        return item
    }

    static func descriptionPatch(activity: JSON, baseline: JSON, current: JSON?, latest: JSON,
                                 text: String) throws -> JSON {
        guard let current, current.id == activity.id, current["end_at"].isNull,
              current["task_id"].int == baseline.id, activity["task_id"].int == baseline.id else {
            throw TrackingError("The Current Activity changed. Reopen it before editing the Task.")
        }
        guard baseline.id > 0, latest.id == baseline.id, !inactive(baseline), !inactive(latest), baseline["status"] != "completed",
              latest["status"] != "completed", let original = baseline["description"].string,
              latest["description"].string == original else {
            throw TrackingError("The Task changed. Reopen it to review its latest Description.")
        }
        return text == original ? [:] : ["description": .string(text)]
    }

    @MainActor
    static func saveDescription(_ text: String, activity: JSON, baseline: JSON,
                                store: TrackingStore, planner: PlannerStore) async throws {
        guard store.ready, store.issue == nil else { throw TrackingError("Connect to save this Description.") }
        if let current = planner.tasks.first(where: { $0.id == baseline.id }), current["recurring_template_id"].isNull {
            let patch = try descriptionPatch(activity: activity, baseline: baseline, current: store.current,
                                             latest: current, text: text)
            // The journal also checks the original Description on the server.
            try planner.edit(current, changes: patch)
        } else {
            // A dated occurrence or quota session may be outside the synced Task list.
            try await planner.flush()
            let path = "tasks/\(baseline.id)"
            let latest = try await planner.request(.get, path)
            let patch = try descriptionPatch(activity: activity, baseline: baseline, current: store.current,
                                             latest: latest, text: text)
            guard !patch.object.isEmpty else { return }
            try await planner.request(.patch, path, body: patch, beforeSend: {
                _ = try descriptionPatch(activity: activity, baseline: baseline, current: store.current,
                                         latest: latest, text: text)
            })
        }
    }
}

struct TrackingTaskLink: View {
    let planner: PlannerStore
    let store: TrackingStore
    let activity: JSON
    var editingDescription = false
    @State private var task: JSON?
    @State private var problem: String?

    var body: some View {
        Group {
            if let task {
                if editingDescription || TrackingLinks.inactive(task) {
                    TrackingTaskDescription(planner: planner, store: store, activity: activity, task: task)
                } else if !task["recurring_template_id"].isNull {
                    RecurringOccurrenceView(planner: planner, task: task)
                } else {
                    TaskEditor(planner: planner, original: task, project: task["project_id"].int, column: BattleColumn.of(task))
                        .navigationBarBackButtonHidden()
                }
            } else if let problem {
                ContentUnavailableView {
                    Label("Task unavailable", systemImage: "checklist")
                } description: { Text(problem) } actions: {
                    Button("Retry") { Task { await load() } }
                }
            } else { ProgressView("Loading Task…") }
        }
        .task { if task == nil { await load() } }
    }

    private func load() async {
        problem = nil
        do { task = try await TrackingLinks.task(for: activity, planner: planner) }
        catch { problem = DayIssue.explain(error) }
    }
}

private struct TrackingTaskDescription: View {
    let planner: PlannerStore
    let store: TrackingStore
    let activity: JSON
    let task: JSON
    @Environment(\.dismiss) private var dismiss
    @State private var draft: String?
    @State private var saving = false
    @State private var discard = false
    @State private var problem: String?

    private var original: String { task["description"].string ?? "" }
    private var changed: Bool { (draft ?? original) != original }
    private var readOnly: Bool { TrackingLinks.inactive(task) || task["status"] == "completed" }
    private var online: Bool { store.ready && store.issue == nil }

    var body: some View {
        Form {
            Section {
                if readOnly {
                    Text(original.isEmpty ? "No Task Description." : original).textSelection(.enabled)
                } else {
                    TextField("Task Description", text: Binding(get: { draft ?? original }, set: { draft = $0 }),
                              axis: .vertical)
                        .lineLimit(5...18).accessibilityIdentifier("tracking.description")
                }
            } header: { Text(task["title"].string ?? "Task") }
            footer: {
                if readOnly { Text("This Task is read-only.") }
                else if !online { Text("Connect to save this Description.") }
                else { Text("Saving replaces the Task Description. The recording’s Supporting Note stays unchanged.") }
            }
            if let problem { Text(problem).foregroundStyle(Color.nowLine) }
        }
        .navigationTitle("Task Description").navigationBarTitleDisplayMode(.inline)
        .navigationBarBackButtonHidden()
        .toolbar {
            ToolbarItem(placement: .cancellationAction) {
                Button(readOnly ? "Done" : "Cancel") { if changed { discard = true } else { dismiss() } }
            }
            if !readOnly {
                ToolbarItem(placement: .confirmationAction) {
                    if saving { ProgressView() }
                    else {
                        Button("Save") { save() }
                            .disabled(!changed || !online).accessibilityIdentifier("tracking.saveDescription")
                    }
                }
            }
        }
        .interactiveDismissDisabled(saving || changed)
        .disabled(saving)
        .confirmationDialog("Discard Task Description changes?", isPresented: $discard, titleVisibility: .visible) {
            Button("Discard changes", role: .destructive) { dismiss() }
        }
    }

    private func save() {
        guard !saving, let draft else { return }
        saving = true
        Task {
            defer { saving = false }
            do {
                try await TrackingLinks.saveDescription(draft, activity: activity, baseline: task, store: store, planner: planner)
                dismiss()
            } catch { problem = TrackingStore.message(error) }
        }
    }
}

struct TrackingPlanLink: View {
    let plan: JSON
    @State private var model: DayModel
    @State private var item: DayItem?
    @State private var problem: String?
    @Environment(\.dismiss) private var dismiss

    init(planner: PlannerStore, store: TrackingStore, plan: JSON) {
        self.plan = plan
        _model = State(initialValue: DayModel(planner: planner, tracking: store))
    }

    var body: some View {
        Group {
            if let item {
                DayEditor(model: model, item: item, interval: item.interval) { action in
                    dismiss()
                    action()
                }
                .navigationBarBackButtonHidden()
            } else if let problem {
                ContentUnavailableView {
                    Label("Planned Block unavailable", systemImage: "calendar")
                } description: { Text(problem) } actions: {
                    Button("Retry") { Task { await load() } }
                }
            } else { ProgressView("Loading Planned Block…") }
        }
        .task { if item == nil { await load() } }
    }

    private func load() async {
        problem = nil
        do { item = try await TrackingLinks.plannedBlock(plan, model: model) }
        catch { problem = DayIssue.explain(error) }
    }
}
