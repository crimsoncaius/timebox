import SwiftUI
import TimeboxCore

extension View {
    func trackingSheets(store: TrackingStore, planner: PlannerStore) -> some View {
        modifier(TrackingPresentation(store: store, planner: planner))
    }
}

private struct TrackingPresentation: ViewModifier {
    let store: TrackingStore
    let planner: PlannerStore
    @Environment(\.scenePhase) private var phase

    func body(content: Content) -> some View {
        content
            .onAppear { store.planner = planner }
            .task(id: phase) {
                guard phase == .active else { return }
                while !Task.isCancelled {
                    await store.refresh()
                    do { try await Task.sleep(for: .seconds(store.hasPendingChanges ? 5 : 30)) }
                    catch { return }
                }
            }
            .sheet(item: Binding(get: { store.presentsFocus ? nil : store.panel }, set: { store.panel = $0 })) {
                TrackingSheet(panel: $0, store: store, planner: planner)
            }
            .fullScreenCover(isPresented: Binding(get: { store.presentsFocus }, set: {
                if !$0 { store.configureFocus(active: false) }
            })) {
                TrackingFocus(store: store, planner: planner)
            }
    }
}

struct TrackingSheet: View {
    let panel: TrackingPanel
    let store: TrackingStore
    let planner: PlannerStore

    var body: some View {
        NavigationStack {
            switch panel {
            case .editor, .transition, .plan:
                TrackingEditor(store: store, planner: planner, panel: panel)
            case .notes(let editor):
                TrackingNotesSheet(store: store, planner: planner, editor: editor)
            case .taskDescription(let activity):
                TrackingTaskLink(planner: planner, store: store, activity: activity, editingDescription: true)
            case .record(let plan):
                TrackingRecording(store: store, plan: plan)
            case .review:
                TrackingRecovery(store: store)
            }
        }
        .tint(Color.actual)
        .environment(\.timeZone, store.timeZone)
        .presentationDragIndicator(.visible)
    }
}

enum TrackingLabel {
    private static func name(_ item: JSON) -> String? {
        for value in [item["name"], item["task"]["title"], item["task_title"], item["title"]] {
            if let text = value.string?.trimmingCharacters(in: .whitespacesAndNewlines), !text.isEmpty { return text }
        }
        return nil
    }

    private static func meaningful(_ type: String?) -> String? {
        guard let text = type?.trimmingCharacters(in: .whitespacesAndNewlines),
              !text.isEmpty, text.lowercased() != "unspecified" else { return nil }
        return text
    }

    static func title(_ item: JSON) -> String {
        name(item) ?? meaningful(item["task_type"]["name"].string) ?? "Unnamed activity"
    }

    static func secondary(_ item: JSON) -> String? {
        name(item) == nil ? nil : meaningful(item["task_type"]["name"].string)
    }

    static func planTitle(_ plan: JSON, types: [JSON]) -> String {
        let type = plan["task_type"]["name"].string ?? types.first { $0.id == plan["task_type_id"].int }?["name"].string
        let parts = [name(plan), meaningful(type)].compactMap { $0 }
        return parts.isEmpty ? "Unnamed activity" : parts.joined(separator: " · ")
    }

    static func duration(_ interval: TimeInterval) -> String {
        let seconds = Int(max(interval, 0))
        return String(format: "%d:%02d:%02d", seconds / 3600, seconds / 60 % 60, seconds % 60)
    }

    static func runningTime(_ seconds: Int) -> String {
        let value = max(0, seconds)
        if value >= 3600 { return duration(Double(value)) }
        return String(format: "%d:%02d", value / 60, value % 60)
    }

    /// Elapsed time uses fixed 24-hour days, independent of the reporting calendar.
    static func elapsed(_ seconds: Int) -> String {
        let units = [(seconds / 86400, "day"), (seconds / 3600 % 24, "hour"),
                     (seconds / 60 % 60, "min"), (seconds % 60, "sec")]
        let parts = units.filter { $0.0 > 0 }.map { count, unit in
            "\(count) \(unit)" + (count == 1 ? "" : "s")
        }
        return parts.isEmpty ? "0 secs" : parts.joined(separator: " ")
    }
}

struct TrackingBar: View {
    let store: TrackingStore
    @Environment(\.workoutStore) private var workouts
    @Environment(\.openWorkout) private var openWorkout

    @Environment(\.dynamicTypeSize) private var typeSize

    var body: some View {
        VStack(spacing: 0) {
            Group {
                if let current = store.current {
                    running(current)
                } else {
                    HStack(spacing: 6) {
                        options
                        Button {
                            if let plan = store.currentPlan {
                                do { try store.submit(.start, fields: TrackingStore.selection(plan: plan)) }
                                catch { store.feedback = TrackingStore.message(error) }
                            } else { store.showStart() }
                        } label: {
                            HStack(spacing: 6) {
                                Image(systemName: "play").font(.system(size: 12, weight: .semibold))
                                Text("Start").font(.timeboxBody(14, weight: .medium))
                            }
                            .foregroundStyle(Color.onActual)
                            .padding(.horizontal, 16).frame(minHeight: 40)
                            .background(Color.actual, in: Capsule())
                            .frame(minHeight: 44).contentShape(Capsule())
                        }
                        .accessibilityLabel("Start tracking").accessibilityIdentifier("tracking.start")
                    }
                    .padding(.leading, 16).padding(.trailing, 10).frame(minHeight: 48)
                }
            }
            .buttonStyle(.plain)
            .background(Color.actualTint)
            .overlay(alignment: .leading) { Color.actual.frame(width: 4) }
            .clipShape(RoundedRectangle(cornerRadius: 14))
            .disabled(!store.ready)
            TrackingStatus(store: store)
        }
        .font(.timeboxBody(13.5)).tint(Color.actual)
        .padding(.horizontal, 20).padding(.vertical, 8)
    }

    private func running(_ current: JSON) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            Button { store.showEditor(current) } label: {
                HStack(alignment: .top, spacing: 12) {
                    VStack(alignment: .leading, spacing: 2) {
                        HStack(spacing: 6) {
                            Circle().frame(width: 6, height: 6)
                            Text("NOW TRACKING").font(.timeboxBody(10.5, weight: .medium)).tracking(0.95)
                        }
                        .foregroundStyle(Color.actual)
                        Text(TrackingLabel.title(current)).font(.timeboxBody(17, weight: .semibold))
                            .foregroundStyle(Color.ink).multilineTextAlignment(.leading).lineLimit(2)
                    }
                    .padding(.top, 3).frame(maxWidth: .infinity, alignment: .leading)
                    if let start = TrackingTime.parse(current["start_at"]) {
                        TimelineView(.periodic(from: .now, by: 1)) { _ in
                            let elapsed = max(0, Int(store.now.timeIntervalSince(start)))
                            Text(TrackingLabel.runningTime(elapsed))
                                .font(.timeboxBody(36, weight: .medium)).monospacedDigit()
                                .lineLimit(1).minimumScaleFactor(0.55).foregroundStyle(Color.ink)
                                .accessibilityLabel("Running Time " + TrackingLabel.elapsed(elapsed))
                        }
                    }
                }
                .frame(minHeight: 44).contentShape(Rectangle())
            }
            .accessibilityHint("Edit Current Activity and notes")
            .accessibilityIdentifier("tracking.current")
            HStack(spacing: 0) {
                TrackingSuggestion(store: store, inline: true)
                Spacer(minLength: 0)
                options
            }
            HStack(spacing: 8) {
                Button { store.showStart() } label: {
                    HStack(spacing: 6) {
                        Image(systemName: "arrow.left.arrow.right").font(.system(size: 12, weight: .semibold))
                            .frame(width: 18)
                        if !typeSize.isAccessibilitySize { Text("Switch") }
                    }
                    .frame(minHeight: 40).padding(.horizontal, 16)
                    .foregroundStyle(Color.paper).background(Color.ink, in: Capsule())
                    .frame(minHeight: 44).contentShape(Capsule())
                }
                .accessibilityLabel("Switch").accessibilityIdentifier("tracking.switch")
                Button { store.showStop() } label: {
                    HStack(spacing: 6) {
                        Image(systemName: "square").font(.system(size: 11, weight: .semibold))
                            .frame(width: 16)
                        if !typeSize.isAccessibilitySize { Text("Stop") }
                    }
                    .frame(minHeight: 40).padding(.horizontal, 16)
                    .background(Color.field, in: Capsule()).overlay(Capsule().strokeBorder(Color.muted))
                    .frame(minHeight: 44).contentShape(Capsule())
                }
                .accessibilityLabel("Stop").accessibilityIdentifier("tracking.stop")
                Spacer(minLength: 0)
                HStack(spacing: 4) {
                    roundAction("Notes", id: "tracking.notes", icon: "text.alignleft") {
                        store.showNotes(current)
                    }
                    roundAction("Focus", id: "tracking.focus", icon: "viewfinder") {
                        store.configureFocus(active: true)
                    }
                }
            }
            .foregroundStyle(Color.ink).font(.timeboxBody(14, weight: .medium))
            .lineLimit(1).minimumScaleFactor(0.8)
        }
        .padding(.leading, 16).padding(.trailing, 12).padding(.vertical, 6)
    }

    private func roundAction(_ title: String, id: String, icon: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Image(systemName: icon).font(.system(size: 14, weight: .semibold))
                .overlay { if icon == "viewfinder" { Circle().frame(width: 6, height: 6) } }
                .frame(width: 40, height: 40)
                .background(Color.field, in: Circle()).overlay(Circle().strokeBorder(Color.hairline))
                .frame(width: 44, height: 44).contentShape(Rectangle())
        }
        .accessibilityLabel(title).accessibilityIdentifier(id)
    }

    private var options: some View {
        Menu {
            if let id = store.current?.id, let workout = workouts?.snapshot.linked(id) {
                Button("Open workout", systemImage: "dumbbell") { openWorkout(workout.id) }
            }
            Button("Plan Now", systemImage: "calendar.badge.plus") { store.showPlanNow() }
                .disabled(store.snapshot["plan_now_revision"].isNull || store.hasPendingChanges)
            Button("Log time", systemImage: "clock.badge.plus") {
                let end = store.current.flatMap { TrackingTime.parse($0["start_at"]) } ?? store.now
                store.showAdd(start: end.addingTimeInterval(-1800), end: end)
            }
            if let current = store.current {
                if current["task_id"].int != nil {
                    Button("Task Description", systemImage: "doc.text") { store.panel = .taskDescription(current) }
                        .accessibilityIdentifier("tracking.taskDescription")
                }
                Button("Edit activity and notes", systemImage: "square.and.pencil") { store.showEditor(current) }
            }
            if let target = store.undoTarget {
                Button("Undo activity change", systemImage: "arrow.uturn.backward") { Task { await store.undo(target) } }
            }
            if !store.rejected.isEmpty {
                Button("Review rejected changes", systemImage: "exclamationmark.triangle") { store.showReview() }
            }
        } label: {
            if store.current == nil {
                Text("Not tracking").font(.timeboxBody(13.5))
                    .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
                    .foregroundStyle(Color.muted).contentShape(Rectangle())
            } else {
                Image(systemName: "ellipsis").font(.system(size: 14, weight: .medium))
                    .foregroundStyle(Color.muted).frame(width: 44, height: 44).contentShape(Rectangle())
            }
        }
        .accessibilityLabel("Tracking options")
        .accessibilityValue(store.current == nil ? "Not tracking" : "Recording")
        .accessibilityIdentifier("tracking.options")
    }
}

struct TrackingSuggestion: View {
    let store: TrackingStore
    var inline = false
    @Environment(\.dynamicTypeSize) private var typeSize

    var body: some View {
        if let current = store.current {
            let plan = store.currentPlan
            if inline {
                let since = TrackingTime.parse(current["start_at"]).map { "since " + clock($0) }
                let details = [TrackingLabel.secondary(current), since].compactMap { $0 }.joined(separator: " · ")
                HStack(spacing: 0) {
                    Text(details).foregroundStyle(Color.muted).truncationMode(.middle)
                    if let plan {
                        if !details.isEmpty { Text(" · ").foregroundStyle(Color.muted) }
                        if plan.id == current["planned_block_id"].int {
                            Text("matches your plan").foregroundStyle(Color.planned)
                        } else {
                            suggestion(plan, current: current)
                        }
                    }
                }
                .font(.timeboxBody(12)).lineLimit(typeSize.isAccessibilitySize ? nil : 1)
                .multilineTextAlignment(.leading)
            } else if let plan, plan.id != current["planned_block_id"].int {
                suggestion(plan, current: current)
            }
        }
    }

    private func clock(_ date: Date) -> String {
        let minutes = DayAxis(clock: ReportingClock(timeZone: store.timeZone)).minute(date)
        return String(format: "%d:%02d", minutes / 60, minutes % 60)
    }

    @ViewBuilder private func suggestion(_ plan: JSON, current: JSON) -> some View {
        let matches = current["task_type_id"] == plan["task_type_id"] && current["task_id"] == plan["task_id"]
        let name = TrackingLabel.planTitle(plan, types: store.snapshot["task_types"].array)
        let action = {
            if matches {
                do { try store.countToward(plan, current: current) }
                catch { store.feedback = TrackingStore.message(error) }
            } else { store.showStart(plan: plan) }
        }
        if inline {
            let start = TrackingTime.parse(plan["start_at"]).map { " at " + clock($0) } ?? ""
            let hint = matches ? "matches your plan · count it" : name + " planned" + start
            Button(action: action) {
                Text(hint).font(.timeboxBody(12, weight: .medium)).foregroundStyle(Color.planned)
                    .truncationMode(.middle).frame(minHeight: 44).contentShape(Rectangle())
            }
            .accessibilityLabel(matches ? "Count toward plan" : "Switch to plan")
            .accessibilityValue(name)
            .disabled(!store.ready)
        } else {
            let layout = typeSize.isAccessibilitySize || matches
                ? AnyLayout(VStackLayout(alignment: .leading, spacing: 8))
                : AnyLayout(HStackLayout(spacing: 8))
            layout {
                VStack(alignment: .leading, spacing: 2) {
                    Text("PLANNED NOW").font(.heading(11, weight: .medium)).tracking(2.2)
                        .foregroundStyle(Color.planned)
                    Text(name).font(.timeboxBody(16, weight: .medium)).foregroundStyle(Color.ink)
                    if let range = TrackingTime.interval(plan) {
                        Text(timing(range)).font(.system(.caption2, design: .monospaced)).foregroundStyle(Color.muted)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                Button(matches ? "Count toward plan" : "Switch", action: action)
                    .buttonStyle(TimeboxPrimaryButton(height: 44)).disabled(!store.ready)
                    .accessibilityLabel(matches ? "Count toward plan" : "Switch to plan")
            }
            .padding(.leading, 16).padding(.trailing, 10).padding(.vertical, 10)
            .background(Color.planSurface)
            .overlay(alignment: .leading) { Color.planned.frame(width: 4) }
            .clipShape(RoundedRectangle(cornerRadius: 12))
            .overlay { RoundedRectangle(cornerRadius: 12).strokeBorder(Color.planBorder) }
        }
    }

    private func timing(_ range: DateInterval) -> String {
        let dates = InsightDates(ReportingClock(timeZone: store.timeZone))
        let minutes = max(0, Int(range.end.timeIntervalSince(store.now) / 60))
        let left = minutes == 0 ? "0 mins" : TrackingLabel.elapsed(minutes * 60)
        return dates.label(range.start, "h:mm a") + " – " + dates.label(range.end, "h:mm a") + " · " + left + " left"
    }
}

struct TrackingStatus: View {
    let store: TrackingStore
    @Environment(\.scenePhase) private var phase

    private var showingStatus: Bool { phase == .active && store.panel == nil }

    var body: some View {
        VStack(spacing: 4) {
            if store.needsReview {
                Button("Review rejected activity changes") { store.showReview() }
            }
            if let issue = store.issue {
                HStack {
                    Text(issue).foregroundStyle(Color.muted)
                    Spacer()
                    Button("Retry") { Task { await store.refresh() } }.disabled(store.syncing)
                }
            } else if !store.ready || store.hasPendingChanges {
                Label(store.hasPendingChanges ? "Saved on iPhone" : "Syncing activity",
                      systemImage: "arrow.triangle.2.circlepath").foregroundStyle(Color.muted)
            }
            if store.availableTaskUndo != nil || store.taskProblem != nil {
                let completion = store.availableTaskUndo
                HStack {
                    if let problem = store.taskProblem { Text(problem).foregroundStyle(Color.nowLine) }
                    else { Text("Task completed") }
                    Spacer()
                    if let completion {
                        let action = store.taskProblem == nil ? "Undo" : "Retry"
                        Button(store.changingTask ? "Undoing…" : action) { Task { await store.undoTaskCompletion(completion) } }
                            .accessibilityIdentifier("tracking.undoCompletion")
                    }
                    Button("Dismiss", systemImage: "xmark") { store.dismissTaskFeedback(store.taskUndo) }
                        .labelStyle(.iconOnly)
                }
                .disabled(store.changingTask)
            }
            if let message = store.feedback {
                HStack {
                    Text(message).foregroundStyle(Color.ink)
                    Spacer()
                    if let target = store.undoTarget {
                        Button("Undo") { Task { await store.undo(target) } }
                            .accessibilityIdentifier("tracking.undo")
                    }
                }
                .task(id: showingStatus ? message : nil) {
                    guard showingStatus else { return }
                    do { try await Task.sleep(for: .seconds(6)) } catch { return }
                    if store.feedback == message { store.feedback = nil }
                }
            }
        }
        .font(.timeboxBody(13, weight: .medium))
    }
}

private struct TrackingRecovery: View {
    let store: TrackingStore
    @Environment(\.dismiss) private var dismiss
    @State private var problem: String?

    var body: some View {
        List {
            Section {
                Text("These changes couldn’t sync. Check your Day and correct the timeline before continuing.")
                Text("Marking them reviewed keeps a copy on this iPhone.")
            }
            ForEach(store.rejected, id: \.selfOperation) { command in
                Section(command["kind"].string?.capitalized ?? "Change") {
                    if let name = command["name"].string { Text(name) }
                    if let start = TrackingTime.parse(command["effective"]["at"]) {
                        LabeledContent("From") { Text(start, format: .dateTime.day().month().hour().minute()) }
                    }
                    if let end = TrackingTime.parse(command["effective"]["end"]) {
                        LabeledContent("Until") { Text(end, format: .dateTime.day().month().hour().minute()) }
                    }
                    if let note = command["note"].string { Text(note).textSelection(.enabled) }
                    DisclosureGroup("Saved command") {
                        Text(String(decoding: (try? JSONEncoder().encode(command)) ?? Data(), as: UTF8.self))
                            .font(.caption.monospaced()).textSelection(.enabled)
                    }
                }
            }
            if let problem { Text(problem).foregroundStyle(.red) }
            Button("Mark reviewed") {
                do { try store.markReviewed(); dismiss() }
                catch { problem = TrackingStore.message(error) }
            }
        }
        .navigationTitle("Rejected changes").navigationBarTitleDisplayMode(.inline)
        .toolbar { Button("Close") { dismiss() } }
    }
}

private extension JSON {
    var selfOperation: String? { self["operation_id"].string }
}

struct ActivitySyncNotice: View {
    let store: TrackingStore
    @Environment(\.scenePhase) private var phase
    @Environment(\.accessibilityVoiceOverEnabled) private var voiceOver
    private var visible: Bool { phase == .active && store.panel == nil && !voiceOver }

    var body: some View {
        if let id = store.pendingCorrection {
            TransientFeedback(
                "Time updated on another device",
                dismissLabel: "Dismiss recording update",
                onDismiss: { store.dismissCorrection(id) }
            ) {
                Image(systemName: "arrow.triangle.2.circlepath")
                    .foregroundStyle(Color.actual)
                    .padding(.trailing, 6)
                    .accessibilityHidden(true)
            }
            .padding(.horizontal, 16)
            .task(id: visible ? id : nil) {
                guard visible else { return }
                do { try await Task.sleep(for: .seconds(6)) } catch { return }
                store.dismissCorrection(id)
            }
        }
    }
}
