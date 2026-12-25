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
    @Bindable var preferences: AssistantReviewPreferences

    var body: some View {
        preferenceToggle("Review Ambient changes later",
               "Let Day save reversible plan, Task and activity changes with Undo. Quick Tracking can start, switch or stop an activity.",
               $preferences.ambientReviewLater)
        preferenceToggle("Review Internal changes later",
               "Let Assistant chat start, switch or stop live tracking with Undo.",
               $preferences.internalReviewLater)
        preferenceToggle("Always confirm changes",
               "Ask before applying any Assistant change, including Quick Tracking. This overrides both review settings.",
               $preferences.alwaysConfirmChanges)
    }
}

@MainActor
private func preferenceToggle(_ title: String, _ detail: String, _ value: Binding<Bool>) -> some View {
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
            TimeboxTopBar("Preferences") {}
            ScrollView {
                VStack(spacing: 16) {
                    phonePlan
                    account
                    connectedAssistants
                    NavigationLink {
                        WorkoutPluginList(store: workouts)
                    } label: {
                        HStack {
                            Label("Plugins", systemImage: "puzzlepiece.extension")
                            Spacer()
                            Image(systemName: "chevron.right").accessibilityHidden(true)
                        }
                        .padding(.horizontal, 16)
                        .frame(minHeight: 48)
                        .background(Color.card, in: RoundedRectangle(cornerRadius: 14))
                    }
                    .buttonStyle(.plain)
                    otherPreferences
                }
                .padding(.horizontal, 12).padding(.bottom, 24)
            }
        }
        .font(.timeboxBody(13.5)).foregroundStyle(Color.ink)
        .background(Color.paper.ignoresSafeArea())
        .navigationTitle("Preferences").navigationBarTitleDisplayMode(.inline)
        .toolbar(.hidden, for: .navigationBar)
    }

    private var phonePlan: some View {
        let plan = planner.account.phonePlan
        let detail = plan.enabled || plan.selected != nil
            ? "Use your ChatGPT allowance for Assistant and Quick Tracking. Your phone sends messages and planner context to OpenAI. Timebox receives answers and tool calls."
            : "Assistant and Quick Tracking use Timebox AI. Personal ChatGPT plans aren’t enabled for this build."
        return PreferenceGroup(title: "ChatGPT plan", scope: "This device", description: detail) {
            NavigationLink {
                PhonePlanSettingsView(planner: planner).toolbar(.visible, for: .navigationBar)
            } label: {
                if let current = plan.selected {
                    HStack(spacing: 8) {
                        Text(plan.models.first(where: { $0.id == current })?.name ?? current)
                        Image(systemName: "chevron.right").accessibilityHidden(true)
                    }
                } else if plan.locked || plan.connecting || plan.disconnecting {
                    Text("Manage ChatGPT plan")
                } else {
                    Text(plan.enabled ? "Continue with ChatGPT" : "About Timebox AI")
                }
            }
            .buttonStyle(PreferenceButton())
        }
    }

    private var account: some View {
        PreferenceGroup(title: "Account", scope: accountScope) {
            PreferenceRow(title: info?.email ?? "Timebox account",
                          detail: info.map { "\($0.admin ? "Administrator" : "Member") · \($0.status) · This device" }) {
                Button("Sign out") {
                    guard session.active === work.account else { return }
                    if work.pending {
                        confirmation = Confirmation(title: "Discard unsynced changes?",
                            detail: "Stay signed in to sync or review your changes. Signing out removes unsynced edits and recordings from this iPhone.",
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
                            detail: "End all Timebox app and browser sessions for \(info.email). Connected assistants keep their access.",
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
            if let message { Text(message).font(.timeboxBody(12)).padding(8) }
            if busy { ProgressView().frame(maxWidth: .infinity) }
            else if assistants == nil || info == nil {
                Button("Retry") { run { account in try await load(account) } }
            }
        }
        .buttonStyle(PreferenceButton())
        .task(id: session.active?.id) {
            guard let account = session.active else { return }
            do {
                busy = true
                defer { busy = false }
                try await load(account)
            } catch { report(error) }
        }
        .alert(confirmation?.title ?? "", isPresented: Binding(
            get: { confirmation != nil }, set: { if !$0 { confirmation = nil } }
        ), presenting: confirmation) { pending in
            Button(pending.action, role: pending.destructive ? .destructive : nil) {
                guard session.active === work.account else { return }
                if let change = pending.change { apply(change) }
                else { session.signOut() }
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

    @ViewBuilder private var otherPreferences: some View {
        PreferenceGroup(title: "Day & time", scope: "All devices") {
            link("Reporting Time Zone", detail: planner.clock.calendar.timeZone.identifier, action: "Change") {
                ReportingZoneView(planner: planner)
            }
        }
        PreferenceGroup(title: "Google Calendar", scope: "All devices") {
            link("Calendar access", detail: "Bring commitments into your plan.", action: "Manage") {
                CalendarIntegrationView(planner: planner)
            }
        }
        PreferenceGroup(title: "Reminders", scope: "This device") {
            link("Reminders", action: "Manage") { ReminderSettingsView(planner: planner) }
        }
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
        PreferenceGroup(title: "Assistant changes", scope: "This session",
                        description: "These choices reset when you sign out or restart the app.") {
            AssistantPreferences(preferences: planner.account.reviewPreferences)
        }
        PreferenceGroup(title: "Appearance", scope: "This device") {
            PreferenceRow(title: "Theme") {
                Picker("Theme", selection: $appearance) {
                    ForEach(Appearance.allCases, id: \.self) { Text($0.rawValue).tag($0) }
                }
                .labelsHidden().pickerStyle(.menu).accessibilityIdentifier("settings.theme")
            }
            PreferenceRow(title: "Shortcuts") {
                Button("Customize", action: customize).buttonStyle(PreferenceButton())
                    .accessibilityLabel("Customize shortcuts")
            }
        }
        PreferenceGroup(title: "Planner", scope: "This device") {
            link("Sync status", action: "Review") { PlannerSyncView(planner: planner) }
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
                    Text("Connected \(grant.created_at.prefix(16).replacingOccurrences(of: "T", with: " ")) UTC")
                        .font(.footnote).foregroundStyle(.secondary)
                }
                Spacer()
                Button("Revoke", role: .destructive) {
                    confirmation = Confirmation(title: "Revoke access?",
                        detail: "Remove only this connection for \(group.client).",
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
            try await session.apply(change, to: account, hasPendingChanges: work.pending)
            if !change.endsSession {
                assistants = nil
                assistants = try await account.assistants()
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
