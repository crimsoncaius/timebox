import SwiftUI
import TimeboxCore

enum BattleColumn: String, CaseIterable, Identifiable {
    case todo = "To Do", active = "Active", completed = "Done"
    var id: Self { self }
    static func ordered(_ lhs: JSON, _ rhs: JSON) -> Bool {
        let a = lhs["position"].int ?? 0, b = rhs["position"].int ?? 0
        return a == b ? lhs.id < rhs.id : a < b
    }
    static func of(_ task: JSON) -> Self {
        if task["status"] == "completed" { return .completed }
        return task["status"] == "in_progress" ? .active : .todo
    }
    var changes: JSON {
        ["status": self == .active ? "in_progress" : "open", "is_blocked": false,
         "blocking_reason": .null]
    }
}

struct TaskFilter: Equatable {
    var urgency = Set<String>()
    var importance = Set<String>()
    var paths = Set<String>()
    var empty: Bool { urgency.isEmpty && importance.isEmpty && paths.isEmpty }

    static func typeCounts(_ tasks: [JSON]) -> [String: Int] {
        var counts = [String: Int]()
        for task in tasks {
            guard let name = task["task_type"]["name"].string, name != TaskTypeRules.neutral else { continue }
            let parts = name.split(separator: "/")
            for index in parts.indices {
                counts[parts[...index].joined(separator: "/"), default: 0] += 1
            }
        }
        return counts
    }

    func covers(_ path: String) -> Bool {
        paths.contains { path.hasPrefix($0 + "/") }
    }

    mutating func togglePath(_ path: String) {
        guard !covers(path) else { return }
        if paths.remove(path) == nil {
            paths = paths.filter { !$0.hasPrefix(path + "/") }
            paths.insert(path)
        }
    }

    mutating func followRenames(from old: [JSON], to updated: [JSON], resolve: (Int) -> Int) {
        guard !paths.isEmpty else { return }
        // A path can be reused by a different type in the same sync update.
        let selected = Set(old.compactMap { type -> Int? in
            guard let name = type["name"].string, paths.contains(name) else { return nil }
            return resolve(type.id)
        })
        paths = Set(updated.compactMap { selected.contains($0.id) ? $0["name"].string : nil })
        paths = paths.filter { !covers($0) }
    }
    func includes(_ task: JSON) -> Bool {
        let path = task["task_type"]["name"].string ?? ""
        return (urgency.isEmpty || urgency.contains(task["urgency"].string ?? ""))
            && (importance.isEmpty || importance.contains(task["importance"].string ?? ""))
            && (paths.isEmpty || paths.contains(path) || covers(path))
    }
}

enum BattleOrder {
    /// Insert relative to visible neighbours, then number the complete columns.
    /// Swapping position values fails when a previous edit left a tie.
    static func command(tasks: [JSON], moving: [JSON], to target: BattleColumn,
                        before: Int? = nil, after: Int? = nil) throws -> JSON {
        guard let first = moving.first, target != .completed else { throw PlannerFailure.invalid }
        let source = BattleColumn.of(first)
        let ids = Set(moving.map(\.id))
        guard source != .completed, moving.count == ids.count else { throw PlannerFailure.invalid }
        let fields = ["status", "position", "is_blocked"]
        let current = tasks.filter { ids.contains($0.id) }
        guard current.count == moving.count, moving.allSatisfy({ original in
            BattleColumn.of(original) == source &&
                current.first { $0.id == original.id }?.fields(fields) == original.fields(fields)
        }) else { throw PlannerFailure.inconsistent }

        func remaining(_ column: BattleColumn) -> [JSON] {
            tasks.filter { BattleColumn.of($0) == column && !ids.contains($0.id) }.sorted(by: BattleColumn.ordered)
        }
        var destination = remaining(target)
        let insertion: Int
        if let anchor = before ?? after {
            guard let index = destination.firstIndex(where: { $0.id == anchor }) else { throw PlannerFailure.inconsistent }
            insertion = before == nil ? index + 1 : index
        } else { insertion = destination.count }
        destination.insert(contentsOf: moving, at: insertion)
        var previous = [JSON](), next = [JSON]()
        func place(_ rows: [JSON], in column: BattleColumn) {
            for (index, row) in rows.enumerated() {
                previous.append(row.fields(fields).merging(["task_id": row["id"]]))
                next.append(["task_id": row["id"], "status": column.changes["status"], "position": .int(index)])
            }
        }
        if source != target { place(remaining(source), in: source) }
        place(destination, in: target)
        return ["kind": "order", "values": ["placements": .array(next)], "expected": ["placements": .array(previous)]]
    }
}

extension PlannerStore {
    /// Boundary moves use the complete status column, even when a Project
    /// filter hides the first or last row.
    func moveToBoundary(_ task: JSON, top: Bool) throws {
        guard task["status"] != "completed" else { throw PlannerFailure.invalid }
        let lane = tasks.filter { $0["status"] == task["status"] }.sorted(by: BattleColumn.ordered)
        guard let index = lane.firstIndex(where: { $0.id == task.id }) else { throw PlannerFailure.invalid }
        let destination = top ? 0 : lane.count
        guard index != (top ? 0 : lane.count - 1) else { return }
        try reorder(lane, from: [index], to: destination)
    }

    func reorder(_ rows: [JSON], from: IndexSet, to: Int) throws {
        guard let first = from.first, (0...rows.count).contains(to), from.allSatisfy(rows.indices.contains),
              !rows.contains(where: { $0["status"] == "completed" }) else { throw PlannerFailure.invalid }
        var sorted = rows
        sorted.move(fromOffsets: from, toOffset: to)
        guard sorted != rows else { return }
        let remaining = rows.indices.filter { !from.contains($0) }
        let insertion = remaining.prefix { $0 < to }.count
        let before = remaining.dropFirst(insertion).first.map { rows[$0].id }
        let after = remaining.prefix(insertion).last.map { rows[$0].id }
        try submit(BattleOrder.command(tasks: tasks, moving: from.map { rows[$0] }, to: BattleColumn.of(rows[first]),
                                       before: before, after: after))
    }

    func moveToColumn(_ row: JSON, to target: BattleColumn, visible: [JSON]) throws {
        guard target != BattleColumn.of(row) else { return }
        let last = visible.filter { BattleColumn.of($0) == target }.max(by: BattleColumn.ordered)
        try submit(BattleOrder.command(tasks: tasks, moving: [row], to: target, after: last?.id))
    }
}

struct BattlePlanView: View {
    let planner: PlannerStore
    let tracking: TrackingStore
    @AppStorage("battle.hideCompleted") private var hideCompleted = false
    @Environment(PlannerPages.self) private var pages
    @Environment(\.dynamicTypeSize) private var typeSize
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var editMode: EditMode = .inactive
    @State private var showSearch = false
    @FocusState private var searchFocused: Bool
    private var project: Int? { pages.battle.project }
    private var column: BattleColumn { pages.battle.column }
    private var search: String { pages.battle.search }
    var focusTask: Int? = nil
    @State private var panel: Panel?
    @State private var showingRecurring = false
    @State private var message: String?
    @State private var undoAction: UndoAction?
    @State private var menuTask: JSON?
    @State private var choosingProject = false
    @State private var trashCandidate: JSON?
    @State private var blocking: JSON?
    @State private var reason = ""

    private enum Panel: Identifiable {
        case editor(JSON?), projects, filters, collection(String)
        var id: String {
            switch self {
            case let .editor(row): "editor-\(row?.id ?? 0)"
            case .projects: "projects"
            case .filters: "filters"
            case let .collection(state): state
            }
        }
    }
    private enum UndoAction {
        case queued(String), online(Int, JSON)
    }
    private var projectTasks: [JSON] {
        guard let project else { return planner.tasks }
        let id = planner.resolved(project)
        return planner.tasks.filter { ($0["project_id"].int ?? 0) == id }
    }

    private var scope: [JSON] {
        projectTasks.filter { row in
            pages.battle.filter.includes(row)
                && (search.isEmpty || (row["title"].string ?? "").localizedCaseInsensitiveContains(search)
                    || (row["description"].string ?? "").localizedCaseInsensitiveContains(search)
                    || row["subtasks"].array.contains { $0["title"].string?.localizedCaseInsensitiveContains(search) == true })
        }
    }
    private var scopeTitle: String {
        guard let project else { return "All Tasks" }
        if project == 0 { return "Admin" }
        return planner.projects.first { $0.id == planner.resolved(project) }?["name"].string ?? "All Tasks"
    }

    private var visibleColumns: [BattleColumn] {
        BattleColumn.allCases.filter { !hideCompleted || $0 != .completed }
    }

    var body: some View {
        @Bindable var state = pages
        let columns = Dictionary(grouping: scope, by: BattleColumn.of).mapValues { $0.sorted(by: BattleColumn.ordered) }
        let rows = columns[column] ?? []
        let done = hideCompleted ? [] : columns[.completed] ?? []
        VStack(spacing: 0) {
            boardHeader(columns)
            if let message { feedback(message) }
            TabView(selection: $state.battle.column) {
                ForEach(visibleColumns) { lane in
                    taskList(lane, rows: columns[lane] ?? [])
                        .tag(lane)
                        .accessibilityHidden(lane != column)
                }
            }
            .tabViewStyle(.page(indexDisplayMode: .never))
            .overlay(alignment: .bottomTrailing) {
                if !rows.isEmpty && !searchFocused && !editMode.isEditing {
                    newTaskButton(showPlus: true).padding(18)
                }
            }
        }
        .environment(\.editMode, $editMode)
        .background(Color.paper)
        .accessibilityHidden(menuTask != nil)
        .overlayPreferenceValue(TaskMenuAnchor.self) { anchor in
            if let row = menuTask, let anchor {
                taskPopup(row, anchor: anchor)
            }
        }
        .onChange(of: rows.map(\.id)) {
            if let menuTask, !rows.contains(where: { $0.id == menuTask.id }) { self.menuTask = nil }
        }
        .onDisappear { menuTask = nil }
        .assistantContext(tasks: rows.filter { $0.id > 0 && !planner.pending($0.id) }.map {
            ["id": $0["id"], "label": $0["title"]]
        }, selected: project.map { [String(planner.resolved($0))] } ?? [])
        .navigationTitle("Tasks")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar(.hidden, for: .navigationBar)
        .navigationDestination(isPresented: $showingRecurring) {
            RecurringTasksView(planner: planner)
                .toolbar(.visible, for: .navigationBar)
        }
        .confirmationDialog("Move this Task to Trash?", isPresented: Binding(
            get: { trashCandidate != nil }, set: { if !$0 { trashCandidate = nil } }),
            titleVisibility: .visible, presenting: trashCandidate) { row in
                Button("Move to Trash") { trash(row) }
        } message: { row in
            Text(row["subtasks"].array.isEmpty
                 ? "You can restore “\(row["title"].string ?? "Task")” for 30 days."
                 : "This also moves its Subtasks to Trash. You can restore “\(row["title"].string ?? "Task")” for 30 days.")
        }
        .alert("Block Task", isPresented: Binding(
            get: { blocking != nil }, set: { if !$0 { blocking = nil } }), presenting: blocking) { row in
                TextField("Reason (optional)", text: $reason)
                Button("Mark blocked") { setBlocked(row, blocked: true) }
                    .disabled(reason.unicodeScalars.count > 1000)
                Button("Cancel", role: .cancel) {}
        } message: { row in
            Text(reason.unicodeScalars.count > 1000 ? "Use at most 1,000 characters." : (row["title"].string ?? "Task"))
        }
        .task(id: focusTask) {
            if let focusTask {
                if let task = planner.tasks.first(where: { $0.id == focusTask }) { panel = .editor(task) }
                else { message = "This task is no longer available." }
            }
        }
        .sheet(item: $panel) { panel in
            NavigationStack {
                switch panel {
                case let .editor(row):
                    if let row, row["recurrence_kind"] == "quota_parent" {
                        RecurringOccurrenceView(planner: planner, task: row)
                    } else {
                        TaskEditor(planner: planner, original: row, project: project, column: column) { task in
                            move(task, to: BattleColumn.of(task) == .completed ? .todo : .completed)
                        }
                    }
                case .projects: ProjectsView(planner: planner, selectedID: project.map(planner.resolved))
                case .filters:
                    BattleFilters(types: planner.types, counts: TaskFilter.typeCounts(projectTasks),
                                  filter: $state.battle.filter, hideCompleted: $hideCompleted,
                                  resultCount: scope.count - (hideCompleted ? columns[.completed]?.count ?? 0 : 0),
                                  completedCount: done.count) {
                        let placements: [JSON] = done.map { ["task_id": $0["id"], "title": $0["title"]] }
                        attempt { try planner.submit(["kind": "archive", "values": ["placements": .array(placements)]]) }
                    }
                case let .collection(state): TaskCollection(planner: planner, state: state, project: project, filter: pages.battle.filter)
                }
            }
        }
        .onChange(of: column) { editMode = .inactive }
        .onChange(of: hideCompleted) { reconcileSelection() }
        .onChange(of: planner.projects, initial: true) { reconcileSelection() }
        .onAppear {
            if planner.hasTaskDraft && panel == nil { panel = .editor(nil) }
        }
    }

    private func reconcileSelection() {
        pages.battle.reconcile(projects: planner.projects, resolve: planner.resolved, hideCompleted: hideCompleted)
    }

    private func boardHeader(_ columns: [BattleColumn: [JSON]]) -> some View {
        @Bindable var state = pages
        return VStack(spacing: 0) {
            TimeboxTopBar("Tasks") {}
            Color.hairline.frame(height: 1)
            HStack(spacing: 4) {
                projectsMenu
                Spacer(minLength: 0)
                if editMode.isEditing {
                    Button("Done") { editMode = .inactive }
                        .frame(minWidth: 44, minHeight: 48)
                }
                Button { panel = .filters } label: {
                    Image(systemName: "line.3.horizontal.decrease")
                        .font(.system(size: 19, weight: .medium))
                        .foregroundStyle(pages.battle.filter.empty ? Color.ink : Color.planned)
                        .frame(width: 48, height: 48).contentShape(Rectangle())
                }
                .accessibilityLabel("Filters")
                .accessibilityValue(pages.battle.filter.empty ? "" : "Applied")
            }
            .padding(.horizontal, 12).padding(.vertical, 6)
            if showSearch || !search.isEmpty {
                HStack {
                    Image(systemName: "magnifyingglass").foregroundStyle(Color.muted)
                    TextField("Search Tasks", text: $state.battle.search)
                        .textFieldStyle(.plain).focused($searchFocused)
                        .submitLabel(.search)
                    Button("Cancel") {
                        pages.battle.search = ""
                        showSearch = false
                        searchFocused = false
                    }.frame(minHeight: 44)
                }
                .font(.timeboxBody(14))
                .padding(.horizontal, 12)
                .background(Color.card, in: RoundedRectangle(cornerRadius: 12))
                .padding(.horizontal, 12)
                .onAppear { searchFocused = showSearch }
            }
            if typeSize.isAccessibilitySize {
                ScrollViewReader { proxy in
                    ScrollView(.horizontal) {
                        tabs(columns).fixedSize(horizontal: true, vertical: false)
                    }
                    .fixedSize(horizontal: false, vertical: true)
                    .scrollBounceBehavior(.basedOnSize)
                    .onChange(of: column, initial: true) { proxy.scrollTo(column, anchor: .center) }
                }
            } else {
                tabs(columns)
            }
        }
    }

    private func tabs(_ columns: [BattleColumn: [JSON]]) -> some View {
        HStack(spacing: 0) {
            ForEach(visibleColumns) { item in
                let selected = item == column
                let count = columns[item]?.count ?? 0
                Button {
                    withAnimation(reduceMotion ? nil : .easeInOut(duration: 0.22)) { pages.battle.column = item }
                } label: {
                    VStack(spacing: 5) {
                        Text("\(item.rawValue)  \(count)")
                            .font(.timeboxBody(13.5, weight: .medium)).monospacedDigit()
                            .foregroundStyle(selected ? Color.ink : Color.muted)
                        Rectangle().fill(selected ? Color.ink : Color.clear).frame(width: 38, height: 2)
                    }
                    .padding(.vertical, 10)
                    .padding(.horizontal, typeSize.isAccessibilitySize ? 12 : 2)
                    .frame(maxWidth: .infinity, minHeight: 44)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .id(item)
                .accessibilityAddTraits(selected ? .isSelected : [])
                .dropDestination(for: String.self) { ids, _ in
                    guard let id = ids.first.flatMap(Int.init), let row = planner.tasks.first(where: { $0.id == id }),
                          row["recurrence_kind"] != "quota_parent", item != BattleColumn.of(row),
                          row["status"] != "completed" || item == .todo else { return false }
                    move(row, to: item)
                    return true
                }
            }
        }.padding(.horizontal, 8)
    }

    private func taskList(_ lane: BattleColumn, rows: [JSON]) -> some View {
        List {
            if rows.isEmpty {
                emptyColumn(lane)
                    .listRowBackground(Color.clear).listRowSeparator(.hidden)
                    .listRowInsets(EdgeInsets())
            }
            ForEach(rows, id: \.id) { row in
                taskRow(row)
                    .moveDisabled(lane == .completed)
                    .listRowInsets(EdgeInsets(top: 4, leading: 16, bottom: 4, trailing: 16))
                    .listRowSeparator(.hidden)
                    .listRowBackground(
                        RoundedRectangle(cornerRadius: 14)
                            .fill(Color.field).stroke(Color.hairline, lineWidth: 1)
                            .padding(.horizontal, 12)
                    )
            }.onMove { from, to in attempt { try planner.reorder(rows, from: from, to: to) } }
        }
        .listStyle(.plain)
        .listRowSpacing(10)
        .contentMargins(.top, 8, for: .scrollContent)
        .contentMargins(.bottom, 96, for: .scrollContent)
        .scrollContentBackground(.hidden)
        .scrollDismissesKeyboard(.interactively)
        .refreshable { await planner.refresh() }
    }

    private func newTaskButton(showPlus: Bool) -> some View {
        Button { panel = .editor(nil) } label: {
            HStack(spacing: 7) {
                if showPlus { Image(systemName: "plus").font(.system(size: 15)) }
                Text("New task")
            }
            .font(.timeboxBody(14, weight: .medium))
            .padding(.horizontal, 24).padding(.vertical, 8).frame(minHeight: 48)
            .foregroundStyle(Color.onAccent).background(Color.planned, in: Capsule())
        }
        .buttonStyle(.plain)
        .accessibilityLabel("New task")
        .accessibilityIdentifier("battle.add")
    }

    private func emptyColumn(_ lane: BattleColumn) -> some View {
        let filtered = !search.isEmpty || !pages.battle.filter.empty
        let (title, detail) = switch lane {
        case .todo: ("No To Do tasks", "Add a task when you have something to work on. Your next steps will appear here.")
        case .active: ("No active tasks", "Tasks you start appear here, so you can keep track of what’s underway.")
        case .completed: ("No completed tasks yet", "Tasks you mark complete will appear here.")
        }
        return TimeboxEmptyState(
            icon: lane == .completed ? "checkmark.circle" : "checklist",
            title: filtered ? "No matching \(lane.rawValue.lowercased()) tasks" : title,
            detail: filtered ? "Try changing your filters to see more tasks." : detail,
            titleID: filtered ? "No matching tasks" : "No tasks here"
        ) {
            if !search.isEmpty { Button("Clear search") { pages.battle.search = "" }.frame(minHeight: 44) }
            if !pages.battle.filter.empty { Button("Clear filters") { pages.battle.filter = TaskFilter() }.frame(minHeight: 44) }
            if lane == .todo {
                newTaskButton(showPlus: false)
            } else {
                Button("View To Do tasks") { pages.battle.column = .todo }
                    .font(.timeboxBody(14, weight: .medium)).padding(.horizontal, 24)
                    .frame(minHeight: 48).foregroundStyle(Color.onAccent)
                    .background(Color.planned, in: Capsule())
                if lane == .active {
                    Button("New task") { panel = .editor(nil) }
                        .font(.timeboxBody(14, weight: .medium)).frame(minHeight: 44)
                        .accessibilityIdentifier("battle.add")
                }
            }
        }
        .buttonStyle(.borderless)
    }

    private func feedback(_ text: String) -> some View {
        HStack {
            Text(text).font(.footnote)
                .frame(maxWidth: .infinity, alignment: .leading)
            if let undoAction {
                Button { undo(undoAction) } label: {
                    Text("Undo").frame(minWidth: 44, minHeight: 44).contentShape(Rectangle())
                }
            }
            Button { message = nil } label: {
                Image(systemName: "xmark").foregroundStyle(Color.muted)
                    .frame(minWidth: 44, minHeight: 44).contentShape(Rectangle())
            }.accessibilityLabel("Dismiss")
        }
        .padding(.leading).padding(.trailing, 8)
        .background(Color.planSurface)
    }

    private var projectsMenu: some View {
        Menu {
            Section("Tasks") {
                Button("All Tasks", systemImage: "list.bullet.rectangle") { pages.battle.project = nil }
                Button("Admin", systemImage: "tray") { pages.battle.project = 0 }
                Button("Recurring Tasks", systemImage: "repeat") { showingRecurring = true }
            }
            Section("Projects") {
                ForEach(planner.projects, id: \.id) { row in
                    Button(row["name"].string ?? "", systemImage: "folder") { pages.battle.project = row.id }
                }
                Button("Manage Projects", systemImage: "folder.badge.gearshape") { panel = .projects }
            }
            Section("Library") {
                Button("Archive", systemImage: "archivebox") { panel = .collection("archived") }
                Button("Trash", systemImage: "trash") { panel = .collection("trash") }
            }
            Section {
                Button("Search Tasks", systemImage: "magnifyingglass") { showSearch = true }
                if column != .completed {
                    Button(editMode.isEditing ? "Done" : "Reorder Tasks", systemImage: "arrow.up.arrow.down") {
                        editMode = editMode.isEditing ? .inactive : .active
                    }
                }
            }
        } label: {
            let folder = project != nil && project != 0
            HStack(spacing: 7) {
                Image(systemName: folder ? "folder" : "list.bullet.rectangle")
                    .font(.system(size: 16)).foregroundStyle(folder ? Color.projectInk : Color.ink)
                Text(scopeTitle).font(.timeboxBody(14, weight: .medium)).lineLimit(1)
                Image(systemName: "arrowtriangle.down.fill").font(.system(size: 9))
            }
            .padding(.horizontal, 12).frame(minHeight: 48).contentShape(Rectangle())
            .foregroundStyle(Color.muted)
        }
        .buttonStyle(.plain)
        .accessibilityLabel("Projects")
        .accessibilityValue(scopeTitle)
        .accessibilityIdentifier("battle.projects")
    }

    private func taskRow(_ row: JSON) -> some View {
        let column = BattleColumn.of(row)
        return Group {
            if typeSize.isAccessibilitySize {
                VStack(spacing: 0) {
                    details(row).padding(.horizontal, 8)
                    HStack { completion(row); Spacer(); taskMenu(row) }
                }
            } else {
                HStack(alignment: .top, spacing: 0) {
                    completion(row)
                    details(row)
                    taskMenu(row)
                }
            }
        }
        .draggable(String(row.id))
        .contextMenu { actions(row) }
        .swipeActions(allowsFullSwipe: false) {
            Button("Trash", role: .destructive) { trashCandidate = row }
            if column != .completed && row["recurrence_kind"] != "quota_parent" {
                let next: BattleColumn = column == .active ? .todo : .active
                Button(next.rawValue, systemImage: "arrow.left.arrow.right") { move(row, to: next) }.tint(.planned)
            }
        }
    }

    private func completion(_ row: JSON) -> some View {
        let quota = row["recurrence_kind"] == "quota_parent"
        let done = BattleColumn.of(row) == .completed
        return Button {
            if quota { panel = .editor(row) }
            else { move(row, to: done ? .todo : .completed) }
        } label: {
            Image(systemName: quota ? "list.number" : done ? "checkmark.circle" : "circle")
                .font(.system(size: 18, weight: .medium)).foregroundStyle(Color.muted)
                .frame(minWidth: 44, minHeight: 44).contentShape(Rectangle())
        }
        .buttonStyle(.borderless)
        .accessibilityLabel(quota ? "Sessions" : done ? "Reopen" : "Complete")
        .accessibilityValue(row["title"].string ?? "")
    }

    private func taskMenu(_ row: JSON) -> some View {
        let selected = menuTask?.id == row.id
        return Button {
            searchFocused = false
            choosingProject = false
            menuTask = row
        } label: {
            Image(systemName: "ellipsis").font(.system(size: 16, weight: .medium))
                .rotationEffect(.degrees(90)).foregroundStyle(Color.muted)
                .frame(minWidth: 44, minHeight: 44).contentShape(Rectangle())
        }
        .buttonStyle(.borderless)
        .background(selected ? Color.card : .clear, in: Circle())
        .anchorPreference(key: TaskMenuAnchor.self, value: .bounds) { selected ? $0 : nil }
        .accessibilityLabel("Task actions")
        .accessibilityValue(row["title"].string ?? "")
    }

    private func details(_ row: JSON) -> some View {
        let name = row["title"].string ?? ""
        let done = BattleColumn.of(row) == .completed
        let project = row["project"]["name"].string
        let type = row["task_type"]["name"].string
        let due = deadline(row)
        let status = signals(row)
        let ready = !done && !planner.pending(row.id) && DayPlanning.candidates([row], search: "").contains { $0.id == row.id }
        let context = [project, type, due, ready ? "Ready to Plan" : nil, row["blocking_reason"].string].compactMap { $0 }
        return Button { panel = .editor(row) } label: {
            VStack(alignment: .leading, spacing: 0) {
                Text(name).font(.timeboxBody(15, weight: .medium))
                    .strikethrough(done).foregroundStyle(done ? Color.muted : Color.ink)
                    .lineLimit(typeSize.isAccessibilitySize ? nil : 2)
                    .lineSpacing(3).padding(.vertical, 10).padding(.trailing, 12)
                    .frame(minHeight: 44, alignment: .leading)
                if project != nil || type != nil || due != nil {
                    TaskMetadataFlow(gap: 10) {
                        if let project { contextLabel(project, "folder", .projectInk) }
                        if let type { contextLabel(type, "tag") }
                        if let due { contextLabel(due, "calendar", !done && row["overdue"] == true ? .nowLine : .muted) }
                    }.padding(.bottom, 6)
                }
                if !status.isEmpty {
                    TaskMetadataFlow(gap: 6) {
                        ForEach(status, id: \.self) { signal in
                            let alert = signal == "Urgent" || signal == "Blocked"
                            Text(signal)
                                .foregroundStyle(alert ? Color.nowLine : Color.muted)
                                .padding(.vertical, 2).padding(.horizontal, 6).frame(minHeight: 20)
                                .background(alert ? Color.nowLine.opacity(0.08) : Color.card, in: Capsule())
                        }
                    }.padding(.bottom, 6)
                }
            }
            .font(.timeboxBody(11)).foregroundStyle(Color.muted)
            .multilineTextAlignment(.leading).fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading).contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel(name)
        .accessibilityValue((context + status).joined(separator: ", "))
    }

    private func contextLabel(_ text: String, _ icon: String, _ tint: Color = .muted) -> some View {
        HStack(spacing: 4) {
            Image(systemName: icon).font(.system(size: 11)).foregroundStyle(tint)
            Text(text)
        }.frame(minHeight: 16)
    }

    private func deadline(_ row: JSON) -> String? {
        let time = TrackingTime.parse(row["deadline_at"])
        guard let date = time ?? InsightDates(planner.clock).date(row["deadline_date"].string) else { return nil }
        let calendar = planner.clock.calendar
        var style = Date.FormatStyle.dateTime.month().day()
        if !calendar.isDate(date, equalTo: planner.clock.now, toGranularity: .year) { style = style.year() }
        if time != nil { style = style.hour().minute() }
        style.timeZone = calendar.timeZone
        let overdue = BattleColumn.of(row) != .completed && row["overdue"] == true
        return "Due " + date.formatted(style) + (overdue ? " · overdue" : "")
    }

    private func signals(_ row: JSON) -> [String] {
        var parts = [String]()
        if BattleColumn.of(row) != .completed {
            if row["urgency"] == "high" { parts.append("Urgent") }
            if row["importance"] == "high" { parts.append("Important") }
            if row["is_blocked"] == true { parts.append("Blocked") }
        }
        let children = row["subtasks"].array
        if !children.isEmpty { parts.append("\(children.filter { $0["checked"] == true }.count)/\(children.count) subtasks") }
        return parts
    }

    @ViewBuilder private func actions(_ row: JSON) -> some View {
        let column = BattleColumn.of(row)
        if TaskMenu.canMove(row) {
            Button("Move to project", systemImage: "folder") {
                choosingProject = true
                menuTask = row
            }
        }
        Button("Details", systemImage: "pencil") { panel = .editor(row) }
        if row["recurrence_kind"] == "quota_parent" {
            Button("Sessions", systemImage: "list.number") { panel = .editor(row) }
        } else if column != .completed {
            if row["is_blocked"] != true {
                if !row["recurrence_kind"].isNull {
                    Button(row["ready_to_plan"] == true ? "Remove from Ready to Plan" : "Ready to Plan") { toggleReady(row) }
                }
                Button("Start tracking", systemImage: "play") { tracking.showStart(task: row) }.disabled(row.id < 0)
            }
            if row["is_blocked"] == true {
                Button("Unblock") { setBlocked(row, blocked: false) }
            } else {
                Button("Block") { reason = ""; blocking = row }
            }
            ForEach(BattleColumn.allCases.filter { $0 != column }) { target in
                Button(target.rawValue) { move(row, to: target) }
            }

        } else { Button("Reopen") { move(row, to: .todo) } }
        if column != .completed {
            Button("Move to top", systemImage: "arrow.up.to.line") { attempt { try planner.moveToBoundary(row, top: true) } }
            Button("Move to bottom", systemImage: "arrow.down.to.line") { attempt { try planner.moveToBoundary(row, top: false) } }
        }
        Button("Trash", role: .destructive) { trashCandidate = row }
    }

    private func attempt(_ change: () throws -> Void) {
        do { try change() } catch { notify(error.localizedDescription) }
    }
    private func taskPopup(_ row: JSON, anchor: Anchor<CGRect>) -> some View {
        TaskMenu(task: row, projects: planner.projects, anchor: anchor, choosing: $choosingProject,
                 dismiss: { menuTask = nil },
                 toggleBlock: {
                     if row["is_blocked"] == true { setBlocked(row, blocked: false) }
                     else { reason = ""; blocking = row }
                 },
                 reopen: { move(row, to: .todo) },
                 trash: { trashCandidate = row }) { project, name in
            attempt {
                let operation = try planner.moveProject(row, to: project)
                notify("Moved to \(name)", undo: .queued(operation))
            }
        }
    }

    private func notify(_ text: String, undo: UndoAction? = nil) { message = text; undoAction = undo }
    private func trash(_ row: JSON) {
        attempt { notify("Moved to Trash", undo: .queued(try planner.trash(row))) }
    }
    private func setBlocked(_ row: JSON, blocked: Bool) {
        let text = reason.trimmingCharacters(in: .whitespacesAndNewlines)
        attempt { try planner.edit(row, changes: [
            "is_blocked": .bool(blocked), "blocking_reason": blocked && !text.isEmpty ? .string(text) : .null
        ]) }
    }
    private func toggleReady(_ row: JSON) {
        attempt { try planner.edit(row, changes: ["ready_to_plan": .bool(row["ready_to_plan"] != true)]) }
    }
    private func move(_ row: JSON, to target: BattleColumn) {
        guard target != BattleColumn.of(row), row["recurrence_kind"] != "quota_parent" else { return }
        let completed = BattleColumn.of(row) == .completed
        if !row["recurring_template_id"].isNull && (completed || target == .completed) {
            Task {
                do {
                    let response = try await planner.request(.post, "tasks/\(row.id)/" + (completed ? "reopen" : "complete"))
                    if !completed { notify("Task completed", undo: .online(row.id, response["undo_token"])) }
                } catch { notify((error as? HTTPFailure)?.detail ?? error.localizedDescription) }
            }
        } else if target == .completed {
            attempt { notify("Task completed", undo: .queued(try planner.complete(row))) }
        } else if completed {
            attempt { try planner.submit(["kind": "reopen", "target": row["id"], "expected": row.fields(["status", "completed_at"])]) }
        } else {
            attempt { try planner.moveToColumn(row, to: target, visible: scope) }
        }
    }
    private func undo(_ action: UndoAction) {
        message = nil
        switch action {
        case let .queued(id): attempt { try planner.undo(id) }
        case let .online(id, token):
            Task {
                do { try await planner.request(.post, "tasks/\(id)/undo-completion", body: ["undo_token": token]) }
                catch { notify(error.localizedDescription) }
            }
        }
    }
}

/// Metadata wraps between labels, including when Dynamic Type changes the available space.
private struct TaskMetadataFlow: Layout {
    let gap: CGFloat

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        arrange(subviews, width: proposal.width ?? .infinity, origin: nil)
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        _ = arrange(subviews, width: bounds.width, origin: bounds.origin)
    }

    private func arrange(_ subviews: Subviews, width: CGFloat, origin: CGPoint?) -> CGSize {
        var x: CGFloat = 0, y: CGFloat = 0, height: CGFloat = 0, used: CGFloat = 0
        for item in subviews {
            let proposal = ProposedViewSize(width: min(item.sizeThatFits(.unspecified).width, width), height: nil)
            let size = item.sizeThatFits(proposal)
            if x > 0 && x + size.width > width {
                x = 0
                y += height + 4
                height = 0
            }
            if let origin {
                item.place(at: CGPoint(x: origin.x + x, y: origin.y + y), anchor: .topLeading, proposal: proposal)
            }
            used = max(used, x + size.width)
            x += size.width + gap
            height = max(height, size.height)
        }
        return CGSize(width: used, height: y + height)
    }
}
