import FamilyControls
import SwiftUI
import TimeboxCore

struct PlannerDayView: View {
    @State private var model: DayModel
    @Environment(DayAssistant.self) private var assistant
    @Environment(AssistantSession.self) private var planningAssistant: AssistantSession?
    @Environment(\.dynamicTypeSize) private var typeSize
    @Environment(\.accessibilityVoiceOverEnabled) private var voiceOver
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Binding var date: Date
    @AppStorage("day.showWeek") private var showWeek = true
    @AppStorage("day.showTracking") private var showTracking = true
    @ObservedObject private var authorization = AuthorizationCenter.shared
    @AppStorage("day.showAppActivity") private var showAppActivity = false
    @State private var previewApps: Bool
    @AppStorage("day.showGaps") private var showGaps = true
    @AppStorage("day.listMode") private var listMode = false
    @State private var panel: Panel?
    @State private var confirmCancel = false
    @State private var todayRequest = 0
    @State private var afterDismiss: (() -> Void)?

    private enum Panel: Identifiable {
        case calendar, display, tasks, editor(DayItem?, DateInterval), appHour(DateInterval)
        var detents: Set<PresentationDetent> {
            switch self {
            case .display: [.height(520), .large]
            case .appHour: [.medium, .large]
            case .calendar, .tasks, .editor: [.large]
            }
        }
        var id: String {
            switch self {
            case .calendar: "calendar"
            case .display: "display"
            case .appHour: "appHour"
            case .tasks: "tasks"
            case .editor(let item, _): item?.id ?? "new"
            }
        }
    }

    init(planner: PlannerStore, tracking: TrackingStore, date: Binding<Date>) {
        self.init(model: DayModel(planner: planner, tracking: tracking), date: date)
    }

    init(model: DayModel, date: Binding<Date>, previewApps: Bool = false) {
        _model = State(initialValue: model)
        _date = date
        _previewApps = State(initialValue: previewApps)
    }

    private var axis: DayAxis { model.axis }
    private var dayKey: String { model.key(date) }
    private var planningGrid: Bool {
        model.planning && !listMode && !typeSize.isAccessibilitySize && !voiceOver
    }
    private var assistantSelection: [String] {
        var selected: [String] = []
        if let id = model.armed?.id, id > 0 { selected.append(String(id)) }
        if case let .editor(item?, _) = panel, item.kind == .plan, item.record.id > 0 {
            selected.append("planned_block:\(item.record.id)")
        }
        if case let .editor(row?, _, _) = model.tracking.panel, row.id > 0 {
            selected.append("actual_block:\(row.id)")
        }
        return selected
    }

    var body: some View {
        VStack(spacing: 0) {
            header
            if showWeek {
                if typeSize.isAccessibilitySize { dateNavigation }
                else { week }
            }
            if !model.loaded(date) && model.loadProblem == nil {
                ProgressView().progressViewStyle(.linear).tint(Color.planned)
                    .accessibilityLabel("Loading Day")
            }
            if showTracking && (!model.planning || planningGrid) && assistant.range == nil {
                TrackingBar(store: model.tracking)
            }
            if let error = model.loadProblem {
                HStack {
                    Text(error).lineLimit(2)
                    Spacer()
                    Button("Retry") { Task { await model.load(date, refresh: true) } }
                }
                .font(.timeboxBody(14)).padding(.horizontal).padding(.vertical, 6)
            }
            if let completion = model.completion, model.planner.canUndo(completion) {
                HStack {
                    Text("Task completed")
                    Spacer()
                    Button("Undo") { Task { await model.undoCompletion() } }
                        .accessibilityIdentifier("day.undoCompletion")
                    Button("Dismiss", systemImage: "xmark.circle") { model.completion = nil }
                        .labelStyle(.iconOnly).frame(width: 40, height: 44)
                }
                .disabled(model.saving)
                .font(.timeboxBody(15, weight: .medium)).padding(.horizontal).background(Color.planTint)
            }
            if model.planning && !planningGrid { session }
            TimelineView(.periodic(from: .now, by: 30)) { _ in
                let now = axis.clock.now
                DaySchedule(model: model, date: $date, now: now, items: model.items(date, now: now),
                            scale: $model.scale, showGaps: showGaps,
                            showApps: (showAppActivity || previewApps) && authorization.authorizationStatus.allowsAppActivity,
                            showAppHour: { panel = .appHour($0) },
                            listMode: listMode, todayRequest: todayRequest,
                            open: open, add: add, chooseTask: { panel = .tasks }, setTime: setTime)
            }
            if assistant.range != nil { DayRangeControls(model: assistant) }
            else if assistant.result != nil { DayResultControls(model: assistant) }
        }
        .background(Color.paper.ignoresSafeArea())
        .onChange(of: dayKey) { previewApps = false }
        .task(id: dayKey + axis.zone.identifier + String(model.planner.revision)) {
            if model.reconcileZone() {
                if assistant.range != nil { assistant.dismissQuestion() }
                panel = nil
            }
            await model.load(date)
        }
        .task(id: dayKey + axis.zone.identifier + String(model.planner.revision)) { await model.loadTasks(date) }
        .onChange(of: model.unavailableSelections(on: date), initial: true) { _, ids in
            model.removeUnavailable(ids)
            if case let .editor(item?, _) = panel, item.kind == .draft, ids.contains(item.record.id) {
                panel = nil
            }
        }
        .transaction { if reduceMotion { $0.disablesAnimations = true } }
        .sheet(item: $panel, onDismiss: {
            let action = afterDismiss
            afterDismiss = nil
            action?()
        }) { sheet in
            NavigationStack {
                switch sheet {
                case .calendar:
                    DatePicker("Date", selection: $date, displayedComponents: .date)
                        .datePickerStyle(.graphical).padding(.horizontal)
                        .navigationTitle("Choose date").navigationBarTitleDisplayMode(.inline)
                        .toolbar { Button("Done") { panel = nil } }
                case .display: display
                case .appHour(let hour):
                    VStack(spacing: 16) {
                        Text("\(model.planner.insightDates.label(hour.start, "EEE d MMM")) · \(axis.range(hour))")
                            .font(.timeboxBody(14, weight: .medium))
                        if authorization.authorizationStatus.allowsAppActivity {
                            ScreenTimeReport(surface: .evidence, interval: hour)
                        }
                    }
                    .padding(20)
                    .navigationTitle("App Activity").navigationBarTitleDisplayMode(.inline)
                    .toolbar { Button("Done") { panel = nil } }
                case .tasks:
                    DayTaskList(model: model, date: date, allowClear: false) { task in
                        model.armed = task
                        panel = nil
                    }
                    .toolbar { Button("Done") { panel = nil } }
                case .editor(let item, let interval):
                    DayEditor(model: model, item: item, interval: interval) { action in
                        afterDismiss = action
                        panel = nil
                    }
                }
            }
            .presentationDetents(typeSize.isAccessibilitySize ? [.large] : sheet.detents)
            .presentationDragIndicator(.visible)
        }
        .alert("Day", isPresented: Binding(get: { model.notice != nil }, set: { if !$0 { model.notice = nil } })) {
            Button("OK") { model.notice = nil }
        } message: { Text(model.notice ?? "") }
        .confirmationDialog("Discard the unsaved placements?", isPresented: $confirmCancel, titleVisibility: .visible) {
            Button("Discard placements") { model.cancel() }
        }
        .environment(\.calendar, axis.calendar)
        .environment(\.timeZone, axis.zone)
        .assistantContext(tasks: model.available(date).map { ["id": $0["id"], "label": $0["title"]] },
                          selected: assistantSelection, date: dayKey)
        .tint(.planned)
    }

    private var header: some View {
        VStack(spacing: 0) {
            HStack(spacing: 2) {
                Text("Day").font(.heading(27, weight: .ultraLight)).tracking(-1.2)
                    .accessibilityAddTraits(.isHeader).accessibilityIdentifier("timebox.title")
                Spacer(minLength: 4)
                if !showTracking && !model.planning { revealTracking }
                if planningGrid && !model.drafts.isEmpty {
                    Button("Cancel") { confirmCancel = true }
                        .font(.timeboxBody(13.5, weight: .medium)).frame(minWidth: 44, minHeight: 48)
                        .padding(.trailing, 8)
                        .disabled(model.saving).accessibilityIdentifier("day.plan")
                }
                Button {
                    if planningGrid {
                        if model.drafts.isEmpty { model.cancel() } else { savePlan() }
                    } else if model.planning {
                        if model.drafts.isEmpty { model.cancel() } else { confirmCancel = true }
                    } else { model.begin() }
                } label: {
                    HStack(spacing: 6) {
                        if planningGrid {
                            if model.saving { ProgressView().controlSize(.small).tint(Color.onAccent) }
                            else { Image(systemName: "checkmark").font(.system(size: 14, weight: .medium)) }
                        } else { TimeboxIcon(.battlePlan, size: 17) }
                        if !typeSize.isAccessibilitySize {
                            Text(planningGrid ? "Done" : "Plan").font(.timeboxBody(13.5, weight: .medium))
                        }
                    }
                    .foregroundStyle(model.planning ? Color.onAccent : Color.planned)
                    .frame(height: 36).padding(.horizontal, 12)
                    .background(model.planning ? Color.planned : Color.clear, in: Capsule())
                    .overlay(Capsule().strokeBorder(model.planning ? Color.clear : Color.planBorder))
                    .frame(minWidth: 44, minHeight: 48).contentShape(Rectangle())
                }
                .disabled(model.saving)
                .accessibilityLabel(planningGrid ? "Done" : (model.planning ? "Exit planning" : "Plan"))
                .accessibilityValue(planningGrid && !model.drafts.isEmpty ? "Save \(model.drafts.count) placement\(model.drafts.count == 1 ? "" : "s")" : "")
                .accessibilityIdentifier(planningGrid && !model.drafts.isEmpty ? "day.savePlan" : "day.plan")
                if planningGrid, let planningAssistant {
                    Button { planningAssistant.expanded.toggle() } label: {
                        Image(systemName: planningAssistant.expanded ? "xmark" : planningAssistant.sending ? "ellipsis" : "mic.fill")
                            .font(.system(size: 17, weight: .medium)).foregroundStyle(Color.onAccent)
                            .frame(width: 48, height: 48).background(Color.planned, in: Circle())
                    }
                    .padding(.leading, 6)
                    .accessibilityLabel(planningAssistant.expanded ? "Close Assistant" : "Open Assistant")
                    .accessibilityIdentifier("assistant.open")
                }
                Button { panel = .display } label: {
                    Image(systemName: "slider.horizontal.3").font(.system(size: 19, weight: .semibold))
                        .frame(width: 48, height: 48).contentShape(Circle()).foregroundStyle(Color.muted)
                }
                .accessibilityLabel("Day view").accessibilityIdentifier("day.display")
            }
            .padding(.leading, 20).padding(.trailing, 12).padding(.top, typeSize.isAccessibilitySize ? 0 : 10)

            HStack(spacing: 8) {
                Button { panel = .calendar } label: {
                    VStack(alignment: .leading, spacing: 1) {
                        Text(dayKicker)
                            .font(.timeboxBody(12))
                            .foregroundStyle(isToday ? Color.planned : Color.muted)
                        Text(dayTitle).font(.heading(23, weight: .ultraLight)).tracking(-1.04)
                    }
                    .lineLimit(1).minimumScaleFactor(0.72).dynamicTypeSize(...DynamicTypeSize.xxLarge)
                    .frame(minWidth: 44, minHeight: 48, alignment: .leading).contentShape(Rectangle())
                }
                .accessibilityIdentifier("day.pickDate")
                .accessibilityLabel("Choose date")
                .accessibilityValue(Text(date, format: .dateTime.weekday(.wide).month(.wide).day().year()))
                .accessibilityAdjustableAction { direction in
                    date = axis.shift(date, by: direction == .increment ? 1 : -1)
                }
                .accessibilityAction(named: "Previous week") { date = axis.shift(date, by: -7) }
                .accessibilityAction(named: "Next week") { date = axis.shift(date, by: 7) }
                Spacer(minLength: 0)
                Button { date = axis.clock.now; todayRequest += 1 } label: {
                    HStack(spacing: 8) {
                        Image(systemName: isToday ? "checkmark" : "calendar")
                            .font(.system(size: 14, weight: .medium)).foregroundStyle(isToday ? Color.planned : Color.onAccent)
                        if !typeSize.isAccessibilitySize {
                            Text(isToday ? "Today" : "Go to today")
                                .font(.timeboxBody(13.5, weight: .medium)).lineLimit(1)
                        }
                    }
                    .padding(.horizontal, 14).frame(minWidth: 44, minHeight: 42)
                    .foregroundStyle(isToday ? Color.ink : Color.onAccent)
                    .background(isToday ? Color.planSurface : Color.planned, in: Capsule())
                    .overlay(Capsule().strokeBorder(Color.planBorder))
                    .frame(minHeight: 48).contentShape(Capsule())
                }
                .accessibilityLabel("Today").accessibilityIdentifier("day.today")
            }
            .padding(.horizontal, 20).padding(.vertical, typeSize.isAccessibilitySize ? 1 : 12)
        }
        .buttonStyle(.plain).foregroundStyle(Color.ink)
    }

    private var isToday: Bool { axis.day(date) == axis.day(axis.clock.now) }

    private var dayKicker: String {
        let weekday = date.formatted(Date.FormatStyle(timeZone: axis.zone).weekday(.wide))
        let today = axis.day(axis.clock.now)
        switch axis.day(date) {
        case today: return weekday + " · Today"
        case axis.shift(today, by: -1): return weekday + " · Yesterday"
        case axis.shift(today, by: 1): return weekday + " · Tomorrow"
        default: return weekday
        }
    }

    private var dayTitle: String {
        let style = Date.FormatStyle(timeZone: axis.zone)
        let month = date.formatted(style.month(.wide))
        let day = axis.calendar.component(.day, from: date)
        let year = axis.calendar.component(.year, from: date)
        return "\(day) \(month)" + (year == axis.calendar.component(.year, from: axis.clock.now) ? "" : " \(year)")
    }

    private var revealTracking: some View {
        let store = model.tracking
        let attention = store.needsReview || store.issue != nil || store.hasPendingChanges
            || !store.snapshot["check_in"]["question"].isNull
        let active = store.current != nil
        return Button { showTracking = true } label: {
            Image(systemName: attention ? "exclamationmark.circle" : active ? "record.circle.fill" : "timer")
                .font(.title3).foregroundStyle(attention ? Color.nowLine : Color.actual)
                .frame(width: 44, height: 44)
        }
        .accessibilityLabel("Show Activity Tracking")
        .accessibilityValue(attention ? "Needs attention" : active ? "Recording" : "Stopped")
        .accessibilityIdentifier("day.restoreTracking")
    }

    private var dateNavigation: some View {
        HStack {
            Button { date = axis.shift(date, by: -1) } label: {
                Image(systemName: "chevron.left").frame(width: 44, height: 44).contentShape(Rectangle())
            }.accessibilityLabel("Previous day")
            Spacer()
            Text(date, format: .dateTime.weekday(.abbreviated).month(.abbreviated).day())
                .font(.headline).accessibilityAddTraits(.isHeader)
            Spacer()
            Button { date = axis.shift(date, by: 1) } label: {
                Image(systemName: "chevron.right").frame(width: 44, height: 44).contentShape(Rectangle())
            }.accessibilityLabel("Next day")
        }.padding(.horizontal, 12)
    }

    private var week: some View {
        HStack(spacing: 0) {
            ForEach(axis.week(date), id: \.self) { day in
                let selected = axis.day(date) == day
                Button { date = day } label: {
                    let today = axis.day(axis.clock.now) == day
                    VStack(spacing: 0) {
                        Text(day, format: .dateTime.weekday(.narrow))
                            .font(.timeboxBody(10.5, weight: .medium))
                        Text(day, format: .dateTime.day())
                            .font(.timeboxBody(12, weight: selected ? .medium : .regular))
                    }
                    .foregroundStyle(today ? Color.onAccent : selected ? Color.ink : Color.muted)
                    .dynamicTypeSize(...DynamicTypeSize.xLarge)
                    .frame(maxWidth: .infinity, minHeight: 44)
                    .background(today ? Color.planned : Color.clear, in: RoundedRectangle(cornerRadius: 12))
                    .overlay {
                        if selected && !today { RoundedRectangle(cornerRadius: 12).strokeBorder(Color.ink, lineWidth: 1.5) }
                    }
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityLabel(Text(day, format: .dateTime.weekday(.wide).month(.wide).day()))
                .accessibilityIdentifier("date.\(model.key(day))")
                .accessibilityAddTraits(selected ? .isSelected : [])
            }
        }
        .padding(.horizontal, 10).padding(.top, 4).padding(.bottom, 8)
        .gesture(DragGesture(minimumDistance: 30).onEnded { value in
            if let days = DayViewport.swipe(horizontal: value.translation.width,
                                             vertical: value.translation.height, editing: false) {
                date = axis.shift(date, by: days * 7)
            }
        })
    }

    private var display: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 0) {
                HStack {
                    Text("Display settings").font(.heading(27, weight: .ultraLight)).tracking(-1.2)
                        .accessibilityAddTraits(.isHeader)
                    Spacer(minLength: 0)
                    NavigationLink { displayOptions } label: {
                        Image(systemName: "ellipsis").font(.system(size: 19, weight: .medium))
                            .frame(width: 44, height: 44).contentShape(Circle())
                    }
                    .accessibilityLabel("More options").accessibilityIdentifier("day.moreOptions")
                }.padding(.bottom, 18)
                displayToggle("Week strip", icon: "calendar", value: $showWeek)
                displayToggle("Activity Tracking", icon: "play", value: $showTracking)
                displayToggle("Untracked time", icon: "clock", value: $showGaps)
                AppActivityDayToggle(preview: $previewApps)
                    .frame(minHeight: 64)
                    .overlay(alignment: .bottom) { Color.hairline.frame(height: 1) }
                Button { model.scale = 1 } label: {
                    HStack(spacing: 14) {
                        Image(systemName: "arrow.counterclockwise").frame(width: 22)
                        Text("Reset zoom")
                        Spacer(minLength: 0)
                        Text("\(model.scale.formatted(.number.precision(.fractionLength(1...2))))×")
                            .font(.timeboxBody(11)).monospacedDigit()
                    }
                    .frame(minHeight: 56).contentShape(Rectangle())
                }
                .buttonStyle(.plain).disabled(model.scale == 1)
                .accessibilityIdentifier("day.resetZoom")
                Text("Activity Tracking keeps running when hidden.")
                    .font(.timeboxBody(12)).foregroundStyle(Color.muted)
                    .padding(.top, 14).padding(.bottom, 10)
                GoogleCalendarDaySection(planner: model.planner, date: dayKey)
            }
            .font(.timeboxBody(13.5, weight: .medium)).foregroundStyle(Color.ink)
            .padding(.horizontal, 24).padding(.top, 28)
        }
        .scrollBounceBehavior(.basedOnSize)
        .safeAreaInset(edge: .bottom, spacing: 0) {
            Button { panel = nil } label: {
                Text("Done").font(.timeboxBody(14, weight: .medium))
                    .frame(maxWidth: .infinity, minHeight: 48)
                    .foregroundStyle(Color.paper).background(Color.ink, in: RoundedRectangle(cornerRadius: 14))
            }.padding(.horizontal, 24).padding(.vertical, 14).background(Color.paper)
        }
        .background(Color.paper).toolbar(.hidden, for: .navigationBar)
    }

    private var displayOptions: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                if voiceOver || typeSize.isAccessibilitySize {
                    Text("Blocks appear as a list while VoiceOver or accessibility text sizes are in use.")
                } else {
                    displayToggle("Show blocks as a list", icon: "list.bullet", value: $listMode)
                        .accessibilityIdentifier("day.showList")
                }
                VStack(spacing: 8) {
                    LabeledContent("Zoom", value: "\(model.scale.formatted(.number.precision(.fractionLength(1...2))))×")
                    Slider(value: $model.scale, in: 0.5...12, step: 0.25) { Text("Zoom") }
                        .accessibilityValue("\(model.scale.formatted(.number.precision(.fractionLength(0...2)))) times")
                }
                LabeledContent("Reporting Time Zone", value: axis.zone.identifier)
                Text("Hold a block to move it or hold an edge to resize it. Tap a block to set precise times.")
                    .font(.timeboxBody(12)).foregroundStyle(Color.muted)
                Button("Refresh Day") {
                    panel = nil
                    Task { await model.load(date, refresh: true) }
                }.frame(minHeight: 44)
            }.font(.timeboxBody(14)).padding(.horizontal, 24).padding(.vertical, 12)
        }
        .background(Color.paper)
        .navigationTitle("More options").navigationBarTitleDisplayMode(.inline)
        .toolbar(.visible, for: .navigationBar)
        .toolbar { Button("Done") { panel = nil } }
    }

    private func displayToggle(_ name: String, icon: String, value: Binding<Bool>) -> some View {
        Toggle(isOn: value) {
            HStack(spacing: 14) {
                Image(systemName: icon).font(.system(size: 17, weight: .medium))
                    .foregroundStyle(Color.muted).frame(width: 22)
                Text(name)
            }
        }
        .tint(Color.planned)
        .frame(minHeight: 64)
        .overlay(alignment: .bottom) { Color.hairline.frame(height: 1) }
    }

    private var session: some View {
        VStack(spacing: 6) {
            HStack {
                Button("Cancel", role: .cancel) {
                    if model.drafts.isEmpty { model.cancel() } else { confirmCancel = true }
                }
                Spacer()
                Button { panel = .tasks } label: { Label("Tasks", systemImage: "magnifyingglass") }
                    .accessibilityIdentifier("day.tasks")
                Spacer()
                if model.saving { ProgressView() }
                else {
                    Button("Save (\(model.drafts.count))", action: savePlan)
                        .disabled(model.drafts.isEmpty).accessibilityIdentifier("day.savePlan")
                }
            }
            .font(.timeboxBody(15, weight: .semibold)).padding(.horizontal, 16).frame(minHeight: 40)
            taskRail
        }
        .disabled(model.saving)
    }

    private var taskRail: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack {
                if let armed = model.armed {
                    Button { model.armed = nil } label: {
                        Label(DayPlanning.taskLabel(armed), systemImage: "xmark.circle.fill")
                    }.buttonStyle(.borderedProminent)
                    Button("Set time") { setTime(armed) }.buttonStyle(.bordered)
                    Text("Or tap Planned").foregroundStyle(Color.muted)
                } else {
                    ForEach(model.drafts) { draft in
                        Button { date = draft.interval.start; open(draft) } label: {
                            Label(draft.title, systemImage: "calendar.badge.clock")
                        }
                        .buttonStyle(.bordered)
                    }
                    let tasks = model.picker(date, search: "")
                    if model.taskProblem != nil {
                        Button("Retry loading Tasks") { Task { await model.loadTasks(date) } }.buttonStyle(.bordered)
                    }
                    if tasks.isEmpty {
                        Button("Search To Do Tasks") { panel = .tasks }.buttonStyle(.bordered)
                    } else {
                        ForEach(tasks, id: \.id) { task in
                            let label = DayPlanning.taskLabel(task)
                            if task["readiness_pending"] == true {
                                Text("\(label) · Saving").foregroundStyle(Color.muted)
                                    .accessibilityLabel("\(label) is saving and unavailable")
                            } else {
                                Button(label) { model.armed = task }
                                    .buttonStyle(.bordered)
                                    .draggable("timebox.day.\(task.id)")
                                    .accessibilityHint("Select a time in Planned.")
                            }
                        }
                    }
                }
            }
            .font(.timeboxBody(14, weight: .medium)).lineLimit(1).padding(.horizontal, 12)
        }
    }

    private func savePlan() {
        Task {
            do { try await model.commit() }
            catch { model.notice = DayIssue.explain(error) }
        }
    }

    private func setTime(_ task: JSON) {
        let now = axis.clock.now
        let desired = axis.day(date) == axis.day(now) ? now : axis.gridTime(480, on: date)
        guard let slot = availableSlot(desired, actual: false) else { return }
        let draft = DayItem(kind: .draft, record: task, sourceDate: dayKey, interval: slot)
        panel = .editor(draft, slot)
    }

    private func open(_ item: DayItem) {
        if item.kind == .assistant { assistant.visit(item.interval.start) }
        else if item.actual { model.tracking.showEditor(item.record) }
        else { panel = .editor(item, item.interval) }
    }

    private func availableSlot(_ instant: Date, actual: Bool) -> DateInterval? {
        let now = axis.clock.now
        let items = model.items(instant, now: now)
        let day = axis.clock.dayInterval(containing: instant)
        if actual && day.start >= now { model.notice = "Choose a past time to add an Actual Block."; return nil }
        let window = DateInterval(start: day.start, end: actual ? min(day.end, now) : day.end)
        let occupied = items.filter { $0.actual == actual }.map(\.interval)
        let grid = actual ? nil : axis
        guard let slot = DayPlanning.slot(near: instant, in: window, occupied: occupied, grid: grid)
                ?? DayPlanning.slot(near: instant, duration: 60, in: window, occupied: occupied, grid: grid) else {
            model.notice = "There is no available space on this date."
            return nil
        }
        return slot
    }

    private func add(_ instant: Date, _ actual: Bool, _ dropped: JSON?) {
        guard let slot = availableSlot(instant, actual: actual) else { return }
        if actual {
            model.tracking.showAdd(start: slot.start, end: slot.end)
        } else if model.planning, let task = dropped ?? model.armed {
            do { try model.place(task, slot) }
            catch { model.notice = DayIssue.explain(error) }
        } else if model.planning {
            panel = .tasks
        } else {
            panel = .editor(nil, slot)
        }
    }
}
