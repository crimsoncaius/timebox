import SwiftUI
import TimeboxCore

struct BattleFilters: View {
    let types: [JSON]
    let counts: [String: Int]
    @Binding var filter: TaskFilter
    @Binding var hideCompleted: Bool
    let resultCount: Int
    let completedCount: Int
    let archive: () -> Void
    @Environment(\.dismiss) private var dismiss
    @Environment(\.dynamicTypeSize) private var typeSize
    @State private var search = ""
    @State private var archiving = false
    private static let initialHeight = PresentationDetent.height(504)
    @State private var height = initialHeight

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                HStack {
                    Text("Filters").font(.heading(19)).tracking(-0.38).accessibilityAddTraits(.isHeader)
                    Spacer()
                    if !filter.empty {
                        Button("Clear all") { filter = TaskFilter() }
                            .font(.timeboxBody(12.5, weight: .medium)).frame(minHeight: 44)
                    }
                }
                choices("Urgency", $filter.urgency)
                choices("Importance", $filter.importance)
                typeFilter
                Color.hairline.frame(height: 1)
                Toggle(isOn: $hideCompleted) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("Hide completed").font(.timeboxBody(14, weight: .medium))
                        Text("Keeps finished work out of the board")
                            .font(.timeboxBody(11.5)).foregroundStyle(Color.muted)
                    }
                }
                if completedCount > 0 {
                    Button("Archive completed (\(completedCount))", systemImage: "archivebox") { archiving = true }
                        .font(.timeboxBody(13, weight: .medium)).foregroundStyle(Color.muted).frame(minHeight: 44)
                        .confirmationDialog("Archive \(completedCount) completed Tasks?", isPresented: $archiving,
                                            titleVisibility: .visible) {
                            Button("Archive completed") { archive(); dismiss() }
                        }
                }
            }
            .foregroundStyle(Color.ink)
            .padding(.horizontal, 20).padding(.top, 36).padding(.bottom, 12)
        }
        .scrollDismissesKeyboard(.interactively)
        .scrollBounceBehavior(.basedOnSize)
        .safeAreaInset(edge: .bottom, spacing: 0) {
            Button("Show \(resultCount) \(resultCount == 1 ? "task" : "tasks")") { dismiss() }
                .buttonStyle(TimeboxPrimaryButton(height: 50, fullWidth: true))
                .padding(.horizontal, 20).padding(.bottom, 16).padding(.top, 8)
                .background(Color.field)
        }
        .background(Color.field)
        .presentationDetents(typeSize.isAccessibilitySize ? [.large] : [Self.initialHeight, .large],
                             selection: typeSize.isAccessibilitySize ? .constant(.large) : $height)
        .presentationDragIndicator(.visible)
        .tint(Color.planned)
    }

    private func heading(_ title: String) -> some View {
        Text(title.uppercased()).font(.timeboxBody(10.5, weight: .medium)).tracking(1.68)
            .foregroundStyle(Color.muted).accessibilityLabel(title).accessibilityAddTraits(.isHeader)
    }

    private var typeFilter: some View {
        let paths = TaskTypeRules.choices(types, allowUnset: true).compactMap { $0["name"].string }
        let query = search.trimmingCharacters(in: .whitespacesAndNewlines)
        let results = paths.filter { query.isEmpty || $0.localizedCaseInsensitiveContains(query) }
        let shape = RoundedRectangle(cornerRadius: 12)
        return VStack(alignment: .leading, spacing: 8) {
            heading("Task type")
            if !filter.paths.isEmpty {
                ScrollView(.horizontal) {
                    HStack(spacing: 6) {
                        ForEach(filter.paths.sorted(), id: \.self) { path in
                            Button { filter.togglePath(path) } label: {
                                HStack {
                                    Text(path)
                                    Image(systemName: "xmark").accessibilityHidden(true)
                                }
                                .font(.timeboxBody(12.5)).padding(.horizontal, 12)
                                .frame(minHeight: 34).background(Color.selected, in: Capsule())
                                .overlay(Capsule().strokeBorder(Color.outlineVariant))
                                .frame(minHeight: 44).contentShape(Rectangle())
                            }
                            .accessibilityLabel("Remove \(path)")
                        }
                    }
                }.scrollIndicators(.hidden)
            }
            HStack(spacing: 8) {
                Image(systemName: "magnifyingglass").accessibilityHidden(true)
                TextField("Search types", text: $search, prompt: Text("Search types").foregroundColor(.muted))
                    .textInputAutocapitalization(.never).autocorrectionDisabled()
                    .accessibilityIdentifier("battle.filterType")
                if !search.isEmpty {
                    Button { search = "" } label: {
                        Image(systemName: "xmark.circle.fill").frame(width: 44, height: 44)
                    }.accessibilityLabel("Clear search")
                }
            }
            .font(.timeboxBody(13.5)).foregroundStyle(Color.muted)
            .padding(.horizontal, 12).frame(minHeight: 44)
            .background(Color.paper, in: shape).overlay(shape.strokeBorder(Color.hairline))
            Group {
                if results.isEmpty {
                    Text(paths.isEmpty ? "No task types yet." : "No type matches that path.")
                        .font(.timeboxBody(12.5)).foregroundStyle(Color.muted)
                        .padding(.horizontal, 12).frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
                } else {
                    ScrollView {
                        LazyVStack(spacing: 0) {
                            ForEach(results, id: \.self) { path in typeResult(path) }
                        }
                    }
                    .frame(height: min(220, CGFloat(results.count) * 48))
                    .scrollBounceBehavior(.basedOnSize)
                }
            }
            .background(Color.paper, in: shape).clipShape(shape).overlay(shape.strokeBorder(Color.hairline))
        }
    }

    private func typeResult(_ path: String) -> some View {
        let covered = filter.covers(path)
        let checked = filter.paths.contains(path)
        return Button { filter.togglePath(path) } label: {
            HStack {
                Text(path).font(.timeboxBody(13.5)).multilineTextAlignment(.leading)
                Spacer(minLength: 4)
                Text("\(counts[path, default: 0])").font(.timeboxBody(11)).foregroundStyle(Color.muted)
                Image(systemName: covered || checked ? "checkmark.square.fill" : "square")
                    .foregroundStyle(checked ? Color.planned : Color.outline)
            }
            .padding(.horizontal, 12).frame(minHeight: 48)
            .background(checked ? Color.planTint : .clear).contentShape(Rectangle())
        }
        .buttonStyle(.plain).disabled(covered)
        .accessibilityValue(covered ? "Included by parent" : (checked ? "Selected" : ""))
    }

    private func choices(_ label: String, _ selection: Binding<Set<String>>) -> some View {
        let layout = typeSize.isAccessibilitySize ? AnyLayout(VStackLayout(spacing: 7)) : AnyLayout(HStackLayout(spacing: 7))
        return VStack(alignment: .leading, spacing: 9) {
            heading(label)
            layout {
                ForEach(["low", "medium", "high"], id: \.self) { option in
                    let selected = selection.wrappedValue.contains(option)
                    Button {
                        if !selection.wrappedValue.insert(option).inserted { selection.wrappedValue.remove(option) }
                    } label: {
                        Text(option.capitalized).font(.timeboxBody(13, weight: .medium))
                            .frame(maxWidth: .infinity, minHeight: 40)
                            .foregroundStyle(selected ? Color.onSelected : Color.ink)
                            .background(selected ? Color.selected : .clear, in: RoundedRectangle(cornerRadius: 12))
                            .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(selected ? Color.outlineVariant : .hairline))
                            .frame(minHeight: 44).contentShape(Rectangle())
                    }
                    .accessibilityAddTraits(selected ? .isSelected : [])
                }
            }
        }
    }
}

extension PlannerStore {
    func projectTaskCount(_ project: Int) async throws -> Int {
        try await flush()
        let id = resolved(project)
        guard id > 0 else { throw PlannerFailure.waiting }
        var count = 0
        for state in ["active", "archived", "trash"] {
            let collection = try await request(.get, "tasks", query: [.init(name: "state", value: state)])
            guard case let .array(tasks) = collection["items"] else { throw PlannerFailure.inconsistent }
            count += tasks.filter { $0["project_id"].int == id }.count
        }
        return count
    }
}

struct ProjectsView: View {
    let planner: PlannerStore
    let selectedID: Int?
    @Environment(\.dismiss) private var dismiss
    @State private var editMode: EditMode = .inactive
    @State private var name = ""
    @State private var changing: JSON?
    @State private var editing = false
    @State private var deleting: JSON?
    @State private var message: String?
    @State private var counting = false
    @State private var affected = 0

    var body: some View {
        VStack(spacing: 0) {
            TimeboxTopBar("Projects") {
                if planner.projects.count > 1 { EditButton().frame(minWidth: 44, minHeight: 44) }
                Button("Close") { dismiss() }.frame(minWidth: 44, minHeight: 44)
            }
            List {
                if let message { Text(message).foregroundStyle(Color.nowLine) }
                if counting { ProgressView("Checking Tasks in this Project…") }
                ForEach(planner.projects, id: \.id) { project in
                    projectRow(project)
                        .swipeActions(allowsFullSwipe: false) {
                            Button("Delete", role: .destructive) { prepareDeletion(project) }
                        }
                        .contextMenu {
                            Button("Delete Project", systemImage: "trash", role: .destructive) { prepareDeletion(project) }
                        }
                        .listRowInsets(EdgeInsets(top: 0, leading: 20, bottom: 0, trailing: 12))
                        .listRowBackground(Color.clear)
                }
                .onMove { from, to in
                    let ids = planner.projects.map { $0["id"] }
                    var next = ids
                    next.move(fromOffsets: from, toOffset: to)
                    submit(["kind": "project_order", "expected": ["ids": .array(ids)], "values": ["ids": .array(next)]])
                }
                Button("New Project", systemImage: "plus") { changing = nil; name = ""; editing = true }
                    .frame(minHeight: 44).listRowBackground(Color.clear).listRowSeparator(.hidden)
            }
            .font(.timeboxBody(13.5))
            .listStyle(.plain)
            .scrollContentBackground(.hidden)
        }
        .environment(\.editMode, $editMode)
        .background(Color.paper)
        .disabled(counting)
        .navigationTitle("Projects")
        .toolbar(.hidden, for: .navigationBar)
        .presentationDragIndicator(.visible)
        .alert(changing == nil ? "New Project" : "Rename Project", isPresented: $editing) {
            TextField("Name", text: $name)
            Button("Save") {
                let clean = name.trimmingCharacters(in: .whitespacesAndNewlines)
                guard !clean.isEmpty, clean.count <= 200 else { message = "Use 1–200 characters."; return }
                let values: JSON = ["name": .string(clean)]
                if let changing {
                    submit(["kind": "project_edit", "target": changing["id"], "values": values, "expected": changing.fields(["name"])])
                } else { submit(["kind": "project_create", "values": values]) }
            }
            Button("Cancel", role: .cancel) {}
        }
        .confirmationDialog("Delete this Project and all its Tasks?", isPresented: Binding(
            get: { deleting != nil }, set: { if !$0 { deleting = nil } }), titleVisibility: .visible, presenting: deleting) { row in
            Button("Delete Project and Tasks", role: .destructive) {
                Task {
                    do {
                        try await planner.flush()
                        try await planner.request(.delete, "projects/\(planner.resolved(row.id))")
                    } catch { message = (error as? HTTPFailure)?.detail ?? error.localizedDescription }
                }
            }
        } message: { row in
            Text("Deleting “\(row["name"].string ?? "Project")” permanently removes \(affected) \(affected == 1 ? "Task" : "Tasks"), including any in Archive and Trash.")
        }
    }
    private func projectRow(_ project: JSON) -> some View {
        let label = project["name"].string ?? ""
        func edit() {
            changing = project
            name = label
            editing = true
        }
        return HStack(spacing: 8) {
            Button(action: edit) {
                HStack(spacing: 8) {
                    if selectedID == project.id {
                        Circle().fill(Color.projectInk).frame(width: 10, height: 10)
                    } else {
                        Image(systemName: "folder").font(.system(size: 16)).foregroundStyle(Color.muted)
                    }
                    Text(label).foregroundStyle(Color.ink).multilineTextAlignment(.leading)
                }
                .frame(maxWidth: .infinity, minHeight: 48, alignment: .leading).contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityLabel(label)
            .accessibilityAddTraits(selectedID == project.id ? .isSelected : [])
            Menu {
                Button("Edit", systemImage: "pencil", action: edit)
                Button("Delete", systemImage: "trash", role: .destructive) { prepareDeletion(project) }
            } label: {
                Image(systemName: "ellipsis").font(.system(size: 16, weight: .medium)).foregroundStyle(Color.muted)
                    .frame(width: 48, height: 48).contentShape(Rectangle())
            }
            .buttonStyle(.borderless)
            .accessibilityLabel("More actions for \(label)")
        }
    }
    private func prepareDeletion(_ project: JSON) {
        guard !counting else { return }
        counting = true
        message = nil
        Task {
            defer { counting = false }
            do {
                affected = try await planner.projectTaskCount(project.id)
                deleting = project
            } catch { message = (error as? HTTPFailure)?.detail ?? error.localizedDescription }
        }
    }
    private func submit(_ action: JSON) {
        do { try planner.submit(action); message = nil } catch { message = error.localizedDescription }
    }
}

struct TaskCollection: View {
    let planner: PlannerStore
    let state: String
    let project: Int?
    let filter: TaskFilter
    @Environment(\.dismiss) private var dismiss
    @Environment(\.dynamicTypeSize) private var typeSize
    @State private var rows = [JSON]()
    @State private var serverOffset: TimeInterval?
    @State private var message: String?
    @State private var deleting: JSON?
    @State private var loading = true
    @State private var search = ""

    private var visible: [JSON] {
        let id = project.map(planner.resolved)
        return rows.filter { task in
            (id == nil || (task["project_id"].int ?? 0) == id) && filter.includes(task) &&
            (search.isEmpty || task["title"].string?.localizedCaseInsensitiveContains(search) == true)
        }
    }

    static func details(_ task: JSON, serverNow: Date?) -> String {
        var parts = [task["project"]["name"].string ?? "No Project"]
        if let parent = task["parent_title"].string { parts.append(parent) }
        if let serverNow, let deleted = TrackingTime.parse(task["deleted_at"]) {
            let elapsed = max(0, Int(serverNow.timeIntervalSince(deleted) / 86_400))
            let remaining = max(0, 30 - elapsed)
            parts.append("\(remaining) \(remaining == 1 ? "day" : "days") remaining")
        }
        return parts.joined(separator: " · ")
    }

    var body: some View {
        let tasks = visible
        ScrollView {
            LazyVStack(spacing: 10) {
                if let message { Text(message).foregroundStyle(Color.nowLine) }
                if loading { ProgressView() }
                else if tasks.isEmpty && message == nil { emptyCollection }
                ForEach(tasks, id: \.id) { row in
                    collectionRow(row).padding(.horizontal, 16)
                }
            }
            .padding(.vertical, 16)
        }
        .background(Color.paper)
        .navigationTitle(state == "trash" ? "Trash" : "Archive")
        .navigationBarTitleDisplayMode(.inline)
        .searchable(text: $search)
        .toolbar { Button("Done") { dismiss() } }
        .presentationDragIndicator(.visible)
        .task { await load() }.refreshable { await load() }
        .confirmationDialog("Permanently delete this Task?", isPresented: Binding(
            get: { deleting != nil }, set: { if !$0 { deleting = nil } }), titleVisibility: .visible, presenting: deleting) { row in
            Button("Delete permanently", role: .destructive) { change(row, permanently: true) }
        } message: { row in
            Text("\(row["title"].string ?? "Task") · \(Self.details(row, serverNow: nil)). This can’t be undone.")
        }
    }
    @ViewBuilder private var emptyCollection: some View {
        if !search.isEmpty || !filter.empty || project != nil {
            TimeboxEmptyState(icon: "magnifyingglass", title: "No matching Tasks",
                              detail: "Try changing your search or your board filters.") {
                if !search.isEmpty { Button("Clear search") { search = "" }.frame(minHeight: 44) }
            }
        } else if state == "trash" {
            TimeboxEmptyState(icon: "trash", title: "Trash is empty",
                              detail: "Tasks you delete stay here for 30 days, so you have time to restore them.") {}
        } else {
            TimeboxEmptyState(icon: "archivebox", title: "No archived tasks",
                              detail: "Completed tasks you archive appear here. You can restore them to the board any time.") {}
        }
    }

    private func collectionRow(_ row: JSON) -> some View {
        let layout = typeSize.isAccessibilitySize ? AnyLayout(VStackLayout(alignment: .leading, spacing: 4)) :
            AnyLayout(HStackLayout(spacing: 16))
        return VStack(alignment: .leading, spacing: 4) {
            Text(row["title"].string ?? "").font(.timeboxBody(13.5, weight: .medium)).foregroundStyle(Color.ink)
            Group {
                if let serverOffset, state == "trash" {
                    TimelineView(.periodic(from: .now, by: 60)) { context in
                        Text(Self.details(row, serverNow: context.date.addingTimeInterval(serverOffset)))
                    }
                } else { Text(Self.details(row, serverNow: nil)) }
            }
            .font(.timeboxBody(12)).foregroundStyle(Color.muted)
            layout {
                Button("Restore") { change(row, permanently: false) }.frame(minHeight: 44)
                if state == "trash" {
                    Button("Delete permanently", role: .destructive) { deleting = row }
                        .frame(minHeight: 44).foregroundStyle(Color.nowLine)
                }
            }.font(.timeboxBody(13.5, weight: .medium))
        }
        .padding(.horizontal, 14).padding(.top, 14).padding(.bottom, 6)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.card, in: RoundedRectangle(cornerRadius: 14))
    }
    private func load() async {
        defer { loading = false }
        do {
            try await planner.flush()
            let result = try await planner.request(.get, "tasks", query: [.init(name: "state", value: state)])
            rows = result["items"].array
            serverOffset = TrackingTime.parse(result["server_now_iso"])?.timeIntervalSinceNow
            message = nil
        } catch { message = (error as? HTTPFailure)?.detail ?? error.localizedDescription }
    }
    private func change(_ row: JSON, permanently: Bool) {
        Task {
            do {
                let operation = permanently ? "permanent" : (state == "trash" ? "restore" : "unarchive")
                try await planner.request(permanently ? .delete : .post, "tasks/\(row.id)/\(operation)")
                await load()
            } catch { message = (error as? HTTPFailure)?.detail ?? error.localizedDescription }
        }
    }
}
