import SwiftUI
import TimeboxCore

struct WorkoutLibraryView: View {
    enum Filter: String, CaseIterable, Identifiable {
        case all = "All", recent = "Recent", frequent = "Frequent"
        var id: String { rawValue }
    }
    enum Sheet: String, Identifiable {
        case create, filters
        var id: String { rawValue }
    }

    let store: WorkoutStore
    let workout: WorkoutSession?
    var open: ((String) -> Void)?
    @State private var selected: Set<String> = []
    @State private var selectionOrder: [String] = []
    @State private var query = ""
    @State private var filter = Filter.all
    @State private var equipment = ""
    @State private var muscle = ""
    @State private var sheet: Sheet?
    @FocusState private var searching: Bool
    @Environment(\.dismiss) private var dismiss

    private var snapshot: WorkoutSnapshot { store.snapshot }
    private var dates: WorkoutDates { WorkoutDates(calendar: snapshot.calendar) }
    private var filterCount: Int { (equipment.isEmpty ? 0 : 1) + (muscle.isEmpty ? 0 : 1) }
    private var suggestions: [WorkoutDefinition] {
        guard let workout,
              let previous = snapshot.workouts.first(where: {
                  $0.id != workout.id && $0.canRepeat && $0.date < workout.date &&
                      $0.name.localizedCaseInsensitiveCompare(workout.name) == .orderedSame
              }) else { return [] }
        return previous.exercises.filter(\.hasRecordedWork).map { snapshot.definition($0.id) }
    }

    private func definitions(using usage: [String: [WorkoutExerciseOccurrence]]) -> [WorkoutDefinition] {
        let search = query.trimmingCharacters(in: .whitespacesAndNewlines)
        let matches = snapshot.library.filter {
            $0.matches(search) && (equipment.isEmpty || $0.equipment == equipment) && (muscle.isEmpty || $0.muscle == muscle)
        }
        guard filter != .all else { return matches }
        return matches.filter { usage[$0.id] != nil }.sorted {
            let left = usage[$0.id] ?? []
            let right = usage[$1.id] ?? []
            if filter == .frequent && left.count != right.count { return left.count > right.count }
            let latestLeft = left.first?.workout.date ?? .distantPast
            let latestRight = right.first?.workout.date ?? .distantPast
            if latestLeft != latestRight { return latestLeft > latestRight }
            return $0.name.localizedStandardCompare($1.name) == .orderedAscending
        }
    }

    var body: some View {
        let usage = Dictionary(grouping: snapshot.exerciseHistory(), by: \.exercise.id)
        List {
            Section { controls }
            let matches = definitions(using: usage)
            let suggested = suggestions.filter { item in matches.contains { $0.id == item.id } }
            if !suggested.isEmpty {
                Section("Previous \(workout?.name ?? "workout")") {
                    ForEach(suggested) { row($0, usage: usage[$0.id] ?? []) }
                }
            }
            Section {
                if matches.isEmpty { emptyResults }
                ForEach(matches) { row($0, usage: usage[$0.id] ?? []) }
            }
        }
        .contentMargins(.top, 12, for: .scrollContent)
        .scrollDismissesKeyboard(.interactively)
        .toolbar {
            if let workout {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button(selected.isEmpty ? "Add" : "Add (\(selected.count))") {
                        if store.submit(["action": "add", "workout": .string(workout.id),
                                         "exercises": .array(selectionOrder.map(JSON.string))]) != nil { dismiss() }
                    }.disabled(selected.isEmpty).accessibilityIdentifier("workouts.library.add")
                }
            }
        }
        .sheet(item: $sheet) { presented in
            NavigationStack {
                switch presented {
                case .create:
                    CustomWorkoutExerciseView(store: store) { id in
                        if workout != nil { toggle(id) }
                    }
                case .filters: filterSheet
                }
            }
            .tint(Color.planned)
        }
        .navigationTitle(workout == nil ? "Workouts" : "Add Exercises")
        .navigationBarTitleDisplayMode(.inline)
    }

    @ViewBuilder private var controls: some View {
        HStack(spacing: 9) {
            Image(systemName: "magnifyingglass").foregroundStyle(Color.muted).accessibilityHidden(true)
            TextField("Search exercises", text: $query)
                .focused($searching).submitLabel(.search).onSubmit { searching = false }
                .accessibilityIdentifier("workouts.library.search")
            if !query.isEmpty {
                Button("Clear search", systemImage: "xmark.circle.fill") { query = "" }
                    .labelStyle(.iconOnly).buttonStyle(.borderless)
                    .foregroundStyle(Color.muted).frame(width: 44, height: 44)
            }
        }
        .font(.timeboxBody(15))
        .frame(minHeight: 44)
        Picker("Show exercises", selection: $filter) {
            ForEach(Filter.allCases) { Text($0.rawValue).tag($0) }
        }
        .pickerStyle(.segmented)
        ViewThatFits(in: .horizontal) {
            HStack { createButton; Spacer(minLength: 10); filtersButton }
            VStack(alignment: .leading, spacing: 0) { createButton; filtersButton }
        }
    }

    private var createButton: some View {
        Button("Create exercise", systemImage: "plus.circle") {
            searching = false
            sheet = .create
        }
        .buttonStyle(.borderless).frame(minHeight: 44)
    }

    private var filtersButton: some View {
        Button(filterCount == 0 ? "Filters" : "Filters (\(filterCount))", systemImage: "line.3.horizontal.decrease.circle") {
            searching = false
            sheet = .filters
        }
        .buttonStyle(.borderless).frame(minHeight: 44)
    }

    @ViewBuilder private var emptyResults: some View {
        if filterCount > 0 || !query.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            Text("No matching exercises. Try another search or clear your filters.").foregroundStyle(Color.muted)
            if filterCount > 0 { Button("Clear filters", action: clearFilters) }
        } else if filter != .all {
            Text("Exercises appear here after you log working sets in a finished workout.")
                .foregroundStyle(Color.muted)
            Button("Show all exercises") { filter = .all }
        } else {
            Text("No exercises yet. Create an exercise to get started.").foregroundStyle(Color.muted)
        }
    }

    private var filterSheet: some View {
        Form {
            category("Equipment", values: snapshot.library.map(\.equipment), selection: $equipment)
            category("Muscle", values: snapshot.library.map(\.muscle), selection: $muscle)
            Button("Clear filters", action: clearFilters).disabled(filterCount == 0)
        }
        .navigationTitle("Filters")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { sheet = nil } } }
    }

    private func clearFilters() {
        equipment = ""
        muscle = ""
    }

    private func category(_ label: String, values: [String], selection: Binding<String>) -> some View {
        Picker(label, selection: selection) {
            Text("All").tag("")
            ForEach(Set(values.filter { !$0.isEmpty }).sorted(), id: \.self) { Text($0).tag($0) }
        }
    }

    private func row(_ definition: WorkoutDefinition, usage: [WorkoutExerciseOccurrence]) -> some View {
        let existing = workout?.exercises.contains { $0.id == definition.id } ?? false
        let checked = selected.contains(definition.id)
        return Button {
            if workout != nil { toggle(definition.id) }
            else {
                searching = false
                open?(definition.id)
            }
        } label: {
            HStack(spacing: 12) {
                VStack(alignment: .leading, spacing: 4) {
                    Text(definition.name).font(.timeboxBody(15, weight: .medium)).foregroundStyle(Color.ink)
                    if !definition.metadata.isEmpty {
                        Text(definition.metadata).font(.subheadline).foregroundStyle(Color.muted)
                    }
                    if filter == .frequent && !usage.isEmpty {
                        Text(usage.count == 1 ? "1 session" : "\(usage.count.formatted()) sessions")
                            .font(.footnote).foregroundStyle(Color.muted)
                    } else if let latest = usage.first {
                        Text("Last used \(dates.format(latest.workout.date, .dateTime.day().month().year()))")
                            .font(.footnote).foregroundStyle(Color.muted)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                if workout != nil {
                    Image(systemName: checked || existing ? "checkmark.circle.fill" : "circle")
                        .foregroundStyle(existing ? Color.actual : Color.planned)
                        .accessibilityHidden(true)
                } else { WorkoutDisclosure() }
            }
            .frame(minHeight: 44)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .disabled(existing)
        .accessibilityValue(existing ? "Already added" : checked ? "Selected" : "")
        .accessibilityAddTraits(checked ? .isSelected : [])
    }

    private func toggle(_ id: String) {
        if selected.contains(id) { selected.remove(id); selectionOrder.removeAll { $0 == id } }
        else { selected.insert(id); selectionOrder.append(id) }
    }
}

private struct CustomWorkoutExerciseView: View {
    let store: WorkoutStore
    let created: (String) -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var name = ""
    @State private var equipment = ""
    @State private var muscle = ""
    @State private var aliases = ""
    @State private var mode = WorkoutMode.total

    var body: some View {
        Form {
            TextField("Exercise name", text: $name)
            TextField("Equipment", text: $equipment)
            TextField("Muscle group", text: $muscle)
            Picker("Measurement", selection: $mode) {
                ForEach(WorkoutMode.allCases) { Text($0.rawValue.capitalized).tag($0) }
            }
            TextField("Aliases (comma-separated)", text: $aliases)
            if let issue = store.issue { Text(issue).foregroundStyle(.secondary) }
        }
        .navigationTitle("Custom Exercise")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
            ToolbarItem(placement: .confirmationAction) {
                Button("Create") { save() }
                    .disabled(name.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ||
                              equipment.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }
        }
    }

    private func save() {
        let names = aliases.split(separator: ",").map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
        let fields: JSON = ["name": .string(name), "equipment": .string(equipment), "muscle": .string(muscle),
                            "mode": .string(mode.rawValue), "aliases": .array(names.map(JSON.string))]
        if let id = store.submit(["action": "create", "custom": fields]) {
            created(id)
            dismiss()
        }
    }
}
