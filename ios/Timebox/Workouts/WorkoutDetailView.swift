import SwiftUI
import TimeboxCore

struct WorkoutDetailView: View {
    enum Sheet: Identifiable {
        case library, summary, exercise(String), set(String, WorkoutSet?, WorkoutSet?), repeatWorkout, resumeWorkout, compare, sync
        case remove(WorkoutSnapshot, WorkoutSession, WorkoutExercise), discard(WorkoutSnapshot, WorkoutSession)
        var id: String {
            switch self {
            case .library: "library"
            case .summary: "summary"
            case .exercise(let id): "exercise-\(id)"
            case .set(let id, let edit, _): "set-\(id)-\(edit?.id ?? "new")"
            case .repeatWorkout: "repeat"
            case .resumeWorkout: "resume"
            case .compare: "compare"
            case .sync: "sync"
            case .remove(_, _, let exercise): "remove-\(exercise.id)"
            case .discard: "discard"
            }
        }
    }

    let store: WorkoutStore
    let tracking: TrackingStore
    let id: String
    @Environment(\.dismiss) private var dismiss
    @Environment(\.openPlannerDay) private var openDay
    @State private var sheet: Sheet?
    @State private var collapsed: Set<String> = []
    @State private var deleting: (String, WorkoutSet)?
    @State private var repeatedID: String?
    @State private var progress: String?
    @State private var merging: String?
    private var snapshot: WorkoutSnapshot { store.snapshot }

    var body: some View {
        Group {
            if let session = snapshot.workout(repeatedID ?? id) {
                content(session)
                    .navigationTitle(session.name)
                    .sheet(item: $sheet) { sheetContent($0, session: session) }
                    .navigationDestination(item: $progress) { WorkoutProgressView(store: store, exercise: $0) }
                    .confirmationDialog("Merge workout intervals?", isPresented: Binding(
                        get: { merging != nil }, set: { if !$0 { merging = nil } }), presenting: merging) { other in
                            Button("Merge workouts") { submit("merge", session, extra: ["other": .string(other)]) }
                        } message: { _ in
                            Text("Time and sets from both workouts will appear in this workout.")
                        }
                    .confirmationDialog("Delete this set?", isPresented: Binding(
                        get: { deleting != nil }, set: { if !$0 { deleting = nil } }), presenting: deleting) { pair in
                            Button("Delete set", role: .destructive) {
                                submit("delete", session, exercise: pair.0, extra: [
                                    "set_id": .string(pair.1.id), "expected_set": pair.1.fields
                                ])
                            }
                        } message: { pair in
                            Text(pair.1.reviewDetails(for: snapshot.definition(pair.0).mode))
                        }
            } else {
                ContentUnavailableView {
                    Label("Workout unavailable", systemImage: "dumbbell")
                } actions: {
                    if !store.pending.isEmpty {
                        NavigationLink("Review saved changes") { WorkoutSyncView(store: store) }
                    }
                }
            }
        }
        .navigationBarTitleDisplayMode(.inline)
        .toolbar(.visible, for: .navigationBar)
        .tint(Color.planned)
        .refreshable { await store.refresh() }
    }

    private func content(_ session: WorkoutSession) -> some View {
        List {
            if !session.active { summary(session) }
            if !store.pending.isEmpty || store.issue != nil {
                Section {
                    Button(store.pending.first?.rejection != nil ? "Review workout changes" : "Workout sync status",
                           systemImage: "arrow.triangle.2.circlepath") { sheet = .sync }
                }
            }
            if session.exercises.isEmpty {
                Section {
                    Text(session.active ? "Add an exercise to log your first set." : "Time-only workout")
                        .foregroundStyle(.secondary)
                }
            }
            ForEach(session.exercises) { exercise in
                card(exercise, session: session)
            }
            if !session.active {
                Section {
                    Button("Add exercise", systemImage: "plus") { sheet = .library }
                    Button("Discard workout", role: .destructive) { sheet = .discard(snapshot, session) }
                }
            }
        }
        .safeAreaInset(edge: .top, spacing: 0) {
            if session.active {
                let volume = snapshot.volume(for: session)
                TimelineView(.periodic(from: .now, by: 1)) { tick in
                    WorkoutSummaryStrip(duration: session.elapsed(at: tick.date), volume: volume,
                                        unit: snapshot.unit, sets: session.sets)
                        .padding(.horizontal, 20).padding(.vertical, 8)
                        .background(.regularMaterial)
                }
            }
        }
        .safeAreaInset(edge: .bottom, spacing: 0) {
            if session.active { activeControls(session) }
        }
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                Menu("Workout options", systemImage: "ellipsis.circle") {
                    Button("Edit details", systemImage: "square.and.pencil") { sheet = .summary }
                    if session.active {
                        Button("Discard workout", systemImage: "trash", role: .destructive) { sheet = .discard(snapshot, session) }
                    }
                }
            }
        }
    }

    @ViewBuilder private func summary(_ session: WorkoutSession) -> some View {
        Section {
            WorkoutRow(session: session, showsTotals: false)
            WorkoutSummaryStrip(duration: session.duration, volume: snapshot.volume(for: session),
                                unit: snapshot.unit, sets: session.sets)
            if let notes = session.fields["notes"].string, !notes.isEmpty { Text(notes) }
            if !session.detached { Button("Open linked Day", systemImage: "calendar") { openDay(session.date) } }
            if snapshot.active == nil {
                if session.canRepeat {
                    Button("Repeat workout", systemImage: "repeat") { sheet = .repeatWorkout }
                }
                if session.resumable {
                    Button("Resume workout", systemImage: "arrow.clockwise") { sheet = .resumeWorkout }
                }
            } else if let active = snapshot.active, session.resumable, active.id != session.id {
                Button("Merge with \(active.name)", systemImage: "arrow.triangle.merge") {
                    merging = active.id
                }
            }
            if snapshot.workouts.contains(where: { $0.id != session.id && !$0.active && !$0.exercises.isEmpty }) {
                Button("Compare workouts", systemImage: "arrow.left.arrow.right") { sheet = .compare }
            }
        }
        if session.detached {
            Section("Reconnect recorded time") {
                Button("Restore linked Task Type") { submit("relink", session, extra: ["restore_type": true]) }
                Menu("Link to another time entry") {
                    ForEach(snapshot.workouts.filter { !$0.detached && !$0.active && $0.exercises.isEmpty && $0.intervals.count == 1 }) { other in
                        if let block = other.activity {
                            Button("\(other.name) · \(snapshot.recordDate(other.intervals[0]["start"]))") {
                                submit("relink", session, extra: ["attach": .int(block)])
                            }
                        }
                    }
                }
            }
        }
    }

    private func card(_ exercise: WorkoutExercise, session: WorkoutSession) -> some View {
        let definition = snapshot.definition(exercise.id)
        let previous = session.active ? snapshot.previous(exercise.id, before: session)?.workingSets ?? [] : []
        let showsPrevious = !previous.isEmpty
        let matches = exercise.workingSetMatches(previous: previous)
        let nextOrdinal = exercise.workingSets.count
        let nextPrevious = previous.indices.contains(nextOrdinal) ? previous[nextOrdinal] : nil
        let suggestion = exercise.sets.last(where: \.working) ?? previous.first(where: \.working)
        let position = session.exercises.firstIndex { $0.id == exercise.id } ?? 0
        return Section {
            if !collapsed.contains(exercise.id) {
                if !exercise.notes.isEmpty {
                    Text(exercise.notes).font(.subheadline).foregroundStyle(.secondary)
                }
                if showsPrevious {
                    HStack(spacing: 10) {
                        Text("Previous").frame(maxWidth: .infinity, alignment: .leading)
                        Text("Current").frame(maxWidth: .infinity, alignment: .leading)
                        Color.clear.frame(width: 40, height: 1)
                    }
                    .font(.caption.weight(.semibold)).foregroundStyle(Color.muted)
                    .accessibilityHidden(true)
                }
                ForEach(Array(exercise.sets.enumerated()), id: \.element.id) { offset, set in
                    setRow(set, definition: definition, number: offset + 1,
                           previous: matches[offset], showsPrevious: showsPrevious)
                }
                if session.active {
                    nextSet(definition: definition, session: session, suggestion: suggestion,
                            previous: nextPrevious, showsPrevious: showsPrevious)
                } else {
                    Button("Add set", systemImage: "plus") { sheet = .set(exercise.id, nil, nil) }
                }
                if !exercise.records.isEmpty {
                    Label(exercise.records.joined(separator: " · "), systemImage: "medal")
                        .font(.caption).foregroundStyle(Color.actual)
                }
            }
        } header: {
            HStack {
                Button {
                    if collapsed.contains(exercise.id) { collapsed.remove(exercise.id) }
                    else { collapsed.insert(exercise.id) }
                } label: {
                    Label(definition.mode == .perHand ? "\(definition.name) · per hand" : definition.name, systemImage: collapsed.contains(exercise.id) ? "chevron.right" : "chevron.down")
                        .font(.headline).foregroundStyle(.primary)
                        .frame(minHeight: 44, alignment: .leading)
                }
                .buttonStyle(.plain)
                .accessibilityHint(collapsed.contains(exercise.id) ? "Expand sets" : "Collapse sets")
                Spacer(minLength: 4)
                Menu("Exercise options", systemImage: "ellipsis") {
                    Button("Exercise history and charts", systemImage: "chart.xyaxis.line") { progress = exercise.id }
                    Button("Exercise notes", systemImage: "note.text") { sheet = .exercise(exercise.id) }
                    Button("Move up", systemImage: "arrow.up") {
                        submit("move", session, exercise: exercise.id, extra: ["position": .int(position - 1)])
                    }.disabled(position == 0)
                    Button("Move down", systemImage: "arrow.down") {
                        submit("move", session, exercise: exercise.id, extra: ["position": .int(position + 1)])
                    }.disabled(position >= session.exercises.count - 1)
                    if session.active {
                        Button("Start exercise rest", systemImage: "timer") {
                            store.beginRest(workout: session.id, exercise: exercise.id)
                        }
                    }
                    Button("Remove exercise", systemImage: "trash", role: .destructive) {
                        sheet = .remove(snapshot, session, exercise)
                    }
                }.labelStyle(.iconOnly).frame(minWidth: 44, minHeight: 44)
            }
            .textCase(nil)
        }
    }

    private func setRow(_ set: WorkoutSet, definition: WorkoutDefinition,
                        number: Int, previous: WorkoutSet?, showsPrevious: Bool) -> some View {
        let exercise = definition.id
        let measurement = set.measurement(for: definition.mode, compact: showsPrevious)
        return HStack(spacing: 10) {
            if showsPrevious { previousValue(previous, definition: definition) }
            Button {
                sheet = .set(exercise, set, nil)
            } label: {
                HStack(alignment: .top, spacing: 5) {
                    Image(systemName: set.done ? "checkmark.circle.fill" : "circle")
                        .foregroundStyle(set.done ? Color.actual : Color.muted).accessibilityHidden(true)
                    VStack(alignment: .leading, spacing: 2) {
                        Text(showsPrevious ? measurement : "Set \(number) · \(measurement)").monospacedDigit()
                            .foregroundStyle(set.done ? Color.actual : Color.muted)
                        if let kind = set.fields["kind"].string, kind != "working" {
                            Text(kind.capitalized).font(.caption).foregroundStyle(Color.muted)
                        }
                        if let note = set.fields["notes"].string, !note.isEmpty {
                            Text(note).font(.caption).foregroundStyle(Color.muted)
                        }
                    }
                }
                .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
                .contentShape(Rectangle())
            }
            .buttonStyle(.borderless)
            .accessibilityLabel("Set \(number), \(set.measurement(for: definition.mode))")
            .accessibilityValue([set.done ? "Recorded" : "Not recorded", set.fields["kind"].string, set.fields["notes"].string]
                .compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: ", "))
            .accessibilityHint("Edit set")
            Menu("Set options", systemImage: "ellipsis") {
                Button("Edit set", systemImage: "pencil") { sheet = .set(exercise, set, nil) }
                Button("Duplicate set", systemImage: "plus.square.on.square") { sheet = .set(exercise, nil, set) }
                Button("Delete set", systemImage: "trash", role: .destructive) { deleting = (exercise, set) }
            }.labelStyle(.iconOnly).frame(width: 40, height: 44)
        }
    }

    @ViewBuilder private func previousValue(_ set: WorkoutSet?, definition: WorkoutDefinition) -> some View {
        if let set {
            Button {
                sheet = .set(definition.id, nil, set.workingDraft)
            } label: {
                Text(set.measurement(for: definition.mode, compact: true))
                    .font(.footnote.monospacedDigit()).foregroundStyle(Color.planned)
                    .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.borderless)
            .accessibilityLabel("Previous set, \(set.measurement(for: definition.mode))")
            .accessibilityHint("Copy measurements into a new set")
        } else {
            Text("–").font(.footnote).foregroundStyle(Color.muted)
                .frame(maxWidth: .infinity, alignment: .leading).accessibilityHidden(true)
        }
    }

    private func nextSet(definition: WorkoutDefinition, session: WorkoutSession, suggestion: WorkoutSet?,
                         previous: WorkoutSet?, showsPrevious: Bool) -> some View {
        HStack(spacing: 10) {
            if showsPrevious { previousValue(previous, definition: definition) }
            Button {
                sheet = .set(definition.id, nil, suggestion?.workingDraft)
            } label: {
                VStack(alignment: .leading, spacing: 2) {
                    if let suggestion {
                        Text(suggestion.measurement(for: definition.mode, compact: showsPrevious)).monospacedDigit()
                        Text("Suggested").font(.caption).foregroundStyle(Color.muted)
                    } else {
                        Label("Add set", systemImage: "plus")
                    }
                }
                .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
                .contentShape(Rectangle())
            }
            .buttonStyle(.borderless)
            if let suggestion {
                Button("Confirm set", systemImage: "checkmark.circle") {
                    submit("log", session, exercise: definition.id, extra: ["sets": [suggestion.workingDraft.input]])
                }
                .labelStyle(.iconOnly)
                .buttonStyle(.borderless)
                .font(.title2)
                .frame(width: 40, height: 44)
            } else if showsPrevious {
                Color.clear.frame(width: 40, height: 1).accessibilityHidden(true)
            }
        }
    }

    private func activeControls(_ session: WorkoutSession) -> some View {
        VStack(spacing: 8) {
            if let rest = store.rest, rest.workout == session.id {
                TimelineView(.periodic(from: .now, by: 1)) { tick in
                    let seconds = max(0, Int(ceil(rest.deadline.timeIntervalSince(tick.date))))
                    ViewThatFits(in: .horizontal) {
                        HStack { restStatus(seconds); restButtons }
                        VStack { restStatus(seconds); restButtons }
                    }
                }
            }
            ViewThatFits(in: .horizontal) {
                HStack { activeButtons(session) }
                VStack { activeButtons(session) }
            }
        }
        .frame(maxWidth: .infinity)
        .padding(.horizontal, 12).padding(.vertical, 8).background(.regularMaterial)
    }

    private func restStatus(_ seconds: Int) -> some View {
        Text(seconds == 0 ? "Rest complete" : "Rest · \(TrackingLabel.runningTime(seconds))")
            .font(.subheadline.monospacedDigit()).frame(maxWidth: .infinity, alignment: .leading)
    }

    private var restButtons: some View {
        HStack {
            Button("−15") { store.changeRest(by: -15) }.accessibilityLabel("Subtract 15 seconds")
            Button("+15") { store.changeRest(by: 15) }.accessibilityLabel("Add 15 seconds")
            Button("Skip") { store.setRest(nil) }.accessibilityLabel("Skip rest")
        }.buttonStyle(.bordered)
    }

    @ViewBuilder private func activeButtons(_ session: WorkoutSession) -> some View {
        Button("Add exercise", systemImage: "plus") { sheet = .library }
            .accessibilityIdentifier("workouts.addExercise")
        Button("Rest", systemImage: "timer") { store.beginRest(workout: session.id) }
        if store.lastSet?["workout"].string == session.id {
            Button("Undo set", systemImage: "arrow.uturn.backward") { store.undoSet(in: session.id) }
                .labelStyle(.iconOnly)
        }
        Button("Finish") {
            if store.submit(["action": "finish", "workout": .string(session.id)]) != nil { sheet = .summary }
        }
        .buttonStyle(.borderedProminent).tint(Color.actual)
        .accessibilityIdentifier("workouts.finish")
    }

    private func sheetContent(_ presented: Sheet, session: WorkoutSession) -> some View {
        NavigationStack {
            switch presented {
            case .library:
                WorkoutLibraryView(store: store, workout: session)
            case .summary:
                WorkoutNotesView(store: store, session: session)
            case .exercise(let exercise):
                WorkoutNotesView(store: store, session: session, exercise: exercise)
            case .set(let exercise, let set, let suggested):
                WorkoutSetEditor(store: store, session: session, exercise: exercise, set: set, suggested: suggested)
            case .repeatWorkout:
                WorkoutStartView(store: store, tracking: tracking, repeatWorkout: session) { repeatedID = $0 }
            case .resumeWorkout:
                WorkoutStartView(store: store, tracking: tracking, resumeWorkout: session) { repeatedID = $0 }
            case .compare:
                WorkoutComparisonView(store: store, session: session.id)
            case .sync:
                WorkoutSyncView(store: store)
            case .remove(let seen, let session, let exercise):
                WorkoutDeletionView(snapshot: seen, session: session, exercise: exercise) { _ in
                    if submit("remove", session, exercise: exercise.id, seen: seen) { sheet = nil }
                }
            case .discard(let seen, let session):
                WorkoutDeletionView(snapshot: seen, session: session) { discardWorkout(session, deleteTime: $0, seen: seen) }
            }
        }
        .tint(Color.planned)
    }

    private func discardWorkout(_ session: WorkoutSession, deleteTime: Bool, seen: WorkoutSnapshot) {
        if store.submit(["action": "discard", "workout": .string(session.id), "delete_time": .bool(deleteTime)], seen: seen) != nil {
            sheet = nil
            dismiss()
        }
    }

    @discardableResult
    private func submit(_ action: String, _ session: WorkoutSession, exercise: String? = nil, extra: JSON = [:],
                        seen: WorkoutSnapshot? = nil) -> Bool {
        var command = extra
        command["action"] = .string(action)
        command["workout"] = .string(session.id)
        if let exercise { command["exercise"] = .string(exercise) }
        return store.submit(command, seen: seen) != nil
    }
}

private struct WorkoutSummaryStrip: View {
    let duration: Int
    let volume: Double?
    let unit: String
    let sets: Int
    @Environment(\.dynamicTypeSize) private var textSize

    var body: some View {
        let layout = textSize.isAccessibilitySize ? AnyLayout(VStackLayout(alignment: .leading, spacing: 7)) :
            AnyLayout(HStackLayout(alignment: .top, spacing: 10))
        let mass = volume.map { "\($0.formatted(.number.precision(.fractionLength(0...2)))) \(unit)" }
        layout {
            metric("Duration", value: TrackingLabel.runningTime(duration), spoken: TrackingLabel.elapsed(duration))
            metric("Volume", value: mass ?? "–", spoken: mass ?? "Unavailable")
            metric("Sets", value: sets.formatted())
        }
    }

    private func metric(_ label: String, value: String, spoken: String? = nil) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(value).font(.subheadline.weight(.medium).monospacedDigit()).foregroundStyle(Color.actual)
            Text(label).font(.caption).foregroundStyle(Color.muted)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(label)
        .accessibilityValue(spoken ?? value)
    }
}

private struct WorkoutNotesView: View {
    let store: WorkoutStore
    // Freeze the version being edited. A sync must not turn an untouched field into an overwrite.
    @State private var session: WorkoutSession
    @State private var seen: WorkoutSnapshot
    let exercise: String?
    @State private var name = ""
    @State private var notes = ""
    @State private var partial = false
    @Environment(\.dismiss) private var dismiss

    init(store: WorkoutStore, session: WorkoutSession, exercise: String? = nil) {
        self.store = store
        self.exercise = exercise
        _session = State(initialValue: session)
        _seen = State(initialValue: store.snapshot)
    }

    var body: some View {
        Form {
            if exercise == nil {
                Section {
                    TextField("Workout name", text: $name)
                    Toggle("Partial workout", isOn: $partial)
                }
                Section("Summary") {
                    WorkoutSummaryStrip(duration: session.duration, volume: store.snapshot.volume(for: session),
                                        unit: store.snapshot.unit, sets: session.sets)
                }
            }
            Section("Notes") { TextField("Notes", text: $notes, axis: .vertical).lineLimit(4...10) }
            if let issue = store.issue { Text(issue).foregroundStyle(.secondary) }
        }
        .navigationTitle(exercise == nil ? session.active ? "Workout Details" : "Workout Summary" : "Exercise Notes")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .cancellationAction) { Button("Close") { dismiss() } }
            ToolbarItem(placement: .confirmationAction) { Button("Save") { save() } }
        }
        .onAppear {
            name = session.name
            partial = session.partial
            notes = exercise.flatMap { id in session.exercises.first { $0.id == id }?.notes } ??
                session.fields["notes"].string ?? ""
        }
    }

    private func save() {
        var command: JSON = ["action": "update", "workout": .string(session.id)]
        if let exercise {
            command["exercise"] = .string(exercise)
            if notes != session.exercises.first(where: { $0.id == exercise })?.notes { command["notes"] = .string(notes) }
        } else {
            if notes != (session.fields["notes"].string ?? "") { command["notes"] = .string(notes) }
            let title = name.trimmingCharacters(in: .whitespacesAndNewlines)
            if title != session.name { command["name"] = .string(title.isEmpty ? "Workout" : title) }
            if partial != session.partial { command["partial"] = .bool(partial) }
        }
        let changed = !command["notes"].isNull || !command["name"].isNull || !command["partial"].isNull
        if !changed || store.submit(command, seen: seen) != nil { dismiss() }
    }
}

private struct WorkoutSetEditor: View {
    let store: WorkoutStore
    let session: WorkoutSession
    let exercise: String
    let set: WorkoutSet?
    let suggested: WorkoutSet?
    @Environment(\.dismiss) private var dismiss
    @State private var unit = "kg"
    @State private var kind = "working"
    @State private var weight = ""
    @State private var reps = ""
    @State private var seconds = ""
    @State private var left = ""
    @State private var right = ""
    @State private var notes = ""
    @State private var split = false
    private var definition: WorkoutDefinition { store.snapshot.definition(exercise) }
    private var increment: Double { store.snapshot.settings["increment"].double ?? 2.5 }
    private var decimalWeight: String { weight.replacingOccurrences(of: ",", with: ".") }
    private var valid: Bool {
        if definition.mode.usesWeight {
            let supported = Double(decimalWeight).map { $0.isFinite && (0...999999.999).contains($0) } ?? false
            let fraction = decimalWeight.split(separator: ".", omittingEmptySubsequences: false).dropFirst().first
            if !supported || (fraction?.count ?? 0) > 3 { return false }
        }
        if definition.mode == .seconds { return (Int(seconds) ?? 0) > 0 }
        if split {
            return (left.isEmpty || (Int(left) ?? 0) > 0) && (right.isEmpty || (Int(right) ?? 0) > 0) &&
                (!left.isEmpty || !right.isEmpty)
        }
        return (Int(reps) ?? 0) > 0
    }

    var body: some View {
        Form {
            Section {
                if definition.mode.usesWeight {
                    LabeledContent(definition.mode.loadLabel) {
                        adjustmentControls(definition.mode.loadLabel.lowercased()) {
                            adjustWeight(-increment)
                        } increase: {
                            adjustWeight(increment)
                        } content: {
                            TextField("0", text: $weight).keyboardType(.decimalPad).multilineTextAlignment(.center)
                                .accessibilityLabel(definition.mode.loadLabel)
                                .accessibilityIdentifier("workouts.set.weight")
                        }
                    }
                    Picker("Unit", selection: $unit) {
                        Text("kg").tag("kg")
                        Text("lb").tag("lb")
                    }
                }
                if definition.mode == .seconds {
                    numberField("Seconds", value: $seconds)
                } else {
                    if definition.mode == .unilateral { Toggle("Enter left and right separately", isOn: $split) }
                    if split {
                        numberField("Left reps", value: $left)
                        numberField("Right reps", value: $right)
                    } else {
                        numberField(definition.mode == .unilateral ? "Reps per side" : "Reps", value: $reps)
                            .accessibilityIdentifier("workouts.set.reps")
                    }
                }
                Picker("Set type", selection: $kind) {
                    Text("Working").tag("working")
                    Text("Warm-up").tag("warm-up")
                    Text("Drop").tag("drop")
                    Text("Failure").tag("failure")
                }
            } header: { Text(definition.name) }
            Section("Notes") { TextField("Set notes", text: $notes, axis: .vertical) }
            if let issue = store.issue { Text(issue).foregroundStyle(.secondary) }
        }
        .navigationTitle(set == nil ? "Log Set" : "Edit Set")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
            ToolbarItem(placement: .confirmationAction) {
                Button(set == nil ? "Confirm set" : "Save set") { save() }.disabled(!valid)
                    .accessibilityIdentifier("workouts.set.confirm")
            }
        }
        .onAppear {
            let row = (set ?? suggested)?.fields ?? .null
            unit = row["unit"].string ?? store.snapshot.unit
            kind = row["kind"].string ?? "working"
            weight = row["weight"].string ?? ""
            reps = row["reps"].int.map(String.init) ?? ""
            seconds = row["seconds"].int.map(String.init) ?? ""
            left = row["left_reps"].int.map(String.init) ?? ""
            right = row["right_reps"].int.map(String.init) ?? ""
            split = !left.isEmpty || !right.isEmpty
            notes = row["notes"].string ?? ""
        }
    }

    private func numberField(_ label: String, value: Binding<String>) -> some View {
        LabeledContent(label) {
            adjustmentControls(label.lowercased()) {
                let current = Int(value.wrappedValue) ?? 0
                value.wrappedValue = current > 1 ? String(current - 1) : ""
            } increase: {
                let limit = label == "Seconds" ? 86_400 : 100_000
                let current = min(limit - 1, max(0, Int(value.wrappedValue) ?? 0))
                value.wrappedValue = String(current + 1)
            } content: {
                TextField("0", text: value).keyboardType(.numberPad).multilineTextAlignment(.center)
                    .accessibilityLabel(label)
            }
        }
    }

    private func adjustmentControls<Content: View>(_ label: String, decrease: @escaping () -> Void,
                                                   increase: @escaping () -> Void, @ViewBuilder content: () -> Content) -> some View {
        HStack(spacing: 0) {
            Button(action: decrease) {
                Image(systemName: "minus.circle").frame(width: 44, height: 44).contentShape(Rectangle())
            }
            .accessibilityLabel("Decrease \(label)")
            content().frame(minWidth: 40, idealWidth: 58, maxWidth: 90)
            Button(action: increase) {
                Image(systemName: "plus.circle").frame(width: 44, height: 44).contentShape(Rectangle())
            }
            .accessibilityLabel("Increase \(label)")
        }
        .buttonStyle(.borderless)
    }

    private func adjustWeight(_ offset: Double) {
        weight = min(999_999.999, max(0, (Double(decimalWeight) ?? 0) + offset))
            .formatted(.number.locale(Locale(identifier: "en_US_POSIX")).precision(.fractionLength(0...3)).grouping(.never))
    }

    private func save() {
        var payload: JSON = [
            "weight": definition.mode.usesWeight ? .string(decimalWeight) : .null,
            "unit": .string(unit),
            "reps": definition.mode != .seconds && !split ? Int(reps).map(JSON.int) ?? .null : .null,
            "left_reps": split ? Int(left).map(JSON.int) ?? .null : .null,
            "right_reps": split ? Int(right).map(JSON.int) ?? .null : .null,
            "seconds": definition.mode == .seconds ? Int(seconds).map(JSON.int) ?? .null : .null,
            "kind": .string(kind), "done": true, "notes": .string(notes)
        ]
        var command: JSON = ["action": set == nil ? "log" : "edit", "workout": .string(session.id), "exercise": .string(exercise)]
        if let set {
            command["set_id"] = .string(set.id)
            command["expected_set"] = set.fields
        } else { payload["id"] = .string(UUID().uuidString.lowercased()) }
        command["sets"] = [payload]
        if store.submit(command) != nil { dismiss() }
    }
}
