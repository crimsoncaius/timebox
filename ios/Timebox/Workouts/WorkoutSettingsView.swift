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

/// A whole number that can be typed exactly or nudged with a stepper.
private struct WorkoutNumberField: View {
    let title: String
    @Binding var text: String
    let range: ClosedRange<Int>
    var step = 1

    var body: some View {
        VStack(alignment: .leading) {
            HStack {
                LabeledContent(title) {
                    TextField(title, text: $text).keyboardType(.numberPad).multilineTextAlignment(.trailing).monospacedDigit()
                }
                Stepper(title, onIncrement: action(step), onDecrement: action(-step)).labelsHidden()
            }
            if WorkoutSettingsDraft.number(text, in: range) == nil {
                Text("Enter a number from \(range.lowerBound) to \(range.upperBound).").font(.footnote).foregroundStyle(.red)
            }
        }
    }

    private func action(_ change: Int) -> (() -> Void)? {
        WorkoutSettingsDraft.stepped(text, by: change, in: range).map { next in { text = next } }
    }
}

struct WorkoutSettingsView: View {
    let store: WorkoutStore
    @State private var draft = WorkoutSettingsDraft(.null)
    @State private var disable = false
    @State private var exporting = false
    @State private var document: WorkoutCSV?
    @State private var message: String?
    @State private var reviewing = false
    @AppStorage("workouts.rest.sound") private var sound = false
    @AppStorage("workouts.rest.vibration") private var vibration = false
    @Environment(\.dismiss) private var dismiss

    private var snapshot: WorkoutSnapshot { store.snapshot }
    private var enableAllowed: Bool { store.loaded && draft.enableAllowed }

    var body: some View {
        Form {
            if !store.loaded && store.issue == nil { ProgressView("Loading Workouts…") }
            if snapshot.enabled {
                enabledSections
            } else {
                Section {
                    Text("Track strength training and link each workout to its recorded time. You can rename the linked Task Type later.")
                        .font(.subheadline).foregroundStyle(.secondary)
                    Picker("Task Types", selection: $draft.create) {
                        Text("Create exercise/gym").tag(true)
                        Text("Use existing").tag(false)
                    }
                    Picker("Weight unit", selection: $draft.unit) { unitOptions }
                    Button("Enable Workouts") {
                        if store.submit(["action": "configure", "settings": draft.enabling], seen: draft.baseline(snapshot)) != nil {
                            draft = WorkoutSettingsDraft(snapshot.settings)
                            Task { await store.refresh() }
                        }
                    }
                    .disabled(!enableAllowed)
                    .accessibilityIdentifier("workouts.enable")
                }
                if !draft.create { typeSection }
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
            // This runs again after returning from Exercise Rest Times, so it must keep edits.
            if !store.loaded { await store.refresh() }
            draft.follow(snapshot.settings)
        }
        .onChange(of: snapshot.settings) { draft.follow(snapshot.settings) }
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
            Picker("Weight unit", selection: $draft.unit) { unitOptions }
            TextField("Workout names (comma-separated)", text: $draft.names, axis: .vertical)
            LabeledContent("Weight increment") {
                TextField("Increment", text: $draft.increment).keyboardType(.decimalPad).multilineTextAlignment(.trailing)
            }
        }
        Section("Rest timer") {
            WorkoutNumberField(title: "Default rest (seconds)", text: $draft.rest, range: WorkoutSettingsDraft.restRange, step: 15)
            Toggle("Start automatically after a set", isOn: $draft.autoRest)
            Toggle("Sound on this iPhone", isOn: $sound)
            Toggle("Vibration on this iPhone", isOn: $vibration)
            NavigationLink("Exercise rest times") {
                List(snapshot.library) { definition in
                    VStack(alignment: .leading) {
                        Toggle(definition.name, isOn: Binding(
                            get: { draft.overrides[definition.id] != nil },
                            set: { draft.overrides[definition.id] = $0 ? draft.rest : nil }
                        ))
                        if draft.overrides[definition.id] != nil {
                            WorkoutNumberField(title: "Rest (seconds)", text: Binding(
                                get: { draft.overrides[definition.id] ?? draft.rest }, set: { draft.overrides[definition.id] = $0 }
                            ), range: WorkoutSettingsDraft.restRange, step: 15)
                        }
                    }
                }
                .navigationTitle("Exercise Rest Times")
            }
        }
        Section("Habit") {
            Picker("Complete a habit", selection: $draft.habit) {
                Text("None").tag(nil as Int?)
                ForEach(snapshot.fields["habits"].array, id: \.id) { item in
                    Text(item["name"].string ?? "").tag(Optional(item.id))
                }
            }
            if draft.habit != nil {
                WorkoutNumberField(title: "Minimum workout minutes", text: $draft.habitMinutes, range: WorkoutSettingsDraft.habitRange)
                Toggle("Count time-only workouts", isOn: $draft.habitTimeOnly)
            }
        }
        Section {
            Button("Save settings") { save() }
                .disabled(!draft.valid)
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
                    get: { draft.types.contains(row.id) },
                    set: { if $0 { draft.types.append(row.id) } else { draft.types.removeAll { $0 == row.id } } }
                ))
            }
            if draft.types.count > 1 {
                Picker("Default Task Type", selection: Binding(
                    get: { draft.types.first ?? 0 },
                    set: { id in draft.types.removeAll { $0 == id }; draft.types.insert(id, at: 0) }
                )) {
                    ForEach(snapshot.types.filter { draft.types.contains($0.id) }, id: \.id) {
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

    private func save() {
        let changes = draft.changes
        if changes.object.isEmpty ||
            store.submit(["action": "configure", "settings": changes], seen: draft.baseline(snapshot)) != nil { dismiss() }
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
    @State private var review: WorkoutReview?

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
                        Button("Review pending change") { review = store.review(change) }
                    } else {
                        Text("Saved on iPhone").foregroundStyle(.secondary)
                    }
                }
            }
        }
        .navigationTitle("Workout Sync")
        .sheet(item: $review) { review in
            NavigationStack { WorkoutReviewView(store: store, review: review) }
        }
    }
}
