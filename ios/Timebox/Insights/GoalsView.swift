import SwiftUI
import TimeboxCore

struct GoalsView: View {
    let planner: PlannerStore
    @Environment(\.assistantAnchor) private var assistantAnchor
    @Environment(PlannerPages.self) private var pages
    @State private var report = InsightReport()
    @State private var creating = false
    @State private var scroll = ScrollPosition(edge: .top)
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    private var dates: InsightDates { planner.insightDates }
    private var context: [JSON] {
        report.value["goals"].array.map { ["id": $0["id"], "label": $0["task_type"]] }
    }
    private var monday: Date {
        dates.date(report.value["week_start"].string) ?? pages.goalsWeek ?? dates.start(dates.today, unit: "week")
    }

    private var weekTitle: String {
        if monday == dates.start(dates.today, unit: "week") { return "This week" }
        return dates.label(monday, "d MMM") + " – " + dates.label(dates.shifted(monday, by: 6), "d MMM")
    }

    var body: some View {
        VStack(spacing: 0) {
            Color.hairline.frame(height: 1)
            InsightPager(title: weekTitle,
                         previous: monday > (dates.date(report.value["earliest_week_start"].string) ?? monday),
                         next: dates.shifted(monday, by: 7) <= dates.today, unit: "week") {
                pages.goalsWeek = dates.shifted(monday, by: $0, unit: "week")
            } today: { pages.goalsWeek = nil }
            .disabled(report.loading).padding(.horizontal, 14).frame(minHeight: 48)

            ScrollView {
                VStack(spacing: 12) {
                    InsightStatus(report: report, planner: planner, retry: load)
                    if !report.value.isNull {
                        let goals = report.value["goals"].array
                        if goals.isEmpty {
                            TimeboxEmptyState(icon: "flag", title: "No time goals for this week",
                                              detail: "Choose a Task Type and a repeating time target. Your Actual Blocks supply the progress.") {}
                        }
                        ForEach(goals, id: \.id) { goal in
                            GoalCard(planner: planner, original: goal, week: monday,
                                     captured: TrackingTime.parse(report.value["captured_at"]) ?? dates.clock.now,
                                     changed: load) { offset in
                                withAnimation(reduceMotion ? nil : .easeInOut(duration: 0.24)) {
                                    scroll.scrollTo(y: offset)
                                }
                            }
                        }
                    }
                }
                .padding(12).padding(.bottom, 92)
                .coordinateSpace(name: "goals.content")
            }
            .scrollPosition($scroll)
            .refreshable { await load() }
            .overlay(alignment: .bottomTrailing) {
                Button { creating = true } label: {
                    HStack(spacing: 8) {
                        Image(systemName: "plus").accessibilityHidden(true)
                        Text("Add Time Goal")
                    }
                }
                .buttonStyle(TimeboxPrimaryButton()).accessibilityIdentifier("goals.new")
                .padding(18)
            }
        }
        .insightTitle("Time Goals")
        .assistantContext(rows: context, date: dates.key(monday))
        .onChange(of: assistantAnchor, initial: true) { _, date in
            if let date { pages.goalsWeek = dates.start(min(dates.today, date), unit: "week") }
        }
        .sheet(isPresented: $creating) {
            NavigationStack {
                GoalEditor(planner: planner, original: nil) {
                    if pages.goalsWeek == nil { await load() } else { pages.goalsWeek = nil }
                }
            }
        }
        .task(id: planner.insightRevision + (pages.goalsWeek.map(dates.key) ?? "")) { await load() }
    }

    private func load() async {
        let query: [URLQueryItem] = pages.goalsWeek.map { [.init(name: "week", value: dates.key($0))] } ?? []
        await report.load(planner, "time-goals", query: query)
    }
}

enum GoalDay {
    // The viewport is in the detail view's coordinates. Clear the floating
    // button and card padding, but keep the chart above a long list visible.
    static func revealOffset(top: CGFloat, height: CGFloat, viewport: CGRect) -> CGFloat? {
        let overflow = height + 100 - viewport.maxY
        guard overflow > 0, viewport.minY < 0 else { return nil }
        return min(top, top + height + 100 - viewport.height)
    }

    static func slice(_ block: JSON, from day: Date, until midnight: Date, captured: Date) -> JSON? {
        guard let start = TrackingTime.parse(block["start_at"]) else { return nil }
        let lower = max(start, day)
        let end = TrackingTime.parse(block["end_at"])
        let upper = min(end ?? captured, captured, midnight)
        guard lower < upper else { return nil }
        var fields = block.object
        fields["start_at"] = TrackingTime.stamp(lower)
        fields["end_at"] = end == nil && captured < midnight ? .null : TrackingTime.stamp(upper)
        fields["credited_seconds"] = .double(upper.timeIntervalSince(lower))
        return .object(fields)
    }
}

private struct GoalProgress: View {
    let goal: JSON
    let dates: InsightDates
    let week: Date
    let expanded: Bool
    let toggle: () -> Void
    let edit: () -> Void
    let delete: () -> Void
    let canManage: Bool

    private func label(_ key: JSON) -> String {
        guard let date = dates.date(key.string) else { return key.string ?? "" }
        return dates.label(date, "d MMM yyyy")
    }

    private func outcome(_ remaining: Double) -> String {
        switch goal["period"]["outcome"].string {
        case "met": "Met"
        case "missed": "Missed"
        case "excused": "Excused · goal ended"
        case "upcoming": "Upcoming"
        default: InsightLabel.duration(ceil(remaining / 60) * 60) + " to go"
        }
    }

    var body: some View {
        let period = goal["period"]
        let time = period["duration_seconds"].double ?? 0
        let target = max(60, (period["target_minutes"].double ?? 0) * 60)
        let count = goal["interval"].int ?? 1
        let unit = goal["unit"].string ?? "week"
        let cadence = count == 1 ? "Every \(unit)" : "Every \(count) \(unit)s"
        let range = period["start"] == period["end"] ? label(period["start"]) :
            label(period["start"]) + " – " + label(period["end"])
        let amount = "\(InsightLabel.duration(time)) / \(InsightLabel.duration(target))"
        let wholeWeek = period["start"].string == dates.key(week) &&
            period["end"].string == dates.key(dates.shifted(week, by: 6))
        return VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 2) {
                Button(action: toggle) {
                    VStack(alignment: .leading, spacing: 4) {
                        Text(goal["task_type"].string ?? "Task Type").font(.timeboxBody(16, weight: .medium))
                        Text(wholeWeek ? cadence : range + " · " + cadence).foregroundStyle(Color.muted)
                    }
                    .multilineTextAlignment(.leading)
                    .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading).contentShape(Rectangle())
                }
                .accessibilityValue(amount + ", " + outcome(target - time))
                .accessibilityHint(expanded ? "Collapse goal" : "Expand goal")
                .accessibilityIdentifier("goals.expand.\(goal.id)")
                if expanded {
                    if goal["end_date"].isNull {
                        Button("Edit goal", systemImage: "pencil", action: edit)
                            .frame(minWidth: 44, minHeight: 44).disabled(!canManage)
                    }
                    Button("Delete goal", systemImage: "trash", action: delete)
                        .frame(minWidth: 44, minHeight: 44).disabled(!canManage)
                    Color.hairline.frame(width: 1, height: 22)
                }
                Button(action: toggle) {
                    Image(systemName: expanded ? "chevron.up" : "chevron.down")
                        .frame(width: 44, height: 44).contentShape(Rectangle())
                }.accessibilityLabel(expanded ? "Collapse goal" : "Expand goal")
            }
            .labelStyle(.iconOnly).buttonStyle(.plain).font(.system(size: 16))
            .foregroundStyle(Color.muted)
            HStack(spacing: 8) {
                Text(amount).font(.timeboxBody(13.5, weight: .medium)).monospacedDigit()
                Spacer()
                Text(outcome(target - time)).foregroundStyle(Color.muted)
            }
            Capsule().fill(Color.goalTrack)
                .overlay(alignment: .leading) {
                    GeometryReader { proxy in
                        Capsule().fill(Color.goalProgress).frame(width: proxy.size.width * min(1, max(0, time / target)))
                    }
                }
                .frame(height: 7).accessibilityHidden(true)
            if !goal["end_date"].isNull {
                Text("Ended " + label(goal["end_date"])).foregroundStyle(Color.muted)
            } else if !goal["next_target_minutes"].isNull {
                Text(InsightLabel.target(goal["next_target_minutes"]) + " from " + label(goal["next_target_date"]))
                    .foregroundStyle(Color.muted)
            }
        }
        .font(.timeboxBody(12)).foregroundStyle(Color.ink)
    }
}

private struct GoalCard: View {
    let planner: PlannerStore
    let original: JSON
    let week: Date
    let captured: Date
    let changed: () async -> Void
    let reveal: (CGFloat) -> Void
    @State private var expanded = false
    @State private var revealOnOpen = false
    @State private var anchor: Date?
    @State private var report = InsightReport()
    @State private var editing = false
    @State private var deleting = false
    @State private var busy = false
    @State private var problem: String?

    private var goal: JSON { periodRequest == nil || report.value.isNull ? original : report.value }
    private var dates: InsightDates { planner.insightDates }
    private var selected: Date { anchor ?? dates.date(original["period"]["start"].string) ?? week }
    // The weekly response already contains the full current period and all its blocks.
    private var periodRequest: String? {
        let key = dates.key(selected)
        if let start = original["period"]["start"].string, let end = original["period"]["end"].string,
           start <= key && key <= end { return nil }
        return key
    }
    private var period: JSON { goal["period"] }
    private var beginning: Date { dates.date(period["start"].string) ?? selected }
    private var ending: Date { dates.date(period["end"].string) ?? selected }

    private var days: [Date] { (0..<7).map { dates.shifted(week, by: $0) } }
    private var selectedDay: Date? {
        let eligible = days.filter { beginning <= $0 && $0 <= min(ending, dates.today) }
        if let anchor, eligible.contains(anchor) { return anchor }
        return eligible.last { (goal["days"][dates.key($0)].double ?? 0) > 0 } ?? eligible.last
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            GoalProgress(goal: goal, dates: dates, week: week, expanded: expanded,
                         toggle: {
                             expanded.toggle()
                             revealOnOpen = expanded
                         }, edit: { editing = true }, delete: { deleting = true },
                         canManage: !report.loading && report.issue == nil)
            if expanded {
                VStack(alignment: .leading, spacing: 8) {
                    Color.hairline.frame(height: 1)
                    if let problem { Text(problem).foregroundStyle(Color.nowLine) }
                    InsightStatus(report: report, planner: planner, retry: load)
                    chart
                    if let day = selectedDay { contributions(day) }
                    else { Text("This goal has not started.") }
                }
                .onGeometryChange(for: CGFloat?.self) { proxy in
                    guard let viewport = proxy.bounds(of: .scrollView) else { return nil }
                    let top = proxy.frame(in: .named("goals.content")).minY
                    return GoalDay.revealOffset(top: top, height: proxy.size.height, viewport: viewport)
                } action: { offset in
                    guard revealOnOpen else { return }
                    revealOnOpen = false
                    if let offset { reveal(offset) }
                }
            }
        }
        .font(.timeboxBody(12)).foregroundStyle(Color.muted)
        .frame(maxWidth: .infinity, alignment: .leading).padding(16)
        .background(Color.card, in: .rect(cornerRadius: 14))
        .overlay { RoundedRectangle(cornerRadius: 14).strokeBorder(Color.hairline) }
        .onChange(of: week) { anchor = nil; report = InsightReport() }
        .task(id: planner.insightRevision + (periodRequest ?? "") + String(expanded)) {
            if periodRequest == nil { report = InsightReport() }
            else if expanded && !busy { await load() }
        }
        .disabled(busy)
        .sheet(isPresented: $editing) {
            NavigationStack {
                GoalEditor(planner: planner, original: goal) {
                    await changed()
                    await load()
                }
            }
        }
        .confirmationDialog("Delete this goal?", isPresented: $deleting, titleVisibility: .visible) {
            Button("Delete goal", role: .destructive) {
                busy = true
                Task {
                    defer { busy = false }
                    do {
                        try await planner.request(.delete, "time-goals/\(goal.id)")
                        await changed()
                    } catch { problem = TrackingStore.message(error) }
                }
            }
        } message: { Text("Permanently remove this goal and all its targets and results. Actual Blocks stay unchanged.") }
    }

    private var chart: some View {
        let peak = goal["days"].object.values.compactMap(\.double).max() ?? 0
        let selection = selectedDay
        return HStack(spacing: 2) {
            ForEach(days, id: \.self) { date in
                let active = dates.canSelectGoalDay(date, goal: goal) && date <= dates.today
                let seconds = goal["days"][dates.key(date)].double ?? 0
                let chosen = date == selection
                Button { anchor = date } label: {
                    VStack(spacing: 6) {
                        RoundedRectangle(cornerRadius: 4)
                            .fill(seconds == 0 ? Color.goalTrack : chosen ? Color.actual : Color.goalProgress)
                            .frame(width: 18, height: seconds == 0 ? 2 : max(3, 80 * seconds / max(1, peak)))
                            .frame(height: 80, alignment: .bottom)
                        Text(dates.label(date, "EEE")).lineLimit(1).minimumScaleFactor(0.6)
                    }
                    .frame(maxWidth: .infinity).padding(.vertical, 7)
                    .background(chosen ? Color.actual.opacity(0.12) : Color.clear, in: .rect(cornerRadius: 8))
                    .contentShape(Rectangle())
                }
                .accessibilityLabel(dates.label(date, "d MMM yyyy") + ", " + InsightLabel.duration(seconds))
                .accessibilityAddTraits(chosen ? .isSelected : [])
                .disabled(!active || report.loading).buttonStyle(.plain)
            }
        }
    }

    private func contributions(_ day: Date) -> some View {
        let midnight = dates.shifted(day, by: 1)
        let blocks = period["blocks"].array.reversed().compactMap {
            GoalDay.slice($0, from: day, until: midnight, captured: captured)
        }
        return VStack(alignment: .leading, spacing: 8) {
            HStack {
                Text(dates.label(day, "EEEE, d MMM")).accessibilityAddTraits(.isHeader)
                Spacer()
                Text(InsightLabel.duration(goal["days"][dates.key(day)].double)).foregroundStyle(Color.actual)
            }.font(.timeboxBody(13.5, weight: .medium)).foregroundStyle(Color.ink)
            if blocks.isEmpty { Text("No time recorded on this day.") }
            ForEach(blocks, id: \.id) { block in
                NavigationLink { ReportDay(day) } label: {
                    blockLabel(block, start: TrackingTime.parse(block["start_at"]) ?? day)
                }
                .buttonStyle(.plain).accessibilityIdentifier("goals.block.\(block.id)")
            }
        }
    }

    private func blockLabel(_ block: JSON, start: Date) -> some View {
        let name = block["name"].string ?? ""
        let type = block["task_type"].string ?? ""
        let end = TrackingTime.parse(block["end_at"]).map {
            dates.key($0) == dates.key(start) ? dates.label($0, "HH:mm") : "24:00"
        } ?? "Running"
        return HStack(alignment: .top, spacing: 12) {
            Color.actual.frame(width: 3, height: 32).clipShape(Capsule())
            VStack(alignment: .leading, spacing: 3) {
                Text(name.isEmpty ? type : name).font(.timeboxBody(13.5)).foregroundStyle(Color.ink)
                Text(dates.label(start, "HH:mm") + " – " + end)
                if type != goal["task_type"].string && !name.isEmpty { Text(type) }
            }
            Spacer(minLength: 0)
            Text(InsightLabel.duration(block["credited_seconds"].double))
                .font(.timeboxBody(13.5, weight: .medium)).foregroundStyle(Color.ink)
        }
        .padding(.vertical, 4).contentShape(Rectangle())
    }

    private func load() async {
        guard periodRequest != nil else { return }
        await report.load(planner, "time-goals/\(original.id)/period",
                          query: [.init(name: "anchor", value: dates.key(selected)), .init(name: "week", value: dates.key(week))])
    }
}

private struct GoalEditor: View {
    let planner: PlannerStore
    let original: JSON?
    let saved: () async -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var typeID: Int?
    @State private var unit: String
    @State private var interval: Int
    @State private var hours: String
    @State private var minutes: String
    @State private var customDate: Date?
    @State private var saving = false
    @State private var problem: String?
    @State private var confirmReplace = false
    @State private var discard = false

    init(planner: PlannerStore, original: JSON?, saved: @escaping () async -> Void) {
        self.planner = planner
        self.original = original
        self.saved = saved
        let target = original?["next_target_minutes"].int ?? original?["target_minutes"].int ?? 240
        _typeID = State(initialValue: original?["task_type_id"].int)
        _unit = State(initialValue: original?["unit"].string ?? "week")
        _interval = State(initialValue: original?["interval"].int ?? 1)
        _hours = State(initialValue: String(target / 60))
        _minutes = State(initialValue: String(target % 60))
    }

    private var dates: InsightDates { planner.insightDates }
    private var start: Date { original == nil ? customDate ?? dates.start(dates.today, unit: unit) : dates.today }
    private var end: Date { dates.periodEnd(from: start, every: interval, unit: unit) }
    private var replacing: Bool {
        guard let original else { return false }
        return typeID != original["task_type_id"].int || unit != original["unit"].string || interval != original["interval"].int
    }
    private var target: Int? {
        guard let h = Int(hours), let m = Int(minutes), (0...8760).contains(h), (0..<60).contains(m),
              (1...525600).contains(h * 60 + m) else { return nil }
        return h * 60 + m
    }

    private var dirty: Bool {
        let initialTarget = original?["next_target_minutes"].int ?? original?["target_minutes"].int ?? 240
        return typeID != original?["task_type_id"].int || unit != (original?["unit"].string ?? "week")
            || interval != (original?["interval"].int ?? 1) || target != initialTarget || customDate != nil
    }

    private enum Field: String, Identifiable {
        case duration, period, date
        var id: String { rawValue }
        var title: String {
            switch self {
            case .duration: "How much time?"
            case .period: "Over which period?"
            case .date: "Goal start date"
            }
        }
    }
    @State private var field: Field?
    @State private var showingHelp = false
    private var cadence: String { interval == 1 ? "every \(unit)" : "every \(interval) \(unit)s" }
    private var duration: String { target.map { InsightLabel.target(.int($0)) } ?? "Set duration" }
    private var startLabel: String { dates.label(start, "d MMM yyyy") }
    private var endLabel: String { dates.label(end, "d MMM yyyy") }
    private var range: String { startLabel == endLabel ? startLabel : startLabel + " – " + endLabel }
    private var validDate: Bool { dates.clock.calendar.component(.year, from: end) < 9999 }
    private var canSave: Bool { !saving && typeID != nil && target != nil && dirty && validDate }
    private var saveTitle: String {
        if saving { return "Saving…" }
        if original == nil { return "Create Time Goal" }
        return replacing ? "Replace goal" : "Save target"
    }

    var body: some View {
        VStack(spacing: 0) {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    if let original { edit(original) } else { sentence }
                    Text("Reporting time zone · " + dates.clock.calendar.timeZone.identifier)
                        .font(.timeboxBody(12)).foregroundStyle(Color.muted)
                    if let problem { Text(problem).foregroundStyle(Color.nowLine) }
                }
                .font(.timeboxBody(13.5)).foregroundStyle(Color.ink)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(20)
            }
            Button(saveTitle) {
                if replacing { confirmReplace = true } else { save() }
            }
            .buttonStyle(TimeboxPrimaryButton(height: 44, fullWidth: true))
            .disabled(!canSave).padding(20)
        }
        .background(Color.raised)
        .navigationTitle(original == nil ? "New Time Goal" : "Edit Time Goal")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .cancellationAction) {
                Button("Cancel") { if dirty { discard = true } else { dismiss() } }
            }
            ToolbarItem(placement: .topBarTrailing) {
                Button { showingHelp = true } label: { Image(systemName: "info.circle") }
                    .accessibilityLabel("Help: Goal progress")
                    .popover(isPresented: $showingHelp) {
                        Text("Actual Blocks in this Task Type and its descendants count, including existing recorded time. Extra time does not carry forward.")
                            .font(.timeboxBody(13.5)).padding(16).frame(maxWidth: 300)
                            .presentationCompactAdaptation(.popover)
                    }
            }
        }
        .disabled(saving)
        .interactiveDismissDisabled(saving || dirty)
        .sheet(item: $field) { selected in
            if selected == .date {
                TimeboxWheelDatePicker(
                    kicker: selected.title,
                    initial: CalendarDay(start, clock: dates.clock),
                    today: CalendarDay(dates.today, clock: dates.clock),
                    onCancel: { field = nil },
                    onConfirm: { day in
                        customDate = day.start(in: dates.clock)
                        field = nil
                    }
                )
            } else {
                fieldEditor(selected)
            }
        }
        .confirmationDialog("Discard unsaved changes?", isPresented: $discard, titleVisibility: .visible) {
            Button("Discard changes") { dismiss() }
            Button("Keep editing", role: .cancel) {}
        }
        .confirmationDialog("Replace this goal today?", isPresented: $confirmReplace, titleVisibility: .visible) {
            Button("Replace goal", role: .destructive) { save() }
        } message: { Text("An unmet final period is excused. The new goal starts today with its full target.") }
    }

    @ViewBuilder private var sentence: some View {
        Text("I want to spend").foregroundStyle(Color.muted)
        Button { field = .duration } label: { GoalSentenceValue { Text(duration) } }
            .buttonStyle(.plain).accessibilityIdentifier("goal-duration").accessibilityHint("Edit duration")
        Text("on").foregroundStyle(Color.muted)
        TaskTypeField(planner: planner, selection: $typeID, title: "Choose a Task Type", recommendationEnabled: false)
            .labeledContentStyle(GoalTypeStyle(hasValue: typeID != nil)).buttonStyle(.plain)
            .accessibilityIdentifier("goal-task-type").accessibilityHint("Edit Task Type")
        Button { field = .period } label: { GoalSentenceValue { Text(cadence) } }
            .buttonStyle(.plain).accessibilityIdentifier("goal-period").accessibilityHint("Edit period")
        Text("starting").foregroundStyle(Color.muted)
        Button { field = .date } label: { GoalSentenceValue { Text(startLabel) } }
            .buttonStyle(.plain).accessibilityIdentifier("goal-start-date").accessibilityHint("Edit start date")
        if validDate {
            if target != nil { Text(duration + " by " + endLabel).foregroundStyle(Color.muted) }
            if dates.key(start) != dates.key(dates.start(start, unit: unit)) {
                Text("This first period is shorter. Its full target still applies.")
                    .font(.timeboxBody(12)).foregroundStyle(Color.muted)
            }
            Text(range).font(.timeboxBody(13.5, weight: .medium))
        } else { Text("Choose an earlier date").foregroundStyle(Color.nowLine) }
    }

    @ViewBuilder private func edit(_ goal: JSON) -> some View {
        TaskTypeField(planner: planner, selection: $typeID, recommendationEnabled: false)
            .frame(minHeight: 44)
        Text("Target duration").font(.timeboxBody(13.5, weight: .medium))
        durationFields
        Text("Repeat").font(.timeboxBody(13.5, weight: .medium))
        periodFields
        Color.hairline.frame(height: 1)
        if replacing {
            Text("Replace from " + startLabel).font(.timeboxBody(13.5, weight: .medium))
            Text("The existing goal ends today. Its final period is excused if the target is unmet. The replacement starts today with its full target for \(range). Earlier targets and results remain in past weeks.")
                .font(.timeboxBody(12)).foregroundStyle(Color.muted)
        } else {
            if let date = dates.date(goal["next_target_date"].string) {
                Text("Takes effect " + dates.label(date, "d MMM yyyy")).font(.timeboxBody(13.5, weight: .medium))
            }
            Text("This period keeps its \(InsightLabel.target(goal["target_minutes"])) target. Earlier targets stay unchanged.")
                .font(.timeboxBody(12)).foregroundStyle(Color.muted)
        }
    }

    private func fieldEditor(_ selected: Field) -> some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                Text(selected.title).font(.heading(27, weight: .ultraLight))
                    .accessibilityAddTraits(.isHeader)
                switch selected {
                case .duration: durationFields
                case .period: periodFields
                case .date: EmptyView()
                }
                Button("Done") { field = nil }
                    .buttonStyle(TimeboxPrimaryButton(height: 44, fullWidth: true))
            }
            .font(.timeboxBody(13.5)).foregroundStyle(Color.ink)
            .padding(20).padding(.top, 8)
        }
        .presentationDetents([.medium, .large]).presentationDragIndicator(.visible)
    }

    @ViewBuilder private var durationFields: some View {
        HStack(spacing: 12) {
            numberField("Hours", text: $hours, digits: 4)
            numberField("Minutes", text: $minutes, digits: 2)
        }
        if original == nil {
            ScrollView(.horizontal) {
                HStack(spacing: 8) {
                    ForEach([30, 60, 120, 240], id: \.self) { value in
                        choice(InsightLabel.target(.int(value)), selected: target == value) {
                            hours = String(value / 60)
                            minutes = String(value % 60)
                        }
                    }
                }
            }.scrollIndicators(.hidden)
        }
        if target == nil {
            Text("Enter 1 minute to 8,760 hours. Minutes must be between 0 and 59.")
                .font(.timeboxBody(12)).foregroundStyle(Color.nowLine)
        }
    }

    private func numberField(_ title: String, text: Binding<String>, digits: Int) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(title).font(.timeboxBody(12)).foregroundStyle(Color.muted).accessibilityHidden(true)
            TextField(title, text: Binding(get: { text.wrappedValue }, set: {
                text.wrappedValue = String($0.filter(\.isNumber).prefix(digits))
            }))
            .keyboardType(.numberPad)
            .font(original == nil ? .heading(34, weight: .ultraLight) : .timeboxBody(16))
            .tracking(original == nil ? -1.2 : 0)
            .accessibilityIdentifier("goal-" + title.lowercased())
        }
        .padding(12)
        .overlay { RoundedRectangle(cornerRadius: 12).strokeBorder(Color.muted, lineWidth: 0.75) }
    }

    @ViewBuilder private var periodFields: some View {
        ScrollView(.horizontal) {
            HStack(spacing: 8) {
                ForEach(["day", "week", "month"], id: \.self) { value in
                    choice(value.capitalized, selected: unit == value) { unit = value }
                }
            }
        }.scrollIndicators(.hidden)
        Stepper("Repeat \(cadence)", value: $interval, in: 1...100)
        Text("Weeks start Monday. Months follow the calendar.")
            .font(.timeboxBody(12)).foregroundStyle(Color.muted)
    }

    private func choice(_ label: String, selected: Bool, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(label).font(.timeboxBody(13.5, weight: .medium))
                .foregroundStyle(selected ? Color.onSelected : .ink)
                .padding(.horizontal, 16).frame(minHeight: 34)
                .background(selected ? Color.selected : .clear, in: Capsule())
                .overlay { if !selected { Capsule().strokeBorder(Color.muted, lineWidth: 0.75) } }
                .frame(minHeight: 44).contentShape(Rectangle())
        }
        .buttonStyle(.plain).accessibilityAddTraits(selected ? .isSelected : [])
    }

    private func save() {
        guard canSave, let typeID, let target else { return }
        saving = true
        Task {
            defer { saving = false }
            do {
                try await planner.flush()
                let id = planner.resolved(typeID)
                guard id > 0 else { throw PlannerFailure.waiting }
                var body: JSON = ["task_type_id": .int(id), "target_minutes": .int(target),
                                  "unit": .string(unit), "interval": .int(interval)]
                if let original {
                    if replacing { try await planner.request(.post, "time-goals/\(original.id)/replace", body: body) }
                    else {
                        try await planner.request(.patch, "time-goals/\(original.id)/target", body: ["target_minutes": .int(target)])
                    }
                } else {
                    body["start_date"] = .string(dates.key(start))
                    try await planner.request(.post, "time-goals", body: body)
                }
                await saved()
                dismiss()
            } catch { problem = TrackingStore.message(error) }
        }
    }
}

private struct GoalSentenceValue<Label: View>: View {
    @ViewBuilder let label: () -> Label

    var body: some View {
        HStack(spacing: 12) {
            label().font(.heading(27, weight: .ultraLight)).tracking(-1.2)
                .foregroundStyle(Color.ink).multilineTextAlignment(.leading)
                .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 0)
            Image(systemName: "chevron.down").font(.system(size: 14, weight: .semibold))
                .foregroundStyle(Color.muted).frame(width: 24, height: 24).accessibilityHidden(true)
        }
        .padding(.vertical, 8).frame(minHeight: 56)
        .overlay(alignment: .bottom) { Color.grid.frame(height: 1) }
        .contentShape(Rectangle())
    }
}

private struct GoalTypeStyle: LabeledContentStyle {
    let hasValue: Bool

    func makeBody(configuration: Configuration) -> some View {
        GoalSentenceValue {
            if hasValue { configuration.content }
            else { configuration.label }
        }
    }
}
