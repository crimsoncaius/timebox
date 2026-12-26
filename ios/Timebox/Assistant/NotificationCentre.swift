import SwiftUI
import TimeboxCore

struct PlannerNotice: Identifiable, Equatable {
    let id: String
    let value: JSON
    init?(_ value: JSON) {
        guard let id = value["id"].string, UUID(uuidString: id) != nil,
              let run = value["run_id"].string, UUID(uuidString: run) != nil,
              value["version"].int != nil else { return nil }
        self.id = id
        self.value = value
    }
    var ref: JSON { ["id": .string(id), "version": value["version"]] }
    var unread: Bool { value["unread"] == true }
    var completed: Bool { value["section"] == "recent" }
    var group: String { value["group"].string ?? "Today" }
    var actions: [String] { value["actions"].array.compactMap(\.string) }
}

@MainActor @Observable
final class NotificationInbox {
    private(set) var revision = -1
    private(set) var items = [PlannerNotice]()
    private(set) var enabled = true
    var presented = false
    var links: [PlannerNotice] = []
    var copies = [String: Int]()
    var pendingVisit: PlannerNotice?
    var requestedAction: AssistantTap?
    var highlight: String?
    var replyTarget: String?
    var alert: PlannerNotice?
    var displayed = Set<String>()
    var duration = 5
    var offline = false
    var busy = false
    var issue: String?
    var unread: [PlannerNotice] { items.filter(\.unread) }
    var local: LocalCommands?
    var attention: Bool { local?.pending == true || items.contains { $0.value["section"] == "attention" } }
    var groups: [String] {
        var seen = Set<String>()
        return items.map(\.group).filter { seen.insert($0).inserted }
    }

    func receive(_ data: JSON) {
        guard let version = data["revision"].int, let active = data["enabled"].bool else { return }
        guard version >= revision || !active else { return }
        enabled = active
        duration = data["duration"].int ?? 5
        links = data["links"].array.compactMap(PlannerNotice.init)
        copies = data["channel_items"].array.reduce(into: [:]) { values, copy in
            if let id = copy["id"].string { values[id] = copy["version"].int }
        }
        let next = active ? data["items"].array.compactMap(PlannerNotice.init) : []
        if let previous = alert, !(links + next).contains(where: { $0.unread && $0.ref == previous.ref }) {
            alert = nil
        }
        if !active { alert = nil }
        else if alert == nil, let row = PlannerNotice(data["alert"]), !displayed.contains(row.id) { alert = row }
        revision = version
        if !active { presented = false }
        if next != items { items = next }
        offline = false
    }
}

extension AssistantSession {
    func refreshInbox() async {
        do {
            let data = try await request("notifications")
            try Task.checkCancellation()
            inbox.receive(data)
            try await planner.localCommands.reconcile(data["anchor"], session: self)
            await AssistantDelivery.shared.reconcile(inbox)
        } catch { if !Task.isCancelled { inbox.offline = true } }
    }

    func markRead(_ run: String) {
        Task {
            if !inbox.items.contains(where: { $0.value["run_id"].string == run && $0.unread }) { await refreshInbox() }
            let rows = inbox.unread.filter { $0.value["run_id"].string == run }
            await applyNotice("read", rows)
        }
    }

    func applyNotice(_ action: String, _ rows: [PlannerNotice], _ reply: String? = nil) async {
        let writing = action != "read"
        guard !rows.isEmpty, !writing || !inbox.busy else { return }
        if writing { inbox.busy = true; inbox.issue = nil }
        defer { if writing { inbox.busy = false } }
        var body: JSON = ["action": .string(action), "items": .array(rows.map(\.ref))]
        if let reply { body["message"] = .string(reply) }
        if ["reply", "retry", "cancel", "revise", "use_provider"].contains(action) {
            body["run_id"] = .string(UUID().uuidString.lowercased())
        }
        do {
            let response = try await request("notifications", body: body)
            inbox.receive(response)
            if writing {
                if let command = commands.first(where: { $0.id == rows[0].value["run_id"].string && !$0.pending }) {
                    dismissCommand(command)
                }
                if ["undo", "undo_selected", "apply_group"].contains(action) {
                    if day.runID == rows[0].value["run_id"].string { day.cancel() }
                    await planner.refresh()
                    await tracking.refresh()
                }
            }
        } catch {
            guard !Task.isCancelled else { return }
            if writing { inbox.issue = "Could not complete this action. The result may have changed." }
            else { inbox.offline = true }
            await refreshInbox()
        }
    }
}

extension EnvironmentValues {
    @Entry var notificationInbox: NotificationInbox?
}

struct NotificationBell: View {
    @Environment(\.notificationInbox) private var inbox
    var body: some View {
        if let inbox, inbox.enabled {
            let count = inbox.unread.count
            Button { inbox.presented = true } label: {
                Image(systemName: "bell").font(.system(size: 19)).foregroundStyle(Color.ink)
                    .frame(width: 44, height: 44).contentShape(Rectangle())
                    .overlay(alignment: .topTrailing) {
                        if count > 0 {
                            Text("\(count)").font(.caption2.bold()).foregroundStyle(Color.onAccent)
                                .padding(.horizontal, 5).frame(minHeight: 17).background(Color.planned, in: Capsule())
                        } else if inbox.attention {
                            Circle().fill(Color.planned).frame(width: 8, height: 8).padding(8)
                        }
                    }
            }.accessibilityLabel("Notifications")
                .accessibilityValue(count > 0 ? "\(count) unread" : inbox.attention ? "Needs attention" : "")
        }
    }
}

struct NotificationCentre: View {
    let session: AssistantSession
    let voice: VoiceCapture
    let open: (Destination, JSON) -> Void
    @Environment(\.dismiss) private var dismiss
    private var inbox: NotificationInbox { session.inbox }
    @State private var stopping: [PlannerNotice] = []

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 4) {
                Button("Back", systemImage: "chevron.left") { dismiss() }
                    .labelStyle(.iconOnly).frame(width: 44, height: 44)
                Text("Notifications").font(.heading(27, weight: .ultraLight)).tracking(-1.2)
                    .foregroundStyle(Color.ink).accessibilityAddTraits(.isHeader).minimumScaleFactor(0.75)
                Spacer(minLength: 0)
                Button("Read all") { Task { await session.applyNotice("read", inbox.unread) } }
                    .disabled(inbox.offline || inbox.unread.isEmpty).frame(minHeight: 44)
                Button("Notification settings", systemImage: "gearshape") { open(.settings, [:]) }
                    .labelStyle(.iconOnly).frame(width: 44, height: 44)
            }.padding(.horizontal, 8).padding(.vertical, 8)
            if inbox.offline || inbox.issue != nil {
                Text(inbox.issue ?? "Unable to refresh notifications. Check your connection.").padding(.horizontal)
                Button(inbox.issue == nil ? "Retry" : "View current state") {
                    inbox.issue = nil
                    Task { await session.refreshInbox() }
                }.frame(minHeight: 44)
            }
            ScrollViewReader { reader in
            List {
                LocalCommandRows(queue: session.planner.localCommands, voice: voice)
                ForEach(inbox.groups, id: \.self) { title in
                    let group = inbox.items.filter { $0.group == title }
                    Section {
                        ForEach(group) { item in
                            NotificationRow(item: item, session: session, open: open)
                                .listRowBackground(Color.card)
                                .listRowInsets(EdgeInsets(top: 12, leading: 14, bottom: 6, trailing: 14))
                                .swipeActions(allowsFullSwipe: false) {
                                    if item.completed {
                                        Button("Dismiss") { Task { await session.applyNotice("dismiss", [item]) } }
                                            .tint(.gray).disabled(inbox.offline || inbox.busy)
                                    }
                                }
                        }
                    } header: {
                        HStack {
                            Text(title).font(.timeboxBody(14, weight: .semibold)).foregroundStyle(Color.ink)
                            if group.first?.completed == false { Text("\(group.count)").foregroundStyle(Color.muted) }
                            if group.first?.actions.contains("cancel_all") == true {
                                RecoveryBulk(session: session, items: group)
                            }
                            if group.first?.value["section"] == "running" && group.filter({ $0.actions.contains("stop") }).count > 1 {
                                Button("Stop all") { stopping = group.filter { $0.actions.contains("stop") } }
                            }
                        }.textCase(nil)
                    }
                }
                if inbox.items.contains(where: \.completed) {
                    Button("Clear completed") {
                        Task { await session.applyNotice("clear", inbox.items.filter(\.completed)) }
                    }.disabled(inbox.offline || inbox.busy).listRowBackground(Color.clear)
                }
            }
            .task(id: inbox.pendingVisit?.id) {
                guard let row = inbox.pendingVisit else { return }
                await session.refreshInbox()
                guard !Task.isCancelled else { return }
                defer { inbox.pendingVisit = nil }
                guard !inbox.offline, let fresh = inbox.links.first(where: { $0.id == row.id && $0.value["version"] == row.value["version"] }),
                      let target = fresh.value["targets"].array.first else {
                    inbox.issue = "This notification changed. Review the latest details."
                    return
                }
                session.markRead(row.id)
                open(target["lane"] == "task" ? .battlePlan : target["lane"] == "habit" ? .habits : .day, target)
            }
            .onChange(of: inbox.highlight, initial: true) {
                if let id = inbox.highlight { reader.scrollTo(id, anchor: .center); inbox.highlight = nil }
            }
            .listStyle(.insetGrouped).scrollContentBackground(.hidden)
            .refreshable { await session.refreshInbox() }
            .overlay {
                if inbox.items.isEmpty && !inbox.offline && !session.planner.localCommands.pending {
                    if inbox.revision < 0 { ProgressView("Loading notifications…") }
                    else { Text("No notifications yet").foregroundStyle(Color.muted) }
                }
            }
            }
        }
        .font(.timeboxBody(14)).tint(.planned)
        .background(Color.paper).toolbar(.hidden, for: .navigationBar)
        .confirmationDialog("Stop all running and queued commands? Saved changes will stay.",
            isPresented: Binding(get: { !stopping.isEmpty }, set: { if !$0 { stopping = [] } }),
            titleVisibility: .visible, presenting: stopping) { rows in
            Button("Stop all", role: .destructive) { Task { await session.applyNotice("stop_all", rows) } }
        }
        .confirmationDialog("Confirm Assistant action", isPresented: Binding(
            get: { inbox.requestedAction != nil }, set: { if !$0 { inbox.requestedAction = nil } }),
            titleVisibility: .visible, presenting: inbox.requestedAction) { tap in
            Button(tap.action == "undo" ? "Undo" : "Retry") {
                if let row = inbox.items.first(where: { $0.id == tap.id }), row.value["version"].int == tap.version,
                   row.actions.contains(tap.action), tap.binding == AssistantDelivery.shared.binding {
                    Task { await session.applyNotice(tap.action, [row]) }
                } else { inbox.issue = "This notification changed. Review the latest details." }
            }
        } message: { tap in
            Text(inbox.items.first { $0.id == tap.id }?.value["title"].string ?? "Review the latest details.")
        }
        .task { await session.refreshInbox() }
    }
}

private struct NotificationRow: View {
    let item: PlannerNotice
    let session: AssistantSession
    let open: (Destination, JSON) -> Void
    @State private var visible = false
    @State private var expanded = false
    @State private var resolving = false
    @State private var replying = false
    @State private var editing = false
    @State private var cancelGroup = false
    @State private var draft = ""
    @State private var selected = Set<String>()
    @State private var choices: [String] = []
    @Environment(\.scenePhase) private var phase

    @State private var tryProvider = false
    private var guidance: String { row["recovery"]["label"].string ?? "" }
    private var row: JSON { item.value }
    private var remaining: [JSON] { row["remaining"].array }
    private var targets: [JSON] { row["targets"].array }
    private var question: JSON { row["question"] }
    private var readable: Bool { phase == .active && visible && item.unread && !session.inbox.offline }
    private func act(_ action: String, _ text: String? = nil) {
        Task { await session.applyNotice(action, [item], text) }
    }
    private func view(_ target: JSON) {
        if row["source"] == "reminder" { session.inbox.pendingVisit = item; return }
        open(target["lane"] == "task" ? .battlePlan : target["lane"] == "habit" ? .habits : .day, target)
    }
    private func show() {
        if targets.count == 1 { view(targets[0]) }
        else if !targets.isEmpty || row["status"] == "failed" || row["conversation_id"].isNull { expanded.toggle() }
        else { open(.conversation, row) }
    }

    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            Image(systemName: item.completed ? "checkmark.circle" : row["section"] == "running" ? "clock" : "sparkles")
                .font(.system(size: 19)).foregroundStyle(Color.planned).accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 4) {
                Button(action: show) {
                    VStack(alignment: .leading, spacing: 4) {
                        HStack(alignment: .firstTextBaseline, spacing: 5) {
                            Text(question["prompt"].string ?? row["title"].string ?? "Assistant")
                                .font(.timeboxBody(15.5, weight: .semibold)).foregroundStyle(Color.ink)
                            Spacer(minLength: 0)
                            if item.unread {
                                Circle().fill(Color.planned).frame(width: 7, height: 7).accessibilityLabel("Unread")
                            }
                            Text(row["time"].string ?? "").font(.caption).foregroundStyle(Color.muted)
                        }
                        Text(row[question.isNull ? "detail" : "title"].string ?? "")
                            .foregroundStyle(Color.muted).lineLimit(expanded || item.actions.contains("dismiss_group") ? nil : 3)
                    }.contentShape(Rectangle())
                }.buttonStyle(.plain)
                controls.disabled(session.inbox.busy || session.inbox.offline)
            }
        }
        .buttonStyle(.borderless)
        .onChange(of: session.inbox.replyTarget, initial: true) {
            if session.inbox.replyTarget == item.id { replying = true; session.inbox.replyTarget = nil }
        }
        .onChange(of: row["run_id"]) { replying = false; draft = ""; choices = []; expanded = false }
        .simultaneousGesture(TapGesture().onEnded { if item.unread { act("read") } })
        .onScrollVisibilityChange(threshold: 0.5) { visible = $0 }
        .task(id: readable ? row["version"].int : nil) {
            guard readable else { return }
            do { try await Task.sleep(for: .seconds(1)); await session.applyNotice("read", [item]) } catch {}
        }
    }

    @ViewBuilder private var controls: some View {
        if !row["undo_options"].array.isEmpty {
            let options = row["undo_options"].array
            ForEach(options.indices, id: \.self) { index in
                let option = options[index]
                let key = option["key"].string ?? ""
                let safe = option["safe"] == true
                Toggle((option["label"].string ?? "") + (safe ? "" : " · Changed"), isOn: Binding(
                    get: { safe && selected.contains(key) }, set: { on in
                        if on { selected.insert(key) } else { selected.remove(key) }
                    })).disabled(!safe)
            }
            if item.actions.contains("undo_selected") {
                Button("Undo selected") { act("undo_selected", selected.sorted().joined(separator: ",")) }
                    .disabled(selected.isEmpty).frame(minHeight: 44)
            }
        }
        if editing && (item.actions.contains("edit") || item.actions.contains("revise")) {
            HStack {
                TextField("Edit request", text: $draft).textFieldStyle(.roundedBorder)
                Button(item.actions.contains("edit") ? "Save" : "Retry") {
                    act(item.actions.contains("edit") ? "edit" : "revise", draft)
                    editing = false
                }.disabled(draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || draft.count > 4000)
                Button("Cancel") { editing = false }
            }.frame(minHeight: 44)
        }
        if !question.isNull {
            if !question["options"].array.isEmpty {
                if question["kind"] == "rank" { Text("Choose in priority order. Select again to remove.").foregroundStyle(Color.muted) }
                ViewThatFits(in: .horizontal) {
                    HStack { options }
                    VStack(alignment: .leading) { options }
                }
                if question["kind"] != "single" {
                    Button("Send selection") { act("reply", choices.joined(separator: question["kind"] == "rank" ? " > " : ", ")) }
                        .disabled(choices.isEmpty || question["kind"] == "rank" && choices.count != question["options"].array.count)
                        .frame(minHeight: 44)
                }
            }
            if replying {
                HStack {
                    TextField("Your reply", text: $draft).textFieldStyle(.roundedBorder)
                    Button("Send") { act("reply", draft) }.disabled(draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                }.frame(minHeight: 44)
            }
        }
        ViewThatFits(in: .horizontal) {
            HStack(spacing: 16) { actions }
            VStack(alignment: .leading, spacing: 0) { actions }
        }
        if resolving {
            ForEach(remaining.indices, id: \.self) { i in
                Button(remaining[i]["name"].string ?? "View task") { view(remaining[i]) }.frame(minHeight: 44)
            }
        }
        if expanded {
            ForEach(targets.indices, id: \.self) { i in
                Button(targets[i]["name"].string ?? "View") { view(targets[i]) }.frame(minHeight: 44)
            }
        }
    }

    private var options: some View {
        ForEach(question["options"].array.compactMap(\.string), id: \.self) { option in
            let prefix = choices.firstIndex(of: option).map { question["kind"] == "rank" ? "\($0 + 1). " : "✓ " } ?? ""
            Button(prefix + option) {
                if question["kind"] == "single" { act("reply", option) }
                else if choices.contains(option) { choices.removeAll { $0 == option } }
                else { choices.append(option) }
            }.buttonStyle(.bordered).frame(minHeight: 44)
        }
    }

    @ViewBuilder private var actions: some View {
        if !question.isNull && !replying { Button("Reply") { replying = true }.frame(minHeight: 44) }
        if targets.count == 1 { Button("View") { show() }.frame(minHeight: 44) }
        if !remaining.isEmpty {
            Button("Resolve remaining (\(remaining.count))") { resolving.toggle() }.frame(minHeight: 44)
        }
        if !remaining.isEmpty || targets.count > 1 || row["status"] == "failed" || (row["detail"].string?.count ?? 0) > 120 {
            Button(expanded ? "Less" : "Details") { expanded.toggle() }.frame(minHeight: 44)
        }
        if !editing && (item.actions.contains("edit") || item.actions.contains("revise")) {
            Button(guidance.hasPrefix("Review") ? guidance : "Edit") { draft = row["title"].string ?? ""; editing = true }.frame(minHeight: 44)
        }
        if item.actions.contains("cancel_group") {
            Button("Cancel all") { cancelGroup = true }.frame(minHeight: 44)
                .confirmationDialog("Cancel all requests waiting for this one?", isPresented: $cancelGroup, titleVisibility: .visible) {
                    Button("Cancel all", role: .destructive) { act("cancel_group") }
                }
        }
        if guidance == "Reconnect" { Button("Reconnect") { open(.settings, [:]) }.frame(minHeight: 44) }
        if item.actions.contains("use_provider"), let provider = row["recovery"]["provider"].string {
            Button("Use " + provider) { tryProvider = true }.frame(minHeight: 44)
                .confirmationDialog("Retry using " + provider + "? This may use your AI allowance.", isPresented: $tryProvider, titleVisibility: .visible) {
                    Button("Retry") { act("use_provider", provider) }
                }
        }
        ForEach(item.actions, id: \.self) { name in
            if let label = ["stop": "Stop", "undo": targets.count > 1 ? "Undo all" : "Undo", "retry": row["status"] == "expired" ? "Try again" : (guidance.isEmpty ? "Retry" : guidance), "check_status": "Check status",
                            "cancel": "Cancel", "resolve": "Acknowledge", "apply_group": "Apply all", "dismiss_group": "Dismiss"][name] {
                Button(label) { act(name) }.frame(minHeight: 44)
            }
        }
        if !row["conversation_id"].isNull {
            Button(item.actions.contains("review") ? "Review" : "Open conversation") { open(.conversation, row) }
                .frame(minHeight: 44)
        }
    }
}

private struct RecoveryBulk: View {
    let session: AssistantSession
    let items: [PlannerNotice]
    @State private var action = ""
    var body: some View {
        HStack {
            if items.first?.actions.contains("retry_all") == true {
                Button("Retry all") { action = "retry_all" }
            }
            Button("Cancel all") { action = "cancel_all" }
        }
        .disabled(session.inbox.offline || session.inbox.busy)
        .confirmationDialog(action == "retry_all" ? "Retry all commands? This may use your AI allowance." : "Cancel all commands? Previously saved changes will stay.",
                            isPresented: Binding(get: { !action.isEmpty }, set: { if !$0 { action = "" } }), titleVisibility: .visible) {
            Button("Continue") {
                let confirmed = action
                Task { await session.applyNotice(confirmed, items) }
            }
        }
    }
}
