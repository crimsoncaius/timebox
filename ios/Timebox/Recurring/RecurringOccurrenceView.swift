import SwiftUI
import TimeboxCore

struct RecurringOccurrenceView: View {
    let planner: PlannerStore
    let task: JSON
    @Environment(\.dismiss) private var dismiss
    @State private var read = RoutineRead()
    @State private var undo: JSON?
    @State private var busy = false
    @State private var problem: String?
    @State private var editing = false

    private var current: JSON { read.value.isNull ? task : read.value }
    private var isQuota: Bool { current["recurrence_kind"] == "quota_parent" }
    private var completed: Bool { current["status"] == "completed" }
    private var path: String { "tasks/\(task.id)" }

    var body: some View {
        Form {
            RoutineReadStatus(read: read, retry: load)
            if let problem { Text(problem).foregroundStyle(Color.nowLine) }
            Section {
                Text(current["title"].string ?? "Task").font(.timeboxBody(18, weight: .semibold))
                if let description = current["description"].string, !description.isEmpty { Text(description) }
                if let type = current["task_type"]["name"].string { LabeledContent("Task Type", value: type) }
                if let due = TrackingTime.parse(current["deadline_at"]) {
                    LabeledContent("Deadline") { Text(due, format: .dateTime.day().month().year().hour().minute()) }
                } else if let due = current["deadline_date"].string { LabeledContent("Deadline", value: due) }
                if let importance = current["importance"].string { LabeledContent("Importance", value: importance.capitalized) }
                if let urgency = current["urgency"].string { LabeledContent("Urgency", value: urgency.capitalized) }
                if let date = current["completion_local_date"].string { LabeledContent("Completed", value: date) }
                if !completed, !read.value.isNull {
                    Button(isQuota ? "Edit Quota Tracker" : "Edit Task") { editing = true }
                        .accessibilityIdentifier("occurrence.edit")
                }
            }
            if isQuota {
                Section("Session Tasks") {
                    let count = current["quota_completed"].int ?? 0
                    let target = current["expected_sessions"].int ?? 0
                    LabeledContent("Sessions completed", value: "\(count) / \(target)")
                    ForEach(current["session_tasks"].array, id: \.id) { session in
                        NavigationLink { RecurringOccurrenceView(planner: planner, task: session) } label: {
                            Label(session["title"].string ?? "Session Task",
                                  systemImage: session["status"] == "completed" ? "checkmark.circle.fill" : "circle")
                        }
                    }
                }
            } else if !read.value.isNull {
                Section {
                    Button(completed ? "Reopen Task" : "Complete Task") {
                        Task { await change(completed ? "reopen" : "complete") }
                    }
                    if undo != nil { Button("Undo completion") { Task { await change("undo-completion") } } }
                    if !completed {
                        Button(current["ready_to_plan"] == true ? "Remove from Ready to Plan" : "Add to Ready to Plan") {
                            Task { await change("ready") }
                        }.disabled(current["is_blocked"] == true)
                    }
                }
                if !current["subtasks"].array.isEmpty {
                    Section("Subtasks") {
                        ForEach(current["subtasks"].array, id: \.id) { child in
                            Button {
                                Task { await change(child["checked"] == true ? "uncheck" : "check", child: child) }
                            } label: {
                                Label(child["title"].string ?? "Subtask",
                                      systemImage: child["checked"] == true ? "checkmark.square.fill" : "square")
                            }.disabled(completed)
                        }
                    }
                }
            }
            TaskDestinations(planner: planner, task: current)
        }
        .disabled(busy)
        .navigationTitle(isQuota ? "Quota" : current["recurrence_kind"] == "quota_session" ? "Session Task" : "Task Occurrence")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            if busy { ProgressView() }
            Button("Done") { dismiss() }
        }
        .task(id: planner.revision) { await load() }
        .sheet(isPresented: $editing, onDismiss: { Task { await load() } }) {
            NavigationStack {
                TaskEditor(planner: planner, original: current, project: nil, column: .of(current), editingOccurrence: true)
            }
        }
    }

    private func load() async { await read.load(planner, path) }

    private func change(_ action: String, child: JSON? = nil) async {
        guard !busy else { return }
        busy = true
        problem = nil
        defer { busy = false }
        do {
            if let child {
                try await planner.request(.post, "subtasks/\(child.id)/\(action)")
            } else if action == "ready" {
                try await planner.request(.patch, path, body: ["ready_to_plan": .bool(current["ready_to_plan"] != true)])
            } else {
                let body: JSON? = action == "undo-completion" ? ["undo_token": undo ?? .null] : nil
                let result = try await planner.request(.post, "\(path)/\(action)", body: body)
                undo = result["undo_token"].isNull ? nil : result["undo_token"]
                await planner.tracking?.refresh()
            }
            await load()
        } catch { problem = DayIssue.explain(error) }
    }
}
