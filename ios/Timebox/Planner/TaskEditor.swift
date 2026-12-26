import SwiftUI
import TimeboxCore

enum TaskDetail {
    static let unavailable = "Unavailable"

    /// A draft can outlive the Project or Task Type it chose. Keep it editable
    /// until the person picks a replacement.
    static func unavailableChoice(_ draft: JSON, projects: [JSON], types: [JSON], resolve: (Int) -> Int) -> String? {
        for (field, rows, label) in [("project_id", projects, "Project"), ("task_type_id", types, "Task Type")] {
            if let id = draft[field].int.map(resolve), !rows.contains(where: { $0.id == id }) {
                return "This \(label) is no longer available. Choose another before adding the Task."
            }
        }
        return nil
    }

    static func orderedDates(_ task: JSON, clock: ReportingClock) -> [Date] {
        let dates = InsightDates(clock)
        let today = dates.today
        let days = Set(task["planned_dates"].array.compactMap { dates.date($0.string) }).sorted()
        return days.filter { $0 >= today } + days.reversed().filter { $0 < today }
    }

    static func canTrack(_ task: JSON) -> Bool {
        task.id > 0 && task["archived_at"].isNull && task["deleted_at"].isNull &&
        !task["status"].isNull && task["status"] != "completed" && task["recurrence_kind"] != "quota_parent" &&
        (task["parent_id"].isNull || task["recurrence_kind"] == "quota_session")
    }

    /// A Session Task may be nested under a Quota Tracker outside the local Task index.
    /// Send only changed fields, checking both representations of a deadline together.
    static func occurrencePatch(_ original: JSON, draft: JSON, current: JSON) throws -> JSON {
        var editable: Set<String> = ["title", "description", "task_type_id", "importance", "urgency",
                                     "deadline_at", "deadline_date"]
        if original["recurrence_kind"] != "quota_parent" {
            editable.formUnion(["reminder_at", "status", "is_blocked", "blocking_reason", "ready_to_plan"])
        }
        let patch = draft.object.filter { editable.contains($0.key) && original[$0.key] != $0.value }
        var fields = Set(patch.keys)
        for pair in [["deadline_at", "deadline_date"], ["is_blocked", "blocking_reason"]] {
            if !fields.isDisjoint(with: pair) { fields.formUnion(pair) }
        }
        guard current.id == original.id, current["status"] != "completed",
              current["deleted_at"].isNull, current["archived_at"].isNull,
              fields.allSatisfy({ original[$0] == current[$0] }) else {
            throw DayIssue("This Task changed. Reopen it to review the latest details.")
        }
        return .object(patch)
    }
}

struct TaskDestinations: View {
    let planner: PlannerStore
    let task: JSON
    var dirty = false
    @State private var expanded = false
    @State private var selectedDay: Date?
    @State private var recording: TrackingPanel?

    var body: some View {
        let dates = TaskDetail.orderedDates(task, clock: planner.clock)
        if !dates.isEmpty {
            Section("Planned Dates") {
                ForEach(dates.prefix(expanded ? dates.count : 5), id: \.self) { date in
                    NavigationLink {
                        ReportDay(date)
                    } label: {
                        LabeledContent {
                            Text(date, format: .dateTime.month().day().year())
                        } label: {
                            let calendar = planner.clock.calendar
                            let today = calendar.startOfDay(for: planner.clock.now)
                            switch calendar.dateComponents([.day], from: today, to: date).day {
                            case 0: Text("Today").foregroundStyle(Color.planned)
                            case 1: Text("Tomorrow").foregroundStyle(Color.muted)
                            case -1: Text("Yesterday").foregroundStyle(Color.muted)
                            default: Text(date, format: .dateTime.weekday(.wide))
                            }
                        }
                    }
                    .accessibilityIdentifier("task.planned.\(planner.clock.dateKey(for: date))")
                }
                if dates.count > 5 {
                    Button(expanded ? "Show less" : "Show all (\(dates.count))") { expanded.toggle() }
                }
            }
        }
        if task.id > 0, let tracking = planner.tracking {
            if TaskDetail.canTrack(task) {
                Button("Track Task", systemImage: "play") {
                    recording = .transition(tracking.current, plan: nil, task: task, stopping: false)
                }
                .accessibilityIdentifier("task.track")
                .tint(Color.actual)
                .disabled(dirty || planner.pending(task.id) || !tracking.ready)
                .sheet(item: $recording) { TrackingSheet(panel: $0, store: tracking, planner: planner) }
            }
            NavigationLink("Task history") {
                HistoryView(planner: planner, tracking: tracking, taskID: task.id) { selectedDay = $0 }
                    .toolbar(.visible, for: .navigationBar)
                    .navigationDestination(item: $selectedDay) { ReportDay($0) }
            }
            .accessibilityIdentifier("task.history")
            .disabled(dirty || planner.pending(task.id))
        }
    }
}

struct TaskEditor: View {
    let planner: PlannerStore
    let original: JSON?
    let project: Int?
    let column: BattleColumn
    var editingOccurrence = false
    var toggleCompletion: ((JSON) -> Void)?
    private enum Field { case title, description, subtask }
    @FocusState private var focus: Field?
    @State private var expanded = false
    @State private var sheetExpanded = false
    @Environment(\.dismiss) private var dismiss
    @Environment(\.dynamicTypeSize) private var typeSize
    @Environment(\.verticalSizeClass) private var heightClass
    @State private var saving = false
    @State private var draft: JSON = [:]
    @State private var loaded = false
    @State private var defaultDue = Date.now
    @State private var editedDeadline: TaskDeadlineDraft?
    @State private var editingDeadline = false
    @State private var subtask = ""
    @State private var pendingSubtasks = ""
    @State private var showingDraftSubtask = false
    @State private var draftSubtaskIndex: Int?
    @State private var pendingPath: String?
    @State private var inferredType: InferredTaskType?
    @State private var typeCleared = false
    @State private var converted = false
    @State private var finished = false
    @State private var draftError: String?
    @State private var discard = false
    @State private var initialDraft: JSON = .null
    @State private var editingChild: JSON?
    @State private var childName = ""
    @State private var message: String?
    @State private var removed: String?

    private var current: JSON? {
        guard let original else { return nil }
        return planner.tasks.first { $0.id == planner.resolved(original.id) }
    }
    private var completed: Bool { original?["status"] == "completed" }
    private var blocked: Bool { draft["is_blocked"] == true }
    private var trimmedChild: String { childName.trimmingCharacters(in: .whitespacesAndNewlines) }
    // Re-render an untouched instant in the current Reporting Time Zone. A date-only
    // deadline and an explicit picker choice keep the civil day the person selected.
    private var deadline: TaskDeadlineDraft {
        editedDeadline ?? TaskDeadlineDraft(initialDraft, clock: planner.clock, defaultDue: defaultDue)
    }
    private var deadlineChanges: JSON? {
        guard let editedDeadline else { return [:] }
        return editedDeadline.changes(from: initialDraft, in: planner.clock)
    }
    private let skippedTime = "That time doesn’t exist on this date. Choose another time."
    private var dirty: Bool {
        loaded && !completed && (draft != initialDraft || typeCleared || deadlineChanges != [:] ||
            pendingPath != nil || !pendingSubtasks.isEmpty || !subtask.isEmpty)
    }
    private var childTitles: [String] {
        pendingSubtasks.split(whereSeparator: \.isNewline)
            .map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
    }
    private var selectedSubtask: String? {
        guard let index = draftSubtaskIndex, childTitles.indices.contains(index) else { return nil }
        return childTitles[index]
    }
    private var localDraft: NewTaskDraft? {
        guard original == nil, !finished, dirty else { return nil }
        // Keep unfinished text separate so only confirmed Subtasks can be saved
        // with the Task or copied to the Checklist Items of a new series.
        let input = showingDraftSubtask && subtask != (selectedSubtask ?? "") ? subtask : nil
        return NewTaskDraft(original: initialDraft, fields: draft, subtasks: pendingSubtasks,
                            typePath: pendingPath, deadline: editedDeadline, subtaskInput: input,
                            subtaskIndex: input == nil ? nil : draftSubtaskIndex)
    }
    private var recurringSeed: JSON {
        var seed = draft.merging(["checklist_items": .array(childTitles.map { ["title": .string($0)] })])
        if let pendingPath { seed["task_type_path"] = .string(pendingPath) }
        return seed
    }

    // The short sheet fits the title and five rows. A disclosure, a longer draft
    // or an accessibility size needs the full height, with actions above the keyboard.
    private static let newTaskHeight = PresentationDetent.height(586)
    private var compact: Bool {
        !expanded && !blocked && deadlineChanges != nil && draftError == nil &&
            typeSize <= .large && heightClass != .compact
    }
    private var sheetHeight: Binding<PresentationDetent> {
        Binding(get: { compact && !sheetExpanded ? Self.newTaskHeight : .large },
                set: { sheetExpanded = $0 == .large })
    }

    var body: some View {
        if original == nil && planner.unreadableDraft {
            ContentUnavailableView {
                Label("Couldn’t read the saved Task draft", systemImage: "lock")
            } description: {
                Text(draftError ?? "Reopen Timebox to try again. You can also discard the draft on this iPhone.")
            } actions: {
                Button("Close") { dismiss() }
                Button("Discard draft", role: .destructive) { discard = true }
            }
            .confirmationDialog("Discard this iPhone’s saved Task draft?", isPresented: $discard, titleVisibility: .visible) {
                Button("Discard draft", action: discardAndClose)
            }
        } else if original == nil {
            editor
                .presentationDetents(compact ? [Self.newTaskHeight, .large] : [.large], selection: sheetHeight)
                .onChange(of: focus) { _, field in if field != nil { sheetExpanded = true } }
                .sheet(isPresented: $showingDraftSubtask, onDismiss: {
                    subtask = ""
                    draftSubtaskIndex = nil
                }) {
                    DraftSubtaskSheet(input: $subtask, original: selectedSubtask, count: childTitles.count,
                                      save: saveDraftSubtask)
                }
        } else { editor }
    }

    private var editor: some View {
        VStack(spacing: 0) {
            Text(original == nil ? "New task" : "Task details")
                .font(.heading(27, weight: .ultraLight)).tracking(-1.2)
                .foregroundStyle(Color.ink).accessibilityAddTraits(.isHeader)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.horizontal, 20)
                .padding(.top, typeSize.isAccessibilitySize || heightClass == .compact ? 26 : original == nil ? 40 : 46)
                .padding(.bottom, 8)
            List {
                if let draftError {
                    Text(draftError).foregroundStyle(Color.nowLine)
                    Button("Retry saving draft") { persistDraft() }
                }
                VStack(alignment: .leading, spacing: 12) {
                    titleField
                    if completed {
                        Text("Completed tasks are frozen. Reopen to edit.").foregroundStyle(Color.muted)
                    }
                    fields.disabled(completed)
                }
                .buttonStyle(.plain)
                .listRowInsets(EdgeInsets(top: 0, leading: 20, bottom: 12, trailing: 20))
                .listRowSeparator(.hidden)
                .listRowBackground(Color.clear)
                if original == nil {
                    if expanded {
                        draftSubtasks
                        let repeatHint = "Start a series with this title, description, Task Type and priorities. Subtasks need a schedule."
                        NavigationLink {
                            RecurringEditor(planner: planner, prefill: recurringSeed) {
                                converted = true
                                persistDraft()
                            }
                        } label: {
                            VStack(alignment: .leading, spacing: 3) {
                                Text("Repeat").foregroundStyle(Color.ink)
                                Text(repeatHint)
                                    .font(.timeboxBody(12)).foregroundStyle(Color.muted)
                            }
                            .padding(.vertical, 10)
                        }
                        .accessibilityLabel("Repeat")
                        .accessibilityHint(repeatHint)
                        .listRowSeparator(.hidden)
                        .listRowInsets(EdgeInsets(top: 0, leading: 34, bottom: 0, trailing: 34))
                        .listRowBackground(RoundedRectangle(cornerRadius: 12).fill(Color.card).padding(.horizontal, 20))
                    }
                } else if !editingOccurrence, let current {
                    subtasks(current)
                    TaskDestinations(planner: planner, task: current, dirty: dirty)
                    if let id = current["recurring_template_id"].int {
                        NavigationLink("Recurring Task Series") {
                            RecurringEditor(planner: planner, id: id)
                        }
                    }
                }
            }
            .listStyle(.plain)
            .textCase(nil)
            .listSectionSpacing(8)
            .scrollDismissesKeyboard(.interactively)
            .scrollContentBackground(.hidden)
            footer
        }
        .font(.timeboxBody(13.5))
        .background(Color.raised)
        .navigationTitle(original == nil ? "New Task" : "Task")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar(.hidden, for: .navigationBar)
        .presentationDragIndicator(.visible)
        .onAppear {
            if converted { discardAndClose() }
            else if !loaded { load() }
        }
        .onChange(of: localDraft) { _, _ in if !finished { persistDraft() } }
        .sheet(isPresented: $editingDeadline) {
            DeadlineEditor(selection: deadline, clock: planner.clock) { selection in
                editedDeadline = selection.changes(from: initialDraft, in: planner.clock) == [:] ? nil : selection
            }
        }
        .disabled(saving)
        .interactiveDismissDisabled(dirty || saving || draftError != nil)
        .confirmationDialog(original == nil ? "Discard new task?" : "Discard unsaved changes?", isPresented: $discard, titleVisibility: .visible) {
            Button(original == nil ? "Discard task" : "Discard changes", action: discardAndClose)
            Button("Keep editing", role: .cancel) {}
        } message: {
            Text(original == nil ? "This task has not been created." : "Other saved changes are kept.")
        }
        .alert("Edit Subtask", isPresented: Binding(get: { editingChild != nil }, set: { if !$0 { editingChild = nil } }),
               presenting: editingChild) { child in
            TextField("Title", text: $childName)
            Button("Save") { perform { try planner.edit(child, changes: ["title": .string(trimmedChild)]) } }
                .disabled(!(1...500).contains(trimmedChild.unicodeScalars.count) || trimmedChild == child["title"].string)
            Button("Cancel", role: .cancel) {}
        } message: { _ in
            if trimmedChild.unicodeScalars.count > 500 { Text("Use at most 500 characters.") }
        }
        .alert("Couldn’t save changes", isPresented: Binding(
            get: { message != nil }, set: { if !$0 { message = nil } }), presenting: message) { _ in
                Button("OK", role: .cancel) {}
        } message: { Text($0) }
    }

    private var titleField: some View {
        HStack(spacing: 0) {
            if let current, let toggleCompletion, current["recurrence_kind"] != "quota_parent" {
                Button {
                    dismiss()
                    toggleCompletion(current)
                } label: {
                    Image(systemName: completed ? "checkmark.circle" : "circle")
                        .font(.system(size: 22, weight: .medium))
                        .foregroundStyle(completed ? Color.actual : Color.muted)
                        .frame(width: 48, height: 52).contentShape(Rectangle())
                }
                .accessibilityLabel(completed ? "Reopen task" : "Complete task")
                .disabled(dirty || completed != (current["status"] == "completed"))
            }
            if original == nil {
                VStack(alignment: .leading, spacing: 6) {
                    Text("Task name").font(.timeboxBody(13.5, weight: .medium)).foregroundStyle(Color.ink)
                        .accessibilityHidden(true)
                    TextField("What needs doing?", text: text("title"),
                              prompt: Text("What needs doing?").foregroundStyle(Color.outline))
                        .focused($focus, equals: .title)
                        .foregroundStyle(Color.ink).padding(.horizontal, 16)
                        .frame(maxWidth: .infinity, minHeight: 56)
                        .overlay {
                            RoundedRectangle(cornerRadius: 12)
                                .strokeBorder(focus == .title ? Color.outline : .outlineVariant,
                                              lineWidth: focus == .title ? 2 : 1)
                                .allowsHitTesting(false)
                        }
                        .contentShape(Rectangle()).onTapGesture { focus = .title }
                        .accessibilityIdentifier("task.title").accessibilityLabel("Task title")
                }
            } else {
                TextField("What needs doing?", text: text("title"))
                    .accessibilityIdentifier("task.title")
                    .accessibilityLabel("Task title")
                    .focused($focus, equals: .title)
                    .taskField()
                    .onTapGesture { focus = .title }
                    .disabled(completed)
            }
        }
    }

    @ViewBuilder private var fields: some View {
        if draft["recurring_template_id"].isNull {
            fieldMenu("Project", value: projectLabel) {
                Picker("Project", selection: identifier("project_id")) {
                    Text("Admin").tag(nil as Int?)
                    ForEach(planner.projects, id: \.id) { Text($0["name"].string ?? "").tag(Optional($0.id)) }
                }
            }
        }
        Button { editingDeadline = true } label: {
            LabeledContent("Deadline", value: deadlineLabel)
                .labeledContentStyle(TaskFieldLabelStyle())
        }
        .accessibilityLabel("Deadline")
        .accessibilityValue(deadlineLabel)
        if deadlineChanges == nil {
            Text(skippedTime).foregroundStyle(Color.nowLine)
        }
        if draft["recurrence_kind"] != "quota_parent" {
            fieldMenu("Status", value: statusLabel) {
                Picker("Status", selection: text("status")) {
                    Text("To Do").tag("open")
                    Text("Active").tag("in_progress")
                }
                Button(blocked ? "Unblock task" : "Block task") {
                    draft["is_blocked"] = .bool(!blocked)
                    if !blocked { draft["blocking_reason"] = .null }
                }
            }
            if blocked {
                TextField("What’s blocking this Task?", text: text("blocking_reason"), axis: .vertical)
                    .taskField(disclosure: false)
            }
            if !completed && !draft["recurrence_kind"].isNull {
                Toggle("Ready to Plan", isOn: flag("ready_to_plan")).disabled(blocked)
            }
        }
        TaskTypeField(planner: planner, selection: typeSelection, suggestionFor: draft["title"].string ?? "",
                      automatic: original == nil && draft.object["task_type_id"] == nil,
                      draftPath: original == nil ? $pendingPath : nil,
                      savedPath: typeCleared ? nil : draft["task_type_path"].string,
                      inferred: original == nil ? $inferredType : nil, allowUnset: true, unsetLabel: "Unset")
            .labeledContentStyle(TaskFieldLabelStyle())
        if original == nil && !expanded {
            Button { expanded = true } label: {
                VStack(alignment: .leading, spacing: 2) {
                    Text("More details")
                    Text("Description · Priorities · Subtasks").font(.timeboxBody(12)).foregroundStyle(Color.muted)
                }
                .taskField()
            }
            .accessibilityIdentifier("task.moreDetails")
            .accessibilityHint("Show description, priorities, Subtasks and Repeat.")
        } else {
            TextField("Description", text: text("description"), prompt: Text("Description").foregroundStyle(Color.ink), axis: .vertical)
                .lineLimit(1...10)
                .accessibilityIdentifier("task.description").accessibilityLabel("Task description")
                .focused($focus, equals: .description)
                .taskField()
                .onTapGesture { focus = .description }
            priority("Importance", "importance")
            priority("Urgency", "urgency")
            if draft["recurrence_kind"] != "quota_parent" && !completed {
                Toggle("Reminder", isOn: Binding(get: { !draft["reminder_at"].isNull }, set: { on in
                    draft["reminder_at"] = on ? TrackingTime.stamp(Date().addingTimeInterval(3600)) : .null
                }))
                if let reminder = TrackingTime.parse(draft["reminder_at"]) {
                    DatePicker("Remind me",selection: Binding(get: { reminder }, set: { draft["reminder_at"] = TrackingTime.stamp($0) }))
                    if draft["reminder_at"] == initialDraft["reminder_at"] {
                        Text(!draft["reminder_delivered_at"].isNull ? "Delivered" :
                            !draft["reminder_skipped_at"].isNull || reminder.addingTimeInterval(1800) < Date() ? "Missed" : "Pending")
                            .font(.footnote).foregroundStyle(Color.muted)
                    }
                }
            }
        }
    }

    private var projectLabel: String {
        guard let id = identifier("project_id").wrappedValue else { return "Admin" }
        return planner.projects.first { $0.id == id }?["name"].string ?? TaskDetail.unavailable
    }

    private var typeSelection: Binding<Int?> {
        let selection = identifier("task_type_id")
        return Binding(get: { selection.wrappedValue }, set: { id in
            selection.wrappedValue = id
            // Only a Task's own pending classification can fill an empty type later.
            typeCleared = id == nil && original != nil && !editingOccurrence && draft["recurring_template_id"].isNull
        })
    }

    private var deadlineLabel: String {
        guard deadline.mode != .none else { return "Add deadline" }
        let day = deadline.day.label("EEE d MMM")
        return deadline.mode == .date ? day : "\(day) · \(TimePicking.label(deadline.minute))"
    }

    private var statusLabel: String {
        if completed { return "Done" }
        let status = draft["status"] == "in_progress" ? "Active" : "To Do"
        return blocked ? "\(status) · Blocked" : status
    }

    private func fieldMenu<Content: View>(_ label: String, value: String, @ViewBuilder menu: () -> Content) -> some View {
        Menu {
            menu()
        } label: {
            LabeledContent(label, value: value)
                .labeledContentStyle(TaskFieldLabelStyle())
        }
        .menuIndicator(.hidden)
        .accessibilityLabel(label)
        .accessibilityValue(value)
    }

    @ViewBuilder private var footer: some View {
        let enabled = !(draft["title"].string ?? "").trimmingCharacters(in: .whitespacesAndNewlines).isEmpty &&
            deadlineChanges != nil && (editingOccurrence ? dirty : planner.writesEnabled)
        if original != nil && !dirty {
            Button(action: discardAndClose) {
                Text("Close").font(.timeboxBody(14, weight: .medium))
                    .padding(.vertical, 8).frame(maxWidth: .infinity, minHeight: 48)
                    .foregroundStyle(Color.ink).overlay(Capsule().strokeBorder(Color.muted))
                    .contentShape(Capsule())
            }
            .buttonStyle(.plain).padding(.horizontal, 22).padding(.vertical, 12)
            .accessibilityIdentifier("task.close")
        } else {
            BlockEditorActions(title: original == nil ? "Add task" : "Save", enabled: enabled, busy: saving,
                               cancel: { if dirty { discard = true } else { discardAndClose() } },
                               save: save, saveID: "task.save")
        }
    }

    private func persistDraft() {
        guard original == nil, loaded, !finished else { return }
        do {
            let value = converted ? nil : localDraft
            if value != planner.taskDraft { try planner.persistTaskDraft(value) }
            draftError = nil
        } catch {
            draftError = "Couldn’t save the current draft on this iPhone. Keep this editor open and retry."
        }
    }

    private func discardAndClose() {
        do {
            if original == nil { try planner.persistTaskDraft(nil) }
            finished = true
            dismiss()
        } catch {
            draftError = "Couldn’t clear the saved Task draft. Try again before closing."
        }
    }

    private func load() {
        loaded = true
        if original == nil, let saved = planner.taskDraft {
            initialDraft = saved.original
            draft = saved.fields
            pendingSubtasks = saved.subtasks
            if let input = saved.subtaskInput {
                subtask = input
                // An invalid index must never overwrite another draft row.
                draftSubtaskIndex = saved.subtaskIndex.flatMap { childTitles.indices.contains($0) ? $0 : nil }
                showingDraftSubtask = true
            }
            expanded = showingDraftSubtask || !pendingSubtasks.isEmpty || !(draft["description"].string ?? "").isEmpty ||
                draft["urgency"].string != nil || draft["importance"].string != nil
            pendingPath = saved.typePath
            editedDeadline = saved.restoredDeadline(in: planner.clock)
            return
        }
        draft = original ?? (column == .completed ? BattleColumn.todo : column).changes
        if original == nil, let project, project != 0 { draft["project_id"] = .int(project) }
        initialDraft = draft
    }

    private func save() {
        perform {
            var fields = ["title", "description", "project_id", "is_blocked", "blocking_reason", "status",
                          "urgency", "importance", "reminder_at"]
            if !draft["recurrence_kind"].isNull { fields.append("ready_to_plan") }
            if pendingPath == nil && draft.object["task_type_id"] != nil { fields.append("task_type_id") }
            guard let deadlineChanges else { message = skippedTime; return }
            var values = draft.fields(fields).merging(deadlineChanges)
            if let pendingPath { values["task_type_path"] = .string(pendingPath) }
            let title = (draft["title"].string ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            guard (1...500).contains(title.unicodeScalars.count) else {
                message = "Use 1 to 500 characters for the Task title."
                return
            }
            values["title"] = .string(title)
            if values["description"].isNull { values["description"] = "" }
            if let reason = values["blocking_reason"].string {
                let clean = reason.trimmingCharacters(in: .whitespacesAndNewlines)
                guard clean.unicodeScalars.count <= 1000 else {
                    message = "Use at most 1,000 characters for the blocking reason."
                    return
                }
                values["blocking_reason"] = clean.isEmpty ? .null : .string(clean)
            }
            if editingOccurrence {
                saveOccurrence(values)
                return
            } else if let original {
                guard subtask.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
                    message = "Add the Subtask or clear its title before saving."
                    return
                }
                try planner.edit(original, changes: values, clearingType: typeCleared)
            } else {
                if let problem = TaskDetail.unavailableChoice(values, projects: planner.projects, types: planner.types,
                                                              resolve: planner.resolved) {
                    message = problem
                    return
                }
                if pendingPath == nil && values.object["task_type_id"] == nil, let inferredType {
                    values = values.merging(inferredType.fields(title: title, types: planner.types))
                }
                guard childTitles.allSatisfy({ $0.unicodeScalars.count <= 500 }) else {
                    message = "Use at most 500 characters per Subtask."
                    return
                }
                try planner.createTask(values, subtasks: childTitles)
                finished = true
            }
            dismiss()
        }
    }

    private func saveOccurrence(_ values: JSON) {
        guard !saving, initialDraft.id > 0 else { return }
        saving = true
        Task {
            defer { saving = false }
            do {
                try await planner.flush()
                var resolved = values
                if let type = values["task_type_id"].int {
                    let id = planner.resolved(type)
                    guard id > 0 else { throw PlannerFailure.waiting }
                    resolved["task_type_id"] = .int(id)
                }
                let path = "tasks/\(initialDraft.id)"
                let current = try await planner.request(.get, path)
                let patch = try TaskDetail.occurrencePatch(initialDraft, draft: resolved, current: current)
                if !patch.object.isEmpty { try await planner.request(.patch, path, body: patch) }
                dismiss()
            } catch { message = DayIssue.explain(error) }
        }
    }

    private func text(_ key: String) -> Binding<String> {
        Binding(get: { draft[key].string ?? "" }, set: { draft[key] = .string($0) })
    }
    private func flag(_ key: String) -> Binding<Bool> {
        Binding(get: { draft[key] == true }, set: { draft[key] = .bool($0) })
    }
    private func identifier(_ key: String) -> Binding<Int?> {
        Binding(get: { draft[key].int.map(planner.resolved) }, set: { draft[key] = $0.map(JSON.int) ?? .null })
    }
    private func priority(_ label: String, _ key: String) -> some View {
        fieldMenu(label, value: draft[key].string?.capitalized ?? "Not set") {
            Picker(label, selection: Binding(get: { draft[key].string }, set: { draft[key] = $0.map(JSON.string) ?? .null })) {
                Text("Not set").tag(nil as String?)
                ForEach(["low", "medium", "high"], id: \.self) { Text($0.capitalized).tag(Optional($0)) }
            }
        }
    }

    private var draftSubtasks: some View {
        let titles = childTitles
        return VStack(alignment: .leading, spacing: 0) {
            Text("Subtasks").font(.timeboxBody(13.5, weight: .medium))
                .frame(minHeight: 28).accessibilityAddTraits(.isHeader)
            ForEach(titles.indices, id: \.self) { index in
                let title = titles[index]
                HStack {
                    Button {
                        focus = nil
                        draftSubtaskIndex = index
                        subtask = title
                        showingDraftSubtask = true
                    } label: {
                        Text(title).multilineTextAlignment(.leading)
                            .frame(maxWidth: .infinity, minHeight: 48, alignment: .leading).contentShape(Rectangle())
                    }
                    .accessibilityHint("Edit subtask")
                    .accessibilityIdentifier("task.editSubtask.\(index)")
                    Button {
                        var updated = childTitles
                        guard updated.indices.contains(index), updated[index] == title else { return }
                        updated.remove(at: index)
                        pendingSubtasks = updated.joined(separator: "\n")
                    } label: {
                        Image(systemName: "xmark").font(.system(size: 17))
                            .frame(width: 48, height: 48).contentShape(Rectangle())
                    }
                    .accessibilityLabel("Remove \(title)")
                    .accessibilityIdentifier("task.removeSubtask.\(index)")
                }
            }
            Button {
                focus = nil
                draftSubtaskIndex = nil
                subtask = ""
                showingDraftSubtask = true
            } label: {
                HStack(spacing: 0) {
                    Image(systemName: "plus").font(.system(size: 18, weight: .semibold))
                        .frame(width: 46).accessibilityHidden(true)
                    Text("Add subtask").font(.timeboxBody(14, weight: .semibold))
                }
                .frame(minHeight: 48).foregroundStyle(Color.muted).contentShape(Rectangle())
            }
            .accessibilityIdentifier("task.addSubtask")
        }
        .buttonStyle(.plain).foregroundStyle(Color.ink)
        .listRowInsets(EdgeInsets(top: 0, leading: 20, bottom: 12, trailing: 20))
        .listRowSeparator(.hidden).listRowBackground(Color.clear)
    }

    private func saveDraftSubtask(_ title: String) {
        var titles = childTitles
        if let index = draftSubtaskIndex {
            guard titles.indices.contains(index) else { return }
            titles[index] = title
            showingDraftSubtask = false
        } else {
            titles.append(title)
        }
        pendingSubtasks = titles.joined(separator: "\n")
        subtask = ""
    }

    private func subtasks(_ task: JSON) -> some View {
        let children = task["subtasks"].array
        return Section {
            ForEach(children, id: \.id) { row in
                let title = row["title"].string ?? ""
                let resolved = row["effectively_resolved"] == true
                HStack {
                    Button {
                        perform { try planner.check(row) }
                    } label: {
                        Image(systemName: resolved ? "checkmark.circle.fill" : "circle")
                            .font(.title2).foregroundStyle(resolved ? Color.actual : Color.muted)
                            .frame(minWidth: 44, minHeight: 44).contentShape(Rectangle())
                    }
                    .buttonStyle(.borderless)
                    .accessibilityLabel(row["checked"] == true ? "Uncheck" : "Check")
                    .accessibilityValue(title)
                    Button { childName = title; editingChild = row } label: {
                        Text(title).font(.timeboxBody()).strikethrough(resolved)
                            .foregroundStyle(resolved ? Color.muted : Color.ink)
                            .multilineTextAlignment(.leading).fixedSize(horizontal: false, vertical: true)
                            .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading).contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .accessibilityHint("Edit Subtask")
                }
                .swipeActions(allowsFullSwipe: false) {
                    Button("Trash", role: .destructive) { perform { removed = try planner.trash(row) } }
                }
            }
            if let removed {
                Button("Undo removal") { perform { try planner.undo(removed); self.removed = nil } }
            }
            if !completed {
                HStack(spacing: 2) {
                    Image(systemName: "plus").font(.system(size: 18, weight: .semibold))
                        .frame(width: 44, height: 48).foregroundStyle(Color.muted)
                        .accessibilityHidden(true)
                    TextField("Add Subtask", text: $subtask, prompt: Text("Add subtask").foregroundStyle(Color.muted))
                        .font(.timeboxBody(14, weight: .semibold))
                        .focused($focus, equals: .subtask)
                        .accessibilityIdentifier("task.addSubtask")
                        .submitLabel(.done)
                        .onSubmit { addSubtask(to: task) }
                    if !subtask.isEmpty {
                        Button { addSubtask(to: task) } label: {
                            Text("Add").frame(minWidth: 44, minHeight: 44).contentShape(Rectangle())
                        }
                        .buttonStyle(.borderless)
                        .disabled(subtask.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                    }
                }
                .contentShape(Rectangle())
                .onTapGesture { focus = .subtask }
                .listRowSeparator(.hidden)
                .listRowInsets(EdgeInsets(top: 0, leading: 20, bottom: 0, trailing: 20))
                .listRowBackground(Color.clear)
            }
        } header: {
            HStack {
                Text("Subtasks")
                Spacer()
                if !children.isEmpty {
                    Text("\(children.filter { $0["checked"] == true }.count)/\(children.count)").monospacedDigit()
                }
            }.font(.timeboxBody(13.5)).foregroundStyle(Color.ink)
        } footer: {
            if !completed && (!children.isEmpty || focus == .subtask) { Text("Subtask changes save immediately.") }
        }.disabled(completed)
    }

    private func addSubtask(to task: JSON) {
        let value = subtask.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !value.isEmpty else { return }
        guard value.unicodeScalars.count <= 500 else {
            message = "Use at most 500 characters for a Subtask."
            return
        }
        perform {
            try planner.submit(["kind": "create", "values": ["title": .string(value), "parent_id": task["id"]]])
            subtask = ""
        }
    }

    private func perform(_ action: () throws -> Void) {
        do { message = nil; try action() } catch { message = error.localizedDescription }
    }
}

private struct DraftSubtaskSheet: View {
    @Binding var input: String
    let original: String?
    let count: Int
    let save: (String) -> Void
    @Environment(\.dismiss) private var dismiss
    @Environment(\.dynamicTypeSize) private var typeSize
    @State private var discard = false
    @FocusState private var focused: Bool

    private var title: String { input.trimmingCharacters(in: .whitespacesAndNewlines) }
    private var changed: Bool { title != (original ?? "") }
    private var error: String? {
        if title.unicodeScalars.count > 500 { return "Use at most 500 characters." }
        if title.contains(where: \.isNewline) { return "Add one subtask at a time." }
        return nil
    }
    private var enabled: Bool { changed && !title.isEmpty && error == nil }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 12) {
                HStack {
                    Text(original == nil ? "Add subtask" : "Edit subtask")
                        .font(.heading(15)).accessibilityAddTraits(.isHeader)
                    Spacer()
                    Button {
                        if changed { discard = true } else { dismiss() }
                    } label: {
                        Image(systemName: "xmark").font(.system(size: 19, weight: .medium))
                            .frame(width: 48, height: 48).contentShape(Rectangle())
                    }
                    .buttonStyle(.plain).accessibilityLabel("Close subtask")
                    .accessibilityIdentifier("task.closeSubtask")
                }
                TextField("Subtask name", text: $input, prompt: Text("Subtask name").foregroundStyle(Color.muted))
                    .focused($focused).font(.timeboxBody(16))
                    .padding(.horizontal, 16).frame(minHeight: 56)
                    .overlay(RoundedRectangle(cornerRadius: 4)
                        .strokeBorder(focused ? Color.ink : .outline, lineWidth: focused ? 2 : 1)
                        .allowsHitTesting(false))
                    .contentShape(Rectangle()).onTapGesture { focused = true }
                    .accessibilityLabel("Subtask name").accessibilityIdentifier("task.subtasks")
                    .submitLabel(.done).onSubmit { if enabled { save(title) } }
                if let error { Text(error).font(.timeboxBody(12)).foregroundStyle(Color.nowLine) }
                Button(original == nil ? "Add subtask" : "Save") { save(title) }
                    .buttonStyle(TimeboxPrimaryButton(height: 44, fullWidth: true, accent: .muted, onAccent: .paper))
                    .disabled(!enabled).accessibilityIdentifier("task.saveSubtask")
                Text(count == 1 ? "1 subtask" : "\(count) subtasks")
                    .font(.timeboxBody(16)).foregroundStyle(Color.muted)
                    .accessibilityIdentifier("task.subtaskCount")
            }
            .padding(.horizontal, 20).padding(.top, 48).padding(.bottom, 16)
        }
        .foregroundStyle(Color.ink).background(Color.card.ignoresSafeArea())
        .presentationDetents(typeSize.isAccessibilitySize ? [.large] : [.height(292), .large])
        .presentationDragIndicator(.visible)
        .interactiveDismissDisabled(changed)
        .confirmationDialog("Discard this subtask draft?", isPresented: $discard, titleVisibility: .visible) {
            Button("Discard subtask") { dismiss() }
            Button("Keep editing", role: .cancel) {}
        }
    }
}

private struct TaskFieldLabelStyle: LabeledContentStyle {
    @Environment(\.dynamicTypeSize) private var typeSize

    func makeBody(configuration: Configuration) -> some View {
        Group {
            if typeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 4) {
                    configuration.label
                    configuration.content.foregroundStyle(Color.muted)
                }
            } else {
                HStack(spacing: 12) {
                    configuration.label.fixedSize(horizontal: true, vertical: false)
                    Spacer(minLength: 0)
                    configuration.content.multilineTextAlignment(.trailing).foregroundStyle(Color.muted)
                }
            }
        }.taskField()
    }
}

private extension View {
    func taskField(disclosure: Bool = true) -> some View {
        HStack(spacing: 12) {
            self.frame(maxWidth: .infinity, alignment: .leading)
            if disclosure {
                Image(systemName: "chevron.right").font(.system(size: 11, weight: .light))
                    .foregroundStyle(Color.muted).accessibilityHidden(true)
            }
        }
        .font(.timeboxBody(13.5)).foregroundStyle(Color.ink)
        .padding(.horizontal, 14).padding(.vertical, 10).frame(minHeight: 52)
        .background(Color.card, in: RoundedRectangle(cornerRadius: 12))
        .contentShape(Rectangle())
    }
}

private struct DeadlineEditor: View {
    @State var selection: TaskDeadlineDraft
    let clock: ReportingClock
    let apply: (TaskDeadlineDraft) -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var pickingDate = false
    @State private var pickingTime = false

    private var invalid: Bool {
        selection.mode == .timed && selection.instant(at: selection.minute, in: clock) == nil
    }

    var body: some View {
        if pickingDate {
            TimeboxDatePickerSheet(kicker: "Deadline", initial: selection.day, clock: clock, onClose: { pickingDate = false }) { day in
                selection.day = day
                if selection.mode == .none { selection.mode = .date }
            }
        } else if pickingTime {
            TimePickerDraft(selection.mode == .timed ? selection.minute : 17 * 60) { $minute in
                TimeboxTimePicker(
                    kicker: "Deadline time", minute: $minute, subtitle: selection.day.label("EEE d MMM"),
                    chips: [540, 720, 1020].map { preset in
                        TimeChip(label: TimePicking.label(preset), minute: preset) { minute = preset }
                    },
                    problem: { selection.instant(at: $0, in: clock) == nil ? "Time unavailable" : nil },
                    onCancel: { pickingTime = false },
                    onConfirm: {
                        selection.minute = minute
                        selection.mode = .timed
                        pickingTime = false
                    })
            }
        } else {
            editor
        }
    }

    private var editor: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 8) {
                    Button { pickingDate = true } label: {
                        Label(selection.mode == .none ? "Choose date" : selection.day.label("EEE d MMM yyyy"),
                              systemImage: "calendar")
                            .frame(maxWidth: .infinity, minHeight: 48, alignment: .leading)
                            .contentShape(Rectangle())
                    }
                    .accessibilityIdentifier("deadline.date")
                    Divider()
                    HStack {
                        Button { pickingTime = true } label: {
                            Label(selection.mode == .timed ? TimePicking.label(selection.minute) : "Add time",
                                  systemImage: "clock")
                                .frame(maxWidth: .infinity, minHeight: 48, alignment: .leading)
                                .contentShape(Rectangle())
                        }
                        .disabled(selection.mode == .none)
                        if selection.mode == .timed {
                            Button { selection.mode = .date } label: {
                                Image(systemName: "xmark").frame(width: 44, height: 44)
                            }.accessibilityLabel("Remove time")
                        }
                    }
                    if invalid { Text("Time unavailable").foregroundStyle(Color.nowLine) }
                    if selection.mode != .none {
                        Button("Clear deadline", role: .destructive) { selection.mode = .none }
                            .frame(minHeight: 44).foregroundStyle(Color.nowLine)
                    }
                    Text(clock.calendar.timeZone.identifier).font(.timeboxBody(12)).foregroundStyle(Color.muted)
                }
                .buttonStyle(.plain)
                .font(.timeboxBody(16))
                .padding(22)
            }
            .navigationTitle("Deadline")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Done") { apply(selection); dismiss() }.disabled(invalid)
                }
            }
        }
        .presentationDetents([.medium, .large])
    }
}
