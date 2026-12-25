import Charts
import SwiftUI

struct WorkoutProgressView: View {
    let store: WorkoutStore
    let exercise: String
    @State private var period = 3
    @State private var chosenMetric: WorkoutChartMetric?
    @State private var weight: Double?
    @State private var selectedDate: Date?
    @State private var selectedCategory: String?
    private var snapshot: WorkoutSnapshot { store.snapshot }
    private var definition: WorkoutDefinition { snapshot.definition(exercise) }
    private var dates: WorkoutDates { WorkoutDates(calendar: snapshot.calendar) }
    private var measures: [WorkoutChartMetric] { WorkoutChartMetric.available(for: definition.mode) }
    private var metric: WorkoutChartMetric { chosenMetric ?? measures[0] }
    private var occurrences: [WorkoutExerciseOccurrence] {
        snapshot.exerciseHistory(exercise, since: dates.progressStart(months: period))
    }
    private var weights: [Double] {
        Set(occurrences.flatMap { metrics($0.exercise).best.keys }).sorted(by: >)
    }

    private func points(weight: Double?) -> [WorkoutChartPoint] {
        let series = occurrences.reversed().compactMap { occurrence -> WorkoutChartPoint? in
            let session = occurrence.workout
            let values = metrics(occurrence.exercise)
            let result: Double?
            switch metric {
            case .load: result = values.load
            case .estimate: result = values.oneRepMax
            case .weightReps: result = weight.flatMap { values.best[$0] }.map(Double.init)
            case .volume: result = values.volume
            case .duration: result = Double(values.seconds)
            case .reps: result = Double(values.reps)
            case .sets, .frequency: result = Double(values.sets)
            }
            guard let result else { return nil }
            return WorkoutChartPoint(id: session.id, date: session.date, value: result)
        }
        return metric == .frequency ? dates.weeklyFrequency(series) : series
    }

    var body: some View {
        let weights = metric == .weightReps ? self.weights : []
        let selectedWeight = weight.flatMap { weights.contains($0) ? $0 : nil }
        let plotted = points(weight: selectedWeight ?? weights.first)
        List {
            Section("Progress") {
                Picker("Period", selection: $period) {
                    Text("1M").accessibilityLabel("1 month").tag(1)
                    Text("3M").accessibilityLabel("3 months").tag(3)
                    Text("6M").accessibilityLabel("6 months").tag(6)
                    Text("1Y").accessibilityLabel("1 year").tag(12)
                    Text("All").accessibilityLabel("All time").tag(0)
                }
                .pickerStyle(.segmented)
                measureChips
                if metric == .weightReps, !weights.isEmpty {
                    Picker("Weight", selection: Binding(get: { selectedWeight }, set: { weight = $0 })) {
                        Text("Heaviest").tag(nil as Double?)
                        ForEach(weights, id: \.self) { value in
                            Text(definition.mode.loadDescription(WorkoutChartMetric.numberLabel(value), unit: snapshot.unit))
                                .tag(Optional(value))
                        }
                    }
                }
                if plotted.isEmpty {
                    Text("No recorded values for this period.").foregroundStyle(Color.muted)
                } else { chart(plotted) }
            }
            let records = occurrences.filter { !$0.exercise.records.isEmpty }
            if !records.isEmpty {
                Section("Records") {
                    ForEach(records) { occurrence in
                        NavigationLink {
                            WorkoutLinkedDetail(session: occurrence.workout.id, store: store)
                        } label: {
                            VStack(alignment: .leading, spacing: 5) {
                                Text(occurrence.exercise.records.joined(separator: " · ")).foregroundStyle(Color.actual)
                                WorkoutRow(session: occurrence.workout)
                                Text(occurrence.exercise.sets.filter(\.done)
                                    .map { $0.measurement(for: definition.mode) }.joined(separator: " · "))
                                    .font(.caption).foregroundStyle(Color.muted)
                            }
                        }
                    }
                }
            }
            Section("Exercise history") {
                if occurrences.isEmpty {
                    Text("No finished workouts with working sets in this period.").foregroundStyle(Color.muted)
                }
                ForEach(occurrences) { occurrence in
                    NavigationLink {
                        WorkoutLinkedDetail(session: occurrence.workout.id, store: store)
                    } label: {
                        VStack(alignment: .leading, spacing: 5) {
                            WorkoutRow(session: occurrence.workout)
                            ForEach(occurrence.exercise.sets) {
                                Text($0.measurement(for: definition.mode)).font(.caption).foregroundStyle(Color.muted)
                            }
                        }
                    }
                }
            }
        }
        .environment(\.calendar, snapshot.calendar)
        .environment(\.timeZone, snapshot.calendar.timeZone)
        .navigationTitle(definition.name)
        .navigationBarTitleDisplayMode(.inline)
        .toolbar(.visible, for: .navigationBar)
        .onChange(of: period) { resetChartSelection() }
        .onChange(of: metric) { resetChartSelection() }
        .onChange(of: weight) { resetChartSelection() }
    }

    private func resetChartSelection() {
        selectedDate = nil
        selectedCategory = nil
    }

    private var measureChips: some View {
        ScrollViewReader { proxy in
            ScrollView(.horizontal) {
                HStack(spacing: 8) {
                    ForEach(measures) { measure in
                        let selected = metric == measure
                        Button {
                            chosenMetric = measure
                        } label: {
                            Text(measure.rawValue).font(.footnote.weight(.medium)).fixedSize()
                                .padding(.horizontal, 12).padding(.vertical, 7)
                                .foregroundStyle(selected ? Color.planned : Color.ink)
                                .background(selected ? Color.planTint : Color.card, in: Capsule())
                                .overlay { Capsule().strokeBorder(selected ? Color.planBorder : Color.hairline) }
                                .frame(minHeight: 44).contentShape(Rectangle())
                        }
                        .buttonStyle(.plain)
                        .accessibilityAddTraits(selected ? .isSelected : [])
                        .id(measure.id)
                    }
                }
            }
            .accessibilityLabel("Measure")
            .scrollIndicators(.hidden)
            .onChange(of: metric, initial: true) { _, measure in
                proxy.scrollTo(measure.id, anchor: .center)
            }
        }
    }

    @ViewBuilder private func chart(_ plotted: [WorkoutChartPoint]) -> some View {
        let selected = selectedPoint(in: plotted)
        Group {
            if metric.isLine { lineChart(plotted, selected: selected) }
            else { barChart(plotted, selected: selected) }
        }
        .chartGesture { proxy in
            SpatialTapGesture().onEnded { proxy.selectXValue(at: $0.location.x) }
                .simultaneously(with: DragGesture(minimumDistance: 12).onChanged {
                    proxy.selectXValue(at: $0.location.x)
                })
        }
        .frame(minHeight: 185)
        .accessibilityLabel(metric.rawValue)
        if let selected {
            let index = plotted.firstIndex { $0.id == selected.id } ?? 0
            let previous = index > 0 ? plotted[index - 1].value : nil
            let delta = metric.change(from: previous, to: selected.value, weightUnit: snapshot.unit)
            NavigationLink {
                WorkoutLinkedDetail(session: selected.id, store: store)
            } label: {
                let day = pointLabel(selected, among: plotted)
                let value = metric.valueLabel(selected.value, weightUnit: snapshot.unit)
                VStack(alignment: .leading, spacing: 3) {
                    Label("\(day) · \(value)", systemImage: "arrow.up.right")
                        .font(.subheadline.monospacedDigit())
                    if let delta {
                        Text(delta).font(.caption.monospacedDigit()).foregroundStyle(Color.muted)
                    }
                }
                .accessibilityElement(children: .combine)
            }
            .accessibilityHint(metric == .frequency ? "Open the latest workout in this week" : "Open workout")
        }
    }

    private func selectedPoint(in plotted: [WorkoutChartPoint]) -> WorkoutChartPoint? {
        if metric.isLine {
            return selectedDate.flatMap { date in
                plotted.min { abs($0.date.timeIntervalSince(date)) < abs($1.date.timeIntervalSince(date)) }
            } ?? plotted.last
        }
        return plotted.first { $0.category(for: metric) == selectedCategory } ?? plotted.last
    }

    private func pointLabel(_ point: WorkoutChartPoint, among plotted: [WorkoutChartPoint]) -> String {
        let day = dates.format(point.date, .dateTime.day().month())
        if metric == .frequency { return "Week of \(day)" }
        let sharedDate = plotted.contains { $0.id != point.id && dates.calendar.isDate($0.date, inSameDayAs: point.date) }
        if sharedDate { return dates.format(point.date, .dateTime.day().month().hour().minute()) }
        return day
    }

    private func lineChart(_ plotted: [WorkoutChartPoint], selected: WorkoutChartPoint?) -> some View {
        Chart {
            ForEach(plotted) { point in
                LineMark(x: .value("Date", point.date), y: .value(metric.rawValue, point.value))
                    .foregroundStyle(Color.actual)
                PointMark(x: .value("Date", point.date), y: .value(metric.rawValue, point.value))
                    .foregroundStyle(Color.actual)
            }
            if let selected {
                RuleMark(x: .value("Selection", selected.date)).foregroundStyle(Color.planned)
            }
        }
        .chartXSelection(value: $selectedDate)
    }

    private func barChart(_ plotted: [WorkoutChartPoint], selected: WorkoutChartPoint?) -> some View {
        let categories = plotted.map { $0.category(for: metric) }
        let pointsByCategory = Dictionary(uniqueKeysWithValues: zip(categories, plotted))
        let ticks = stride(from: 0, to: categories.count, by: max(1, (categories.count + 3) / 4))
            .map { categories[$0] }
        return Chart {
            ForEach(plotted) { point in
                let category = point.category(for: metric)
                BarMark(x: .value(metric == .frequency ? "Week" : "Workout", category),
                        y: .value(metric.rawValue, point.value))
                    .foregroundStyle(selected?.id == point.id ? Color.planned : Color.actual)
                    .accessibilityLabel(pointLabel(point, among: plotted))
                    .accessibilityValue(metric.valueLabel(point.value, weightUnit: snapshot.unit))
            }
        }
        .chartXScale(domain: categories)
        .chartXAxis {
            AxisMarks(values: ticks) { tick in
                AxisTick()
                if let category = tick.as(String.self), let point = pointsByCategory[category] {
                    AxisValueLabel { Text(dates.format(point.date, .dateTime.day().month())) }
                }
            }
        }
        .chartXSelection(value: $selectedCategory)
    }

    private func metrics(_ entry: WorkoutExercise) -> WorkoutMetrics {
        WorkoutMetrics(exercise: entry, mode: definition.mode, unit: snapshot.unit)
    }
}

struct WorkoutLinkedDetail: View {
    let session: String
    let store: WorkoutStore
    @Environment(\.workoutTracking) private var tracking
    var body: some View {
        if let tracking { WorkoutDetailView(store: store, tracking: tracking, id: session) }
    }
}

struct WorkoutComparisonView: View {
    let store: WorkoutStore
    let session: String
    @Environment(\.dismiss) private var dismiss
    @State private var other: String?
    @State private var focus: String?
    private var snapshot: WorkoutSnapshot { store.snapshot }
    private var candidates: [WorkoutSession] { snapshot.workouts.filter { $0.id != session && !$0.active && !$0.exercises.isEmpty } }

    var body: some View {
        List {
            if let current = snapshot.workout(session) {
                Section {
                    WorkoutRow(session: current)
                    Picker("Compare with", selection: $other) {
                        Text("Select workout").tag(nil as String?)
                        ForEach(candidates) { item in
                            Text("\(item.name) · \(item.date.formatted(.dateTime.day().month().year()))").tag(Optional(item.id))
                        }
                    }
                }
                if let other, let reference = snapshot.workout(other) { comparison(current, reference) }
            }
        }
        .navigationTitle("Compare Workouts")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar { Button("Done") { dismiss() } }
        .onAppear {
            let name = snapshot.workout(session)?.name
            other = (candidates.first { $0.name == name } ?? candidates.first)?.id
        }
        .onChange(of: other) { focus = nil }
    }

    @ViewBuilder private func comparison(_ current: WorkoutSession, _ prior: WorkoutSession) -> some View {
        let previous = Dictionary(uniqueKeysWithValues: prior.exercises.map { ($0.id, $0) })
        let matching = current.exercises.filter { previous[$0.id] != nil }
        let priorOnly = prior.exercises.filter { exercise in !current.exercises.contains { $0.id == exercise.id } }
        let currentOnly = current.exercises.filter { previous[$0.id] == nil }
        Section("Session comparison") {
            difference("Time", Double(prior.duration / 60), Double(current.duration / 60), unit: "min")
            difference("Completed sets", Double(prior.sets), Double(current.sets))
            if !matching.isEmpty {
                Picker("Exercise", selection: $focus) {
                    Text("All matching").tag(nil as String?)
                    ForEach(matching) { Text(snapshot.definition($0.id).name).tag(Optional($0.id)) }
                }
            }
        }
        ForEach(matching.filter { focus == nil || $0.id == focus }) { entry in
            if let old = previous[entry.id] {
                let definition = snapshot.definition(entry.id)
                let before = WorkoutMetrics(exercise: old, mode: definition.mode, unit: snapshot.unit)
                let after = WorkoutMetrics(exercise: entry, mode: definition.mode, unit: snapshot.unit)
                Section(definition.name) {
                    difference("Sets", Double(before.sets), Double(after.sets))
                    if definition.mode == .seconds {
                        difference("Seconds", Double(before.seconds), Double(after.seconds))
                    } else {
                        difference("Reps", Double(before.reps), Double(after.reps))
                    }
                    if let previous = before.load, let current = after.load {
                        difference("Max load", previous, current, unit: snapshot.unit)
                    }
                    if let previous = before.volume, let current = after.volume {
                        difference("Volume", previous, current, unit: snapshot.unit)
                    }
                    if let previous = before.oneRepMax, let current = after.oneRepMax {
                        difference("Estimated 1RM", previous, current, unit: snapshot.unit)
                    }
                }
            }
        }
        if !priorOnly.isEmpty {
            Section("Only in comparison workout") {
                ForEach(priorOnly) { Text(snapshot.definition($0.id).name) }
            }
        }
        if !currentOnly.isEmpty {
            Section("Only in selected workout") {
                ForEach(currentOnly) { Text(snapshot.definition($0.id).name) }
            }
        }
    }

    private func difference(_ title: String, _ from: Double, _ to: Double, unit: String = "") -> some View {
        let delta = to - from
        let sign = delta > 0 ? "+" : ""
        return LabeledContent(title, value: "\(number(from)) → \(number(to))  (\(sign)\(number(delta))) \(unit)")
            .monospacedDigit()
    }
}

private func number(_ value: Double) -> String {
    value.formatted(.number.precision(.fractionLength(0...2)))
}
