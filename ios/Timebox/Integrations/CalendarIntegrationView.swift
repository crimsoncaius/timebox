import SwiftUI
import TimeboxCore

private extension CalendarCoordinator {
    convenience init(planner: PlannerStore, day: String? = nil) {
        self.init(day: day, origin: planner.account.origin) { method, path, body, query in
            let reply = try await planner.request(method, path, body: body, query: query)
            // GET /google-calendar may reconcile imports on the server.
            if method == .get && reply["connected"] == true { await planner.refresh() }
            return reply
        }
    }
}

struct CalendarIntegrationView: View {
    let planner: PlannerStore
    @State private var model: CalendarCoordinator
    @Environment(\.scenePhase) private var phase
    @Environment(\.openURL) private var openURL

    init(planner: PlannerStore) {
        self.planner = planner
        _model = State(initialValue: CalendarCoordinator(planner: planner))
    }

    var body: some View {
        Form {
            Section {
                if model.busy {
                    ProgressView("Checking Calendar…")
                } else if model.unavailable {
                    Label("Connection unavailable", systemImage: "icloud.slash")
                    Button("Retry") { Task { await model.load() } }
                } else if !model.state.isNull {
                    connection
                }
                if let error = model.error { Text(error).foregroundStyle(.red) }
                if let message = model.message { Text(message).foregroundStyle(Color.actual) }
            } footer: {
                Text("Calendar access is separate from Google sign-in. Importing a meeting creates a Planned Block. Timebox never records it as actual time automatically.")
            }
            if model.connected && model.configured { selection.disabled(model.unavailable) }
            if !model.unavailable {
                CalendarAttention(planner: planner, model: model)
                if !model.state["account"].isNull { management }
            }
        }
        .navigationTitle("Google Calendar")
        .navigationBarTitleDisplayMode(.inline)
        .environment(\.timeZone, planner.clock.calendar.timeZone)
        .disabled(model.busy)
        .task { await model.load() }
        .refreshable { await model.load() }
        .onChange(of: phase) { _, current in
            if current == .active && model.waitingForGoogle { Task { await model.load() } }
        }
        .calendarReview(model: model, planner: planner)
    }

    @ViewBuilder private var connection: some View {
        if !model.configured {
            Label("Setup needed", systemImage: "gearshape")
            Text("Calendar access hasn’t been configured on this Timebox server.")
        } else if model.waitingForGoogle {
            Text("Finish connecting in Google, then return to Timebox.")
            Button("Check connection") { Task { await model.load() } }
            Button("Cancel") { model.waitingForGoogle = false }
        } else if model.connected {
            Label(model.state["account"].string ?? "Connected", systemImage: "checkmark.circle")
            if let last = CalendarCoordinator.date(model.state["last_success"]) {
                LabeledContent("Last sync") { Text(last, format: .dateTime.month().day().hour().minute()) }
            } else {
                Text("Waiting for the first sync.")
            }
            if let error = model.state["error"].string {
                Text(error).foregroundStyle(.red)
                Text("Existing plans are kept. New changes may be missing.").font(.footnote)
            }
            Button(model.state["error"].isNull ? "Sync now" : "Retry sync") { Task { await model.sync() } }
        } else {
            Label("Not connected", systemImage: "calendar")
            Button("Connect Google Calendar") { connect(moves: false) }
        }
    }

    private var selection: some View {
        Section {
            ForEach(model.selected, id: \.self) { id in
                let name = model.calendars.first { $0["id"].string == id }?["name"].string ?? id
                Button { model.order = model.selected.filter { $0 != id } } label: {
                    Label(name, systemImage: "checkmark.circle.fill")
                }
                .accessibilityAddTraits(.isSelected)
            }
            .onMove { source, target in
                var next = model.selected
                next.move(fromOffsets: source, toOffset: target)
                model.order = next
            }
            ForEach(model.calendars.indices, id: \.self) { index in
                let calendar = model.calendars[index]
                if let id = calendar["id"].string, !model.selected.contains(id) {
                    Button { model.order = model.selected + [id] } label: {
                        Label(calendar["name"].string ?? id, systemImage: "circle")
                            .foregroundStyle(Color.ink)
                    }
                }
            }
            if model.selected != model.savedSelection {
                Button("Preview calendar changes") {
                    let command: JSON = ["kind": "select", "selected": .array(model.selected.map(JSON.string))]
                    Task { await model.preview(command) }
                }
                Button("Reset selection") { model.order = nil }
            }
        } header: {
            HStack {
                Text("Calendars")
                Spacer()
                if model.selected.count > 1 { EditButton() }
            }
        } footer: {
            Text("Drag selected calendars into priority order. When the same event appears on more than one calendar, the first copy takes priority.")
        }
    }

    private var management: some View {
        Section {
            if model.connected {
                if model.configured {
                    if model.state["moves_enabled"] == true {
                        Label("Event moves enabled", systemImage: "checkmark.circle")
                        Button("Reconnect Google") { connect(moves: true) }
                    } else {
                        Button("Enable Google event moves") { connect(moves: true) }
                        Text("Grant separate permission to move eligible events. You’ll review each move before Google is updated.")
                            .font(.footnote).foregroundStyle(.secondary)
                        Button("Reconnect Google") { connect(moves: false) }
                    }
                }
                Button("Disconnect", role: .destructive) {
                    Task { await model.preview(["kind": "disconnect"]) }
                }
            }
            Button(model.connected ? "Disconnect and forget data" : "Forget import data", role: .destructive) {
                Task { await model.preview(["kind": "forget"]) }
            }
        } footer: {
            Text("Disconnecting removes future imported plans. Forgetting also clears cached details and remembered choices.")
        }
    }

    private func connect(moves: Bool) {
        Task {
            guard let url = await model.connect(moves: moves) else { return }
            openURL(url) { success in
                if !success {
                    model.waitingForGoogle = false
                    model.error = "Couldn’t open Google Calendar consent."
                }
            }
        }
    }
}

struct GoogleCalendarDaySection: View {
    let planner: PlannerStore
    @State private var model: CalendarCoordinator

    init(planner: PlannerStore, date: String) {
        self.planner = planner
        _model = State(initialValue: CalendarCoordinator(planner: planner, day: date))
    }

    var body: some View {
        Section {
            if model.busy {
                ProgressView("Checking Calendar…").controlSize(.small)
            } else if let error = model.error {
                Text(error)
                Button("Retry Calendar") { Task { await model.load() } }
            }
            if !model.unavailable {
                ForEach(model.events.indices, id: \.self) { index in
                    let event = model.events[index]
                    if !event["updates"].array.isEmpty {
                        DisclosureGroup(event["name"].string ?? "Calendar updates") {
                            ForEach(event["updates"].array.reversed().indices, id: \.self) { idx in
                                let update = event["updates"].array.reversed()[idx]
                                Text(update["kind"].string ?? "Updated")
                                CalendarSpan(start: update["start"], end: update["end"])
                            }
                        }
                    }
                }
            }
        }
        .task { await model.load() }
        if !model.unavailable { CalendarAttention(planner: planner, model: model).disabled(model.busy) }
    }
}

private struct CalendarAttention: View {
    let planner: PlannerStore
    let model: CalendarCoordinator

    var body: some View {
        if !model.attention.isEmpty {
            Section("Google meetings") {
                ForEach(model.attention.compactMap { $0["id"].string }, id: \.self) { id in
                    let event = model.event(id) ?? .null
                    NavigationLink {
                        CalendarEventEditor(planner: planner, model: model, event: event)
                    } label: {
                        VStack(alignment: .leading, spacing: 4) {
                            Text(event["name"].string ?? "Busy")
                            CalendarSpan(start: event["start"], end: event["end"])
                            Text(event["status"] == "excluded" ? "Left out" : "Needs room")
                                .font(.footnote).foregroundStyle(Color.planned)
                        }
                    }
                }
            }
        }
    }
}

struct CalendarSpan: View {
    let start: JSON
    let end: JSON
    var body: some View {
        if let first = CalendarCoordinator.date(start), let last = CalendarCoordinator.date(end) {
            Text("\(first, format: .dateTime.month().day().hour().minute().timeZone()) – \(last, format: .dateTime.month().day().hour().minute().timeZone())")
                .font(.footnote).foregroundStyle(.secondary)
        }
    }
}

extension View {
    func calendarReview(model: CalendarCoordinator, planner: PlannerStore, event: String? = nil,
                        onSuccess: @escaping () -> Void = {}) -> some View {
        sheet(item: Binding(
            get: { model.review?.command["id"].string == event ? model.review : nil },
            set: { model.review = $0 }
        )) { review in
            NavigationStack {
                List {
                    Text(review.explanation)
                    if review.command["kind"] == "metadata" {
                        metadataChanges(review.command, planner: planner)
                    }
                    if !review.before.isEmpty { changes("Before", review.before) }
                    if !review.after.isEmpty { changes("After", review.after) }
                    Text("\(review.pending) meetings needing attention after this change.")
                    Button("Confirm changes") {
                        Task { if await model.confirm(review) { onSuccess() } }
                    }
                }
                .navigationTitle("Review changes")
                .navigationBarTitleDisplayMode(.inline)
                .toolbar {
                    ToolbarItem(placement: .cancellationAction) {
                        Button("Back") { model.review = nil }
                    }
                }
            }
        }
    }

    // Excluded meetings don't yet have a Planned Block to show in the diff.
    private func metadataChanges(_ command: JSON, planner: PlannerStore) -> some View {
        let task = command["task_id"].int.map { id in
            CalendarTask.flatten(planner.tasks, projects: planner.projects).first { $0.id == id }?.label ?? "Task \(id)"
        }
        let type = command["task_type_id"].int.map { id in
            planner.types.first { $0.id == id }?["name"].string ?? "Task Type \(id)"
        }
        let note = command["note"].string ?? ""
        return Section("Timebox details") {
            LabeledContent("Task Type", value: type ?? "unspecified")
            LabeledContent("Task", value: task ?? "No linked Task")
            LabeledContent("Supporting Note", value: note.isEmpty ? "None" : note)
        }
    }

    private func changes(_ title: String, _ entries: [JSON]) -> some View {
        Section(title) {
            ForEach(entries.indices, id: \.self) { index in
                let plan = entries[index]
                VStack(alignment: .leading) {
                    Text(plan["name"].string ?? plan["task_title"].string ?? "Planned Block")
                    CalendarSpan(start: plan["start_at"], end: plan["end_at"])
                    if let note = plan["note"].string, !note.isEmpty { Text(note).font(.footnote) }
                }
            }
        }
    }
}
