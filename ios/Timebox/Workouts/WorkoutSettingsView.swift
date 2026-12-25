import SwiftUI
import TimeboxCore
import UniformTypeIdentifiers
import UserNotifications

struct WorkoutPluginList: View {
    let store: WorkoutStore

    var body: some View {
        List {
            NavigationLink {
                WorkoutSettingsView(store: store)
            } label: {
                Label("Workouts", systemImage: "dumbbell")
                Spacer()
                Text(store.snapshot.enabled ? "On" : "Off").foregroundStyle(.secondary)
            }
        }
        .navigationTitle("Plugins")
        .toolbar(.visible, for: .navigationBar)
        .task { await store.refresh() }
    }
}

struct WorkoutSettingsView: View {
    let store: WorkoutStore
    @State private var originalSettings: JSON = .null
    @State private var types: [Int] = []
    @State private var create = true
    @State private var unit = "kg"
    @State private var names = ""
    @State private var increment = "2.5"
    @State private var rest = 90
    @State private var autoRest = false
    @State private var overrides: [String: Int] = [:]
    @State private var habit: Int?
    @State private var habitMinutes = 20
    @State private var habitTimeOnly = true
    @State private var disable = false
    @State private var exporting = false
    @State private var document: WorkoutCSV?
    @State private var message: String?
    @State private var reviewing = false
    @AppStorage("workouts.rest.sound") private var sound = false
    @AppStorage("workouts.rest.vibration") private var vibration = false
    @Environment(\.dismiss) private var dismiss

    private var snapshot: WorkoutSnapshot { store.snapshot }
    private var enableAllowed: Bool { store.loaded && (create || !types.isEmpty) }
    private var parsedIncrement: Double? { Double(increment.replacingOccurrences(of: ",", with: ".")) }

    var body: some View {
        Form {
            if !store.loaded && store.issue == nil { ProgressView("Loading Workouts…") }
            if snapshot.enabled {
                enabledSections
            } else {
                Section {
                    Text("Track strength training and link each workout to its recorded time. You can rename the linked Task Type later.")
                        .font(.subheadline).foregroundStyle(.secondary)
                    Picker("Task Types", selection: $create) {
                        Text("Create exercise/gym").tag(true)
                        Text("Use existing").tag(false)
                    }
                    Picker("Weight unit", selection: $unit) { unitOptions }
                    Button("Enable Workouts") {
                        var settings: JSON = ["enabled": true, "unit": .string(unit)]
                        if create { settings["create_type"] = "exercise/gym" }
                        else { settings["task_type_ids"] = .array(types.map(JSON.int)) }
                        if store.submit(["action": "configure", "settings": settings]) != nil {
                            Task { await store.refresh(); applySettings() }
                        }
                    }
                    .disabled(!enableAllowed)
                    .accessibilityIdentifier("workouts.enable")
                }
                if !create { typeSection }
            }
            if !store.pending.isEmpty || store.issue != nil {
                Section { Button("Workout sync status") { reviewing = true } }
            }
            if let message { Text(message).foregroundStyle(.secondary) }
        }
        .navigationTitle("Workouts")
        .navigationBarTitleDisplayMode(.inline)
        .tint(Color.planned)
        .task {
            if store.loaded { applySettings() }
            else {
                await store.refresh()
                applySettings()
            }
        }
        .confirmationDialog("Disable Workouts?", isPresented: $disable, titleVisibility: .visible) {
            Button("Disable Workouts") {
                if store.submit(["action": "configure", "settings": ["enabled": false]]) != nil { dismiss() }
            }
            Button("Cancel", role: .cancel) {}
        } message: { Text("Your workouts will be available when you enable the plugin again.") }
        .navigationDestination(isPresented: $reviewing) { WorkoutSyncView(store: store) }
        .fileExporter(isPresented: $exporting, document: document, contentType: .commaSeparatedText,
                      defaultFilename: "timebox-workouts") {
            if case let .failure(error) = $0 { message = error.localizedDescription }
        }
        .onChange(of: sound) { requestAlerts() }
        .onChange(of: vibration) { requestAlerts() }
    }

    @ViewBuilder private var enabledSections: some View {
        typeSection
        Section("Logging") {
            Picker("Weight unit", selection: $unit) { unitOptions }
            TextField("Workout names (comma-separated)", text: $names, axis: .vertical)
            LabeledContent("Weight increment") {
                TextField("Increment", text: $increment).keyboardType(.decimalPad).multilineTextAlignment(.trailing)
            }
        }
        Section("Rest timer") {
            Stepper("Default rest · \(rest) sec", value: $rest, in: 15...3600, step: 15)
            Toggle("Start automatically after a set", isOn: $autoRest)
            Toggle("Sound on this iPhone", isOn: $sound)
            Toggle("Vibration on this iPhone", isOn: $vibration)
            NavigationLink("Exercise rest times") {
                List(snapshot.library) { definition in
                    VStack(alignment: .leading) {
                        Toggle(definition.name, isOn: Binding(
                            get: { overrides[definition.id] != nil },
                            set: { overrides[definition.id] = $0 ? rest : nil }
                        ))
                        if overrides[definition.id] != nil {
                            Stepper("\(overrides[definition.id] ?? rest) sec", value: Binding(
                                get: { overrides[definition.id] ?? rest }, set: { overrides[definition.id] = $0 }
                            ), in: 15...3600, step: 15)
                        }
                    }
                }
                .navigationTitle("Exercise Rest Times")
            }
        }
        Section("Habit") {
            Picker("Complete a habit", selection: $habit) {
                Text("None").tag(nil as Int?)
                ForEach(snapshot.fields["habits"].array, id: \.id) { item in
                    Text(item["name"].string ?? "").tag(Optional(item.id))
                }
            }
            if habit != nil {
                Stepper("Minimum time · \(habitMinutes) min", value: $habitMinutes, in: 1...240)
                Toggle("Count time-only workouts", isOn: $habitTimeOnly)
            }
        }
        Section {
            Button("Save settings") { save() }
                .disabled(types.isEmpty || (parsedIncrement ?? 0) <= 0)
            Button("Export CSV", systemImage: "square.and.arrow.up") {
                Task {
                    do {
                        document = try await WorkoutCSV(data: store.exportCSV())
                        exporting = true
                    } catch { message = "Couldn’t export Workouts. Try again when connected." }
                }
            }
            Button("Disable Workouts") { disable = true }
        }
    }

    private var typeSection: some View {
        Section {
            ForEach(snapshot.types, id: \.id) { row in
                Toggle(row["name"].string ?? "", isOn: Binding(
                    get: { types.contains(row.id) },
                    set: { if $0 { types.append(row.id) } else { types.removeAll { $0 == row.id } } }
                ))
            }
            if types.count > 1 {
                Picker("Default Task Type", selection: Binding(
                    get: { types.first ?? 0 },
                    set: { id in types.removeAll { $0 == id }; types.insert(id, at: 0) }
                )) {
                    ForEach(snapshot.types.filter { types.contains($0.id) }, id: \.id) {
                        Text($0["name"].string ?? "").tag($0.id)
                    }
                }
            }
        } header: { Text("Linked Task Types") }
          footer: { Text("Rename linked types in Task Types. Their children also count as workouts.") }
    }

    @ViewBuilder private var unitOptions: some View {
        Text("kg").tag("kg")
        Text("lb").tag("lb")
    }

    private func applySettings() {
        let settings = snapshot.settings
        originalSettings = settings
        types = settings["task_type_ids"].array.compactMap(\.int)
        create = types.isEmpty
        unit = snapshot.unit
        names = settings["names"].array.compactMap(\.string).joined(separator: ", ")
        increment = (settings["increment"].double ?? 2.5).formatted(.number.locale(Locale(identifier: "en_US_POSIX")))
        rest = settings["rest_seconds"].int ?? 90
        autoRest = settings["auto_rest"].bool ?? false
        overrides = settings["rest_overrides"].object.compactMapValues(\.int)
        habit = settings["habit_id"].int
        habitMinutes = settings["habit_minutes"].int ?? 20
        habitTimeOnly = settings["habit_time_only"].bool ?? true
    }

    private func save() {
        let shortcuts = names.split(separator: ",").map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { !$0.isEmpty }
        let settings: JSON = [
            "task_type_ids": .array(types.map(JSON.int)), "unit": .string(unit),
            "names": .array(shortcuts.map(JSON.string)), "rest_seconds": .int(rest), "auto_rest": .bool(autoRest),
            "rest_overrides": .object(overrides.mapValues(JSON.int)), "increment": .double(parsedIncrement ?? 2.5),
            "habit_id": habit.map(JSON.int) ?? .null, "habit_minutes": .int(habitMinutes),
            "habit_time_only": .bool(habitTimeOnly)
        ]
        let changed = settings.object.filter { key, value in
            if key == "increment" { return originalSettings[key].double != value.double }
            return originalSettings[key] != value
        }
        if changed.isEmpty || store.submit(["action": "configure", "settings": .object(changed)]) != nil { dismiss() }
    }

    private func requestAlerts() {
        Task {
            if sound || vibration {
                _ = try? await UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound])
            }
            store.scheduleRest()
        }
    }
}

private struct WorkoutCSV: FileDocument {
    static let readableContentTypes: [UTType] = [.commaSeparatedText]
    let data: Data
    init(data: Data) { self.data = data }
    init(configuration: ReadConfiguration) throws {
        guard let data = configuration.file.regularFileContents else { throw CocoaError(.fileReadCorruptFile) }
        self.data = data
    }
    func fileWrapper(configuration: WriteConfiguration) throws -> FileWrapper { FileWrapper(regularFileWithContents: data) }
}

struct WorkoutSyncView: View {
    let store: WorkoutStore
    @State private var discard: WorkoutChange?
    @State private var retry: WorkoutChange?

    var body: some View {
        List {
            Section {
                if let issue = store.issue { Text(issue).foregroundStyle(.secondary) }
                if store.syncing { ProgressView("Syncing…") }
                if store.pending.isEmpty && store.issue == nil { Label("Up to date", systemImage: "checkmark.icloud") }
                Button("Sync now") { Task { await store.refresh() } }.disabled(store.syncing)
            }
            ForEach(store.pending) { change in
                Section(change.label) {
                    if let rejection = change.rejection {
                        Text(rejection)
                        if let current = store.latestSet(for: change) {
                            LabeledContent("Current set", value: current.description)
                        }
                        if let proposed = change.command["sets"].array.first {
                            LabeledContent("Your set", value: WorkoutSet(fields: proposed).description)
                        }
                        DisclosureGroup("Your saved change") {
                            let fields = change.command.object.filter { !["operation_id", "revision", "at", "expected_set"].contains($0.key) }
                            ReviewFields(value: .object(fields))
                        }
                        Button("Review and retry") { retry = change }
                        Button("Discard saved change", role: .destructive) { discard = change }
                    } else {
                        Text("Saved on iPhone").foregroundStyle(.secondary)
                    }
                }
            }
        }
        .navigationTitle("Workout Sync")
        .confirmationDialog("Apply this change to the latest workout?", isPresented: Binding(
            get: { retry != nil }, set: { if !$0 { retry = nil } }), presenting: retry) { change in
                Button("Apply saved change") { store.retry(change) }
            } message: { change in
                if change.action == "start" && store.snapshot.current != nil {
                    Text("The current activity will stop if you start the workout.")
                }
            }
        .confirmationDialog("Discard this saved change?", isPresented: Binding(
            get: { discard != nil }, set: { if !$0 { discard = nil } }), presenting: discard) { change in
                Button("Discard saved change", role: .destructive) { store.discard(change) }
            }
    }
}
