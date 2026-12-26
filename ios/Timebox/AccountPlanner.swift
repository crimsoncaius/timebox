import SwiftUI
import TimeboxCore

extension EnvironmentValues {
    @Entry var workoutStore: WorkoutStore?
    @Entry var workoutTracking: TrackingStore?
    @Entry var openWorkout = WorkoutNavigation { _ in }
    @Entry var openPlannerDay = DayNavigation { _ in }
    @Entry var retryQuickTracking = QuickNavigation { _ in }
}

struct WorkoutNavigation: Sendable {
    let action: @MainActor @Sendable (String) -> Void
    @MainActor func callAsFunction(_ id: String) { action(id) }
}

struct DayNavigation: Sendable {
    let action: @MainActor @Sendable (Date) -> Void
    @MainActor func callAsFunction(_ date: Date) { action(date) }
}

struct QuickNavigation: Sendable {
    let action: @MainActor @Sendable (JSON) -> Void
    @MainActor func callAsFunction(_ failure: JSON) { action(failure) }
}

struct AccountPlanner: View {
    let session: AccountSession
    let planner: PlannerStore
    let tracking: TrackingStore
    @State private var workouts: WorkoutStore
    @Environment(\.scenePhase) private var phase
    @AppStorage("shortcuts") private var savedLayout = Data()
    @AppStorage("appearance") private var appearance = Appearance.system
    @State private var pages = PlannerPages()
    @State private var keyboardVisible = false
    @State private var linkedDay = false
    @State private var anchorDestination: Destination?
    @State private var dayModel: DayModel
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var more = false
    @State private var accountLabel: String?
    @State private var customizing = false
    @State private var shortcutChanges = ShortcutChanges()
    @State private var reviewing = false
    @State private var quick = false
    @State private var quickActivation = UUID()
    @State private var unlocked = UIApplication.shared.isProtectedDataAvailable
    @State private var extras: JSON = [:]
    @State private var assistant: AssistantSession
    @State private var noticePage: Destination?
    @State private var noticeTarget: JSON = [:]
    @State private var noticeDate = Date()
    @State private var voice: VoiceCapture

    init(session: AccountSession, planner: PlannerStore, tracking: TrackingStore) {
        self.session = session
        self.planner = planner
        self.tracking = tracking
        _workouts = State(initialValue: WorkoutStore(account: planner.account, storage: planner.storage, tracking: tracking))
        _dayModel = State(initialValue: DayModel(planner: planner, tracking: tracking))
        let day = DayAssistant(planner: planner)
        _assistant = State(initialValue: AssistantSession(planner: planner, tracking: tracking, day: day))
        _voice = State(initialValue: VoiceCapture(planner: planner, tracking: tracking))
    }

    private func openDay(_ target: Date) {
        if pages.selection == .day { pages.day = target }
        else {
            pages.linkedDay = target
            linkedDay = true
        }
    }

    private func openWorkout(_ id: String) {
        guard workouts.snapshot.enabled else { return }
        linkedDay = false
        tracking.panel = nil
        workouts.request(id)
        pages.selection = .workouts
    }

    private func navigate(_ page: String, _ key: String?) {
        guard let target = Destination.allCases.first(where: { $0.assistantPage == page }) else { return }
        guard target != .workouts || workouts.snapshot.enabled else { return }
        let style = Date.ISO8601FormatStyle(timeZone: planner.clock.calendar.timeZone).year().month().day()
        linkedDay = false
        anchorDestination = target
        pages.assistantAnchor = key.flatMap { try? style.parse($0) }
        if target == .day, let anchor = pages.assistantAnchor { pages.day = anchor }
        pages.selection = target
    }

    private func updateContext() { assistant.updateScreen(pages.selection, date: pages.day, extras: extras) }

    private var activeAccount: Bool {
        phase == .active && unlocked && !session.endingAccount && session.active === planner.account
    }

    private var canOpenQuick: Bool {
        activeAccount && !more && !customizing && !reviewing && tracking.panel == nil && !tracking.focused &&
            QuickTrackingLaunch.shared.pending
    }

    @ViewBuilder private var waitingForAssistant: some View {
        if let first = voice.handoffs.first {
            HStack {
                Label("Waiting for Assistant", systemImage: "clock")
                Spacer()
                Button("Cancel") { voice.discardHandoff(first.id) }
            }
            .font(.footnote).padding(.horizontal).frame(minHeight: 44)
            .accessibilityIdentifier("quick.waitingForAssistant")
        }
    }

    private var floatingDayDock: Bool {
        pages.selection == .day && !dayModel.planning && !assistant.expanded && !keyboardVisible &&
            assistant.day.range == nil && assistant.day.result == nil && planner.ready &&
            !dayListMode && !textSize.isAccessibilitySize && !voiceOver
    }

    @AppStorage("day.listMode") private var dayListMode = false
    @Environment(\.dynamicTypeSize) private var textSize
    @Environment(\.accessibilityVoiceOverEnabled) private var voiceOver

    @ViewBuilder private var bottom: some View {
        if pages.selection != .conversation && assistant.expanded {
            if pages.selection == .day, !dayModel.planning, let visit = assistant.day.answerVisit,
               let exchange = assistant.exchanges.last {
                DayAnswerDock(visit: visit, exchange: exchange)
            } else {
                AmbientAssistant(session: assistant, voice: voice)
            }
        } else {
            HStack(spacing: 12) {
                ShortcutBar(selection: $pages.selection, pinned: layout.wrappedValue.pinned) { more = true }
                if pages.selection == .conversation && planner.ready {
                    ConversationMic(session: assistant, voice: voice)
                        .padding(.bottom, 8)
                } else if planner.ready {
                    AssistantDockButton(sending: assistant.sending && !assistant.commands.contains(where: \.pending)) { assistant.expanded = true }
                        .padding(.bottom, 8)
                        .accessibilityHint("Touch and hold for Quick Tracking.")
                        .contextMenu { Button("Quick Tracking", systemImage: "mic") { quick = true } }
                }
            }
            .padding(.horizontal, 12)
        }
    }

    private var dockWithNotice: some View {
        bottom.overlay(alignment: .bottomTrailing) {
            if activeAccount && !more && !quick && !customizing && !reviewing && !tracking.focused {
                CommandActivity(session: assistant, deferred: keyboardVisible || assistant.expanded ||
                    voice.busy || voice.recorder.active || !assistant.draft.isEmpty || (pages.selection == .day && assistant.day.result != nil)) { item in
                    Task { await assistant.viewCommand(item) }
                }
                .fixedSize(horizontal: false, vertical: true)
                .offset(y: pages.selection == .battlePlan ? -142 : -86)
            }
        }.overlay(alignment: .top) {
            if !more && !assistant.expanded && !tracking.focused && pages.selection == .day {
                ActivitySyncNotice(store: tracking).alignmentGuide(.top) { $0[.bottom] + 6 }
            }
        }
    }

    private var storedLayout: ShortcutLayout {
        (try? JSONDecoder().decode(ShortcutLayout.self, from: savedLayout)) ?? ShortcutLayout()
    }

    private var layout: Binding<ShortcutLayout> {
        Binding {
            storedLayout.workoutsEnabled(workouts.snapshot.enabled)
        } set: { updated in
            let layout = workouts.snapshot.enabled ? updated : updated.preservingWorkoutShortcut(from: storedLayout)
            shortcutChanges.update(layout) { savedLayout = $0 }
        }
    }

    private func visitNotice(_ page: Destination, _ target: JSON) {
        noticeTarget = target
        if let date = target["date"].string.flatMap(assistant.day.axis.calendarDate) { noticeDate = date }
        if page == .day, let arrival = DayArrival(target, axis: assistant.day.axis) {
            assistant.day.visit(arrival.instant, target: arrival.id)
        }
        if page == .conversation, let id = target["conversation_id"].string {
            Task {
                assistant.detach()
                await assistant.open(id)
                if assistant.inbox.presented { noticePage = page }
            }
        } else { noticePage = page }
    }

    @ViewBuilder private func noticeDestination(_ page: Destination) -> some View {
        VStack(spacing: 0) {
            Button("Notifications", systemImage: "chevron.left") { noticePage = nil }
                .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading).padding(.horizontal)
            switch page {
            case .day: PlannerDayView(model: dayModel, date: $noticeDate)
            case .habits: HabitsView(planner: planner, focus: noticeTarget).environment(\.assistantAnchor, noticeDate)
            case .battlePlan: BattlePlanView(planner: planner, tracking: tracking, focusTask: noticeTarget["id"].int)
            case .conversation:
                ConversationView(session: assistant, voice: voice, keyboardVisible: keyboardVisible,
                                 focusRun: noticeTarget["run_id"].string)
            default:
                AccountSettingsView(session: session, assistant: assistant, voice: voice, workouts: workouts, appearance: $appearance,
                                    openQuick: { quick = true }, customize: { customizing = true })
            }
        }.background(Color.paper).toolbar(.hidden, for: .navigationBar)
    }

    var body: some View {
        @Bindable var inbox = assistant.inbox
        NavigationStack {
            destination
                .overlay(alignment: .bottom) { if floatingDayDock { dockWithNotice } }
                .safeAreaInset(edge: .bottom, spacing: 0) {
                    VStack(spacing: 4) {
                        waitingForAssistant
                        if pages.selection != .workouts && !keyboardVisible && !assistant.expanded,
                           workouts.snapshot.enabled, let active = workouts.snapshot.active {
                            Button { openWorkout(active.id) } label: {
                                Label("Open workout · \(active.name)", systemImage: "dumbbell")
                                    .font(.subheadline).foregroundStyle(Color.actual)
                                    .frame(maxWidth: .infinity, minHeight: 44)
                            }
                            .accessibilityIdentifier("workouts.resume")
                        }
                        if planner.hasPendingChanges || planner.issue != nil || (planner.ready && !planner.writesEnabled && !planner.syncing) {
                            Button { reviewing = true } label: {
                                Label(syncSummary, systemImage: planner.issue == nil ? "arrow.triangle.2.circlepath" : "icloud.slash")
                                    .font(.footnote).frame(maxWidth: .infinity).padding(7)
                                    .background(Color.planSurface)
                            }
                        }
                        if !floatingDayDock && (pages.selection != .day || !dayModel.planning || assistant.expanded) &&
                            (!keyboardVisible || (pages.selection != .conversation && assistant.expanded)) { dockWithNotice }
                    }
                }
                .navigationDestination(isPresented: $inbox.presented) {
                    NotificationCentre(session: assistant, voice: voice, open: visitNotice)
                        .safeAreaInset(edge: .bottom) { if !keyboardVisible { bottom } }
                        .navigationDestination(item: $noticePage) { page in
                            noticeDestination(page).environment(\.notificationInbox, nil)
                        }
                        .environment(\.notificationInbox, nil)
                }
                .navigationDestination(isPresented: $linkedDay) {
                    PlannerDayView(model: dayModel, date: $pages.linkedDay)
                        .navigationBarTitleDisplayMode(.inline)
                        .navigationBarBackButtonHidden(dayModel.planning)
                }
        }
        .overlay {
            if let visit = assistant.day.answerVisit, let flight = visit.flight {
                DayAnswerFlight(visit: visit, flight: flight).id(flight.id)
            }
        }
        .disabled(session.endingAccount)
        .environment(dayModel)
        .environment(pages)
        .onChange(of: planner.clock.calendar.timeZone, initial: true) { _, zone in
            pages.useReportingZone(zone)
        }
        .onChange(of: planner.types) { old, next in
            pages.updateTaskTypes(from: old, to: next, resolve: planner.resolved)
        }
        .onReceive(NotificationCenter.default.publisher(for: UIResponder.keyboardWillShowNotification)) { _ in
            keyboardVisible = true
        }
        .onReceive(NotificationCenter.default.publisher(for: UIResponder.keyboardWillHideNotification)) { _ in
            keyboardVisible = false
        }
        .allowsHitTesting(!more)
        .accessibilityHidden(more)
        .overlay {
            if more {
                ShortcutMenu(selection: $pages.selection, layout: layout, presented: $more,
                             accountLabel: accountLabel,
                             assistant: pages.selection == .conversation ? nil : { assistant.expanded = true },
                             shortcutChanges: shortcutChanges,
                             persistShortcuts: { savedLayout = $0 })
                    .task {
                        guard accountLabel == nil, let info = try? await planner.account.info(),
                              !Task.isCancelled, session.active === planner.account else { return }
                        let name = info.email.prefix { $0 != "@" }
                        accountLabel = name.prefix(1).uppercased() + name.dropFirst()
                    }
            }
        }
        .overlay(alignment: .bottom) {
            if !more {
                ShortcutFailureFeedback(changes: shortcutChanges) { savedLayout = $0 }
                    .padding(.bottom, 84)
            }
        }
        .transientFeedbackAutoDismiss(
            id: shortcutChanges.failureID,
            duration: .seconds(10),
            onExpire: { shortcutChanges.dismissFailure() }
        )
        .animation(reduceMotion ? nil : .easeInOut(duration: 0.22), value: more)
        .sheet(isPresented: $customizing) { ShortcutEditor(layout: layout) }
        .sheet(isPresented: $reviewing) { NavigationStack { PlannerSyncView(planner: planner) } }
        .sheet(isPresented: $quick) { QuickTrackingView(voice: voice, activation: quickActivation) }
        .trackingSheets(store: tracking, planner: planner)
        .environment(\.workoutStore, workouts)
        .environment(\.workoutTracking, tracking)
        .environment(\.openWorkout, WorkoutNavigation { openWorkout($0) })
        .task(id: activeAccount) {
            if activeAccount { await workouts.observe() }
        }
        .task(id: tracking.snapshot["cursor"].int) {
            if activeAccount { await workouts.refresh() }
        }
        .onChange(of: workouts.snapshot.enabled) { _, enabled in
            if !enabled && pages.selection == .workouts { pages.selection = .day }
        }
        .environment(\.openPlannerDay, DayNavigation { openDay($0) })
        .environment(\.notificationInbox, assistant.inbox)
        .onChange(of: pages.selection) { inbox.presented = false }
        .onChange(of: assistant.expanded) { if assistant.expanded { inbox.presented = false } }
        .environment(assistant)
        .environment(assistant.day)
        .environment(voice)
        .environment(\.assistantAnchor, pages.selection == anchorDestination ? pages.assistantAnchor : nil)
        .environment(\.retryQuickTracking, QuickNavigation { failure in
            voice.retry(failure: failure)
            quick = true
        })
        .onPreferenceChange(AssistantScreenKey.self) { value in
            Task { @MainActor in extras = value; updateContext() }
        }
        .task(id: pages.selection) {
            guard pages.selection != .appActivity else { return }
            await planner.account.screenViewed(pages.selection.assistantPage)
        }
        .onChange(of: pages.selection, initial: true) {
            if pages.selection != .day { assistant.day.answerVisit = nil }
            if pages.selection != anchorDestination { pages.assistantAnchor = nil; anchorDestination = nil }
            if pages.selection == .conversation { assistant.expanded = false }
            extras = [:]
            updateContext()
        }
        .onChange(of: pages.day) { updateContext() }
        .onChange(of: planner.revision) { updateContext() }
        .onReceive(NotificationCenter.default.publisher(for: UIApplication.protectedDataWillBecomeUnavailableNotification)) { _ in
            unlocked = false
            voice.recorder.cancel()
        }
        .onReceive(NotificationCenter.default.publisher(for: UIApplication.protectedDataDidBecomeAvailableNotification)) { _ in
            unlocked = true
        }
        .onChange(of: canOpenQuick, initial: true) { _, ready in
            guard ready else { return }
            QuickTrackingLaunch.shared.pending = false
            quickActivation = UUID()
            quick = true
        }
        .onChange(of: voice.handoffs.last?.id) { _, id in
            if id != nil { quick = false }
        }
        .onChange(of: voice.nextHandoff(to: assistant, active: activeAccount)?.id, initial: true) { _, id in
            if let id { voice.sendHandoff(id, to: assistant, active: activeAccount) }
        }
        .onAppear {
            tracking.workouts = workouts
            assistant.decisions.workouts = workouts
            planner.decisions = assistant.decisions
            assistant.navigate = navigate
        }
        .onDisappear {
            assistant.detach()
            voice.cancel()
            assistant.navigate = nil
        }
        .task(id: "\(activeAccount)-\(assistant.sending)-\(assistant.queueRevision)") {
            if activeAccount { await assistant.observeCommands() }
        }
        .task(id: phase) { if phase == .active { await assistant.decisions.recover() } }
        .environment(\.calendar, planner.clock.calendar)
        .environment(\.timeZone, planner.clock.calendar.timeZone)
        .task(id: activeAccount) {
            if activeAccount { await AssistantDelivery.shared.resume(assistant) }
            else { await AssistantDelivery.shared.change("away") }
        }
        .task(id: activeAccount ? AssistantDelivery.shared.pending : nil) {
            if activeAccount, let tap = AssistantDelivery.shared.pending { await assistant.handle(tap) }
        }
        .task(id: activeAccount) {
            while activeAccount && !Task.isCancelled {
                await assistant.refreshInbox()
                do { try await Task.sleep(for: .milliseconds(2300)) } catch { return }
            }
        }
        .task(id: phase) {
            guard phase == .active else { return }
            await planner.observeChanges()
        }
    }

    private var syncSummary: String {
        if planner.operations.contains(where: { $0.rejection != nil }) { return "Review unsynced changes" }
        if planner.syncing && planner.issue != nil { return "Retrying sync…" }
        if planner.issue != nil { return "Couldn’t sync · Retry" }
        if planner.hasPendingChanges { return "\(planner.operations.count) saved on iPhone" }
        return "Planner edits paused"
    }

    @ViewBuilder private var destination: some View {
        if !planner.ready && pages.selection != .settings {
            if let issue = planner.issue {
                ContentUnavailableView {
                    Label("Waiting for your planner", systemImage: "icloud.slash")
                } description: { Text(issue) } actions: { Button("Retry") { Task { await planner.refresh() } } }
            } else { ProgressView("Loading your planner…") }
        } else {
            switch pages.selection {
            case .day: PlannerDayView(model: dayModel, date: $pages.day)
            case .battlePlan: BattlePlanView(planner: planner, tracking: tracking)
            case .calendar: ChronicleView(planner: planner)
            case .trends: TrendsView(planner: planner)
            case .appActivity:
                AppActivityView(clock: planner.clock, tracking: tracking, selection: $pages.appActivity) {
                    customizing = true
                }
            case .goals: GoalsView(planner: planner)
            case .history: HistoryView(planner: planner, tracking: tracking, openDay: openDay)
            case .conversation: ConversationView(session: assistant, voice: voice, keyboardVisible: keyboardVisible)
            case .habits: HabitsView(planner: planner)
            case .recurring: RecurringTasksView(planner: planner)
            case .types: TaskTypesView(planner: planner)
            case .workouts: WorkoutsView(store: workouts, tracking: tracking)
            case .settings:
                AccountSettingsView(session: session, assistant: assistant, voice: voice, workouts: workouts, appearance: $appearance,
                                    openQuick: { quick = true }, customize: { customizing = true })
            }
        }
    }
}

struct PlannerSyncView: View {
    let planner: PlannerStore
    @Environment(\.dismiss) private var dismiss
    @State private var message: String?
    @State private var removing: PlannerOperation?

    private func task(for op: PlannerOperation) -> JSON? {
        guard op.action["kind"] == "edit" else { return nil }
        let id = planner.resolved(op.localID)
        for row in planner.tasks {
            if row.id == id { return row }
            if let child = row["subtasks"].array.first(where: { $0.id == id }) { return child }
        }
        return nil
    }

    @ViewBuilder private func summary(_ op: PlannerOperation) -> some View {
        let values = op.action["values"]
        let current = task(for: op)
        let review = PlannerReview(op, target: planner.resolved(op.localID), tasks: planner.tasks)
        let name = review?.title ?? current?["title"].string ?? values["title"].string ?? values["name"].string
        Text(name ?? op.action["expected"]["title"].string ?? "Planner change")
            .font(.timeboxBody(weight: .semibold))
        if op.rejection != nil, let review {
            ForEach([("Your change", review.action + " · " + review.saved), ("In Tasks", review.current)], id: \.0) { label, text in
                VStack(alignment: .leading, spacing: 5) {
                    Text(label).font(.caption).foregroundStyle(Color.muted)
                    Text(text).textSelection(.enabled)
                }
            }
        }
        if op.rejection != nil, op.action["kind"] == "edit" {
            ForEach(["title", "description", "blocking_reason"], id: \.self) { key in
                if let saved = values.object[key] {
                    let field = key.replacingOccurrences(of: "_", with: " ")
                    VStack(alignment: .leading, spacing: 5) {
                        Text("Your saved \(field)").font(.caption).foregroundStyle(Color.muted)
                        Text(display(saved)).textSelection(.enabled)
                        if let latest = current?.object[key] {
                            Text("In Tasks").font(.caption).foregroundStyle(Color.muted)
                            Text(display(latest)).textSelection(.enabled)
                        }
                    }
                }
            }
        }
    }

    private func display(_ value: JSON) -> String {
        guard let text = value.string, !text.isEmpty else { return "None" }
        return text
    }

    var body: some View {
        List {
            Section {
                if planner.syncing { ProgressView("Syncing…") }
                else if let issue = planner.issue { Text(issue) }
                else if planner.ready && !planner.writesEnabled { Text("New edits are paused.") }
                else if planner.operations.isEmpty { Label("Up to date", systemImage: "checkmark.icloud") }
                Button("Sync now") { Task { await planner.refresh() } }.disabled(planner.syncing)
                if let message { Text(message) }
            }
            ForEach(planner.operations) { op in
                Section {
                    if let error = op.rejection { Text(error).foregroundStyle(.red) }
                    summary(op)
                    Text(op.accepted, style: .time).font(.caption)
                    if op.rejection != nil {
                        DisclosureGroup("Saved edit") {
                            Text(String(decoding: (try? JSONEncoder().encode(op.action)) ?? Data(), as: UTF8.self))
                                .font(.caption.monospaced()).textSelection(.enabled)
                        }
                        Button("Discard saved edit", role: .destructive) { removing = op }
                    }
                } header: { Text(op.action["kind"].string ?? "Change") }
            }
        }
        .navigationTitle("Sync status")
        .confirmationDialog("Discard this edit from this iPhone?", isPresented: Binding(
            get: { removing != nil }, set: { if !$0 { removing = nil } }), presenting: removing) { op in
            Button("Discard edit", role: .destructive) {
                do { try planner.discard(op) } catch { message = error.localizedDescription }
            }
        }
        .toolbar { Button("Done") { dismiss() } }
    }
}
