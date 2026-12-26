import SwiftUI
import TimeboxCore

enum TaskTypeRules {
    static let neutral = "unspecified"

    // Tasks and recurring series can be unset. Blocks instead have a fixed
    // neutral category which remains available in the other pickers.
    static func choices(_ types: [JSON], allowUnset: Bool) -> [JSON] {
        allowUnset ? types.filter { $0["name"].string != neutral } : types
    }

    /// The path Android and web store for this input, or nil when it names nothing.
    static func canonical(_ input: String) -> String? {
        let parts = input.components(separatedBy: "/").map(collapsed).filter { !$0.isEmpty }
        return parts.isEmpty ? nil : parts.joined(separator: "/").lowercased()
    }

    static func collapsed(_ input: String) -> String {
        input.split(whereSeparator: \.isWhitespace).joined(separator: " ")
    }

    static func search(_ types: [JSON], _ query: String, selected: Int? = nil) -> [JSON] {
        guard let path = canonical(query) else {
            return types.sorted { left, right in
                if (left.id == selected) != (right.id == selected) { return left.id == selected }
                let a = left["name"].string ?? "", b = right["name"].string ?? ""
                if (a == neutral) != (b == neutral) { return b == neutral }
                let first = left["usage_count"].int ?? 0, second = right["usage_count"].int ?? 0
                return first == second ? a < b : first > second
            }
        }
        return types.filter { ($0["name"].string.flatMap(canonical) ?? "").localizedCaseInsensitiveContains(path) }
    }

    /// Older versions could save a path with repeated spaces. Reuse it instead
    /// of adding one that looks the same.
    static func named(_ path: String, in types: [JSON]) -> JSON? {
        types.first { $0["name"].string == path } ?? types.first { $0["name"].string.flatMap(canonical) == path }
    }

    static func nestedPaths(_ types: [JSON], source: String, destination: String) -> [String] {
        types.compactMap { row in
            guard let name = row["name"].string, name.hasPrefix(source + "/") else { return nil }
            return destination + name.dropFirst(source.count)
        }.sorted()
    }

    static func canMerge(_ source: JSON, into target: JSON?) -> Bool {
        guard let name = source["name"].string, let destination = target?["name"].string,
              name != neutral, destination != neutral, name != destination else { return false }
        return !name.hasPrefix(destination + "/") && !destination.hasPrefix(name + "/")
    }

    // task_usage_count already includes active, archived, and trashed Tasks.
    static func totalUsage(_ counts: JSON) -> Int {
        ["usage_count", "task_usage_count", "recurring_template_usage_count", "time_goal_usage_count"]
            .reduce(0) { $0 + (counts[$1].int ?? 0) }
    }
}

/// The automatic Task Type a draft is showing. Another draft of the same name can
/// be offered something else, so Save sends this one instead of leaving it out.
struct InferredTaskType: Equatable {
    let name: String
    let path: String
    let id: Int?

    init?(_ preview: JSON, name: String, choices: [JSON], allowUnset: Bool) {
        self.name = name
        if let path = preview["new_path"].string, !allowUnset || path != TaskTypeRules.neutral {
            self.path = path
            id = nil
        } else if let type = choices.first(where: { $0.id == preview["task_type_id"].int }), let path = type["name"].string {
            self.path = path
            id = type.id
        } else { return nil }
    }

    /// Nothing once the title or catalog has moved on from what was shown.
    func fields(title: String, types: [JSON]) -> JSON {
        guard TaskTypeRules.collapsed(title) == name else { return [:] }
        guard let id else { return ["task_type_path": .string(path)] }
        return types.contains { $0.id == id } ? ["task_type_id": .int(id)] : [:]
    }
}

extension PlannerStore {
    static func normalizedTypePath(_ input: String) throws -> String {
        guard let path = TaskTypeRules.canonical(input) else { throw PlannerFailure.invalid }
        return path
    }

    @discardableResult
    func saveType(_ input: String, replacing type: JSON? = nil) throws -> Int {
        let name = try Self.normalizedTypePath(input)
        if let type, type["name"].string == TaskTypeRules.neutral || name == TaskTypeRules.neutral {
            throw PlannerFailure.invalid
        }
        let parts = name.components(separatedBy: "/")
        let existing = Set(types.compactMap { $0["name"].string })
        if let match = type == nil ? TaskTypeRules.named(name, in: types) : types.first(where: { $0["name"].string == name }) {
            guard type == nil || type?.id == match.id else { throw PlannerFailure.invalid }
            return match.id
        }
        let paths = parts.indices.map { parts[...$0].joined(separator: "/") }.filter {
            !existing.contains($0) && (type == nil || $0 != name)
        }
        let values: JSON = ["name": .string(name), "paths": .array(paths.map(JSON.string))]
        if let type, let old = type["name"].string {
            guard !name.hasPrefix(old + "/") else { throw PlannerFailure.invalid }
            let children: [JSON] = types.filter { $0["name"].string?.hasPrefix(old + "/") == true }.map {
                ["task_type_id": $0["id"], "name": $0["name"]]
            }
            return try submit(["kind": "type_edit", "target": type["id"], "values": values,
                               "expected": ["name": type["name"], "children": .array(children)]])
        }
        return try submit(["kind": "type_create", "values": values])
    }
}

struct TaskTypeField: View {
    let planner: PlannerStore
    @Binding var selection: Int?
    var title = "Task Type"
    var suggestionFor = ""
    var automatic = false
    // Creation forms send the path with the owning record. Cancelling a draft
    // must never add entries to the shared Task Type catalog.
    var draftPath: Binding<String?>? = nil
    /// A new path already saved with the record, before sync adds it to the catalog.
    var savedPath: String? = nil
    var inferred: Binding<InferredTaskType?>? = nil
    var allowUnset = false
    var unsetLabel = "None"
    var recommendationEnabled = true
    @State private var preview: JSON = .null
    @State private var identifying = false
    @State private var showingPathHelp = false
    @GestureState private var pull: CGFloat = 0
    @State private var picking = false
    @State private var query = ""
    @State private var error: String?
    @State private var recommendation: JSON = .null

    private struct Context: Equatable {
        let name: String
        let query: String
        let catalog: [JSON]
        let automatic: Bool
    }

    private var choices: [JSON] { TaskTypeRules.choices(planner.types, allowUnset: allowUnset) }

    private var context: Context {
        let name = TaskTypeRules.collapsed(suggestionFor)
        return Context(name: String(name.prefix(2000)), query: picking ? String(query.prefix(2000)) : "",
                       catalog: planner.types, automatic: automatic && selection == nil && draftPath?.wrappedValue == nil)
    }

    private func lookup(_ request: Context, infer: Bool) async throws -> JSON {
        let payload: JSON = ["name": .string(request.name), "automatic": .bool(infer),
                             "picker_query": infer ? "" : .string(request.query)]
        let response = try await planner.account.data(.init(.post, "task-types/recommendation",
                                                            body: JSONEncoder().encode(payload)))
        try Task.checkCancellation()
        guard request == context else { throw CancellationError() }
        return try JSONDecoder().decode(JSON.self, from: response)
    }

    private var hint: String? {
        guard context.automatic else { return nil }
        if let shown = InferredTaskType(preview, name: context.name, choices: choices, allowUnset: allowUnset) {
            return "Inferred · " + shown.path + (shown.id == nil ? " (new)" : "")
        }
        return identifying ? "Identifying…" : nil
    }

    var body: some View {
        Button {
            query = ""
            error = nil
            picking = true
        } label: {
            LabeledContent(title) {
                let id = selection.map(planner.resolved)
                let selected = choices.first(where: { $0.id == id })?["name"].string
                // A type deleted on another device stays visible as a choice to replace.
                let missing = id != nil && planner.ready && !planner.types.contains { $0.id == id }
                Text(draftPath?.wrappedValue ?? selected ?? savedPath ?? hint ??
                     (missing ? TaskDetail.unavailable : allowUnset ? unsetLabel : "Choose…"))
            }
        }
        .task(id: Context(name: context.name, query: "", catalog: context.catalog, automatic: context.automatic)) {
            preview = .null
            inferred?.wrappedValue = nil
            identifying = false
            guard context.automatic, !context.name.isEmpty else { return }
            do {
                try await Task.sleep(for: .milliseconds(450))
                identifying = true
                let shown = context
                preview = try await lookup(shown, infer: true)
                inferred?.wrappedValue = InferredTaskType(preview, name: shown.name, choices: choices, allowUnset: allowUnset)
            } catch {}
            if !Task.isCancelled { identifying = false }
        }
        .fullScreenCover(isPresented: $picking) {
            GeometryReader { geometry in
                ZStack(alignment: .bottom) {
                    Color.black.opacity(0.4).ignoresSafeArea()
                        .onTapGesture { picking = false }
                        .accessibilityHidden(true)
                    picker
                        .frame(height: geometry.size.height * 0.8)
                        .background {
                            UnevenRoundedRectangle(topLeadingRadius: 24, topTrailingRadius: 24)
                                .fill(Color.field).ignoresSafeArea(.container, edges: .bottom)
                        }
                        .offset(y: pull)
                }
            }
            .presentationBackground(.clear)
            .interactiveDismissDisabled()
        }
    }

    private var picker: some View {
        VStack(spacing: 12) {
            VStack(spacing: 12) {
                Capsule().fill(.secondary).frame(width: 34, height: 4)
                Text("Choose a Task Type").font(.heading(28))
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .accessibilityAddTraits(.isHeader)
            }
            .padding(.top, 16)
            .contentShape(Rectangle())
            .gesture(DragGesture()
                .updating($pull) { value, offset, _ in offset = max(0, value.translation.height) }
                .onEnded { value in
                    if value.translation.height > 64 { picking = false }
                })
            HStack {
                HStack {
                    Image(systemName: "magnifyingglass").foregroundStyle(.secondary)
                    TextField(choices.isEmpty ? "Name this type, e.g. coding/ai" : "Search or create a type", text: $query)
                        .textInputAutocapitalization(.never).autocorrectionDisabled()
                        .accessibilityIdentifier("task-type-search")
                    if !query.isEmpty {
                        Button("Clear search", systemImage: "xmark.circle.fill") { query = "" }
                            .labelStyle(.iconOnly)
                    }
                }
                .padding(12)
                .overlay { RoundedRectangle(cornerRadius: 12).stroke(Color.outlineVariant) }
                Button { showingPathHelp = true } label: {
                    Image(systemName: "info.circle").font(.title3).frame(width: 44, height: 44)
                }
                .foregroundStyle(Color.muted)
                .accessibilityLabel("Help: Task Type Paths")
                .popover(isPresented: $showingPathHelp) {
                    Text("Use / to nest a Task Type Path, such as coding/ai. Creating a nested path also creates any missing parent Task Types.")
                        .font(.timeboxBody(13.5)).padding(16).frame(maxWidth: 300)
                        .presentationCompactAdaptation(.popover)
                }
            }
            results
            Button("Done") { picking = false }
                .buttonStyle(TimeboxPrimaryButton(height: 44, fullWidth: true))
                .accessibilityIdentifier("task-type-done")
        }
        .padding(.horizontal, 20).padding(.bottom, 12)
        .accessibilityAction(.escape) { picking = false }
    }

    private func typeOption(_ row: JSON) -> some View {
        Button { choose(row.id) } label: {
            HStack {
                Text(row["name"].string ?? "")
                if recommendation["task_type_id"].int == row.id { Image(systemName: "sparkles") }
                Spacer()
                if row.id == selection.map(planner.resolved) { Image(systemName: "checkmark") }
            }
        }
    }

    private var results: some View {
        List {
            let selected = selection.map(planner.resolved)
            let rows = TaskTypeRules.search(choices, query, selected: selected)
            let emptyQuery = TaskTypeRules.canonical(query) == nil
            let showUnset = allowUnset && emptyQuery
            let pinned = emptyQuery && rows.first?.id == selected ? rows.first : nil
            if let pinned { typeOption(pinned) }
            else if showUnset { Button(unsetLabel) { choose(nil) } }
            if let error { Text(error).foregroundStyle(.red) }
            if let name = hint { Text(name).foregroundStyle(.secondary) }
            if let suggested = choices.first(where: { $0.id == recommendation["task_type_id"].int }),
               suggested["name"].string != TaskTypeRules.neutral, suggested.id != selection.map(planner.resolved) {
                Section("Suggested Task Type") {
                    Button(suggested["name"].string ?? "Use suggestion", systemImage: "sparkles") {
                        choose(suggested.id)
                    }
                    Button("Dismiss suggestion") { recommendation = .null }
                }
            }
            let alternatives = choices.filter { preview["alternatives"].array.contains($0["id"]) }
            if !alternatives.isEmpty {
                Section("Alternatives") {
                    ForEach(alternatives, id: \.id) { row in
                        Button(row["name"].string ?? "") { choose(row.id) }
                    }
                }
            }
            ForEach(rows.dropFirst(pinned == nil ? 0 : 1), id: \.id) { row in
                typeOption(row)
            }
            if showUnset && pinned != nil { Button(unsetLabel) { choose(nil) } }
            if !allowUnset && automatic && !choices.contains(where: { $0["name"].string == TaskTypeRules.neutral }) {
                Button(TaskTypeRules.neutral) { create(TaskTypeRules.neutral) }
            }
            if let candidate = try? PlannerStore.normalizedTypePath(query),
               !allowUnset || candidate != TaskTypeRules.neutral,
               TaskTypeRules.named(candidate, in: choices) == nil {
                Button("Create “\(candidate)”", systemImage: "plus") { create(candidate) }
            }
        }
        .listStyle(.plain)
        .scrollContentBackground(.hidden)
        .clipShape(.rect(cornerRadius: 12))
        .overlay { RoundedRectangle(cornerRadius: 12).stroke(Color.hairline).allowsHitTesting(false) }
        .accessibilityIdentifier("task-type-results")
        .task(id: context) {
            recommendation = .null
            guard recommendationEnabled else { return }
            let value = context
            guard !value.query.isEmpty || (!value.automatic && !value.name.isEmpty) else { return }
            do {
                try await Task.sleep(for: .milliseconds(500))
                let result = try await lookup(value, infer: false)
                if result["reason"] == "recommended", (result["confidence"].double ?? 0) >= 0.8 {
                    recommendation = result
                }
            } catch {}
        }
    }

    private func choose(_ id: Int?) {
        draftPath?.wrappedValue = nil
        selection = id
        picking = false
    }

    private func create(_ input: String) {
        do {
            let name = try PlannerStore.normalizedTypePath(input)
            guard !allowUnset || name != TaskTypeRules.neutral else { throw PlannerFailure.invalid }
            if let existing = TaskTypeRules.named(name, in: planner.types) {
                choose(existing.id)
            } else if let draftPath {
                selection = nil
                draftPath.wrappedValue = name
                picking = false
            } else {
                choose(try planner.saveType(name))
            }
        }
        catch { self.error = error.localizedDescription }
    }
}

struct TypeOutlineRow: Identifiable {
    let type: JSON
    let path: String
    let label: String
    let depth: Int
    let branch: Bool
    var id: Int { type.id }

    static func visible(_ types: [JSON], search: String, collapsed: Set<Int>) -> [Self] {
        let query = TaskTypeRules.canonical(search)
        let records = types.compactMap { type in
            type["name"].string.map { (type, $0, $0.split(separator: "/")) }
        }
        if let query {
            return records.compactMap { type, path, _ in
                guard TaskTypeRules.canonical(path)?.localizedCaseInsensitiveContains(query) == true else { return nil }
                return Self(type: type, path: path, label: path, depth: 0, branch: false)
            }
        }
        let sorted = records.sorted { $0.2.lexicographicallyPrecedes($1.2) }
        var hiddenPrefix: String?
        var result: [Self] = []
        for (i, entry) in sorted.enumerated() {
            let (type, path, parts) = entry
            if let hiddenPrefix, path.hasPrefix(hiddenPrefix) { continue }
            let prefix = path + "/"
            let branch = i + 1 < sorted.count && sorted[i + 1].1.hasPrefix(prefix)
            hiddenPrefix = branch && collapsed.contains(type.id) ? prefix : nil
            result.append(Self(type: type, path: path, label: String(parts.last ?? ""),
                               depth: max(parts.count - 1, 0), branch: branch))
        }
        return result
    }
}

struct TaskTypesView: View {
    @Environment(\.workoutStore) private var workouts
    let planner: PlannerStore
    @Environment(PlannerPages.self) private var pages
    @Environment(\.dynamicTypeSize) private var typeSize
    @FocusState private var searching: Bool
    @State private var creating = false
    @State private var path = ""
    @State private var message: String?
    @State private var usage: [Int: JSON] = [:]
    @State private var rename: TypeOutlineRow?

    var body: some View {
        let nodes = TypeOutlineRow.visible(planner.types, search: pages.typeQuery, collapsed: pages.collapsedTypeIDs)
        let groups = Dictionary(grouping: nodes) { String($0.path.prefix { $0 != "/" }) }
        VStack(spacing: 0) {
            TimeboxTopBar("Task Types") {}
            searchBar.padding(.horizontal, 12).padding(.bottom, 12)
            ScrollView {
                LazyVStack(spacing: 8) {
                    if let message { Text(message).foregroundStyle(Color.nowLine) }
                    if groups.isEmpty {
                        emptyState
                    } else {
                        ForEach(groups.keys.sorted(), id: \.self) { root in
                            let rows = groups[root] ?? []
                            VStack(spacing: 0) {
                                ForEach(rows) { node in
                                    if node.id != rows.first?.id { Color.hairline.frame(height: 1) }
                                    typeRow(node)
                                }
                            }
                            .background(Color.card, in: RoundedRectangle(cornerRadius: 14))
                        }
                    }
                }
                .padding(.horizontal, 12).padding(.bottom, 16)
            }
            .scrollDismissesKeyboard(.interactively)
        }
        .background(Color.paper)
        .navigationTitle("Task Types")
        .toolbar(.hidden, for: .navigationBar)
        .sheet(item: $rename) { row in
            TypeDetail(planner: planner, type: row.type, counts: usage[row.id], initialAction: .rename)
        }
        .alert("New Task Type", isPresented: $creating) {
            TextField("work/design", text: $path).textInputAutocapitalization(.never)
            Button("Create") { add(path) }
            Button("Cancel", role: .cancel) {}
        }
        .task(id: planner.revision) {
            do {
                let rows = try await planner.request(.get, "task-types").array
                usage = Dictionary(uniqueKeysWithValues: rows.map { ($0.id, $0) })
                message = nil
            } catch { if !Task.isCancelled { message = "Connect to refresh usage." } }
        }
    }

    private var searchBar: some View {
        @Bindable var state = pages
        return HStack(spacing: 8) {
            HStack(spacing: 6) {
                Image(systemName: "magnifyingglass").font(.system(size: 16, weight: .medium))
                    .foregroundStyle(Color.muted).frame(width: 46).accessibilityHidden(true)
                TextField("Search or add", text: $state.typeQuery,
                          prompt: Text("Search or add (e.g. coding/ai)").foregroundStyle(Color.muted))
                    .font(.timeboxBody(14)).foregroundStyle(Color.ink)
                    .textInputAutocapitalization(.never).autocorrectionDisabled().focused($searching)
                    .submitLabel(.done).onSubmit { if !pages.typeQuery.isEmpty { add(pages.typeQuery) } }
                    .accessibilityIdentifier("types.search")
                if !pages.typeQuery.isEmpty {
                    Button { pages.typeQuery = "" } label: {
                        Image(systemName: "xmark.circle.fill").foregroundStyle(Color.muted)
                            .frame(width: 44, height: 44)
                    }
                    .accessibilityLabel("Clear search")
                }
            }
            .frame(minHeight: 56)
            .background(Color.field, in: RoundedRectangle(cornerRadius: 12))
            .overlay { RoundedRectangle(cornerRadius: 12).strokeBorder(searching ? Color.muted : Color.hairline) }
            .contentShape(Rectangle())
            .onTapGesture { searching = true }
            Button {
                if pages.typeQuery.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                    path = ""
                    creating = true
                } else { add(pages.typeQuery) }
            } label: {
                Image(systemName: "plus").font(.system(size: 18, weight: .medium))
                    .foregroundStyle(Color.onAccent).frame(width: 48, height: 48)
                    .background(Color.planned, in: RoundedRectangle(cornerRadius: 12))
            }
            .accessibilityLabel("New Task Type").accessibilityIdentifier("types.add")
        }
    }

    private var emptyState: some View {
        VStack(spacing: 8) {
            Text(planner.types.isEmpty ? "No Task Types yet" : "No matching Task Types")
                .font(.heading(20)).foregroundStyle(Color.ink)
            Text(planner.types.isEmpty
                 ? "Add a path such as coding/ai to organize Blocks and Tasks."
                 : "Tap + to add \(pages.typeQuery) as a new Task Type.")
                .font(.timeboxBody(13.5)).foregroundStyle(Color.muted)
        }
        .multilineTextAlignment(.center)
        .padding(20).frame(maxWidth: .infinity)
        .background(Color.card, in: RoundedRectangle(cornerRadius: 14))
        .padding(.top, 8)
    }

    private func typeRow(_ node: TypeOutlineRow) -> some View {
        let counts = usage[node.id]
        let layout = typeSize.isAccessibilitySize ? AnyLayout(VStackLayout(alignment: .leading, spacing: 0))
                                                  : AnyLayout(HStackLayout(spacing: 0))
        return layout {
            if node.branch {
                let collapsed = pages.collapsedTypeIDs.contains(node.id)
                Button {
                    if collapsed { pages.collapsedTypeIDs.remove(node.id) }
                    else { pages.collapsedTypeIDs.insert(node.id) }
                } label: { typeName(node) }
                .accessibilityLabel((collapsed ? "Expand " : "Collapse ") + node.path)
            } else {
                NavigationLink { TypeDetail(planner: planner, type: node.type, counts: counts) } label: {
                    typeName(node)
                }.accessibilityLabel(node.path)
            }
            HStack(spacing: 0) {
                if let counts {
                    let total = TaskTypeRules.totalUsage(counts)
                    Text(total > 0 ? "\(total)×" : "—")
                        .font(.timeboxBody(11.5)).monospacedDigit().foregroundStyle(Color.muted)
                        .padding(.horizontal, 8).fixedSize()
                        .accessibilityLabel("Used \(total) times")
                }
                if node.path == TaskTypeRules.neutral {
                    if !typeSize.isAccessibilitySize { Spacer().frame(width: 96) }
                } else {
                    Button { rename = node } label: {
                        Image(systemName: "pencil").font(.system(size: 18, weight: .medium)).foregroundStyle(Color.ink)
                            .frame(width: 48, height: 48).contentShape(Rectangle())
                    }
                    .accessibilityLabel("Rename \(node.path)")
                    NavigationLink {
                        TypeDetail(planner: planner, type: node.type, counts: counts, initialAction: .delete)
                    } label: {
                        Image(systemName: "trash").font(.system(size: 16)).foregroundStyle(Color.nowLine)
                            .frame(width: 48, height: 48).contentShape(Rectangle())
                    }
                    .accessibilityLabel("Delete \(node.path)")
                }
            }
        }
        .buttonStyle(.plain)
        .padding(.leading, 16).padding(.trailing, 4)
    }

    private func typeName(_ node: TypeOutlineRow) -> some View {
        let parts = node.label.split(separator: "/")
        return HStack(spacing: 6) {
            if node.branch || node.depth > 0 {
                let icon = pages.collapsedTypeIDs.contains(node.id) ? "chevron.right" : "chevron.down"
                Image(systemName: node.branch ? icon : "arrow.turn.down.right")
                    .font(.system(size: 12, weight: .medium)).foregroundStyle(Color.muted)
                    .frame(width: 18).accessibilityHidden(true)
            }
            VStack(alignment: .leading, spacing: 2) {
                if parts.count > 1 {
                    Text(parts.dropLast().joined(separator: " / ") + " /")
                        .font(.timeboxBody(12.5)).foregroundStyle(Color.muted)
                }
                Text(String(parts.last ?? ""))
                    .font(.timeboxBody(13.5, weight: node.branch ? .semibold : .regular)).foregroundStyle(Color.ink)
                    .lineLimit(typeSize.isAccessibilitySize || parts.count > 1 ? nil : 2)
                if workouts?.snapshot.linkedType(node.id) == true {
                    Label("Workouts", systemImage: "dumbbell").font(.caption).foregroundStyle(Color.planned)
                }
            }
        }
        .multilineTextAlignment(.leading)
        .padding(.leading, CGFloat(min(node.depth, 4)) * 16)
        .padding(.vertical, 8)
        .frame(maxWidth: .infinity, minHeight: 52, alignment: .leading)
        .contentShape(Rectangle())
    }

    private func add(_ input: String) {
        do {
            let name = try PlannerStore.normalizedTypePath(input)
            try planner.saveType(name)
            for type in planner.types where name.hasPrefix((type["name"].string ?? "") + "/") {
                pages.collapsedTypeIDs.remove(type.id)
            }
            pages.typeQuery = ""
            searching = false
            message = nil
        } catch { message = error.localizedDescription }
    }
}

private struct TypeDetail: View {
    @Environment(\.workoutStore) private var workouts
    enum Action { case rename, delete }
    @FocusState private var renaming: Bool
    @State private var expanded = false
    @State private var showRename = false
    @State private var height = PresentationDetent.height(324)
    @Environment(\.dynamicTypeSize) private var textSize
    let planner: PlannerStore
    let type: JSON
    let counts: JSON?
    var initialAction: Action? = nil
    @Environment(\.dismiss) private var dismiss
    @State private var path = ""
    @State private var target: Int?
    @State private var preview: JSON?
    @State private var deletion: TaskTypeDeletionReview?
    @State private var deletionIssue: String?
    @State private var confirming: TaskTypeDeletionReview.Confirmation?
    @State private var clear = false
    @State private var blocks: TaskTypeDeletionReview.Resolution = .keep
    @State private var goals: TaskTypeDeletionReview.Resolution = .keep
    @State private var message: String?
    @State private var busy = false
    private var reserved: Bool { type["name"].string == TaskTypeRules.neutral }
    private var canMerge: Bool {
        TaskTypeRules.canMerge(type, into: planner.types.first { $0.id == target })
    }

    var body: some View {
        if initialAction == .rename {
            renameSheet
        } else {
            ScrollViewReader { scroll in
                form.task {
                    if !reserved && deletion == nil { await reviewDeletion(type) }
                    if initialAction == .delete { scroll.scrollTo("deletion", anchor: .top) }
                }
                .onChange(of: deletion?.changed) {
                    if deletion?.changed == true { scroll.scrollTo("deletion", anchor: .top) }
                }
            }
            .navigationTitle("Task Type")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar(.visible, for: .navigationBar)
        }
    }

    private func nestedType(_ path: String, under parent: String) -> some View {
        let parts = path.dropFirst(parent.count).split(separator: "/")
        let depth = max(0, parts.count - 1)
        return HStack(spacing: 6) {
            if depth > 0 {
                Image(systemName: "arrow.turn.down.right").foregroundStyle(Color.muted)
            }
            Text(String(parts.last ?? ""))
        }
        .padding(.leading, CGFloat(min(depth, 4)) * 16)
        .frame(maxWidth: .infinity, alignment: .leading).padding(.vertical, 6)
        .accessibilityElement(children: .ignore).accessibilityLabel(path)
    }

    private var renameSheet: some View {
        let old = type["name"].string ?? ""
        let normalized = try? PlannerStore.normalizedTypePath(path)
        let new = normalized ?? path
        let children = TaskTypeRules.nestedPaths(planner.types, source: old, destination: new)
        let existing = planner.types.first { $0.id != type.id && $0["name"].string == new }
        let blocked = normalized == nil || new.hasPrefix(old + "/") || new == TaskTypeRules.neutral ||
            (existing != nil && !TaskTypeRules.canMerge(type, into: existing))
        return ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                Text("Rename task type").font(.heading(22)).accessibilityAddTraits(.isHeader)
                if workouts?.snapshot.linkedType(type.id) == true {
                    Label("Linked to Workouts", systemImage: "dumbbell").foregroundStyle(Color.planned)
                }
                if let preview {
                    mergeSummary(preview)
                    Button("Back") { self.preview = nil }
                } else {
                    TextField("Task type path", text: $path)
                        .textInputAutocapitalization(.never).autocorrectionDisabled().focused($renaming)
                        .padding(14).overlay(RoundedRectangle(cornerRadius: 12).stroke(Color.ink))
                        .accessibilityIdentifier("types.renamePath")
                        .onChange(of: path) { message = nil }
                    if blocked {
                        Text("Choose a valid path outside this branch.").foregroundStyle(Color.nowLine)
                    } else if existing != nil {
                        Text("Review how \(old) will merge with \(new) before confirming.")
                    } else {
                        let count = children.isEmpty ? "" : children.count == 1 ? " and 1 nested type" : " and \(children.count) nested types"
                        Text("Updates this type\(count), including in past work.").foregroundStyle(Color.muted)
                        if new != path { Text("Saved as \(new)") }
                        if !children.isEmpty {
                            Divider()
                            let label = children.count == 1 ? "1 nested type" : "\(children.count) nested types"
                            DisclosureGroup((expanded ? "Hide " : "Show ") + label, isExpanded: $expanded) {
                                ForEach(children, id: \.self) { name in
                                    nestedType(name, under: new)
                                }
                            }
                            .onChange(of: expanded) {
                                if expanded { renaming = false }
                                height = textSize.isAccessibilitySize || (expanded && children.count > 2)
                                    ? .large : .height(324)
                            }
                        }
                    }
                }
                if let message { Text(message).foregroundStyle(Color.nowLine) }
            }
            .padding(.horizontal, 22).padding(.top, 32).padding(.bottom, 8)
        }
        .safeAreaInset(edge: .bottom) {
            HStack {
                Button("Cancel", role: .cancel) { dismiss() }.frame(minHeight: 44)
                Spacer()
                if preview == nil {
                    Button(existing == nil ? "Rename" : "Preview merge") {
                        if let existing {
                            target = existing.id
                            renaming = false
                            height = .large
                            perform("merge-preview")
                        } else {
                            do { try planner.saveType(new, replacing: type); dismiss() }
                            catch { message = error.localizedDescription }
                        }
                    }
                    .buttonStyle(TimeboxPrimaryButton()).disabled(blocked || new == old)
                }
            }.padding(.horizontal, 22).padding(.vertical, 10).background(Color.paper)
        }
        .disabled(busy).interactiveDismissDisabled(busy)
        .font(.timeboxBody(14)).foregroundStyle(Color.ink)
        .presentationBackground(Color.paper).presentationDragIndicator(.visible)
        .presentationDetents([.height(324), .large], selection: $height)
        .onAppear {
            path = old
            if textSize.isAccessibilitySize { height = .large }
            renaming = true
        }
    }

    private var form: some View {
        Form {
            if let message { Text(message).foregroundStyle(.red) }
            if reserved {
                Section("Path") { Text("Timebox reserves unspecified for unclassified Blocks.") }
            } else {
                Section("Path") {
                    Text(deletion?.name ?? type["name"].string ?? "")
                    Button("Rename branch") { showRename = true }
                        .sheet(isPresented: $showRename) {
                            TypeDetail(planner: planner, type: type, counts: counts, initialAction: .rename)
                        }
                }
            }
            if let counts = deletion?.type ?? counts {
                Section("Usage") {
                    ForEach(counts.object.keys.filter { $0.hasSuffix("count") }.sorted(), id: \.self) { key in
                        LabeledContent(label(key), value: String(counts[key].int ?? 0))
                    }
                }
            }
            if !reserved { management }
        }
        .disabled(busy)
        .font(.timeboxBody(14))
        .scrollContentBackground(.hidden)
        .background(Color.paper)
    }

    @ViewBuilder private var management: some View {
        Section("Move references") {
            Picker("Destination", selection: $target) {
                Text("Choose…").tag(nil as Int?)
                ForEach(planner.types.filter { $0.id != type.id && $0.id > 0 }, id: \.id) {
                    Text($0["name"].string ?? "").tag(Optional($0.id))
                }
            }
            .onChange(of: target) { preview = nil }
            Button("Preview merge") { perform("merge-preview") }.disabled(!canMerge)
            if let preview { mergeSummary(preview) }
        }
        Section("Deletion") {
            if let deletion {
                let decision = deletion.confirmation(clear: clear, blocks: blocks, goals: goals,
                                                     destination: planner.types.first { $0.id == target })
                VStack(alignment: .leading, spacing: 8) {
                    Text(deletion.name).font(.heading(18))
                    if deletion.changed {
                        Text("The Task Type or its references changed. Nothing was deleted. Review the updated details before deleting.")
                            .foregroundStyle(Color.nowLine)
                    }
                }.id("deletion")
                if deletion.hasTasks { Toggle("Clear Task references", isOn: $clear) }
                if deletion.hasBlocks { resolution("Blocks", value: $blocks) }
                if !deletion.goalSummaries.isEmpty {
                    resolution("Time Goals", value: $goals)
                    let count = deletion.goalSummaries.count
                    Text(count == 1 ? "1 Time Goal" : "\(count) Time Goals").font(.timeboxBody(14))
                    ForEach(deletion.goalSummaries.indices, id: \.self) { index in
                        Text(deletion.goalSummaries[index]).font(.timeboxBody(12))
                    }
                }
                Button("Delete Task Type", role: .destructive) { confirming = decision }
                    .disabled(decision == nil)
            } else if let deletionIssue {
                Text(deletionIssue).foregroundStyle(Color.nowLine).id("deletion")
                Button("Refresh deletion details") { Task { await reviewDeletion(type) } }
            } else {
                ProgressView("Loading deletion details…").id("deletion")
            }
        }
        .confirmationDialog(confirming?.title ?? "", isPresented: Binding(
            get: { confirming != nil }, set: { if !$0 { confirming = nil } }),
            titleVisibility: .visible, presenting: confirming) { decision in
            Button("Delete Task Type", role: .destructive) { deleteType(decision) }
        } message: { decision in
            Text(decision.message)
        }
    }

    private func reviewDeletion(_ expected: JSON, changed: Bool = false) async {
        deletion = nil
        deletionIssue = nil
        do {
            var source = expected
            if source.id < 0 {
                try await planner.flush()
                guard let saved = planner.types.first(where: { $0.id == planner.resolved(expected.id) }) else {
                    throw PlannerFailure.waiting
                }
                source = saved
            }
            let result = try await planner.request(.get, "task-types/\(source.id)/delete-preview")
            guard result["task_type"]["created_at"] == source["created_at"] else {
                deletionIssue = "This Task Type was replaced. Choose a Task Type again."
                await planner.refresh()
                return
            }
            deletion = try TaskTypeDeletionReview(result, expected: source, changed: changed)
        } catch {
            deletionIssue = (error as? HTTPFailure)?.detail ?? error.localizedDescription
            if (error as? HTTPFailure)?.status == 404 { await planner.refresh() }
        }
    }

    private func deleteType(_ decision: TaskTypeDeletionReview.Confirmation) {
        guard let expected = deletion?.type, !busy else { return }
        busy = true
        Task {
            defer { busy = false }
            do {
                try await planner.request(.delete, decision.path, query: decision.query)
                dismiss()
            } catch let failure as HTTPFailure where failure.status == 412 {
                clear = false
                blocks = .keep
                goals = .keep
                target = nil
                await reviewDeletion(expected, changed: true)
                await planner.refresh()
            } catch {
                deletion = nil
                deletionIssue = (error as? HTTPFailure)?.detail ?? error.localizedDescription
                await planner.refresh()
            }
        }
    }

    @ViewBuilder private func mergeSummary(_ preview: JSON) -> some View {
        ForEach(preview["changes"].array, id: \.sourceID) { row in
            Text("\(row["source_name"].string ?? "") → \(row["target_name"].string ?? "")")
        }
        ForEach(preview.object.keys.filter { $0.hasSuffix("count") }.sorted(), id: \.self) { key in
            LabeledContent(label(key), value: String(preview[key].int ?? 0))
        }
        Button("Merge branch", role: .destructive) { perform("merge") }.disabled(!canMerge)
    }

    private func label(_ key: String) -> String {
        key.replacingOccurrences(of: "_count", with: "").replacingOccurrences(of: "_", with: " ").capitalized
    }
    private func resolution(_ title: String, value: Binding<TaskTypeDeletionReview.Resolution>) -> some View {
        Picker(title, selection: value) {
            Text("Choose…").tag(TaskTypeDeletionReview.Resolution.keep)
            Text("Move to destination").tag(TaskTypeDeletionReview.Resolution.move)
            Text("Delete").tag(TaskTypeDeletionReview.Resolution.delete)
        }
    }
    private func perform(_ action: String) {
        busy = true
        Task {
            defer { busy = false }
            do {
                try await planner.flush()
                let base = "task-types/\(planner.resolved(type.id))"
                if let target {
                    let result = try await planner.request(.post, base + "/" + action,
                        body: ["target_id": .int(target), "preview_token": preview?["preview_token"] ?? .null])
                    if action == "merge-preview" { preview = result; message = nil; return }
                }
                dismiss()
            } catch {
                message = (error as? HTTPFailure)?.detail ?? error.localizedDescription
                preview = nil
            }
        }
    }
}

private extension JSON {
    var sourceID: Int { self["source_id"].int ?? 0 }
}
