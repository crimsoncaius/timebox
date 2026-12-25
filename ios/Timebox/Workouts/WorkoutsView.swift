import SwiftUI
import TimeboxCore

struct WorkoutsView: View {
    enum Page: String, CaseIterable, Identifiable {
        case overview = "Overview", history = "History", exercises = "Exercises"
        var id: String { rawValue }
    }
    enum Route: Hashable {
        case workout(String), exercise(String)
    }
    enum Sheet: Identifiable {
        case start, repeatSession(WorkoutSession), resume(WorkoutSession), history, settings, sync
        var id: String {
            switch self {
            case .start: "start"
            case .repeatSession(let session): "repeat-\(session.id)"
            case .resume(let session): "resume-\(session.id)"
            case .history: "history"
            case .settings: "settings"
            case .sync: "sync"
            }
        }
    }

    let store: WorkoutStore
    let tracking: TrackingStore
    @State private var page = Page.overview
    @State private var route: Route?
    @State private var sheet: Sheet?
    @State private var month = Date.now
    @State private var date: Date?
    @State private var entered = false
    private var snapshot: WorkoutSnapshot { store.snapshot }
    private var dates: WorkoutDates { WorkoutDates(calendar: snapshot.calendar) }

    var body: some View {
        VStack(spacing: 0) {
            Picker("Workouts page", selection: $page) {
                ForEach(Page.allCases) { Text($0.rawValue).tag($0) }
            }
            .pickerStyle(.segmented).padding(.horizontal, 16).padding(.vertical, 8)
            switch page {
            case .overview:
                List { overview }
                    .contentMargins(.top, 12, for: .scrollContent)
                    .refreshable { await store.refresh() }
            case .history:
                List { history }
                    .contentMargins(.top, 12, for: .scrollContent)
                    .refreshable { await store.refresh() }
            case .exercises:
                WorkoutLibraryView(store: store, workout: nil) { route = .exercise($0) }
            }
        }
        .background(Color.paper)
        .environment(\.calendar, snapshot.calendar)
        .environment(\.timeZone, snapshot.calendar.timeZone)
        .tint(Color.planned)
        .navigationTitle("Workouts")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar(.visible, for: .navigationBar)
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                Button("Workouts settings", systemImage: "gearshape") { sheet = .settings }
            }
        }
        .navigationDestination(item: $route) { route in
            switch route {
            case .workout(let id): WorkoutDetailView(store: store, tracking: tracking, id: id)
            case .exercise(let id): WorkoutProgressView(store: store, exercise: id)
            }
        }
        .sheet(item: $sheet) { presented in
            NavigationStack {
                switch presented {
                case .start:
                    WorkoutStartView(store: store, tracking: tracking) { open($0) }
                case .repeatSession(let session):
                    WorkoutStartView(store: store, tracking: tracking, repeatWorkout: session) { open($0) }
                case .resume(let session):
                    WorkoutStartView(store: store, tracking: tracking, resumeWorkout: session) { open($0) }
                case .history:
                    WorkoutStartView(store: store, tracking: tracking, historical: true, historicalDate: page == .history ? date : nil) { open($0) }
                case .settings:
                    WorkoutSettingsView(store: store)
                case .sync:
                    WorkoutSyncView(store: store)
                }
            }
            .tint(Color.planned)
        }
        .task {
            guard !entered else { return }
            entered = true
            openInitial()
            await store.refresh()
            if route == nil { openInitial() }
        }
        .onChange(of: store.linkedRequest) { _, request in
            if let request { open(request); store.linkedRequest = nil }
        }
    }

    private func openInitial() {
        if let request = store.linkedRequest {
            open(request)
            store.linkedRequest = nil
        } else if let active = snapshot.active {
            open(active.id)
        }
    }

    private func open(_ id: String) { route = .workout(id) }

    @ViewBuilder private var overview: some View {
        Section {
            workoutAction
                .listRowInsets(EdgeInsets())
                .listRowBackground(Color.clear)
        }
        if let resumable = snapshot.workouts.first(where: \.resumable), snapshot.active == nil {
            Section {
                Button("Resume \(resumable.name)", systemImage: "arrow.clockwise") { sheet = .resume(resumable) }
            }
        }
        if !store.pending.isEmpty || store.issue != nil {
            Section {
                Button(store.pending.first?.rejection != nil ? "Review workout changes" :
                       store.pending.isEmpty ? "Workout sync status" : "\(store.pending.count) saved on iPhone",
                       systemImage: "arrow.triangle.2.circlepath") { sheet = .sync }
            }
        }
        let week = snapshot.calendar.dateInterval(of: .weekOfYear, for: .now)
        let sessions = snapshot.workouts.filter { week?.contains($0.date) == true }
        Section {
            WorkoutWeekTotals(sessions: sessions)
            WorkoutCalendar(dates: dates, days: dates.week(containing: .now),
                            recorded: sessions.map(\.date), selected: nil) {
                month = $0
                date = $0
                page = .history
            }
        } header: {
            Text("This week")
        }
        let repeatable = snapshot.quickRepeats()
        if !repeatable.isEmpty {
            Section("Quick repeat") {
                ForEach(repeatable) { workout in
                    Button { sheet = .repeatSession(workout) } label: {
                        HStack(spacing: 12) {
                            Image(systemName: "repeat").foregroundStyle(Color.planned).accessibilityHidden(true)
                            VStack(alignment: .leading, spacing: 3) {
                                Text(workout.name.trimmingCharacters(in: .whitespacesAndNewlines))
                                    .font(.timeboxBody(15, weight: .medium)).foregroundStyle(Color.ink)
                                Text(quickRepeatPreview(workout))
                                    .font(.footnote).foregroundStyle(Color.muted).lineLimit(2)
                            }
                            Spacer(minLength: 4)
                            WorkoutDisclosure()
                        }
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .accessibilityHint("Opens this workout as the starting point for a new session")
                }
            }
        }
        Section("Recent workouts") {
            let workouts = snapshot.history().prefix(5)
            if workouts.isEmpty {
                Text("Finished workouts appear here.").font(.subheadline).foregroundStyle(Color.muted)
                Button("Log past workout", systemImage: "calendar.badge.plus") { sheet = .history }
            }
            ForEach(workouts) { workout in workoutLink(workout) }
        }
        let records = snapshot.exerciseHistory().filter { !$0.exercise.records.isEmpty }.prefix(5)
        if !records.isEmpty {
            Section("Recent records") {
                ForEach(records) { record in
                    Button { open(record.workout.id) } label: {
                        HStack(spacing: 12) {
                            VStack(alignment: .leading, spacing: 4) {
                                Text(snapshot.definition(record.exercise.id).name)
                                    .font(.timeboxBody(15, weight: .medium)).foregroundStyle(Color.ink)
                                Text("\(record.workout.name) · \(dates.format(record.workout.date, .dateTime.day().month()))")
                                    .font(.caption).foregroundStyle(Color.muted)
                                Text(record.exercise.records.joined(separator: " · "))
                                    .font(.subheadline).foregroundStyle(Color.actual)
                            }
                            Spacer(minLength: 6)
                            WorkoutDisclosure()
                        }
                    }
                    .buttonStyle(.plain)
                }
            }
        }
    }

    private func quickRepeatPreview(_ workout: WorkoutSession) -> String {
        let names = workout.exercises.prefix(2).map { snapshot.definition($0.id).name }
        let remaining = workout.exercises.count - names.count
        return (names + (remaining > 0 ? ["+\(remaining)"] : [])).joined(separator: " · ")
    }

    @ViewBuilder private var workoutAction: some View {
        if let active = snapshot.active {
            Button { open(active.id) } label: {
                TimelineView(.periodic(from: .now, by: 1)) { tick in
                    let seconds = active.elapsed(at: tick.date)
                    VStack(spacing: 3) {
                        Label("Open \(active.name)", systemImage: "dumbbell")
                        Text("\(TrackingLabel.runningTime(seconds)) · \(active.setLabel)")
                            .font(.footnote.monospacedDigit())
                            .accessibilityLabel("\(TrackingLabel.elapsed(seconds)), \(active.setLabel)")
                    }
                    .accessibilityElement(children: .combine)
                }
            }
            .buttonStyle(TimeboxPrimaryButton(fullWidth: true, accent: .actual, onAccent: .onActual))
        } else {
            Button { sheet = .start } label: { Label("Start workout", systemImage: "play.fill") }
                .buttonStyle(TimeboxPrimaryButton(fullWidth: true))
                .accessibilityIdentifier("workouts.start")
        }
    }

    @ViewBuilder private var history: some View {
        Section {
            HStack {
                monthButton(-1, name: "Previous month", image: "chevron.left")
                Spacer(minLength: 4)
                Text(dates.format(month, .dateTime.month(.wide).year()))
                    .font(.timeboxBody(16, weight: .medium))
                    .multilineTextAlignment(.center)
                    .accessibilityAddTraits(.isHeader)
                Spacer(minLength: 4)
                monthButton(1, name: "Next month", image: "chevron.right")
            }
            WorkoutCalendar(dates: dates, days: dates.month(containing: month),
                            recorded: snapshot.history().map(\.date), selected: date, month: month) { date = $0 }
        }
        let workouts = snapshot.history(on: date)
        Section {
            Button("Log past workout", systemImage: "calendar.badge.plus") { sheet = .history }
            if workouts.isEmpty {
                Text(date == nil ? "No workouts yet." : "No workouts on this date.")
                    .foregroundStyle(Color.muted)
            }
            ForEach(workouts) { workout in workoutLink(workout, showsPreview: true) }
        } header: {
            ViewThatFits(in: .horizontal) {
                HStack { historyTitle(count: workouts.count); Spacer(); clearDate }
                VStack(alignment: .leading, spacing: 3) { historyTitle(count: workouts.count); clearDate }
            }
            .textCase(nil)
        }
    }

    private func historyTitle(count: Int) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(date.map { dates.format($0, .dateTime.weekday(.abbreviated).day().month()) } ?? "All workouts")
                .font(.timeboxBody(15, weight: .medium)).foregroundStyle(Color.ink)
                .accessibilityAddTraits(.isHeader)
            Text(count == 1 ? "1 workout" : "\(count.formatted()) workouts")
                .font(.caption).foregroundStyle(Color.muted)
        }
    }

    @ViewBuilder private var clearDate: some View {
        if date != nil { Button("Show all") { date = nil }.buttonStyle(.borderless).frame(minHeight: 44) }
    }

    private func monthButton(_ offset: Int, name: String, image: String) -> some View {
        Button {
            month = snapshot.calendar.date(byAdding: .month, value: offset, to: month) ?? month
            date = nil
        } label: {
            Label(name, systemImage: image).labelStyle(.iconOnly).frame(width: 44, height: 44)
        }
        .buttonStyle(.borderless)
        .disabled(offset > 0 && snapshot.calendar.isDate(month, equalTo: .now, toGranularity: .month))
    }

    private func workoutLink(_ workout: WorkoutSession, showsPreview: Bool = false) -> some View {
        Button { open(workout.id) } label: {
            VStack(alignment: .leading, spacing: 8) {
                WorkoutRow(session: workout, showsDisclosure: true)
                if showsPreview { WorkoutHistoryPreview(workout: workout, snapshot: snapshot) }
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
    }
}

private struct WorkoutHistoryPreview: View {
    let workout: WorkoutSession
    let snapshot: WorkoutSnapshot
    @Environment(\.dynamicTypeSize) private var textSize

    var body: some View {
        let exercises = workout.exercises.filter(\.hasRecordedWork)
        if !exercises.isEmpty {
            VStack(alignment: .leading, spacing: 5) {
                if textSize.isAccessibilitySize {
                    Text("Exercise and top set").font(.caption.weight(.semibold)).foregroundStyle(Color.muted)
                    ForEach(exercises.prefix(3)) { exercise in
                        VStack(alignment: .leading, spacing: 2) {
                            Text(exerciseLabel(exercise))
                                .foregroundStyle(Color.ink)
                            Text(topSetLabel(exercise))
                                .monospacedDigit().foregroundStyle(Color.actual)
                        }
                    }
                } else {
                    Grid(alignment: .leading, horizontalSpacing: 12, verticalSpacing: 4) {
                        GridRow {
                            Text("Exercise").frame(maxWidth: .infinity, alignment: .leading)
                            Text("Top set").gridColumnAlignment(.trailing)
                        }
                        .font(.caption.weight(.semibold)).foregroundStyle(Color.muted)
                        ForEach(exercises.prefix(3)) { exercise in
                            GridRow {
                                Text(exerciseLabel(exercise))
                                    .frame(maxWidth: .infinity, alignment: .leading)
                                    .foregroundStyle(Color.ink)
                                Text(topSetLabel(exercise))
                                    .monospacedDigit().foregroundStyle(Color.actual)
                                    .multilineTextAlignment(.trailing)
                            }
                            .accessibilityElement(children: .combine)
                        }
                    }
                }
                if exercises.count > 3 {
                    Text("+\(exercises.count - 3) more").foregroundStyle(Color.muted)
                }
                let volume = snapshot.volume(for: workout)
                if volume != nil || workout.recordCount > 0 {
                    HStack(spacing: 12) {
                        if let volume {
                            let load = volume.formatted(.number.precision(.fractionLength(0...2)))
                            Text("\(load) \(snapshot.unit) volume").monospacedDigit()
                        }
                        if workout.recordCount > 0 {
                            Label(workout.recordCount == 1 ? "1 record" : "\(workout.recordCount) records",
                                  systemImage: "trophy")
                                .foregroundStyle(Color.actual)
                        }
                    }
                    .foregroundStyle(Color.muted).padding(.top, 2)
                }
            }
            .font(.footnote)
            .padding(.bottom, 3)
        }
    }

    private func exerciseLabel(_ exercise: WorkoutExercise) -> String {
        "\(exercise.workingSets.count) × \(snapshot.definition(exercise.id).name)"
    }

    private func topSetLabel(_ exercise: WorkoutExercise) -> String {
        let mode = snapshot.definition(exercise.id).mode
        return exercise.topSet(in: mode, unit: snapshot.unit)?.measurement(for: mode, compact: true) ?? "–"
    }
}

private struct WorkoutWeekTotals: View {
    let sessions: [WorkoutSession]
    @Environment(\.dynamicTypeSize) private var textSize

    var body: some View {
        let seconds = sessions.reduce(0) { $0 + $1.duration }
        let layout = textSize.isAccessibilitySize ? AnyLayout(VStackLayout(alignment: .leading, spacing: 12)) :
            AnyLayout(HStackLayout(alignment: .top, spacing: 10))
        layout {
            total("Sessions", value: sessions.count.formatted())
            total("Duration", value: TrackingLabel.runningTime(seconds), spoken: TrackingLabel.elapsed(seconds))
            total("Sets", value: sessions.reduce(0) { $0 + $1.sets }.formatted())
        }
        .padding(.vertical, 4)
    }

    private func total(_ label: String, value: String, spoken: String? = nil) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(value).font(.heading(24)).monospacedDigit().foregroundStyle(Color.ink)
            Text(label).font(.caption).foregroundStyle(Color.muted)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(label)
        .accessibilityValue(spoken ?? value)
    }
}

private struct WorkoutCalendar: View {
    let dates: WorkoutDates
    let days: [Date]
    let recorded: [Date]
    let selected: Date?
    var month: Date?
    let choose: (Date) -> Void

    var body: some View {
        LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 2), count: 7), spacing: 2) {
            ForEach(days.prefix(7).indices, id: \.self) { index in
                Text(dates.format(days[index], .dateTime.weekday(.abbreviated))).font(.caption2)
                    .lineLimit(1).minimumScaleFactor(0.75)
                    .foregroundStyle(Color.muted).accessibilityHidden(true)
            }
            ForEach(days, id: \.self) { day in cell(day) }
        }
        .buttonStyle(.plain)
        .padding(.vertical, 4)
    }

    private func cell(_ day: Date) -> some View {
        let calendar = dates.calendar
        let picked = selected.map { calendar.isDate($0, inSameDayAs: day) } ?? false
        let logged = recorded.contains { calendar.isDate($0, inSameDayAs: day) }
        let inMonth = month.map { calendar.isDate(day, equalTo: $0, toGranularity: .month) } ?? true
        let today = inMonth && calendar.isDateInToday(day)
        let shape = RoundedRectangle(cornerRadius: 8)
        return Button { choose(day) } label: {
            VStack(spacing: 3) {
                Text(calendar.component(.day, from: day).formatted())
                    .font(.subheadline.monospacedDigit())
                    .minimumScaleFactor(0.7)
                Circle().fill(logged && inMonth ? Color.actual : Color.clear).frame(width: 4, height: 4)
                    .accessibilityHidden(true)
            }
            .frame(maxWidth: .infinity, minHeight: 44)
            .foregroundStyle(picked ? Color.planned : inMonth ? Color.ink : Color.muted)
            .background(picked ? Color.planTint : Color.clear, in: shape)
            .overlay { if today { shape.strokeBorder(Color.planned, lineWidth: 1.5) } }
            .contentShape(shape)
        }
        .disabled(!inMonth || calendar.compare(day, to: .now, toGranularity: .day) == .orderedDescending)
        .accessibilityLabel(dates.format(day, .dateTime.weekday(.wide).day().month().year()))
        .accessibilityValue([today ? "Today" : nil, logged ? "Workout recorded" : nil].compactMap { $0 }.joined(separator: ", "))
        .accessibilityAddTraits(picked ? .isSelected : [])
    }
}

struct WorkoutDisclosure: View {
    var body: some View {
        Image(systemName: "chevron.right").font(.caption.weight(.semibold))
            .foregroundStyle(Color.muted).accessibilityHidden(true)
    }
}

struct WorkoutRow: View {
    let session: WorkoutSession
    var showsDisclosure = false
    var showsTotals = true
    @Environment(\.calendar) private var calendar

    var body: some View {
        HStack(spacing: 12) {
            VStack(alignment: .leading, spacing: 4) {
                Text(session.name).font(.timeboxBody(16, weight: .medium)).foregroundStyle(Color.ink)
                Text(WorkoutDates(calendar: calendar).format(session.date, .dateTime.day().month().year().hour().minute()))
                    .font(.subheadline).foregroundStyle(Color.muted)
                if showsTotals {
                    Text(status).font(.footnote.monospacedDigit()).foregroundStyle(session.active ? Color.actual : Color.muted)
                } else if session.detached || session.partial {
                    Text([session.detached ? "Disconnected" : nil, session.partial ? "Partial" : nil]
                        .compactMap { $0 }.joined(separator: " · ")).font(.footnote).foregroundStyle(Color.muted)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            if showsDisclosure { WorkoutDisclosure() }
        }
        .padding(.vertical, 2)
        .contentShape(Rectangle())
        .accessibilityElement(children: .combine)
    }

    private var status: String {
        let details = session.exercises.isEmpty ? "Time only" : session.setLabel
        return [session.detached ? "Disconnected" : TrackingLabel.elapsed(session.duration),
                details, session.partial ? "Partial" : nil, session.active ? "Active" : nil]
            .compactMap { $0 }.joined(separator: " · ")
    }
}

struct WorkoutStartView: View {
    let store: WorkoutStore
    let tracking: TrackingStore
    var historical = false
    var historicalDate: Date?
    var repeatWorkout: WorkoutSession?
    var resumeWorkout: WorkoutSession?
    let open: (String) -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var name = ""
    @State private var type: Int?
    @State private var repeatID: String?
    @State private var resumeID: String?
    @State private var planID: Int?
    @State private var start = Date.now.addingTimeInterval(-3600)
    @State private var end = Date.now
    @State private var switchCommand: JSON?
    private var snapshot: WorkoutSnapshot { store.snapshot }
    private var linkedTypes: [JSON] {
        snapshot.settings["task_type_ids"].array.compactMap { id in snapshot.types.first { $0["id"] == id } }
    }

    var body: some View {
        Form {
            Section {
                TextField("Workout name", text: $name).disabled(resumeID != nil)
                    .accessibilityIdentifier("workouts.start.name")
                if linkedTypes.count > 1 {
                    Picker("Task Type", selection: $type) {
                        ForEach(linkedTypes, id: \.id) { row in
                            Text(row["name"].string ?? "").tag(Optional(row.id))
                        }
                    }
                }
                if historical {
                    DatePicker("Start", selection: $start, in: ...Date.now)
                    DatePicker("End", selection: $end, in: ...Date.now)
                }
            }
            if !historical {
                Section("Quick start") {
                    ForEach(snapshot.settings["names"].array.compactMap(\.string), id: \.self) { item in
                        Button(item) { name = item; repeatID = nil; planID = nil; resumeID = nil }
                    }
                    Button("Empty workout") { name = ""; repeatID = nil; planID = nil; resumeID = nil }
                }
                if !snapshot.plans.isEmpty {
                    Section("Planned now") {
                        ForEach(snapshot.plans, id: \.id) { plan in
                            Button {
                                name = plan["name"].string ?? ""
                                planID = plan.id
                                type = plan["task_type_id"].int ?? type
                                repeatID = nil
                                resumeID = nil
                            } label: {
                                Label(plan["name"].string ?? "Planned workout",
                                      systemImage: plan.id == planID ? "checkmark.circle.fill" : "calendar")
                            }
                        }
                    }
                }
                let previous = snapshot.workouts.filter(\.canRepeat)
                if !previous.isEmpty {
                    let recent = Array(previous.prefix(10))
                    let preselected = previous.filter { workout in
                        workout.id == repeatID && !recent.contains { $0.id == workout.id }
                    }
                    Section("Repeat exercises") {
                        ForEach(recent + preselected) { workout in
                            Button {
                                repeatID = workout.id
                                name = workout.name
                                planID = nil
                                resumeID = nil
                            } label: {
                                Label(workout.name, systemImage: repeatID == workout.id ? "checkmark.circle.fill" : "repeat")
                            }
                        }
                    }
                }
                if snapshot.active == nil {
                    Section {
                        ForEach(snapshot.workouts.filter(\.resumable)) { workout in
                            Button {
                                name = workout.name
                                resumeID = workout.id
                                repeatID = nil
                                planID = nil
                            } label: {
                                Label("Resume \(workout.name)",
                                      systemImage: resumeID == workout.id ? "checkmark.circle.fill" : "arrow.clockwise")
                            }
                            .accessibilityAddTraits(resumeID == workout.id ? .isSelected : [])
                        }
                    }
                }
            }
            Section {
                Button(historical ? "Save workout" : resumeID == nil ? "Start workout" : "Resume workout") {
                    var command: JSON = ["action": historical ? "historical" : "start",
                                         "name": .string(name.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? "Workout" : name)]
                    if let type { command["task_type_id"] = .int(type) }
                    if let repeatID { command["repeat"] = .string(repeatID) }
                    if let resumeID { command["resume"] = .string(resumeID) }
                    if let planID { command["planned_block_id"] = .int(planID) }
                    if historical {
                        command["start"] = start.workoutTimestamp
                        command["end"] = end.workoutTimestamp
                    }
                    prepare(command)
                }
                .disabled(historical && end <= start)
                .accessibilityIdentifier("workouts.start.save")
            }
            if let issue = store.issue { Text(issue).foregroundStyle(.secondary) }
        }
        .navigationTitle(historical ? "Past Workout" : "Start Workout")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } } }
        .environment(\.calendar, snapshot.calendar)
        .environment(\.timeZone, snapshot.calendar.timeZone)
        .onAppear {
            let original = resumeWorkout ?? repeatWorkout
            name = original?.name ?? ""
            type = linkedTypes.first { $0.id == original?.taskType }?.id ?? linkedTypes.first?.id
            repeatID = repeatWorkout?.id
            resumeID = resumeWorkout?.id
            if historical {
                let range = WorkoutDates(calendar: snapshot.calendar).historicalRange(on: historicalDate)
                start = range.start
                end = range.end
            }
        }
        .confirmationDialog("Switch from the current activity?", isPresented: Binding(
            get: { switchCommand != nil }, set: { if !$0 { switchCommand = nil } }), titleVisibility: .visible) {
                if let command = switchCommand {
                    Button("Switch to workout") { save(command) }
                }
                Button("Cancel", role: .cancel) {}
            } message: { Text(tracking.current.map(TrackingLabel.title) ?? "Your current timer will stop.") }
    }

    private func prepare(_ proposed: JSON) {
        var command = proposed
        if !historical {
            command["expected_current"] = snapshot.current.map(JSON.int) ?? .null
            if snapshot.current != nil && snapshot.active == nil {
                switchCommand = command
                return
            }
        }
        save(command)
    }

    private func save(_ command: JSON) {
        if let id = store.submit(command) {
            dismiss()
            open(command["resume"].string ?? id)
        }
    }
}
