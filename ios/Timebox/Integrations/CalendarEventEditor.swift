import SwiftUI
import TimeboxCore

struct CalendarEventEditor: View {
    let planner: PlannerStore
    let model: CalendarCoordinator
    private let eventID: String
    private var event: JSON { model.event(eventID) ?? .null }
    @State private var revision = UUID()
    @Environment(\.dismiss) private var dismiss
    @State private var excluded = Set<String>()
    @State private var edits: [Int: JSON] = [:]
    @State private var type: Int?
    @State private var task: Int?
    @State private var note: String
    @State private var choosingTask = false
    @State private var preparing = false

    private var tasks: [CalendarTask] { CalendarTask.flatten(planner.tasks, projects: planner.projects) }
    private var taskLabel: String {
        guard let task else { return "No linked Task" }
        let id = planner.resolved(task)
        return tasks.first { $0.id == id }?.label ?? "Task \(id)"
    }

    init(planner: PlannerStore, model: CalendarCoordinator, event: JSON) {
        self.planner = planner
        self.model = model
        eventID = CalendarCoordinator.identifier(event)
        _type = State(initialValue: event["task_type_id"].int)
        _task = State(initialValue: event["task_id"].int)
        _note = State(initialValue: event["note"].string ?? "")
    }

    var body: some View {
        Form {
            if let error = model.error { Text(error).foregroundStyle(.red) }
            if model.busy { ProgressView("Checking plans…") }
            if model.unavailable {
                Button("Retry Calendar") { Task { await model.load() } }
            } else if event.isNull {
                Text("This meeting no longer needs attention.")
                Button("Done") { dismiss() }
            } else {
                Section {
                    Text(event["name"].string ?? "Busy").font(.headline)
                    CalendarSpan(start: event["start"], end: event["end"])
                    if let raw = event["url"].string, let url = URL(string: raw), url.scheme == "https",
                       ["calendar.google.com", "www.google.com"].contains(url.host), url.user == nil, url.password == nil {
                        Link("Open in Google Calendar", destination: url)
                    }
                } footer: {
                    Text("This event’s title and scheduled time come from Google Calendar.")
                }
                if let start = CalendarCoordinator.date(event["start"]), start > planner.clock.now {
                    conflicts.id(revision)
                    metadata
                } else {
                    Text("This meeting has started. Its existing plan is protected.")
                }
            }
        }
        .disabled(model.busy || preparing)
        .environment(\.timeZone, planner.clock.calendar.timeZone)
        .navigationTitle("Google event")
        .navigationBarTitleDisplayMode(.inline)
        .sheet(isPresented: $choosingTask) {
            CalendarTaskPicker(planner: planner, selection: $task)
        }
        .onChange(of: event) { old, current in
            edits.removeAll()
            excluded.removeAll()
            revision = UUID()
            if old["task_type_id"] != current["task_type_id"] { type = current["task_type_id"].int }
            if old["task_id"] != current["task_id"] { task = current["task_id"].int }
            if old["note"] != current["note"] { note = current["note"].string ?? "" }
        }
        .calendarReview(model: model, planner: planner, event: eventID) { dismiss() }
    }

    @ViewBuilder private var conflicts: some View {
        let overlaps = event["overlaps"].array
        if !overlaps.isEmpty {
            Section("Overlapping plans") {
                ForEach(overlaps.indices, id: \.self) { index in
                    let plan = overlaps[index]
                    CalendarConflictRow(plan: plan, edit: $edits[plan.id])
                }
            }
        }
        let peers = event["competing_ids"].array.compactMap(\.string)
        if !peers.isEmpty {
            Section("Overlapping meetings") {
                ForEach(peers, id: \.self) { id in
                    let peer = model.events.first { $0["id"].string == id }
                    Toggle("Leave out \(peer?["name"].string ?? "other meeting")", isOn: Binding(
                        get: { excluded.contains(id) },
                        set: { leaveOut in
                            if leaveOut { excluded.insert(id) } else { excluded.remove(id) }
                        }
                    ))
                }
            }
        }
        Section {
            let leftOut = event["status"] == "excluded"
            Button(leftOut ? "Include again" : "Preview making room") {
                let changes = edits.keys.sorted().compactMap { edits[$0] }
                preview(["kind": leftOut ? "include" : "resolve", "id": event["id"],
                         "edits": .array(changes), "exclude_ids": .array(excluded.sorted().map(JSON.string))])
            }
            if !leftOut {
                Button("Leave this meeting out") { preview(["kind": "exclude", "id": event["id"]]) }
            }
        }
    }

    private var metadata: some View {
        Section {
            TaskTypeField(planner: planner, selection: Binding(
                get: { type ?? planner.types.first { $0["name"] == "unspecified" }?.id },
                set: { type = $0 }
            ), recommendationEnabled: false)
            Button { choosingTask = true } label: {
                LabeledContent("Task", value: taskLabel)
            }
            .accessibilityIdentifier("calendar.linkTask")
            TextField("Supporting Note", text: $note, axis: .vertical).lineLimit(2...8)
            if preparing { ProgressView("Syncing your selections…") }
            Button("Preview local changes", action: previewMetadata)
                .disabled(note.count > 50_000)
                .accessibilityIdentifier("calendar.previewMetadata")
        } header: {
            Text("Timebox details")
        } footer: {
            Text("Creating a Task Type saves it to your catalog. Changes to this meeting stay in Timebox and require confirmation.")
        }
    }

    private func previewMetadata() {
        guard !preparing, !model.busy else { return }
        let draft = CalendarMetadata(event: event, taskID: task, typeID: type, note: note)
        preparing = true
        model.error = nil
        Task {
            defer { preparing = false }
            do {
                try await planner.flush()
                let command = try draft.command(tasks: tasks, types: planner.types, resolve: planner.resolved)
                await model.preview(command, reviewing: draft.event)
            } catch {
                model.error = error.localizedDescription
            }
        }
    }

    private func preview(_ command: JSON) {
        let shown = event
        Task { await model.preview(command, reviewing: shown) }
    }
}

private struct CalendarTaskPicker: View {
    let planner: PlannerStore
    @Binding var selection: Int?
    @Environment(\.dismiss) private var dismiss
    @State private var query = ""

    var body: some View {
        let tasks = CalendarTask.flatten(planner.tasks, projects: planner.projects)
        let matches = CalendarTask.matches(tasks, query: query)
        NavigationStack {
            List {
                Button("No linked Task") { choose(nil) }
                ForEach(matches) { item in
                    Button { choose(item.id) } label: {
                        HStack {
                            VStack(alignment: .leading, spacing: 4) {
                                Text(item.title).foregroundStyle(Color.ink)
                                Text(item.context).font(.footnote).foregroundStyle(.secondary)
                            }
                            Spacer()
                            if item.id == selection.map(planner.resolved) { Image(systemName: "checkmark") }
                        }
                    }
                    .accessibilityIdentifier("calendar.task.\(item.id)")
                }
                if matches.isEmpty { Text("No matching Tasks").foregroundStyle(.secondary) }
            }
            .searchable(text: $query, placement: .navigationBarDrawer(displayMode: .always),
                        prompt: "Search Tasks, Projects or series")
            .navigationTitle("Link a Task")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } } }
        }
    }

    private func choose(_ id: Int?) {
        selection = id
        dismiss()
    }
}

private struct CalendarConflictRow: View {
    let plan: JSON
    @Binding var edit: JSON?
    @State private var start: Date
    @State private var end: Date
    @Environment(\.timeZone) private var zone

    init(plan: JSON, edit: Binding<JSON?>) {
        self.plan = plan
        _edit = edit
        _start = State(initialValue: CalendarCoordinator.date(plan["start"]) ?? .now)
        _end = State(initialValue: CalendarCoordinator.date(plan["end"]) ?? .now)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(plan["name"].string ?? "Planned Block")
            CalendarSpan(start: plan["start"], end: plan["end"])
            Picker("Action", selection: Binding(
                get: { edit?["action"].string ?? "keep" },
                set: { action in
                    switch action {
                    case "remove": edit = ["id": plan["id"], "action": "remove"]
                    case "move": move()
                    default: edit = nil
                    }
                }
            )) {
                Text("Keep").tag("keep")
                if plan["occurrence_id"].isNull { Text("Move").tag("move") }
                Text(plan["occurrence_id"].isNull ? "Remove" : "Leave out").tag("remove")
            }
            if edit?["action"] == "move" {
                TimeboxDateTimeField(title: "Start", value: $start, zone: zone)
                    .onChange(of: start) { move() }
                TimeboxDateTimeField(title: "End", value: $end, zone: zone,
                                     range: start.addingTimeInterval(60)...)
                    .onChange(of: end) { move() }
            }
        }
    }

    private func move() {
        if end < start.addingTimeInterval(60) { end = start.addingTimeInterval(60) }
        edit = ["id": plan["id"], "action": "move", "start": .string(start.ISO8601Format()),
                "end": .string(end.ISO8601Format())]
    }
}

struct GooglePlanMoveButton: View {
    let planner: PlannerStore
    let block: JSON
    @Environment(\.dismiss) private var dismiss
    @State private var choosing = false
    @State private var start = Date()
    @State private var review: CalendarMoveReview?
    @State private var busy = false
    @State private var error: String?

    var body: some View {
        if block["google_calendar"]["move"] == "needs_consent" {
            NavigationLink("Enable Google event moves") { CalendarIntegrationView(planner: planner) }
        } else if block["google_calendar"]["move"] == "ready",
                  let current = CalendarCoordinator.date(block["start_at"]),
                  current > planner.clock.now, block["google_calendar"]["frozen"] != true {
            Button("Move in Google Calendar") {
                error = nil
                review = nil
                start = current
                choosing = true
            }
            .sheet(isPresented: $choosing) {
                NavigationStack {
                    Form {
                        Text(block["name"].string ?? "Google event")
                        if let review {
                            ForEach(review.details.indices, id: \.self) { index in Text(review.details[index]) }
                            Button("Move in Google Calendar") { submit() }
                            Button("Change time") { self.review = nil }
                        } else {
                            TimeboxDateTimeField(title: "New start", value: $start, zone: planner.clock.calendar.timeZone,
                                                 range: planner.clock.now...)
                            Text(planner.clock.calendar.timeZone.identifier).font(.footnote)
                            Button("Review move") { submit() }.disabled(start == current || start < planner.clock.now)
                        }
                        if busy { ProgressView() }
                        if let error { Text(error).foregroundStyle(.red) }
                    }
                    .environment(\.timeZone, planner.clock.calendar.timeZone)
                    .disabled(busy)
                    .navigationTitle("Move Google event")
                    .navigationBarTitleDisplayMode(.inline)
                    .toolbar {
                        ToolbarItem(placement: .cancellationAction) {
                            Button("Cancel") { choosing = false }.disabled(busy)
                        }
                    }
                }
                .interactiveDismissDisabled(busy)
            }
        }
    }

    private func submit() {
        guard !busy else { return }
        busy = true
        error = nil
        let confirmation = review
        Task {
            defer { busy = false }
            do {
                let proposal = try confirmation?.request ??
                    CalendarMoveReview.proposal(block: block, start: start, now: planner.clock.now)
                let result = try await planner.request(.post, "google-calendar/move", body: proposal)
                if confirmation == nil {
                    review = try CalendarMoveReview(proposal: proposal, response: result)
                } else {
                    choosing = false
                    dismiss()
                }
            } catch {
                review = nil
                if confirmation != nil {
                    await planner.refresh()
                    self.error = (error as? HTTPFailure)?.detail ?? "Couldn’t verify the move. Check Calendar before trying again."
                } else {
                    self.error = (error as? HTTPFailure)?.detail ?? "Choose a different future time and review the move."
                }
            }
        }
    }
}
