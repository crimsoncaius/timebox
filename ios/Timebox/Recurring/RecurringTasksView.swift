import SwiftUI
import TimeboxCore

/// Keep a successful read visible while a refresh is pending or has failed.
@MainActor @Observable
final class RoutineRead {
    private var read = ReportRead()
    var value: JSON { read.value }
    var loading: Bool { read.loading }
    var problem: String? { read.issue }
    var showsProgress: Bool { read.showsProgress }

    func replace(_ incoming: JSON) { read.replace(incoming) }

    func load(_ planner: PlannerStore, _ path: String, query: [URLQueryItem] = []) async {
        await load(selection: nil) { try await planner.request(.get, path, query: query) }
    }

    func load(selection: String?, fetch: @MainActor () async throws -> JSON) async {
        let id = read.begin(selection: selection)
        do {
            let result = try await fetch()
            read.finish(id, result: Task.isCancelled ? nil : result)
        } catch {
            read.finish(id, issue: Task.isCancelled ? nil : DayIssue.explain(error))
        }
    }
}

struct RoutineReadStatus: View {
    let read: RoutineRead
    let retry: () async -> Void

    var body: some View {
        if read.showsProgress { ProgressView("Loading…") }
        if let problem = read.problem {
            VStack(alignment: .leading) {
                Label(problem, systemImage: "wifi.exclamationmark").font(.footnote)
                Button("Retry") { Task { await retry() } }
            }
        }
    }
}

struct TimeboxEmptyState<Actions: View>: View {
    let icon: String
    let title: String
    let detail: String
    var titleID: String? = nil
    @ViewBuilder var actions: () -> Actions

    var body: some View {
        VStack(spacing: 0) {
            Group {
                switch icon {
                case "checkmark": TimeboxIcon(.habits, size: 40)
                case "repeat": TimeboxIcon(.recurring, size: 40)
                case "flag": TimeboxIcon(.goals, size: 40)
                case "chart.line.uptrend.xyaxis": TimeboxIcon(.trends, size: 40)
                default: Image(systemName: icon).font(.system(size: 32))
                }
            }
            .foregroundStyle(Color.muted).frame(width: 40, height: 40).accessibilityHidden(true)
            Text(title).font(.heading(15)).tracking(-0.15).foregroundStyle(Color.ink)
                .accessibilityAddTraits(.isHeader).accessibilityIdentifier(titleID ?? title).padding(.top, 16)
            Text(detail).font(.timeboxBody(12)).lineSpacing(3).foregroundStyle(Color.muted)
                .frame(maxWidth: 335).padding(.top, 10).padding(.bottom, 24)
            actions()
        }
        .multilineTextAlignment(.center)
        .frame(maxWidth: .infinity)
        .padding(.horizontal, 28).padding(.top, 70).padding(.bottom, 24)
    }
}

extension DayAxis {
    func routineMonth(_ date: Date) -> String {
        // An unlocalized Gregorian calendar can return placeholders such as M12.
        date.formatted(Date.FormatStyle(locale: .current, calendar: calendar, timeZone: zone).month(.abbreviated))
    }

    func routineTiming(_ row: JSON) -> String {
        if row["mode"] == "quota" {
            guard let end = calendarDate(row["upcoming"].array.first?["end"].string) else { return "No current period" }
            return "Period ends " + routineDate(end)
        }
        guard let next = calendarDate(row["next_occurrence"].string) else { return "No next occurrence" }
        return "Next " + routineDate(next)
    }

    func routineDate(_ date: Date) -> String {
        let month = routineMonth(date)
        return "\(calendar.component(.day, from: date)) \(month)"
    }
}

struct RecurringTasksView: View {
    let planner: PlannerStore
    @State private var read = RoutineRead()
    @Environment(PlannerPages.self) private var pages
    @State private var editor: Editor?
    @State private var searching = false
    @State private var pendingDelete: JSON?
    @State private var deletionError: String?
    @State private var deleting = false

    private struct Editor: Identifiable {
        var template: Int?
        var id: Int { template ?? -1 }
    }

    private var rows: [JSON] {
        read.value.array.filter {
            $0["status"].string == pages.recurringStatus &&
                (pages.recurringSearch.isEmpty || $0["title"].string?.localizedCaseInsensitiveContains(pages.recurringSearch) == true)
        }
    }

    var body: some View {
        @Bindable var state = pages
        let listed = rows
        VStack(spacing: 0) {
            if pages.selection == .recurring {
                TimeboxTopBar("Recurring Tasks") {}
            }
            Color.hairline.frame(height: 1)
            HStack(spacing: 0) {
                statusTabs
                if !read.value.array.isEmpty || !pages.recurringSearch.isEmpty || searching {
                    Button("Search recurring tasks", systemImage: searching ? "xmark" : "magnifyingglass") {
                        if searching { pages.recurringSearch = "" }
                        searching.toggle()
                    }
                    .labelStyle(.iconOnly).foregroundStyle(Color.muted)
                    .frame(width: 44, height: 48)
                }
            }
            .padding(.horizontal, 8)
            if searching || !pages.recurringSearch.isEmpty {
                TextField("Search recurring tasks", text: $state.recurringSearch)
                    .font(.timeboxBody(14)).padding(12)
                    .background(Color.card, in: RoundedRectangle(cornerRadius: 12))
                    .padding(.horizontal, 12)
            }
            if !listed.isEmpty {
                HStack {
                    Text("\(listed.count) series").font(.timeboxBody(12)).foregroundStyle(Color.muted)
                    Spacer()
                    if pages.recurringStatus == "active" {
                        newSeries(addIcon: true)
                    }
                }
                .padding(.horizontal, 16).padding(.vertical, 10)
            }
            ScrollView {
                LazyVStack(spacing: 8) {
                    RoutineReadStatus(read: read, retry: load)
                    if listed.isEmpty, read.problem == nil, !read.loading, !read.value.isNull {
                        emptyState
                    }
                    ForEach(listed, id: \.id) { row in
                        templateCard(row).padding(.horizontal, 12)
                    }
                }
                .padding(.bottom, 24)
            }
            .scrollDismissesKeyboard(.interactively)
            .refreshable { await load() }
        }
        .background(Color.paper.ignoresSafeArea())
        .tint(Color.planned)
        .navigationTitle("Recurring Tasks")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar(pages.selection == .recurring ? .hidden : .visible, for: .navigationBar)
        .sheet(item: $editor, onDismiss: { Task { await load() } }) { editor in
            NavigationStack {
                RecurringEditor(planner: planner, id: editor.template) { pages.recurringStatus = "active" }
            }
        }
        .disabled(deleting)
        .alert("Permanently delete \(pendingDelete?["title"].string ?? "this series")?",
               isPresented: Binding(get: { pendingDelete != nil }, set: { if !$0 { pendingDelete = nil } }),
               presenting: pendingDelete) { row in
            Button("Delete permanently", role: .destructive) { Task { await delete(row) } }
            Button("Cancel", role: .cancel) {}
        } message: { _ in
            Text("Generated tasks will be kept and detached from this series. The series cannot be recovered.")
        }
        .alert("Couldn’t delete series",
               isPresented: Binding(get: { deletionError != nil }, set: { if !$0 { deletionError = nil } })) {
            Button("OK") { deletionError = nil }
        } message: { Text(deletionError ?? "") }
        .task(id: pages.recurringStatus + String(planner.revision)) { await load() }
        .assistantContext(rows: listed.map { ["id": $0["id"], "label": $0["title"]] })
    }

    private var statusTabs: some View {
        ScrollView(.horizontal) {
            HStack(spacing: 0) {
                ForEach(["active", "paused", "ended"], id: \.self) { status in
                    let selected = pages.recurringStatus == status
                    Button { pages.recurringStatus = status } label: {
                        Text(status.capitalized)
                            .font(.timeboxBody(14, weight: .medium))
                            .foregroundStyle(Color.ink)
                            .padding(.horizontal, 16)
                            .frame(minWidth: 90, minHeight: 48)
                            .overlay(alignment: .bottom) {
                                if selected { Color.muted.frame(height: 3) }
                            }
                            .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .accessibilityAddTraits(selected ? .isSelected : [])
                }
            }
        }
        .scrollIndicators(.hidden)
    }

    private func newSeries(addIcon: Bool) -> some View {
        Button { editor = Editor() } label: {
            HStack(spacing: 7) {
                if addIcon { Image(systemName: "plus").accessibilityHidden(true) }
                Text("New recurrence")
            }
        }
        .buttonStyle(TimeboxPrimaryButton())
        .accessibilityIdentifier("recurring.create")
    }

    @ViewBuilder private var emptyState: some View {
        let status = pages.recurringStatus
        if !pages.recurringSearch.isEmpty {
            TimeboxEmptyState(icon: "magnifyingglass", title: "No matching recurring tasks",
                              detail: "Try another name or clear the search.") {
                Button("Clear search") { pages.recurringSearch = ""; searching = false }
                    .buttonStyle(TimeboxPrimaryButton())
            }
        } else {
            let detail = switch status {
            case "paused": "Series you pause appear here. Resume one when you’re ready to continue."
            case "ended": "Series you end appear here, keeping them separate from your active routines."
            default: "Create a Recurring Task Series for work that repeats on a schedule or quota."
            }
            TimeboxEmptyState(icon: status == "ended" ? "archivebox" : "repeat",
                              title: "No \(status) series", detail: detail) {
                if status == "active" {
                    newSeries(addIcon: false)
                } else {
                    Button("View active series") { pages.recurringStatus = "active" }
                        .buttonStyle(TimeboxPrimaryButton())
                }
            }
        }
    }

    private func templateCard(_ row: JSON) -> some View {
        let title = row["title"].string ?? "Recurring task"
        let ended = row["status"] == "ended"
        let shape = RoundedRectangle(cornerRadius: 14)
        return Button { editor = Editor(template: row.id) } label: {
            VStack(alignment: .leading, spacing: 6) {
                Text(title).font(.timeboxBody(15, weight: .medium)).foregroundStyle(Color.ink)
                    .lineLimit(2).lineSpacing(3).padding(.trailing, 44)
                    .frame(maxWidth: .infinity, minHeight: 36, alignment: .leading)
                let count = row["preplanning_schedule"]["unavailable_slots"].array.count
                if count > 0 {
                    Text("\(count) planned \(count == 1 ? "slot needs" : "slots need") attention · Open to resolve")
                        .font(.timeboxBody(12)).foregroundStyle(Color.ink)
                }
                ViewThatFits(in: .horizontal) {
                    HStack(spacing: 10) { facts(row) }.fixedSize(horizontal: true, vertical: false)
                    VStack(alignment: .leading, spacing: 4) { facts(row) }
                }
                .font(.timeboxBody(11)).foregroundStyle(Color.muted)
                if row["status"] != "active" {
                    Text(row["status"].string?.capitalized ?? "")
                        .font(.timeboxBody(11)).foregroundStyle(ended ? Color.muted : .nowLine)
                        .padding(.horizontal, 6).padding(.vertical, 2)
                        .background(ended ? Color.card : .nowLine.opacity(0.08), in: Capsule())
                }
            }
            .padding(.horizontal, 12).padding(.top, 6).padding(.bottom, 10)
            .background(Color.field, in: shape)
            .overlay { shape.strokeBorder(Color.hairline, lineWidth: 1) }
            .contentShape(shape)
        }
        .buttonStyle(.plain)
        .overlay(alignment: .topTrailing) {
            Menu {
                Button("Delete", systemImage: "trash", role: .destructive) { pendingDelete = row }
                    .disabled(!ended)
            } label: {
                Image(systemName: "ellipsis").rotationEffect(.degrees(90))
                    .foregroundStyle(Color.muted).frame(width: 44, height: 44).contentShape(Rectangle())
            }
            .padding(4).accessibilityLabel("Actions for \(title)")
        }
    }

    @ViewBuilder private func facts(_ row: JSON) -> some View {
        let axis = DayAxis(clock: planner.clock)
        if let type = row["task_type"]["name"].string { Label(type, systemImage: "tag") }
        if let cadence = row["cadence"].string { Label(cadence, systemImage: "repeat") }
        Label(axis.routineTiming(row), systemImage: "calendar")
    }

    private func load() async {
        await read.load(planner, "recurring-templates", query: [.init(name: "status", value: pages.recurringStatus)])
    }

    private func delete(_ row: JSON) async {
        guard row["status"] == "ended", !deleting else { return }
        deleting = true
        defer { deleting = false }
        do {
            try await planner.request(.delete, "recurring-templates/\(row.id)")
            await load()
        } catch { deletionError = DayIssue.explain(error) }
    }
}

struct RoutineSheet<Content: View>: View {
    let title: String
    let action: String?
    let enabled: Bool
    var busy = false
    var saveIdentifier: String = "recurring.save"
    let cancel: () -> Void
    let save: () -> Void
    @ViewBuilder let content: () -> Content
    @Environment(\.dynamicTypeSize) private var typeSize
    @Environment(\.verticalSizeClass) private var heightClass

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text(title).font(.heading(27, weight: .ultraLight)).tracking(-1.2)
                .accessibilityAddTraits(.isHeader)
                .padding(.horizontal, 20).padding(.top, heightClass == .compact ? 16 : 40).padding(.bottom, 10)
            if busy { ProgressView().frame(maxWidth: .infinity) }
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    content()
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.horizontal, 20).padding(.bottom, 12)
            }
            .scrollDismissesKeyboard(.interactively)
            if let action {
                Color.hairline.frame(height: 1)
                let layout = typeSize.isAccessibilitySize
                    ? AnyLayout(VStackLayout(spacing: 4)) : AnyLayout(HStackLayout(spacing: 10))
                layout {
                    Button(action: cancel) {
                        Text("Cancel").font(.timeboxBody(14, weight: .medium))
                            .foregroundStyle(Color.muted).padding(.horizontal, 12)
                            .frame(minHeight: 48).contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    Button(action, action: save)
                        .buttonStyle(TimeboxPrimaryButton(fullWidth: true)).disabled(!enabled)
                        .accessibilityIdentifier(saveIdentifier)
                }
                .padding(.horizontal, 20).padding(.top, 12).padding(.bottom, 16)
            } else {
                Button(action: cancel) {
                    Text("Close").font(.timeboxBody(14, weight: .medium))
                        .padding(.vertical, 8).frame(maxWidth: .infinity, minHeight: 48)
                        .overlay(Capsule().strokeBorder(Color.muted)).contentShape(Capsule())
                }
                .buttonStyle(.plain).padding(.horizontal, 20).padding(.vertical, 12)
                .accessibilityIdentifier("recurring.close")
            }
        }
        .font(.timeboxBody(13.5)).foregroundStyle(Color.ink).tint(Color.planned)
        .background(Color.field.ignoresSafeArea())
        .navigationTitle(title).navigationBarTitleDisplayMode(.inline)
        .toolbar(.hidden, for: .navigationBar)
        .presentationDragIndicator(.visible)
        .disabled(busy)
    }
}

struct RecurringEditor: View {
    let planner: PlannerStore
    let habit: Bool
    @Environment(\.dismiss) private var dismiss
    @Environment(\.openPlannerDay) private var openPlannerDay
    @State private var id: Int?
    @State private var original: RecurringDraft
    @State private var draft: RecurringDraft
    @State private var record: JSON = .null
    @State private var preview: JSON = .null
    @State private var previewError: String?
    @State private var previewLoading = false
    @State private var problem: String?
    @State private var busy = false
    @State private var creationID = UUID()
    @State private var confirmBackfill = false
    @State private var confirming: String?
    @State private var savedMessage: String?

    private var trackExisting: (() -> Void)?

    init(planner: PlannerStore, trackExisting: @escaping () -> Void) {
        self.init(planner: planner, habit: true)
        self.trackExisting = trackExisting
    }

    private let onCreate: (() -> Void)?

    init(planner: PlannerStore, id: Int? = nil, habit: Bool = false,
         prefill: JSON = .null, onCreate: (() -> Void)? = nil) {
        self.planner = planner
        self.habit = habit
        self.onCreate = onCreate
        _id = State(initialValue: id)
        var value = RecurringDraft(prefill, habit: habit, axis: DayAxis(clock: planner.clock))
        value.typeCleared = prefill.object["task_type_id"] == .null
        _original = State(initialValue: value)
        _draft = State(initialValue: value)
    }

    private var axis: DayAxis { DayAxis(clock: planner.clock) }
    private var path: String { "recurring-templates" + (id.map { "/\($0)" } ?? "") }
    private var ended: Bool { record["status"] == "ended" }
    private var ready: Bool { id == nil || !record.isNull }
    private var dirty: Bool { draft != original }
    @State private var detailsShown = false
    @State private var expanded = false
    @FocusState private var titleFocused: Bool
    @Environment(\.dynamicTypeSize) private var typeSize
    @Environment(\.verticalSizeClass) private var heightClass
    @Environment(\.colorScheme) private var scheme
    private static let habitHeight = PresentationDetent.height(430)
    private var allowsCompactHabit: Bool {
        habit && id == nil && !detailsShown && typeSize <= .xLarge && heightClass != .compact && problem == nil
    }
    private var habitDetent: Binding<PresentationDetent> {
        Binding(get: { allowsCompactHabit && !expanded ? Self.habitHeight : .large },
                set: { expanded = $0 == .large })
    }
    private var saveTitle: String? {
        if id == nil { return habit ? "Create habit" : "Create recurring task" }
        return dirty ? "Save" : nil
    }

    private var title: String {
        if habit { return id == nil ? "New habit" : "Edit habit" }
        return id == nil ? "New recurring task" : "Recurring task"
    }

    var body: some View {
        RoutineSheet(title: title, action: saveTitle,
                     enabled: ready && (id == nil || dirty) && !draft.title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
                     busy: busy, cancel: {
            if dirty { confirming = "discard" } else { dismiss() }
        }, save: {
            Task { await save() }
        }) {
            if let problem {
                Text(problem).foregroundStyle(Color.nowLine)
                if !ready { Button("Retry") { Task { await load() } } }
            }
            if let savedMessage { Text(savedMessage).foregroundStyle(Color.actual) }
            if ready {
                basics
                if !habit || id != nil { tracking }
                if habit { habitOptions }
                if !habit || detailsShown { defaults }
                if detailsShown || (!habit && id != nil) {
                    details
                    if !ended { previewSection }
                } else if !allowsCompactHabit || expanded {
                    moreDetails
                }
                if let id {
                    Divider()
                    ongoing
                    NavigationLink {
                        RoutineCalendar(planner: planner, id: id).toolbar(.visible, for: .navigationBar)
                    } label: {
                        Label("Calendar", systemImage: "calendar").frame(minHeight: 44)
                    }
                    lifecycle
                }
            }
        }
        .interactiveDismissDisabled(busy || dirty)
        .presentationDetents(allowsCompactHabit ? [Self.habitHeight, .large] : [.large], selection: habitDetent)
        .onChange(of: titleFocused) { _, focused in if focused { expanded = true } }
        .task { if id != nil && record.isNull { await load() } }
        .onChange(of: draft.rule(axis)) { _, _ in preview = .null; previewError = nil }
        .alert("Create past occurrences?", isPresented: $confirmBackfill) {
            Button("Backfill and save") { Task { await save(backfill: true) } }
            Button("Cancel", role: .cancel) {}
        } message: {
            Text("This creates \(preview["past_tasks"].int ?? 0) Tasks across \(preview["past_cycles"].int ?? 0) past cycles.")
        }
        .confirmationDialog(confirmText, isPresented: Binding(get: { confirming != nil },
            set: { if !$0 { confirming = nil } }), titleVisibility: .visible, presenting: confirming) { action in
            let discarding = action == "discard" || action == "existing"
            Button(action == "delete" ? "Delete permanently" : discarding ? "Discard changes" : "\(action.capitalized) series",
                   role: discarding ? nil : .destructive) {
                if action == "discard" { dismiss() }
                else if action == "existing" { trackExisting?() }
                else { Task { await lifecycle(action) } }
            }
        }
    }

    private var confirmText: String {
        if confirming == "discard" || confirming == "existing" { return "Discard unsaved changes?" }
        if confirming == "delete" { return "Permanently delete this series? Generated Tasks and their history will remain." }
        return "End this series? Unchanged Tasks from today onward may be removed. Completed and customized Tasks will remain."
    }

    @ViewBuilder private var habitOptions: some View {
        let note = Text(id == nil ? "Also shown in Recurring Tasks." : "Name and schedule changes also apply to the recurring task.")
            .font(.timeboxBody(12)).foregroundStyle(Color.muted)
        if allowsCompactHabit && !expanded {
            note.accessibilityAction(named: "More details") { detailsShown = true }
        } else {
            note
        }
        if id == nil, let trackExisting {
            Button {
                if dirty { confirming = "existing" } else { trackExisting() }
            } label: {
                Text("Track an existing recurring task")
                    .font(.timeboxBody(13.5, weight: .medium)).foregroundStyle(Color.muted)
                    .multilineTextAlignment(.center)
                    .frame(maxWidth: .infinity, minHeight: 48).contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityIdentifier("recurring.trackExisting")
        }
    }

    private var moreDetails: some View {
        Button { detailsShown = true } label: {
            HStack(spacing: 12) {
                VStack(alignment: .leading, spacing: 3) {
                    Text("More details")
                    Text(draft.quota ? "Description · Priorities · Upcoming" : "Description · Priorities · Subtasks · Upcoming")
                        .font(.timeboxBody(12)).foregroundStyle(Color.muted)
                }
                Spacer(minLength: 0)
                Image(systemName: "chevron.right").font(.system(size: 12)).foregroundStyle(Color.outline)
            }
            .multilineTextAlignment(.leading)
            .padding(.horizontal, 14).padding(.vertical, 10).frame(minHeight: 52)
            .background(scheme == .dark ? Color.raised : .card, in: RoundedRectangle(cornerRadius: 12))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("recurring.moreDetails")
    }

    private var basics: some View {
        VStack(alignment: .leading, spacing: 12) {
            if let status = record["status"].string {
                Text(status.capitalized).font(.heading(11, weight: .medium)).tracking(2).foregroundStyle(Color.muted)
            }
            VStack(alignment: .leading, spacing: 6) {
                let label = habit ? "Habit name" : (id == nil ? "What repeats?" : "Name")
                Text(label).font(.timeboxBody(13.5, weight: .medium))
                let example = habit ? "e.g. Read before bed" : "e.g. Weekly review"
                TextField(label, text: $draft.title, prompt: Text(example).foregroundStyle(Color.outline), axis: .vertical)
                    .focused($titleFocused)
                    .font(.timeboxBody(13.5)).padding(.horizontal, 16).padding(.vertical, 10)
                    .frame(minHeight: 56).contentShape(Rectangle()).onTapGesture { titleFocused = true }
                    .overlay {
                        RoundedRectangle(cornerRadius: 12)
                            .strokeBorder(titleFocused ? Color.outline : .outlineVariant, lineWidth: titleFocused ? 2 : 1)
                            .allowsHitTesting(false)
                    }
                    .accessibilityLabel(label).accessibilityIdentifier("recurring.title")
            }
            VStack(alignment: .leading, spacing: 0) {
                if habit {
                    Text("Repeat").font(.timeboxBody(13.5, weight: .medium)).padding(.bottom, 6)
                } else { kicker("Schedule") }
                ruleLink(planning: false)
                    .accessibilityIdentifier("recurring.repeat")
                    .accessibilityValue(draft.summary)
                if (!habit || detailsShown) && !draft.quota {
                    ruleLink(planning: true)
                }
            }
            if id != nil { conflicts }
        }
    }

    private func ruleLink(planning: Bool) -> some View {
        NavigationLink {
            RecurringRuleEditor(draft: $draft, creating: id == nil, axis: axis,
                                planningOnly: planning)
                .presentationDetents([.large])
        } label: {
            HStack(spacing: 6) {
                if !habit || planning {
                    Text(planning ? "Pre-planning" : "Repeat")
                        .font(.timeboxBody(13.5, weight: .medium)).foregroundStyle(Color.muted)
                    Spacer()
                }
                VStack(alignment: habit ? .leading : .trailing, spacing: 3) {
                    Text(planning ? draft.planningDescription : draft.scheduleDescription)
                    if !planning {
                        Text(draft.dateRange(axis)).font(.timeboxBody(12)).foregroundStyle(Color.muted)
                    }
                }
                .multilineTextAlignment(habit ? .leading : .trailing)
                if habit && !planning { Spacer(minLength: 0) }
                Image(systemName: "chevron.right").font(.system(size: 12)).foregroundStyle(Color.outline)
            }
            .padding(.horizontal, habit ? 14 : 0)
            .padding(.vertical, habit ? 10 : 6).frame(minHeight: 52)
            .background(habit ? (scheme == .dark ? Color.raised : .card) : .clear, in: RoundedRectangle(cornerRadius: 12))
            .overlay(alignment: .bottom) { if !habit { Color.hairline.frame(height: 1) } }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
    }

    private func kicker(_ title: String) -> some View {
        Text(title.uppercased()).font(.timeboxBody(10.5, weight: .semibold)).tracking(0.9)
            .foregroundStyle(Color.muted).accessibilityAddTraits(.isHeader)
    }

    private var defaults: some View {
        VStack(alignment: .leading, spacing: 0) {
            kicker("Task defaults")
            TaskTypeField(planner: planner, selection: Binding(
                get: { draft.taskTypeID },
                set: { draft.taskTypeID = $0; draft.typeCleared = id == nil && $0 == nil }
            ), suggestionFor: draft.title, automatic: id == nil && draft.taskTypeID == nil && !draft.typeCleared,
                           draftPath: id == nil ? $draft.pendingTypePath : nil, allowUnset: true)
                .frame(minHeight: 50)
            Divider()
        }
    }

    private var details: some View {
        VStack(alignment: .leading, spacing: 8) {
            priority("Importance", $draft.importance)
            priority("Urgency", $draft.urgency)
            Text("Description").font(.timeboxBody(13.5, weight: .medium))
            TextField("Description", text: $draft.details, axis: .vertical).lineLimit(2...8)
                .padding(12).background(Color.card, in: RoundedRectangle(cornerRadius: 12))
            if !draft.quota {
                Text("Checklist Items").font(.timeboxBody(13.5, weight: .medium))
                TextField("One item per line", text: $draft.checklist, axis: .vertical)
                    .lineLimit(2...18).accessibilityIdentifier("recurring.checklist")
                    .padding(12).background(Color.card, in: RoundedRectangle(cornerRadius: 12))
                Text("Each Task Occurrence receives these items as Subtasks.")
                    .font(.timeboxBody(12)).foregroundStyle(Color.muted)
            }
        }
    }

    private func priority(_ label: String, _ selection: Binding<String?>) -> some View {
        LabeledContent(label) {
            Picker(label, selection: selection) {
                Text("Not set").tag(nil as String?)
                ForEach(["low", "medium", "high"], id: \.self) { Text($0.capitalized).tag(Optional($0)) }
            }
            .labelsHidden()
        }
        .frame(minHeight: 44)
        .overlay(alignment: .bottom) { Divider() }
    }

    private var tracking: some View {
        let items = record.scheduledChecklistItems
        return VStack(alignment: .leading, spacing: 8) {
            Toggle(isOn: $draft.track) {
                VStack(alignment: .leading, spacing: 4) {
                    Text("Track as habit")
                    Text(!habit ? "Show in Habits" : items.isEmpty ?
                         "Turning this off keeps the recurring task and its history." :
                         "Turning this off keeps the task and its history, and stops tracking all checklist items.")
                        .font(.timeboxBody(12)).foregroundStyle(Color.muted)
                }
            }
            .frame(minHeight: 44)
            .accessibilityIdentifier("recurring.track")
            if !items.isEmpty {
                DisclosureGroup("Checklist Item Habits") {
                    ForEach(items, id: \.id) { item in
                        Toggle(item["title"].string ?? "", isOn: Binding(
                            get: { draft.trackedItems.contains(item.id) },
                            set: { if $0 { draft.trackedItems.insert(item.id) } else { draft.trackedItems.remove(item.id) } }
                        )).frame(minHeight: 44)
                    }
                }
                .disabled(draft.checklist != original.checklist)
                Text(draft.checklist != original.checklist ?
                     "Save the series before choosing individual Checklist Items." :
                     "Changing the series switch resets all Checklist Item choices.")
                    .font(.timeboxBody(12)).foregroundStyle(Color.muted)
            }
        }
        .toggleStyle(.switch)
    }

    private var previewSection: some View {
        VStack(alignment: .leading, spacing: 8) {
            kicker("Upcoming")
            if previewLoading { ProgressView() }
            else { Button("Preview schedule") { Task { await refreshPreview() } }.frame(minHeight: 44) }
            if let previewError { Text(previewError).foregroundStyle(Color.nowLine) }
            let rows = preview.isNull && !dirty ? record["upcoming"].array : preview["upcoming"].array
            ForEach(rows, id: \.selfKey) { window in
                let start = window["start"].string ?? ""
                let end = window["end"].string ?? ""
                Text(start == end ? start : "\(start) – \(end)").monospacedDigit()
            }
            if let past = preview["past_cycles"].int, past > 0, id == nil {
                Text("\(past) past cycles").foregroundStyle(Color.muted)
            }
        }
    }

    @ViewBuilder private var conflicts: some View {
        let unavailable = record["preplanning_schedule"]["unavailable_slots"].array
        if !unavailable.isEmpty {
            VStack(alignment: .leading, spacing: 8) {
                Text("Planned time needs attention").font(.timeboxBody(13.5, weight: .medium))
                Text("Another Planned Block occupies this time. No Planned Block was created for this occurrence.")
                    .font(.timeboxBody(12)).foregroundStyle(Color.muted)
                ForEach(unavailable.indices, id: \.self) { index in
                    let slot = unavailable[index]
                    let time = RecurringSlot(slot)
                    VStack(alignment: .leading, spacing: 6) {
                        Text(slot["task_title"].string ?? "")
                        Text("\(slot["date"].string ?? "") · \(DayAxis.time(time.start)) – \(DayAxis.time(time.end))")
                            .font(.footnote).foregroundStyle(Color.muted)
                        HStack {
                            if let date = axis.calendarDate(slot["date"].string) {
                                Button("View Day") { dismiss(); openPlannerDay(date) }
                            }
                            if slot["can_add_to_ready"] == true, let task = slot["task_id"].int {
                                Button("Add to Ready to Plan") { Task { await addToReady(task) } }
                            }
                        }.buttonStyle(.borderless).disabled(dirty)
                    }
                }
            }
        }
    }

    private var ongoing: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Current work").font(.heading(15)).accessibilityAddTraits(.isHeader)
            if record["current_tasks"].array.isEmpty { Text("No current tasks").foregroundStyle(Color.muted) }
            ForEach(record["current_tasks"].array, id: \.id) { task in
                NavigationLink {
                    RecurringOccurrenceView(planner: planner, task: task).toolbar(.visible, for: .navigationBar)
                } label: {
                    VStack(alignment: .leading) {
                        Text(task["title"].string ?? "Task")
                        if let due = task["deadline_date"].string {
                            Text(due).foregroundStyle(task["overdue"] == true ? Color.nowLine : Color.muted).font(.footnote)
                        }
                    }.frame(minHeight: 44)
                }
            }
        }
    }

    private var lifecycle: some View {
        HStack(spacing: 16) {
            if ended {
                Button("Delete permanently", role: .destructive) { confirming = "delete" }
            } else {
                if record["status"] == "active" {
                    Button("Pause series") { Task { await lifecycle("pause") } }
                } else {
                    Button("Resume series") { Task { await lifecycle("resume") } }
                }
                Button("End series", role: .destructive) { confirming = "end" }
            }
        }.frame(minHeight: 44).disabled(dirty)
    }

    private func accept(_ row: JSON) {
        record = row
        let next = RecurringDraft(row, habit: habit, axis: axis)
        draft = next
        original = next
        preview = .null
        problem = nil
    }

    private func load() async {
        busy = true
        defer { busy = false }
        do { accept(try await planner.request(.get, path)) }
        catch { problem = DayIssue.explain(error) }
    }

    private func refreshPreview() async {
        let rule = draft.rule(axis)
        previewLoading = true
        previewError = nil
        defer { previewLoading = false }
        do {
            try draft.validateRule()
            let result = try await planner.request(.post, "recurring-templates/preview", body: rule)
            if rule == draft.rule(axis) { preview = result }
        } catch { previewError = DayIssue.explain(error) }
    }

    private func save(backfill: Bool = false) async {
        guard !busy else { return }
        busy = true
        problem = nil
        defer { busy = false }
        do {
            try draft.validate()
            if let type = draft.taskTypeID {
                try await planner.flush()
                draft.taskTypeID = planner.resolved(type)
            }
            if id == nil && !backfill && draft.start < axis.day(axis.clock.now) {
                await refreshPreview()
                guard !preview.isNull else { throw DayIssue(previewError ?? "Preview the schedule to confirm past dates.") }
                if preview["past_cycles"].int ?? 0 > 0 { confirmBackfill = true; return }
            }
            let payload = id == nil ? draft.create(axis, backfill: backfill, creationID: creationID) : draft.patch(axis, original: original)
            if id != nil {
                let current = try await planner.request(.get, path)
                guard current["updated_at"] == record["updated_at"], current["checklist_items"] == record["checklist_items"] else {
                    throw DayIssue("This series changed. Reopen it to review the latest details.")
                }
            }
            let row = try await planner.request(id == nil ? .post : .patch, path, body: payload)
            if id == nil { onCreate?() }
            if row["preplanning_schedule"]["unavailable_slots"].array.isEmpty { dismiss() }
            else {
                id = row.id
                accept(row)
                savedMessage = "Saved. Review the occupied times below."
            }
        } catch { problem = DayIssue.explain(error) }
    }

    private func lifecycle(_ action: String) async {
        busy = true
        defer { busy = false }
        do {
            if action == "delete" { try await planner.request(.delete, path) }
            else { try await planner.request(.post, "\(path)/\(action)") }
            dismiss()
        } catch { problem = DayIssue.explain(error) }
    }

    private func addToReady(_ task: Int) async {
        busy = true
        defer { busy = false }
        do {
            try await planner.request(.patch, "tasks/\(task)", body: ["ready_to_plan": true])
            accept(try await planner.request(.get, path))
            savedMessage = "Task added to Ready to Plan."
        } catch { problem = DayIssue.explain(error) }
    }
}

private extension JSON {
    var selfKey: String { self["key"].string ?? "" }
}
