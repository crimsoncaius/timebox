import SwiftUI
import TimeboxCore

struct TrackingFocus: View {
    @Bindable var store: TrackingStore
    let planner: PlannerStore
    @Environment(\.scenePhase) private var phase
    @State private var previousIdleSetting: Bool?
    @State private var completing = false
    @State private var problem: String?

    @Environment(\.dynamicTypeSize) private var typeSize
    @Environment(\.verticalSizeClass) private var verticalSize
    @State private var showingOptions = false
    @State private var wakeHelp = false
    @State private var nextPanel: TrackingPanel?

    var body: some View {
        VStack(spacing: 0) {
            HStack {
                Text("FOCUS").font(.heading(11, weight: .medium)).tracking(2.2)
                    .foregroundStyle(Color.actual).accessibilityAddTraits(.isHeader)
                Spacer(minLength: 12)
                Button("Exit Focus") { store.configureFocus(active: false) }
                    .buttonStyle(FocusOutlineButton(fullWidth: false))
                    .accessibilityHint("Tracking continues")
                    .accessibilityIdentifier("tracking.exitFocus")
            }
            .padding(.vertical, 12)

            if let activity = store.current {
                let inlineActions = typeSize.isAccessibilitySize || verticalSize == .compact
                ScrollView {
                    VStack(alignment: .leading, spacing: 0) {
                        summary(activity)
                        TrackingSuggestion(store: store)
                        if let problem { Text(problem).foregroundStyle(Color.nowLine) }
                        TrackingStatus(store: store)
                        if inlineActions { actions(activity) }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.top, inlineActions ? 12 : 36)
                }
                if !inlineActions { actions(activity) }
            }
        }
        .buttonStyle(.plain)
        .padding(.horizontal, 24)
        .font(.timeboxBody(13.5)).foregroundStyle(Color.ink)
        .background(Color.paper.ignoresSafeArea())
        .overlay(alignment: .top) {
            if !showingOptions { ActivitySyncNotice(store: store).padding(.top, 72) }
        }
        .sheet(item: $store.panel) { TrackingSheet(panel: $0, store: store, planner: planner) }
        .sheet(isPresented: $showingOptions, onDismiss: {
            if let nextPanel, store.focused { store.panel = nextPanel }
            nextPanel = nil
        }) { focusOptions }
        .tint(Color.actual)
        .interactiveDismissDisabled()
        .onChange(of: phase, initial: true) { _, _ in updateIdleTimer() }
        .onChange(of: store.keepAwake) { _, _ in updateIdleTimer() }
        .onChange(of: store.focused) { _, _ in updateIdleTimer() }
        .onDisappear { restoreIdleTimer() }
    }

    private func updateIdleTimer() {
        guard phase == .active && store.focused && store.keepAwake else { restoreIdleTimer(); return }
        if previousIdleSetting == nil { previousIdleSetting = UIApplication.shared.isIdleTimerDisabled }
        UIApplication.shared.isIdleTimerDisabled = true
    }

    private func restoreIdleTimer() {
        if let previousIdleSetting { UIApplication.shared.isIdleTimerDisabled = previousIdleSetting }
        previousIdleSetting = nil
    }

    @ViewBuilder private func summary(_ activity: JSON) -> some View {
        let task = planner.tasks.first { $0.id == activity["task_id"].int }
        if let type = TrackingLabel.secondary(activity) {
            Text(type).font(.heading(11, weight: .medium)).tracking(2.2).foregroundStyle(Color.actual)
        }
        Text(TrackingLabel.title(activity)).font(.heading(34, weight: .ultraLight)).tracking(-1.19)
            .padding(.top, 16).accessibilityAddTraits(.isHeader)
        if let title = task?["title"].string, title != TrackingLabel.title(activity) {
            Text(title).font(.heading(15)).foregroundStyle(Color.muted)
        }
        if let start = TrackingTime.parse(activity["start_at"]) {
            elapsed(start, planID: activity["planned_block_id"].int)
        }
        if let task { linkedTask(task) }
    }

    private func actions(_ activity: JSON) -> some View {
        VStack(spacing: 0) {
            Button("Notes") { store.showNotes(activity) }
                .buttonStyle(FocusOutlineButton())
                .accessibilityIdentifier("tracking.focusNotes")
                .disabled(!store.ready).padding(.top, 12)
            Button("Switch activity") { store.showStart() }
                .buttonStyle(TimeboxPrimaryButton(fullWidth: true, accent: .card, onAccent: .ink))
                .disabled(!store.ready).padding(.top, 8)
                .accessibilityIdentifier("tracking.focusSwitch")
            Button { showingOptions = true } label: {
                Text("Focus options").font(.timeboxBody(12))
                    .foregroundStyle(Color.muted).frame(minHeight: 44)
            }
            .accessibilityIdentifier("tracking.focusOptions")
            .padding(.top, 16)
        }
    }

    private var focusOptions: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                HStack {
                    Text("Focus options").font(.heading(27, weight: .ultraLight)).tracking(-1.2)
                        .accessibilityAddTraits(.isHeader)
                    Spacer(minLength: 4)
                    Menu {
                        if let activity = store.current {
                            Button("Edit activity", systemImage: "square.and.pencil") {
                                guard let start = TrackingTime.parse(activity["start_at"]) else { return }
                                nextPanel = .editor(activity, start, nil)
                                showingOptions = false
                            }
                            Button("Plan Now", systemImage: "calendar.badge.plus") {
                                nextPanel = .plan(store.snapshot)
                                showingOptions = false
                            }.disabled(store.hasPendingChanges)
                            Button("Stop tracking", systemImage: "stop") {
                                nextPanel = .transition(activity, plan: nil, task: nil, stopping: true)
                                showingOptions = false
                            }
                        }
                    } label: {
                        Image(systemName: "ellipsis").frame(width: 44, height: 44).contentShape(Circle())
                    }
                    .accessibilityLabel("Activity actions")
                    .disabled(!store.ready)
                }
                HStack(spacing: 8) {
                    Text("Keep display awake in Focus").frame(maxWidth: .infinity, alignment: .leading)
                    Button { wakeHelp = true } label: {
                        Image(systemName: "info.circle").font(.system(size: 19)).frame(width: 44, height: 44)
                            .foregroundStyle(Color.muted)
                    }
                    .accessibilityLabel("About keeping the display awake")
                    .popover(isPresented: $wakeHelp) {
                        Text("The display stays awake while Focus is active. You can still lock your iPhone.")
                            .font(.timeboxBody(13.5)).padding(16).frame(maxWidth: 280)
                            .presentationCompactAdaptation(.popover)
                    }
                    Toggle("Keep display awake in Focus", isOn: Binding(
                        get: { store.keepAwake }, set: { store.configureFocus(wake: $0) }
                    )).labelsHidden().tint(Color.planned)
                }
                .padding(14).frame(minHeight: 76).background(Color.field, in: RoundedRectangle(cornerRadius: 14))
                Button("Done") { showingOptions = false }
                    .frame(maxWidth: .infinity, minHeight: 48).foregroundStyle(Color.muted)
            }
            .padding(.horizontal, 24).padding(.top, 40)
        }
        .font(.timeboxBody(13.5)).foregroundStyle(Color.ink)
        .scrollBounceBehavior(.basedOnSize).background(Color.card.ignoresSafeArea())
        .presentationDragIndicator(.visible)
        .presentationDetents(typeSize.isAccessibilitySize ? [.large] : [.height(264), .large])
    }

    private func elapsed(_ start: Date, planID: Int?) -> some View {
        let plan = store.snapshot["plans"].array.first { $0.id == planID }
        let end = plan.flatMap { TrackingTime.parse($0["end_at"]) }
        return TimelineView(.periodic(from: .now, by: 1)) { _ in
            let now = store.now
            VStack(alignment: .leading, spacing: 5) {
                Color.hairline.frame(height: 1).padding(.top, 28).padding(.bottom, 11)
                Text(TrackingLabel.elapsed(max(0, Int(now.timeIntervalSince(start)))))
                    .font(.heading(34, weight: .ultraLight)).tracking(-1.19)
                Text("Running Time").font(.timeboxBody(12)).foregroundStyle(Color.muted)
                if let end {
                    let remaining = Int(floor(end.timeIntervalSince(now)))
                    let time = TrackingLabel.runningTime(abs(remaining))
                    Text(remaining < 0 ? "\(time) over plan" : "\(time) left in plan")
                        .font(.heading(15)).foregroundStyle(Color.planned)
                }
            }
            .padding(.bottom, 16)
        }
    }

    @ViewBuilder private func linkedTask(_ task: JSON) -> some View {
        let completed = task["status"] == "completed"
        let subtasks = task["subtasks"].array
        if !subtasks.isEmpty {
            let checked = subtasks.filter { $0["checked"] == true }.count
            Text("SUBTASKS · \(checked) / \(subtasks.count)").font(.heading(11, weight: .medium))
                .tracking(2.2).foregroundStyle(Color.actual).padding(.top, 24)
            ForEach(subtasks, id: \.id) { item in
                let checked = item["checked"] == true
                Button {
                    do { try planner.check(item); problem = nil }
                    catch { problem = TrackingStore.message(error) }
                } label: {
                    HStack(spacing: 12) {
                        Image(systemName: checked ? "checkmark.square.fill" : "square").foregroundStyle(Color.actual)
                        Text(item["title"].string ?? "Subtask").strikethrough(checked)
                            .foregroundStyle(checked ? Color.muted : .ink)
                        Spacer()
                    }
                    .frame(minHeight: 52).contentShape(Rectangle())
                }
                .accessibilityValue(checked ? "Checked" : "Unchecked").disabled(completed || completing)
                Color.hairline.frame(height: 1)
            }
        }
        if !completed {
            Button("Complete Task") {
                completing = true
                Task {
                    defer { completing = false }
                    do {
                        try await store.flush()
                        guard store.current?["task_id"] == task["id"],
                              let latest = planner.tasks.first(where: { $0.id == task.id && $0["status"] != "completed" })
                        else { throw TrackingError("The linked Task changed. Review it first.") }
                        store.taskUndo = try planner.complete(latest)
                        problem = nil
                    } catch { problem = TrackingStore.message(error) }
                }
            }
            .disabled(completing || !planner.writesEnabled)
            .buttonStyle(FocusOutlineButton()).padding(.top, 16)
        }
    }
}

private struct FocusOutlineButton: ButtonStyle {
    var fullWidth = true
    @Environment(\.isEnabled) private var enabled

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.timeboxBody(14, weight: .medium))
            .foregroundStyle(Color.ink).padding(.horizontal, 24).padding(.vertical, 6)
            .frame(maxWidth: fullWidth ? .infinity : nil, minHeight: 48)
            .background(configuration.isPressed ? Color.card : .clear, in: Capsule())
            .overlay(Capsule().strokeBorder(Color.hairline))
            .contentShape(Capsule())
            .opacity(enabled ? 1 : 0.5)
    }
}
