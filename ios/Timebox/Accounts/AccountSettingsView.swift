import SwiftUI
import TimeboxCore
import UniformTypeIdentifiers

private struct PreferenceGroup<Content: View>: View {
    let title: String
    let scope: String
    var description: String? = nil
    @ViewBuilder var content: () -> Content
    @Environment(\.dynamicTypeSize) private var textSize

    var body: some View {
        let shape = RoundedRectangle(cornerRadius: 18)
        let layout = textSize.isAccessibilitySize
            ? AnyLayout(VStackLayout(alignment: .leading, spacing: 6))
            : AnyLayout(HStackLayout(alignment: .top, spacing: 12))
        VStack(alignment: .leading, spacing: 0) {
            layout {
                VStack(alignment: .leading, spacing: 4) {
                    Text(title).font(.heading(15)).tracking(-0.15)
                        .accessibilityAddTraits(.isHeader)
                    if let description {
                        Text(description).font(.timeboxBody(12)).lineSpacing(3).foregroundStyle(Color.muted)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                Text(scope.uppercased())
                    .font(.timeboxBody(9.5, weight: .medium)).tracking(0.75)
                    .foregroundStyle(Color.muted)
                    .fixedSize(horizontal: true, vertical: true)
                    .padding(.horizontal, 8).padding(.vertical, 4)
                    .overlay { Capsule().strokeBorder(Color.hairline, lineWidth: 1) }
            }
            .padding(.horizontal, 16).padding(.top, 16).padding(.bottom, 10)
            VStack(alignment: .leading, spacing: 8) { content() }
                .padding(.horizontal, 8).padding(.bottom, 8)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.card, in: shape)
        .overlay { shape.strokeBorder(Color.hairline, lineWidth: 1) }
    }
}

private struct PreferenceRow<Control: View>: View {
    let title: String
    var detail: String? = nil
    @ViewBuilder var control: () -> Control
    @Environment(\.dynamicTypeSize) private var textSize

    var body: some View {
        let layout = textSize.isAccessibilitySize
            ? AnyLayout(VStackLayout(alignment: .leading, spacing: 6))
            : AnyLayout(HStackLayout(spacing: 12))
        layout {
            VStack(alignment: .leading, spacing: 2) {
                Text(title).font(.timeboxBody(13.5, weight: .medium)).foregroundStyle(Color.ink)
                if let detail {
                    Text(detail).font(.timeboxBody(11.5)).tracking(-0.15).foregroundStyle(Color.muted)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            control().fixedSize(horizontal: !textSize.isAccessibilitySize, vertical: true)
        }
        .padding(.horizontal, 12).padding(.vertical, 14)
        .background(Color.raised, in: RoundedRectangle(cornerRadius: 14))
    }
}

private struct AssistantPreferences: View {
    let assistant: AssistantSession
    private var value: JSON { assistant.permissions }
    private let categories = [("create", "Create tasks"), ("edit", "Edit tasks"), ("complete", "Complete tasks"),
        ("trash", "Move tasks to Trash"), ("schedule", "Schedule blocks"), ("recording", "Change recorded time"),
        ("tracking", "Start or stop tracking"), ("habits", "Update habits")]
    private var detail: String {
        if value["mode"] == "ask" { return "Review every change before it is saved." }
        if value["expanded"] == true { return "Automatically save clear, reversible requests affecting up to five items." }
        return "Automatic changes are limited to the actions available on this server."
    }
    private func confirmationToggle(_ title: String, _ detail: String, _ value: Binding<Bool>) -> some View {
        Toggle(isOn: value) {
            VStack(alignment: .leading, spacing: 2) {
                Text(title).font(.timeboxBody(13.5, weight: .medium)).foregroundStyle(Color.ink)
                if !detail.isEmpty {
                    Text(detail).font(.timeboxBody(11.5)).tracking(-0.15).foregroundStyle(Color.muted)
                }
            }
        }
        .tint(Color.planned)
        .padding(.horizontal, 12).padding(.vertical, 14)
        .background(Color.raised, in: RoundedRectangle(cornerRadius: 14))
        .accessibilityLabel(title).accessibilityHint(detail)
    }

    private func save(_ payload: JSON) { Task { await assistant.syncPermissions(payload) } }
    var body: some View {
        Group {
            if let error = assistant.preferenceIssue { Text(error).foregroundStyle(Color.nowLine) }
            if value.isNull { ProgressView() }
            else {
                PreferenceRow(title: "Confirm changes", detail: detail) {
                    Picker("Confirm changes", selection: Binding(get: { value["mode"].string ?? "ask" },
                        set: { save(["mode": .string($0)]) })) {
                        Text("Always ask").tag("ask")
                        Text("Automatic").tag("automatic")
                        Text("Custom").tag("custom")
                    }.labelsHidden().pickerStyle(.menu)
                }
                if value["mode"] == "custom" {
                    ForEach(categories, id: \.0) { key, label in
                        let enabled = value["categories"].array
                        confirmationToggle(label, "", Binding(get: { enabled.contains(.string(key)) }, set: { on in
                            save(["categories": .array(on ? enabled + [.string(key)] : enabled.filter { $0 != .string(key) })])
                        }))
                    }
                }
                if value["mode"] != "ask" || !value["paused_until"].isNull {
                    let until = TrackingTime.parse(value["paused_until"])
                    confirmationToggle("Pause automatic changes",
                        until.map { "Paused until " + $0.formatted(date: .omitted, time: .shortened) } ?? "For one hour, prepare changes for review.",
                        Binding(get: { until != nil }, set: { save(["pause": .bool($0)]) }))
                }
            }
        }
        .disabled(assistant.savingPreferences)
        .task {
            while !Task.isCancelled {
                await assistant.syncPermissions()
                try? await Task.sleep(for: .seconds(15))
            }
        }
    }
}

@MainActor private func preferenceToggle(_ title: String, _ detail: String, _ value: Binding<Bool>) -> some View {
    PreferenceRow(title: title, detail: detail) {
        Toggle(title, isOn: value).labelsHidden().tint(Color.planned)
    }
    .accessibilityElement(children: .combine)
    .accessibilityLabel(title).accessibilityHint(detail)
}

private struct VoicePreferences: View {
    let voice: VoiceCapture
    @State private var confirmHints = false

    var body: some View {
        let recipients = voice.cloud ? "Apple and Microsoft MAI-Transcribe via OpenRouter" : "Apple’s speech service"
        VStack(spacing: 8) {
            preferenceToggle("Cloud transcription",
                "Send up to 30 seconds of English audio through Timebox to Microsoft MAI-Transcribe via OpenRouter. Changing this setting resets personal hints.",
                Binding(get: { voice.cloud }, set: { voice.cloud = $0 }))
            preferenceToggle("Personal voice hints",
                "Share task types, activity names and task titles with \(recipients). They may be processed online.",
                Binding(get: { voice.personalHints }, set: { if $0 { confirmHints = true } else { voice.personalHints = false } }))
        }
        .alert("Share personal voice hints?", isPresented: $confirmHints) {
            Button("Cancel", role: .cancel) {}
            Button("Allow this session") { voice.personalHints = true }
        } message: {
            Text("Send up to 40 terms, including recent activity names, Task Types and Task titles, to the selected speech services. Notes and descriptions stay private.")
        }
    }
}

private struct PreferenceButton: ButtonStyle {
    @Environment(\.isEnabled) private var enabled

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.timeboxBody(14, weight: .medium))
            .foregroundStyle(configuration.role == .destructive ? Color.nowLine : .muted)
            .padding(.horizontal, 12).frame(minWidth: 44, minHeight: 48)
            .contentShape(Rectangle())
            .opacity(!enabled ? 0.45 : configuration.isPressed ? 0.65 : 1)
    }
}

struct AccountSettingsView: View {
    let session: AccountSession
    private let work: AccountWork
    let workouts: WorkoutStore

    init(session: AccountSession, assistant: AssistantSession, voice: VoiceCapture, workouts: WorkoutStore, appearance: Binding<Appearance>,
         openQuick: @escaping () -> Void, customize: @escaping () -> Void) {
        self._appearance = appearance
        self.openQuick = openQuick
        self.customize = customize
        self.session = session
        self.workouts = workouts
        work = AccountWork(assistant: assistant, voice: voice, workouts: workouts)
    }

    @State private var info: AccountInfo?
    @State private var assistants: [AssistantGroup]?
    @State private var message: String?
    @State private var busy = false
    @State private var openingAssistants = false
    @State private var confirmation: Confirmation?
    @State private var document: PlannerExport?
    @State private var saving = false

    private struct Confirmation {
        let title: String
        let detail: String
        let action: String
        let change: AccountChange?
        /// Red only when data is lost for good; sign-outs and revocations stay neutral.
        var destructive = false
    }

    @Binding var appearance: Appearance
    let openQuick: () -> Void
    let customize: () -> Void

    private var planner: PlannerStore { work.assistant.planner }
    private var accountScope: String {
        #if TIMEBOX_DEV
        "Local"
        #else
        "Google"
        #endif
    }

    var body: some View {
        VStack(spacing: 0) {
            TimeboxTopBar("Settings") {}
            ScrollView {
                VStack(alignment: .leading, spacing: 20) {
                    NavigationLink { accountPage(showAssistants: false) } label: {
                        HStack(spacing: 12) {
                            Image(systemName: "person.fill").foregroundStyle(Color.planned)
                                .frame(width: 44, height: 44)
                                .background(Color.planned.opacity(0.12), in: Circle())
                            VStack(alignment: .leading, spacing: 3) {
                                Text("Account").font(.heading(16))
                                Text(info?.email ?? "Timebox account").foregroundStyle(Color.muted)
                            }
                            Spacer()
                            chevron
                        }
                        .padding(14).contentShape(Rectangle())
                    }
                    .accessibilityIdentifier("settings.account")
                    .background(Color.raised, in: RoundedRectangle(cornerRadius: 17))
                    settingsGroup("Planner") {
                        entry("Appearance", "circle.lefthalf.filled", appearance.rawValue) {
                            detailPage("Appearance") { appearanceSettings }
                        }
                        Divider()
                        Button(action: customize) {
                            summary("Shortcuts", "square.grid.2x2", "\(ShortcutLayout.pinLimit) pinned")
                        }
                        Divider()
                        entry("Plugins", "puzzlepiece.extension", "Workouts") {
                            WorkoutPluginList(store: workouts)
                        }
                        Divider()
                        entry("Reporting time zone", "clock", planner.clock.calendar.timeZone.identifier) {
                            ReportingZoneView(planner: planner)
                        }
                        Divider()
                        entry("Notifications", "bell", "") {
                            detailPage("Notifications") { DeliveryPreferences(assistant: work.assistant) }
                        }
                        Divider()
                        entry("Reminders", "bell", "") { ReminderSettingsView(planner: planner) }
                    }
                    settingsGroup("Assistant & voice") {
                        entry("Assistant confirmations", "sparkles", confirmationSummary) {
                            detailPage("Assistant confirmations") { assistantSettings }
                        }
                        Divider()
                        entry("Quick Tracking & voice", "mic", work.voice.cloud ? "Cloud" : "Device") {
                            detailPage("Quick Tracking & voice") { voiceSettings }
                        }
                        Divider()
                        entry("ChatGPT plan", "creditcard", planSummary) { PhonePlanSettingsView(planner: planner) }
                    }
                    settingsGroup("Connections") {
                        entry("Google Calendar", "calendar") { CalendarIntegrationView(planner: planner) }
                        Divider()
                        entry("Connected assistants", "link", assistants.map { String($0.count) } ?? "") {
                            accountPage(showAssistants: true)
                        }
                        Divider()
                        entry("Sync status", "arrow.triangle.2.circlepath", syncStatus) { PlannerSyncView(planner: planner) }
                    }
                }
                .buttonStyle(.plain)
                .padding(.horizontal, 16).padding(.bottom, 24)
            }
        }
        .font(.timeboxBody(13.5)).foregroundStyle(Color.ink)
        .background(Color.paper.ignoresSafeArea())
        .navigationTitle("Settings").navigationBarTitleDisplayMode(.inline)
        .toolbar(.hidden, for: .navigationBar)
        .task(id: session.active?.id) {
            guard let account = session.active, info == nil, !busy else { return }
            busy = true
            defer { busy = false }
            do { try await load(account) } catch { report(error) }
        }
    }

    private var confirmationSummary: String {
        switch work.assistant.permissions["mode"].string {
        case "ask": "Always ask"
        case "custom": "Custom"
        case "automatic": "Automatic"
        default: ""
        }
    }

    private var planSummary: String {
        let plan = planner.account.phonePlan
        if plan.locked || plan.connecting || plan.disconnecting { return "Manage" }
        guard let current = plan.selected else { return "Timebox AI" }
        return plan.models.first(where: { $0.id == current })?.name ?? current
    }

    private var syncStatus: String {
        if planner.syncing { return "Syncing…" }
        if planner.issue != nil || planner.hasPendingChanges { return "Review" }
        return planner.ready ? "Up to date" : ""
    }

    private var chevron: some View {
        Image(systemName: "chevron.right").font(.system(size: 12, weight: .medium))
            .foregroundStyle(Color.muted).accessibilityHidden(true)
    }

    private func settingsGroup<Rows: View>(_ title: String, @ViewBuilder rows: () -> Rows) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(title.uppercased()).font(.timeboxBody(11, weight: .medium)).tracking(1.2)
                .foregroundStyle(Color.muted).padding(.leading, 5).accessibilityAddTraits(.isHeader)
            VStack(spacing: 0) { rows() }
                .padding(.horizontal, 14)
                .background(Color.raised, in: RoundedRectangle(cornerRadius: 17))
        }
    }

    private func summary(_ title: String, _ icon: String, _ value: String) -> some View {
        HStack(spacing: 12) {
            Image(systemName: icon).font(.system(size: 17)).frame(width: 20).accessibilityHidden(true)
            ViewThatFits(in: .horizontal) {
                HStack {
                    Text(title).fixedSize()
                    Spacer()
                    Text(value).foregroundStyle(Color.muted).fixedSize()
                }
                VStack(alignment: .leading, spacing: 3) {
                    Text(title)
                    if !value.isEmpty { Text(value).foregroundStyle(Color.muted) }
                }.frame(maxWidth: .infinity, alignment: .leading)
            }
            chevron
        }
        .font(.timeboxBody(14)).padding(.vertical, 9).frame(minHeight: 51).contentShape(Rectangle())
    }

    private func entry<Page: View>(_ title: String, _ icon: String, _ value: String = "",
                                   @ViewBuilder page: () -> Page) -> some View {
        NavigationLink { page().toolbar(.visible, for: .navigationBar) } label: {
            summary(title, icon, value)
        }.accessibilityLabel(title).accessibilityValue(value)
    }

    private func detailPage<Page: View>(_ title: String, @ViewBuilder content: () -> Page) -> some View {
        ScrollView { VStack(spacing: 16) { content() }.padding(12) }
            .background(Color.paper.ignoresSafeArea())
            .navigationTitle(title).navigationBarTitleDisplayMode(.inline)
            .toolbar(.visible, for: .navigationBar)
    }

    private func accountPage(showAssistants: Bool) -> some View {
        detailPage(showAssistants ? "Connected assistants" : "Account") {
            if showAssistants {
                connectedAssistants
                accountStatus
            } else {
                account
            }
        }
        .onAppear {
            guard showAssistants else { return }
            assistants = nil
            openingAssistants = true
        }
        // Wait for any earlier request so its older list cannot replace this one.
        .task(id: openingAssistants && !busy) {
            guard openingAssistants, !busy else { return }
            openingAssistants = false
            run { account in
                if info == nil { info = try await account.info() }
                assistants = try await account.assistants()
            }
        }
        .alert(confirmation?.title ?? "", isPresented: Binding(
            get: { confirmation != nil }, set: { if !$0 { confirmation = nil } }
        ), presenting: confirmation) { pending in
            Button(pending.action, role: pending.destructive ? .destructive : nil) {
                guard session.active === work.account else { return }
                if let change = pending.change { apply(change) }
                else if planner.localCommands.discard() { session.signOut() }
            }
            Button("Cancel", role: .cancel) {}
        } message: { pending in Text(pending.detail) }
        .fileExporter(isPresented: $saving, document: document, contentType: .json, defaultFilename: "timebox") { result in
            document = nil
            switch result {
            case .success: message = "Export saved. Keep the file private."
            case .failure: message = "Couldn’t save the export. Please try again."
            }
        }.onChange(of: saving) { _, showing in if !showing { document = nil } }
    }

    private var account: some View {
        PreferenceGroup(title: "Account", scope: accountScope) {
            PreferenceRow(title: info?.email ?? "Timebox account",
                          detail: info.map { "\($0.admin ? "Administrator" : "Member") · \($0.status) · This device" }) {
                Button("Sign out") {
                    guard session.active === work.account else { return }
                    if work.pending || planner.localCommands.pending {
                        confirmation = Confirmation(title: "Discard unsynced changes?",
                            detail: "Stay signed in until sent, or discard local commands, recordings and unsynced Task changes.",
                            action: "Discard and sign out", change: nil, destructive: true)
                    } else {
                        session.signOut()
                    }
                }
                .accessibilityIdentifier("account.signout")
            }
            if let info {
                PreferenceRow(title: "All phones and browsers", detail: "Connected assistants keep their access.") {
                    Button("Sign out all") {
                        confirmation = Confirmation(title: "Sign out everywhere?",
                            detail: "End all Timebox app and browser sessions for \(info.email). Unsent commands and recordings on this device will be discarded. Connected assistants keep their access.",
                            action: "Sign out everywhere", change: .signOutEverywhere)
                    }
                    .accessibilityLabel("Sign out everywhere")
                    .disabled(busy || work.pending)
                }
                PreferenceRow(title: "Export planner", detail: "Save a private JSON file.") {
                    Button("Export") {
                        run { account in
                            document = try await PlannerExport(data: account.export())
                            saving = true
                        }
                    }
                    .accessibilityLabel("Export planner")
                    .disabled(busy || saving)
                }
                if !info.admin {
                    PreferenceRow(title: "Delete account", detail: "Recoverable for 30 days.") {
                        Button("Delete", role: .destructive) {
                            confirmation = Confirmation(title: "Delete account?",
                                detail: "\(info.email) will lose access to Timebox. Sign in again within 30 days to recover your planner. Deletion is permanent after that.",
                                action: "Delete account", change: .delete, destructive: true)
                        }
                        .accessibilityLabel("Delete account")
                        .disabled(busy || work.pending)
                    }
                }
            }
            if let instruction = work.instruction {
                Text("\(instruction) Then you can sign out everywhere or delete your account.")
                    .font(.timeboxBody(12)).foregroundStyle(Color.muted).padding(8)
            }
            accountStatus
        }
        .buttonStyle(PreferenceButton())
    }

    @ViewBuilder private var accountStatus: some View {
        if let message { Text(message).font(.timeboxBody(12)).padding(8) }
        if busy || openingAssistants { ProgressView().frame(maxWidth: .infinity) }
        else if assistants == nil || info == nil {
            Button("Retry") { run { account in try await load(account) } }
        }
    }

    @ViewBuilder private var connectedAssistants: some View {
        if let assistants {
            PreferenceGroup(title: "Connected assistants", scope: "All devices",
                            description: assistants.isEmpty ? "No assistants have access." : nil) {
                ForEach(assistants) { group in
                    DisclosureGroup {
                        VStack(alignment: .leading, spacing: 10) { connections(group) }
                            .buttonStyle(PreferenceButton())
                    } label: {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(group.client).font(.timeboxBody(13.5, weight: .medium))
                            Text(group.grants.count == 1 ? "1 connection" : "\(group.grants.count) connections")
                                .font(.timeboxBody(11.5)).foregroundStyle(Color.muted)
                        }
                    }
                    .padding(14)
                    .background(Color.raised, in: RoundedRectangle(cornerRadius: 14))
                }
            }
            .disabled(busy)
        }
    }

    private var voiceSettings: some View {
        PreferenceGroup(title: "Quick tracking", scope: "This session") {
            link("Voice entry points", action: "Set up") {
                VoiceSettingsView()
            }
            VoicePreferences(voice: work.voice)
            PreferenceRow(title: "Quick Tracking") {
                Button("Open", action: openQuick).buttonStyle(PreferenceButton())
                    .accessibilityLabel("Quick Tracking")
            }
        }
    }

    private var assistantSettings: some View {
        PreferenceGroup(title: "Assistant confirmations", scope: "All devices") {
            AssistantPreferences(assistant: work.assistant)
        }
    }

    private var appearanceSettings: some View {
        PreferenceGroup(title: "Appearance", scope: "This device") {
            PreferenceRow(title: "Theme") {
                Picker("Theme", selection: $appearance) {
                    ForEach(Appearance.allCases, id: \.self) { Text($0.rawValue).tag($0) }
                }
                .labelsHidden().pickerStyle(.menu).accessibilityIdentifier("settings.theme")
            }
        }
    }

    private func link<Destination: View>(_ title: String, detail: String? = nil, action: String,
                                         @ViewBuilder destination: () -> Destination) -> some View {
        NavigationLink {
            destination().toolbar(.visible, for: .navigationBar)
        } label: {
            PreferenceRow(title: title, detail: detail) {
                Text(action).font(.timeboxBody(14, weight: .medium)).foregroundStyle(Color.muted)
                    .padding(.horizontal, 12).frame(minHeight: 48)
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel(title)
        .accessibilityValue(detail ?? "")
    }

    @ViewBuilder private func connections(_ group: AssistantGroup) -> some View {
        if group.canAdjust {
            Toggle("Allow changes", isOn: Binding(get: { group.writes }, set: { apply(.access(group, $0)) }))
                .accessibilityLabel("Allow changes by \(group.client)")
        } else if !group.writes {
            Text("Read only. Reconnect and approve changes to allow edits.")
                .font(.footnote).foregroundStyle(.secondary)
        }
        ForEach(group.grants) { grant in
            HStack {
                VStack(alignment: .leading) {
                    Text(grant.access)
                    Text("Connected \(grant.connectionLabel(in: group.grants))")
                        .font(.footnote).foregroundStyle(.secondary)
                }
                Spacer()
                Button("Revoke", role: .destructive) {
                    confirmation = Confirmation(title: "Revoke access?",
                        detail: grant.revokeExplanation(in: group.grants),
                        action: "Revoke access", change: .revoke(grant))
                }
            }
        }
        Button("Disconnect", role: .destructive) {
            confirmation = Confirmation(title: "Disconnect \(group.client)?",
                detail: "Remove all listed connections for \(group.client).",
                action: "Disconnect", change: .disconnect(group))
        }
    }

    private func apply(_ change: AccountChange) {
        run { account in
            var removed = false
            do {
                try await session.apply(change, to: account, hasPendingChanges: work.pending)
            } catch let error as HTTPFailure where error.status == 404 && !change.endsSession {
                removed = true
            }
            if !change.endsSession {
                assistants = nil
                let current = try await account.assistants()
                assistants = current
                message = removed ? AccountChange.alreadyRemoved : change.stillConnected(in: current)
            }
        }
    }

    private func load(_ account: ActiveAccount) async throws {
        info = try await account.info()
        assistants = try await account.assistants()
    }

    private func run(_ action: @escaping @MainActor (ActiveAccount) async throws -> Void) {
        guard !busy, let account = session.active, account === work.account else { return }
        busy = true
        message = nil
        Task {
            defer { busy = false }
            do { try await action(account) }
            catch { report(error) }
        }
    }

    private func report(_ error: Error) {
        if error is CancellationError { return }
        if (error as? HTTPFailure)?.status == 428 {
            message = "Sign out on this iPhone, sign in again and retry within 15 minutes."
        } else if error is AccountChange.PendingChanges {
            message = work.instruction ?? "Sync or review your changes first."
        } else {
            message = "Couldn’t complete the request. Check your connection and try again."
        }
    }
}

private struct PlannerExport: FileDocument {
    static let readableContentTypes: [UTType] = [.json]
    let data: Data
    init(data: Data) { self.data = data }
    init(configuration: ReadConfiguration) throws {
        guard let contents = configuration.file.regularFileContents else { throw CocoaError(.fileReadCorruptFile) }
        data = contents
    }
    func fileWrapper(configuration: WriteConfiguration) throws -> FileWrapper {
        FileWrapper(regularFileWithContents: data)
    }
}

private struct DeliveryPreferences: View {
    let assistant: AssistantSession
    private var model: AssistantDelivery { .shared }
    @Environment(\.openURL) private var openURL

    var body: some View {
        PreferenceGroup(title: "Notifications", scope: "This device") {
            PreferenceRow(title: "Assistant alerts", detail: model.available
                ? "Get a notification when Assistant finishes while you’re away."
                : "System delivery is unavailable. Updates stay in Timebox.") {
                Button(model.subscribed ? "Turn off" : "Enable") {
                    Task {
                        if model.subscribed { await model.disable() }
                        else { await model.enable() }
                    }
                }.disabled(!model.available)
            }
            if model.available && model.blocked {
                Button("Open notification settings") {
                    if let url = URL(string: UIApplication.openNotificationSettingsURLString) { openURL(url) }
                }
            }
            if let issue = model.issue { Text(issue).foregroundStyle(Color.nowLine) }
        }

        PreferenceGroup(title: "Privacy", scope: "All devices") {
            PreferenceRow(title: "Show previews", detail: "Private commands stay in Timebox.") {
                Picker("Show previews", selection: Binding(get: { model.mode }, set: { value in
                    Task { await model.change("preview", ["preview": .string(value)]) }
                })) {
                    Text("Full details").tag("full")
                    Text("Summary only").tag("summary")
                    Text("Hidden").tag("hidden")
                }.labelsHidden().pickerStyle(.menu).fixedSize()
            }
        }
        NotificationOptions()
    }
}

struct NotificationOptions: View {
    var reminders = false
    private var model: AssistantDelivery { .shared }
    private var options: JSON { model.options }
    private var zone: String { options["timezone"].string ?? "" }
    private let weekdays = ["Mon","Tue","Wed","Thu","Fri","Sat","Sun"]
    private let categories = ["saved","question","review","failed","answer","task","planning","daily_review","block","habit"]
    @State private var local = false
    @State private var selected = ""
    @State private var days = false
    @State private var exceptions = false

    private func set(_ name: String, _ value: JSON, _ key: String = "", channel: String? = nil) {
        var option: JSON = ["name": .string(name), "value": value, "category": .string(key)]
        if let channel {
            option["channel"] = .string(channel)
            option["device"] = .bool(local)
        }
        Task { await model.change("option", ["option": option]) }
    }

    private func clock(_ name: String, _ key: String = "") -> some View {
        let time = (key.isEmpty ? options[name] : options["habits"][key]).string ?? "09:00"
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(secondsFromGMT: 0)!
        let reference = calendar.date(from: DateComponents(year: 2001,month: 1,day: 1,
            hour: Int(time.prefix(2)),minute: Int(time.suffix(2)))) ?? Date()
        return DatePicker(name, selection: Binding(get: { reference }, set: { value in
            set(name,.string(String(format: "%02d:%02d",calendar.component(.hour,from:value),
                                     calendar.component(.minute,from:value))),key)
        }),displayedComponents: .hourAndMinute).environment(\.timeZone,calendar.timeZone).labelsHidden()
    }

    private func toggle(_ name: String,_ key: String = "") -> some View {
        let checked: Bool = switch name {
        case "day": options["days"].array.contains(.int(Int(key) ?? -1))
        case "exception": options["exceptions"].array.contains(.string(key))
        case "habit": !options["habits"][key].isNull
        default: options[name] == true
        }
        let label = switch name {
        case "day": weekdays[Int(key) ?? 0]
        case "exception": options["labels"][key].string ?? key
        case "habit": options["habit_names"][key].string ?? "Habit"
        case "quiet": "Quiet hours"
        default: options["labels"][name].string ?? name
        }
        return Toggle(label,isOn: Binding(get: { checked }, set: {
            set(name, name == "habit" ? ($0 ? .string("09:00") : .null) : .bool($0), key)
        })).labelsHidden()
    }

    private var schedules: some View {
        Group {
            PreferenceGroup(title:"Reminder schedules",scope:"All devices",description:zone + " · Set a Task reminder in the Task editor. Delivery is best effort while online.") {
                ForEach(["planning","daily_review","block"],id:\.self) { key in
                    PreferenceRow(title:options["labels"][key].string ?? key) {
                        HStack {
                            if options[key] == true {
                                if key == "block" {
                                    Picker("Lead time",selection:Binding(get:{options["lead"].int ?? 5},set:{set("lead",.int($0))})) {
                                        ForEach([0,1,5,10,15,30],id:\.self) { n in Text(n == 0 ? "At start" : "\(n) min before").tag(n) }
                                    }.labelsHidden()
                                } else { clock(key + "_time") }
                            }
                            toggle(key)
                        }
                    }
                }
            }
            PreferenceGroup(title:"Habits",scope:"All devices",description:"Only on days with an outstanding occurrence.") {
                if options["habit_names"].object.isEmpty { Text("No active Habits.") }
                ForEach(options["habit_names"].object.keys.sorted(),id:\.self) { key in
                    PreferenceRow(title:options["habit_names"][key].string ?? key) {
                        HStack {
                            if !options["habits"][key].isNull { clock("habit",key) }
                            toggle("habit",key)
                        }
                    }
                }
            }
            if let issue = model.issue { Text(issue).foregroundStyle(Color.nowLine) }
        }
    }

    private var general: some View {
        PreferenceGroup(title:"Delivery",scope:"All devices") {
            PreferenceRow(title:"Banner duration",detail:"Pauses while you interact.") {
                Picker("Banner duration",selection:Binding(get:{options["duration"].int ?? 5},set:{set("duration",.int($0))})) {
                    ForEach([3,5,10,0],id:\.self) { n in Text(n == 0 ? "Until dismissed" : "\(n) seconds").tag(n) }
                }.labelsHidden()
            }
            PreferenceRow(title:"Quiet hours",detail:zone + " · Review one summary when quiet hours end.") { toggle("quiet") }
            if options["quiet"] == true {
                PreferenceRow(title:"From") { clock("start") }
                PreferenceRow(title:"Until") { clock("end") }
                PreferenceRow(title:"Repeat",detail:options["days"].array.isEmpty ? "Never" :
                    options["days"].array.compactMap { $0.int.map { weekdays[$0] } }.joined(separator:", ")) {
                    Button(days ? "Done" : "Edit") { days.toggle() }
                }
                if days {
                    ForEach(weekdays.indices,id:\.self) { i in PreferenceRow(title:weekdays[i]) { toggle("day",String(i)) } }
                }
                PreferenceRow(title:"Allow during quiet hours") { Button(exceptions ? "Done" : "Edit") { exceptions.toggle() } }
                if exceptions {
                    ForEach(categories,id:\.self) { key in PreferenceRow(title:options["labels"][key].string ?? key) { toggle("exception",key) } }
                }
            }
        }
    }

    private func channel(_ key: String, _ name: String, _ label: String) -> some View {
        let base = options["channels"][key][name].bool ?? true
        let override = options["overrides"][key][name].bool
        return PreferenceRow(title:label) {
            if local {
                Picker(label,selection:Binding(get:{override == nil ? 0 : override == true ? 1 : 2},
                    set:{set("channel",$0 == 0 ? .null : .bool($0 == 1),key,channel:name)})) {
                    Text(base ? "Default (on)" : "Default (off)").tag(0)
                    Text("On").tag(1)
                    Text("Off").tag(2)
                }.labelsHidden()
            } else {
                Toggle(label,isOn:Binding(get:{base},set:{set("channel",.bool($0),key,channel:name)})).labelsHidden()
            }
        }
    }

    var body: some View {
        VStack(spacing: 16) {
            if !options.isNull {
                if reminders { schedules }
                else {
                    general
                    PreferenceGroup(title:"Delivery by category",scope:local ? "This device" : "All devices",
                        description:"Running commands and decisions stay in the centre. System alerts require permission.") {
                        PreferenceRow(title:"Override on this device") { Toggle("Override on this device",isOn:$local).labelsHidden() }
                        ForEach(categories,id:\.self) { key in
                            PreferenceRow(title:options["labels"][key].string ?? key) {
                                Button(selected == key ? "Done" : "Edit") { selected = selected == key ? "" : key }
                            }
                            if selected == key {
                                channel(key,"centre","Centre")
                                channel(key,"banner","In-app")
                                channel(key,"system","System")
                            }
                        }
                    }
                }
            } else if model.issue == nil { ProgressView() }
            else { Button("Retry") { Task { await model.change("settings") } } }
        }
        .task { await model.change("join"); await model.change("settings") }
    }
}
