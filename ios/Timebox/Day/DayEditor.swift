import SwiftUI
import TimeboxCore

struct DayTaskList: View {
    let model: DayModel
    let date: Date
    let allowClear: Bool
    let choose: (JSON?) -> Void
    @State private var search = ""

    var body: some View {
        let query = search.trimmingCharacters(in: .whitespacesAndNewlines)
        let tasks = model.picker(date, search: query, includePlaced: allowClear)
        List {
            if allowClear { Button("No linked Task") { choose(nil) } }
            if let error = model.taskProblem {
                Section {
                    Button("Retry") { Task { await model.loadTasks(date) } }
                } footer: { Text(error) }
            }
            Section(query.isEmpty ? "Ready to Plan" : "Matching Tasks") {
                if tasks.isEmpty {
                    Text(query.isEmpty ? "Search for a To Do Task or mark a Task Active." : "No matching Tasks")
                        .foregroundStyle(Color.muted)
                }
                ForEach(tasks, id: \.id) { task in
                    let saving = task["readiness_pending"] == true
                    Button { choose(task) } label: {
                        VStack(alignment: .leading, spacing: 4) {
                            Text(DayPlanning.taskLabel(task)).foregroundStyle(Color.ink)
                            let parts = [task["project"]["name"].string, task["task_type"]["name"].string,
                                         saving ? "Saving" : nil].compactMap { $0 }
                            if !parts.isEmpty {
                                Text(parts.joined(separator: " · ")).font(.footnote).foregroundStyle(Color.muted)
                            }
                        }
                    }
                    .disabled(saving)
                    .accessibilityIdentifier("day.task.\(task.id)")
                }
            }
        }
        .navigationTitle("Tasks").navigationBarTitleDisplayMode(.inline)
        .searchable(text: $search, prompt: "Search Active and To Do")
        .task(id: model.key(date)) { await model.loadTasks(date) }
    }
}

/// A live interval summary shared by the two time editors. Keep the elapsed
/// duration separate from the wall-clock labels across a clock change.
struct BlockTimeSummary: View {
    let axis: DayAxis
    let interval: DateInterval
    let actual: Bool

    static func duration(_ length: TimeInterval, actual: Bool = false) -> String {
        let seconds = Int(length)
        if actual && seconds % 60 != 0 { return TrackingLabel.duration(length) }
        let hours = seconds / 3600, minutes = seconds % 3600 / 60
        if hours == 0 && minutes == 0 { return "<1 min" }
        return [
            hours > 0 ? "\(hours) hour\(hours == 1 ? "" : "s")" : nil,
            minutes > 0 ? "\(minutes) min\(minutes == 1 ? "" : "s")" : nil
        ].compactMap { $0 }.joined(separator: " ")
    }

    var body: some View {
        let duration = Self.duration(interval.duration, actual: actual)
        let accent: Color = actual ? .actual : .planned
        VStack(alignment: .leading, spacing: 5) {
            HStack(spacing: 7) {
                Circle().fill(accent).frame(width: 7, height: 7)
                Text(actual ? "ACTUAL BLOCK" : "PLANNED BLOCK").tracking(1.6)
            }
            .foregroundStyle(accent).font(.timeboxBody(11.5, weight: .semibold))
            ViewThatFits(in: .horizontal) {
                HStack(alignment: .firstTextBaseline) {
                    Text(axis.range(interval)).font(.heading(29)).tracking(-0.87).fixedSize()
                    Spacer(minLength: 8)
                    Text(duration).font(.timeboxBody(13.5)).foregroundStyle(Color.muted).fixedSize()
                }.fixedSize(horizontal: false, vertical: true)
                VStack(alignment: .leading, spacing: 3) {
                    Text(axis.range(interval)).font(.heading(29))
                    Text(duration).foregroundStyle(accent)
                }
            }.monospacedDigit()
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .foregroundStyle(Color.ink)
        .accessibilityElement(children: .ignore)
        .accessibilityAddTraits(.isHeader)
        .accessibilityLabel("\(actual ? "Actual" : "Planned"), \(axis.spokenRange(interval, on: interval.start))")
        .accessibilityValue(duration)
        .accessibilityIdentifier("day.intervalSummary")
    }
}

/// Related time keeps the color of its own lane inside the other lane's editor.
struct BlockLinkCard<Actions: View>: View {
    let axis: DayAxis
    let interval: DateInterval
    let actual: Bool
    let caption: String
    @ViewBuilder var actions: () -> Actions

    var body: some View {
        VStack(alignment: .leading, spacing: 3) {
            LabeledContent(caption, value: BlockTimeSummary.duration(interval.duration))
                .font(.timeboxBody(12)).foregroundStyle(Color.muted)
            Text(axis.range(interval)).font(.heading(22)).monospacedDigit()
                .accessibilityLabel(axis.spokenRange(interval, on: interval.start))
            actions().padding(.top, 6)
        }
        .buttonStyle(.plain)
        .frame(maxWidth: .infinity, alignment: .leading)
        .foregroundStyle(Color.ink)
        .padding(.leading, 17).padding(.trailing, 14).padding(.top, 11).padding(.bottom, 12)
        .background(actual ? Color.actualTint : .planTint)
        .overlay(alignment: .leading) { (actual ? Color.actual : .planned).frame(width: 3) }
        .clipShape(RoundedRectangle(cornerRadius: 14))
    }
}

struct BlockTimeField: View {
    let title: String
    @Binding var date: Date
    let axis: DayAxis
    let id: String
    var showDate = true
    var lane: TimePickerLane = .planned
    /// On an End field: the block's start, for length presets and the duration.
    var startsAt: Date? = nil
    /// On a Start field: the block's end, for the duration.
    var endsAt: Date? = nil
    @State private var picking = false

    var body: some View {
        Button {
            picking = true
        } label: {
            VStack(alignment: .leading, spacing: showDate ? 8 : 2) {
                HStack(spacing: 4) {
                    Text(title)
                    if showDate {
                        Text("·")
                        Text(date, format: .dateTime.day().month(.abbreviated))
                    }
                }.font(.timeboxBody(12)).foregroundStyle(Color.outline)
                Text(axis.label(date)).font(.heading(23)).monospacedDigit().foregroundStyle(Color.ink)
            }
            .padding(.horizontal, 13).padding(.vertical, 8)
            .frame(maxWidth: .infinity, minHeight: showDate ? 72 : 64, alignment: .leading)
            .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(Color.outlineVariant))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel(title)
        .accessibilityValue(Text("\(date, format: .dateTime.day().month(.abbreviated)), \(axis.label(date))"))
        .accessibilityIdentifier(id)
        .sheet(isPresented: $picking) {
            TimePickerDraft(TimeSelection(date, clock: axis.clock)) { $selection in
                TimeboxTimePicker(
                    kicker: (lane == .planned ? "Planned · " : "Actual · ") + title,
                    minute: $selection.minute,
                    lane: lane, subtitle: subtitle, meta: { _ in selection.isSkipped ? nil : length(selection.instant) },
                    chips: chips($selection.instant),
                    preferredStep: lane == .actual ? 1 : 5,
                    problem: { _ in selection.isSkipped ? TimePicking.skippedTime : nil },
                    onCancel: { picking = false }, onConfirm: { date = selection.instant; picking = false }
                ) {
                    VStack(alignment: .leading, spacing: 8) {
                        DatePicker("Date", selection: $selection.day, displayedComponents: .date)
                            .font(.timeboxBody(13.5))
                        TimeOccurrencePicker(title: title, value: $selection.instant, clock: axis.clock)
                        Text(axis.zone.identifier).font(.footnote).foregroundStyle(Color.muted)
                    }
                }
            }
        }
    }

    private var subtitle: String? {
        if let startsAt { return "Starts " + axis.label(startsAt) }
        if let endsAt { return "Ends " + axis.label(endsAt) }
        return nil
    }

    /// The block's length with this choice, or how long ago a recorded start was.
    private func length(_ selection: Date) -> String? {
        let minutes: Int
        if let startsAt { minutes = Int(selection.timeIntervalSince(startsAt) / 60) }
        else if let endsAt { minutes = Int(endsAt.timeIntervalSince(selection) / 60) }
        else if lane == .actual { minutes = Int(Date.now.timeIntervalSince(selection) / 60); return minutes > 0 ? "\(TrackingLabel.elapsed(minutes * 60)) ago" : nil }
        else { return nil }
        return minutes > 0 ? TrackingLabel.elapsed(minutes * 60) : nil
    }

    private func chips(_ selection: Binding<Date>) -> [TimeChip] {
        if lane == .actual {
            return axis.day(selection.wrappedValue) == axis.day(.now)
                ? TimeChip.recent(calendar: axis.calendar) { selection.wrappedValue = $0 } : []
        }
        guard let startsAt else { return [] }
        let start = axis.minute(startsAt)
        return TimePicking.plannedLengths(after: start).map { length in
            TimeChip(label: TimePicking.shortDuration(length), minute: (start + length) % 1440) {
                selection.wrappedValue = startsAt.addingTimeInterval(TimeInterval(length * 60))
            }
        }
    }
}

struct BlockTimeRow: View {
    @Binding var start: Date
    @Binding var end: Date
    let axis: DayAxis
    let prefix: String
    var showDates = true
    var lane: TimePickerLane = .planned
    @Environment(\.dynamicTypeSize) private var typeSize

    var body: some View {
        let layout = typeSize.isAccessibilitySize ? AnyLayout(VStackLayout(spacing: 10)) : AnyLayout(HStackLayout(spacing: 10))
        layout {
            BlockTimeField(title: "Start", date: $start, axis: axis, id: prefix + ".start", showDate: showDates, lane: lane, endsAt: end)
            BlockTimeField(title: "End", date: $end, axis: axis, id: prefix + ".end", showDate: showDates, lane: lane, startsAt: start)
        }
    }
}

struct BlockTextField: View {
    let label: String
    @Binding var text: String
    let lines: Int
    let id: String
    @FocusState private var focused: Bool

    init(_ label: String, text: Binding<String>, lines: Int = 1, id: String) {
        self.label = label
        _text = text
        self.lines = lines
        self.id = id
    }

    var body: some View {
        let multiline = lines > 1
        let placeholder = multiline ? "Add a note" : "Add a name"
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 6) {
                Text(label).fontWeight(.medium)
                Text("optional").foregroundStyle(Color.outline)
            }.accessibilityHidden(true)
            TextField(placeholder, text: $text, prompt: Text(placeholder).foregroundColor(.outline),
                      axis: multiline ? .vertical : .horizontal)
                .focused($focused)
                .lineLimit(lines...(multiline ? 12 : 1))
                .padding(16)
                .frame(maxWidth: .infinity, minHeight: multiline ? 32 + CGFloat(lines) * 18 : 56,
                       alignment: multiline ? .topLeading : .leading)
                .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(focused ? Color.outline : .outlineVariant))
                .contentShape(Rectangle())
                .onTapGesture { focused = true }
                .accessibilityLabel(label).accessibilityIdentifier(id)
        }
        .font(.timeboxBody(13.5)).foregroundStyle(Color.ink)
    }
}

struct BlockEditorActions: View {
    var actual = false
    let title: String
    let enabled: Bool
    let busy: Bool
    let cancel: () -> Void
    let save: () -> Void
    var saveID = "day.saveBlock"
    @Environment(\.dynamicTypeSize) private var typeSize

    var body: some View {
        let layout = typeSize.isAccessibilitySize ? AnyLayout(VStackLayout(spacing: 4)) : AnyLayout(HStackLayout(spacing: 10))
        layout {
            Button(action: cancel) {
                Text("Cancel").padding(.horizontal, 12).frame(minHeight: 48)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain).foregroundStyle(Color.muted)
            Button(action: save) {
                if busy { ProgressView() }
                else { Text(title).multilineTextAlignment(.center) }
            }
            .buttonStyle(TimeboxPrimaryButton(fullWidth: true, accent: actual ? .actual : .planned,
                                              onAccent: actual ? .onActual : .onAccent))
            .disabled(!enabled || busy).accessibilityIdentifier(saveID)
        }
        .font(.timeboxBody(14.5, weight: .medium))
        .padding(.horizontal, 22).padding(.top, 12).padding(.bottom, 16)
        .background(Color.field)
        .overlay(alignment: .top) { Color.hairline.frame(height: 1) }
    }
}

struct BlockDeleteButton: View {
    var title: String = "Delete block"
    let action: () -> Void

    var body: some View {
        Button(role: .destructive, action: action) {
            Text(title)
                .font(.timeboxBody(13.5, weight: .semibold))
                .foregroundStyle(Color.nowLine)
                .padding(.vertical, 12).frame(minHeight: 44)
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
    }
}

// Style the label inside the button so the entire row, including its chevron,
// opens the picker. The picker's own list buttons keep their regular style.
private struct BlockChoiceStyle: LabeledContentStyle {
    func makeBody(configuration: Configuration) -> some View {
        LabeledContent {
            configuration.content.foregroundStyle(Color.muted)
        } label: {
            configuration.label.foregroundStyle(Color.ink)
        }
        .labeledContentStyle(.automatic)
        .padding(.horizontal, 14).padding(.trailing, 18)
        .frame(maxWidth: .infinity, minHeight: 52)
        .background(Color.card, in: RoundedRectangle(cornerRadius: 12))
        .overlay(alignment: .trailing) {
            Image(systemName: "chevron.right").font(.system(size: 11))
                .foregroundStyle(Color.outline).padding(.trailing, 14)
                .allowsHitTesting(false).accessibilityHidden(true)
        }
        .contentShape(Rectangle())
    }
}

extension View {
    func blockChoice() -> some View {
        buttonStyle(.plain).labeledContentStyle(BlockChoiceStyle())
    }
}

struct DayEditor: View {
    let model: DayModel
    let item: DayItem?
    private let initialInterval: DateInterval
    let onTrack: (@escaping () -> Void) -> Void
    @Environment(\.dismiss) private var dismiss
    @Environment(\.openPlannerDay) private var openDay
    @State private var edge = DayItem.Drag.move
    @State private var adjusting = false
    @Environment(\.dynamicTypeSize) private var typeSize
    @State private var start: Date
    @State private var end: Date
    @State private var task: JSON?
    @State private var taskChanged = false
    @State private var typeID: Int?
    @State private var explicitType = false
    @State private var pendingPath: String?
    @State private var name: String
    @State private var note: String
    @State private var choosingTask = false
    @State private var confirmDelete = false
    @State private var confirmDiscard = false
    @State private var completing: JSON?
    @State private var problem: String?

    init(model: DayModel, item: DayItem?, interval: DateInterval, onTrack: @escaping (@escaping () -> Void) -> Void) {
        self.model = model
        self.item = item
        initialInterval = interval
        self.onTrack = onTrack
        _start = State(initialValue: interval.start)
        _end = State(initialValue: interval.end)
        let row = item?.record ?? .null
        _task = State(initialValue: row["task"].isNull ? nil : row["task"])
        _typeID = State(initialValue: row["task_type_id"].int)
        _name = State(initialValue: row["name"].string ?? "")
        _note = State(initialValue: row["note"].string ?? "")
    }

    private var axis: DayAxis { model.axis }
    private var draft: Bool { item?.kind == .draft }
    private var imported: Bool { item?.imported == true }
    private var excludeMeeting: Bool { imported && item?.record["google_calendar"]["frozen"] != true }
    private var edited: Bool {
        let original = item?.record ?? .null
        return taskChanged || typeID != original["task_type_id"].int || pendingPath != nil ||
            name != (original["name"].string ?? "") || note != (original["note"].string ?? "") ||
            start != initialInterval.start || end != initialInterval.end
    }
    private var changed: Bool { item == nil || draft || edited }
    private var inlineTaskPicker: Bool {
        item != nil && !draft && !imported && task == nil && end > start && !typeSize.isAccessibilitySize
    }

    private func googleBlock(_ item: DayItem) -> JSON {
        var row = item.record
        row["date"] = .string(item.sourceDate)
        return row
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                if let problem { Text(problem).foregroundStyle(Color.nowLine) }
                if imported, let item {
                    Text(item.title).font(.heading(20)).foregroundStyle(Color.ink)
                }
                timeSection
                if imported, let item {
                    if let raw = item.record["google_calendar"]["url"].string,
                       let url = URL(string: raw), url.scheme == "https",
                       ["calendar.google.com", "www.google.com"].contains(url.host),
                       url.user == nil, url.password == nil {
                        Link("Open in Google Calendar", destination: url)
                    }
                }
                if let item, !draft { tracking(item) }
                if draft {
                    Text(item?.title ?? "").font(.timeboxBody(16, weight: .medium))
                } else {
                    details
                    if let item, !taskChanged, let linked = model.linkedTask(item) {
                        linkedTask(linked, item: item)
                    }
                    BlockTextField("Note", text: $note, lines: 3, id: "day.note")
                }
                if let item, !draft || model.drafts.contains(where: { $0.id == item.id }) {
                    if imported {
                        GooglePlanMoveButton(planner: model.planner, block: googleBlock(item))
                    }
                    BlockDeleteButton(title: draft ? "Return Task to list" : excludeMeeting ? "Exclude from Day" : "Delete block") {
                        if draft { model.remove(item); dismiss() }
                        else { confirmDelete = true }
                    }
                }
            }
            .font(.timeboxBody(13.5))
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.horizontal, 22).padding(.top, 26).padding(.bottom, 10)
        }
        .scrollDismissesKeyboard(.interactively)
        .background(Color.field)
        .navigationTitle(draft ? "Placement" : item == nil ? "New Planned Block" : "Planned Block")
        .toolbar(.hidden, for: .navigationBar)
        .safeAreaInset(edge: .bottom, spacing: 0) {
            BlockEditorActions(title: saveTitle,
                               enabled: changed && end > start, busy: model.saving,
                               cancel: { if edited { confirmDiscard = true } else { dismiss() } },
                               save: { Task { await save() } })
        }
        .disabled(model.saving)
        .interactiveDismissDisabled(model.saving || edited)
        .alert("Discard your changes?", isPresented: $confirmDiscard) {
            Button("Discard changes") { dismiss() }
            Button("Keep editing", role: .cancel) {}
        }
        .navigationDestination(isPresented: $choosingTask) {
            DayTaskList(model: model, date: start, allowClear: true) { chosen in
                task = chosen
                taskChanged = item?.record["task_id"].int != chosen?.id
                if !explicitType && (item == nil || chosen != nil) { typeID = chosen?["task_type_id"].int }
                choosingTask = false
            }
        }
        .confirmationDialog("Complete this Task?", isPresented: Binding(get: { completing != nil },
                            set: { if !$0 { completing = nil } }), titleVisibility: .visible,
                            presenting: completing) { linked in
            Button("Complete Task") { if let item { transition(linked, item: item) } }
        } message: { _ in
            Text("This ends any current recording for the Task and removes its future plans. Recorded time stays in your history.")
        }
        .confirmationDialog(excludeMeeting ? "Exclude this meeting from Timebox? It will remain in Google Calendar." :
                                "Delete this Planned Block?", isPresented: $confirmDelete, titleVisibility: .visible) {
            Button(excludeMeeting ? "Exclude" : "Delete", role: .destructive) {
                guard let item else { return }
                Task {
                    do { try await model.delete(item); dismiss() }
                    catch { problem = DayIssue.explain(error) }
                }
            }
        }
    }

    private var saveTitle: String {
        if end <= start { return "Fix the times to save" }
        if draft { return "Done" }
        if item == nil { return "Create block" }
        return changed ? "Save changes" : "No changes"
    }

    @ViewBuilder private var timeSection: some View {
        if end > start {
            BlockTimeSummary(axis: axis, interval: DateInterval(start: start, end: end), actual: false)
        }
        let showDates = axis.day(start) != axis.day(end) || axis.day(start) != axis.day(initialInterval.start)
            || axis.day(start) != axis.day(axis.clock.now)
        if !imported { BlockTimeRow(start: $start, end: $end, axis: axis, prefix: "day", showDates: showDates) }
        if end > start {
            let interval = DateInterval(start: start, end: end)
            if let change = axis.change(interval) { Text("\(change). The duration is elapsed time.") }
            if !imported {
                HStack {
                    Button { adjusting.toggle() } label: {
                        HStack(spacing: 8) {
                            Image(systemName: "slider.horizontal.3").font(.system(size: 17))
                            Text("Move or resize").font(.timeboxBody(13.5))
                        }.frame(minHeight: 44).contentShape(Rectangle())
                    }
                    .accessibilityIdentifier("day.adjustments")
                    .accessibilityValue(adjusting ? "Expanded" : "Collapsed")
                    if inlineTaskPicker {
                        Spacer()
                        Button { choosingTask = true } label: {
                            Label("Choose a Task", systemImage: "link").labelStyle(.iconOnly)
                                .frame(width: 44, height: 44).contentShape(Rectangle())
                        }
                        .accessibilityIdentifier("day.chooseTask")
                    }
                }
                .foregroundStyle(Color.muted)
                if adjusting { adjustments(interval) }
            }
        } else { Text("Choose an end time after the start.").foregroundStyle(Color.nowLine) }
        if imported { Text("Change meeting names and times in Google Calendar.") }
        else if let item, item.kind == .plan, model.online(item) || axis.day(start) != axis.day(item.interval.start)
                    || end > axis.shift(start, by: 1) {
            Text("This change needs a connection. An overnight block is saved as one interval.")
        } else if draft { Text("Save the Plan to schedule all placements together.") }
    }

    private func linkedTask(_ linked: JSON, item: DayItem) -> some View {
        let inactive = !linked["archived_at"].isNull || !linked["deleted_at"].isNull
        let completed = linked["status"] == "completed"
        return VStack(alignment: .leading, spacing: 10) {
            if !inactive && !linked["recurring_template_id"].isNull {
                NavigationLink("Open Task") {
                    RecurringOccurrenceView(planner: model.planner, task: linked)
                }
            } else if !inactive && model.planner.tasks.contains(where: { $0.id == linked.id }) {
                NavigationLink("Open Task") {
                    TaskEditor(planner: model.planner, original: linked, project: linked["project_id"].int,
                               column: BattleColumn.of(linked))
                }
            } else if linked.id > 0 {
                NavigationLink("Task history") {
                    HistoryView(planner: model.planner, tracking: model.tracking, taskID: linked.id) { date in
                        openDay(date)
                        dismiss()
                    }
                }
            }
            if !inactive {
                Button(completed ? "Reopen Task" : "Complete Task") {
                    if completed { transition(linked, item: item) }
                    else { completing = linked }
                }
                .disabled(changed)
                .accessibilityIdentifier("day.taskCompletion")
            }
            if inactive { Text("Inactive Tasks are read-only.") }
            else if changed { Text("Save your block changes before completing or reopening the Task.") }
        }
    }

    private func transition(_ linked: JSON, item: DayItem) {
        Task {
            do { try await model.transition(linked, on: item); dismiss() }
            catch { problem = DayIssue.explain(error) }
        }
    }

    @ViewBuilder private var details: some View {
        if !imported { BlockTextField("Name", text: $name, id: "day.blockName") }
        TaskTypeField(planner: model.planner, selection: Binding(
            get: { typeID }, set: { typeID = $0; explicitType = true }
        ), suggestionFor: name.isEmpty ? task?["title"].string ?? "" : name,
                      automatic: item == nil && task == nil && !explicitType,
                      draftPath: item == nil ? $pendingPath : nil,
                      savedPath: typeID == nil && !explicitType ? item?.record["task_type"]["name"].string : nil)
            .blockChoice()
        if !inlineTaskPicker {
            Button { choosingTask = true } label: {
                LabeledContent("Task", value: task.map(DayPlanning.taskLabel) ?? "Choose a Task")
            }
            .blockChoice().accessibilityIdentifier("day.chooseTask")
        }
    }

    @ViewBuilder private func tracking(_ item: DayItem) -> some View {
        let records = model.tracking.records.filter { $0["planned_block_id"].int == item.record.id }
            .compactMap { DayItem.recording($0, now: axis.clock.now, axis: axis) }
        let recorded = records.contains { !$0.running && $0.interval == item.interval }
        if records.count > 1 {
            LabeledContent("Recorded", value: DayAxis.length(records.reduce(0) { $0 + $1.interval.duration }))
        }
        ForEach(records) { actual in
            let exact = !actual.running && actual.interval == item.interval
            BlockLinkCard(axis: axis, interval: actual.interval, actual: true,
                          caption: exact ? "Already recorded · no update needed" : "Linked Actual") {
                trackingActions(item, includeStart: exact && item.record.id > 0) {
                    Button {
                        onTrack { model.tracking.showEditor(actual.record) }
                    } label: {
                        Text(actual.running ? "Running" : "Open Actual")
                            .frame(minHeight: 44).contentShape(Rectangle())
                    }.foregroundStyle(Color.actual)
                }
            }
            .disabled(changed)
        }
        if item.record.id > 0 && !recorded && (!imported || item.interval.start < axis.clock.now) {
            let available = item.interval.start < axis.clock.now
            let interval = available ? DateInterval(start: item.interval.start, end: min(item.interval.end, axis.clock.now)) : item.interval
            let caption = records.isEmpty ? "Record from this plan" : "Record again from this plan"
            BlockLinkCard(axis: axis, interval: interval, actual: true,
                          caption: available ? caption : "Available after this block starts.") {
                trackingActions(item, includeStart: true) {
                    Button {
                        onTrack { model.tracking.showRecord(plan: item.record) }
                    } label: {
                        Text(item.interval.end > interval.end ? "Record Actual until now" : "Record as planned")
                            .padding(.horizontal, 14).frame(minHeight: 44)
                            .overlay(Capsule().strokeBorder(Color.muted))
                            .contentShape(Capsule())
                    }
                    .disabled(!available)
                }
            }
            .disabled(changed)
        }
    }

    @ViewBuilder private func trackingActions(_ item: DayItem, includeStart: Bool,
                                              @ViewBuilder action: () -> some View) -> some View {
        if includeStart {
            let begin = Button {
                onTrack { model.tracking.showStart(plan: item.record) }
            } label: {
                Text(model.tracking.current == nil ? "Start tracking" : "Switch to this block")
                    .frame(minHeight: 44).contentShape(Rectangle())
            }
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 16) { action(); begin }.fixedSize()
                VStack(alignment: .leading, spacing: 4) { action(); begin }
            }
        } else { action() }
    }

    private func adjustments(_ interval: DateInterval) -> some View {
        let selection = DayItem(kind: item?.kind ?? .plan, record: item?.record ?? [:],
                                sourceDate: model.key(start), interval: interval)
        return VStack(alignment: .leading, spacing: 10) {
            Picker("Move or resize", selection: $edge) {
                Text("Block").tag(DayItem.Drag.move)
                Text("Start").tag(DayItem.Drag.start)
                Text("End").tag(DayItem.Drag.end)
            }
            .pickerStyle(.segmented)
            .accessibilityIdentifier("day.adjust")
            let columns = typeSize.isAccessibilitySize ? 2 : 4
            LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 6), count: columns)) {
                ForEach([-5, -1, 1, 5], id: \.self) { minutes in
                    let proposal = selection.adjusted(edge, by: minutes)
                    let amount = abs(minutes) == 1 ? "1 minute" : "5 minutes"
                    Button {
                        start = proposal.start
                        end = proposal.end
                    } label: {
                        Text(minutes > 0 ? "+\(minutes) min" : "−\(abs(minutes)) min")
                            .font(.footnote.weight(.medium))
                            .frame(maxWidth: .infinity, minHeight: 44)
                            .background(Color.planTint, in: RoundedRectangle(cornerRadius: 10))
                    }
                    .buttonStyle(.borderless)
                    .disabled(proposal == interval)
                    .accessibilityLabel("\(amount) \(minutes < 0 ? "earlier" : "later")")
                    .accessibilityIdentifier("day.adjust.\(minutes)")
                }
            }
        }
        .padding(.vertical, 4)
    }

    private func save() async {
        guard start < end else { return }
        let interval = DateInterval(start: start, end: end)
        do {
            if draft, let item { try model.place(item.record, interval) }
            else {
                let old = item?.record ?? .null
                var values = DayPlanning.typeSelection(typeID, explicit: explicitType, editing: item,
                                                       linked: task != nil, types: model.planner.types,
                                                       draftPath: pendingPath)
                if taskChanged { values["task_id"] = task.map { .int($0.id) } ?? .null }
                for (key, text) in [("name", name), ("note", note)] where text != old[key].string ?? "" {
                    let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
                    values[key] = trimmed.isEmpty ? .null : .string(trimmed)
                }
                try await model.save(item, interval: interval, changes: values, task: taskChanged ? task : nil)
            }
            dismiss()
        } catch { problem = DayIssue.explain(error) }
    }
}
