import SwiftUI
import TimeboxCore

struct ChronicleView: View {
    let planner: PlannerStore
    private let highlight: JSON?
    private let range: (label: String, days: String)?
    @Environment(\.assistantAnchor) private var assistantAnchor
    @Environment(PlannerPages.self) private var pages
    @State private var localMonth: Date
    @State private var selectedDay: Date?
    private var month: Date {
        get { highlight == nil ? pages.calendarMonth ?? localMonth : localMonth }
        nonmutating set {
            if highlight == nil { pages.calendarMonth = newValue } else { localMonth = newValue }
        }
    }
    @State private var report = InsightReport()

    init(planner: PlannerStore, highlight: JSON? = nil, range: (label: String, days: String)? = nil) {
        self.planner = planner
        self.highlight = highlight
        self.range = range
        let dates = planner.insightDates
        let latest = highlight?["days"].object.keys.max()
        _localMonth = State(initialValue: dates.start(dates.date(latest) ?? dates.today, unit: "month"))
    }

    private var dates: InsightDates { planner.insightDates }
    private var key: String { String(dates.key(month).prefix(7)) }
    private var days: [JSON] { report.value["days"].array }
    private var contributing: [String: JSON] { clearedHighlight ? [:] : highlight?["days"].object ?? [:] }
    private var context: [JSON] {
        days.sorted { $0.insightDate < $1.insightDate }.map { row in
            let planned = row["planned_count"].int ?? 0
            let actual = row["actual_count"].int ?? 0
            let labels = [planned > 0 ? "\(planned) planned" : nil,
                          actual > 0 ? "\(actual) actual" : nil,
                          row["has_completion"] == true ? "Completed" : nil]
            return ["id": row["date"], "label": .string(labels.compactMap { $0 }.joined(separator: " · "))]
        }
    }

    @Environment(\.dismiss) private var dismiss
    @State private var showingHelp = false
    @State private var showingSaved = false
    @State private var clearedHighlight = false

    var body: some View {
        VStack(spacing: 0) {
            if let highlight, !clearedHighlight { highlightedSummary(highlight) }
            InsightPager(title: "This month", previous: true, next: canAdvance,
                         unit: "month", filled: true, shift: move) {
                month = dates.start(dates.today, unit: "month")
            }
            .padding(.horizontal, 8).padding(.bottom, 10)
            ScrollView {
                VStack(alignment: .leading, spacing: 0) {
                    calendar
                    InsightStatus(report: report, planner: planner, retry: load)
                    Button { showingHelp = true } label: {
                        Image(systemName: "info.circle")
                            .font(.system(size: 21)).foregroundStyle(Color.muted)
                            .frame(width: 48, height: 48).contentShape(Rectangle())
                    }
                    .buttonStyle(.plain).accessibilityLabel("Help: Calendar")
                    .padding(.top, 20)
                    .popover(isPresented: $showingHelp) {
                        VStack(alignment: .leading, spacing: 12) {
                            Text("Calendar").font(.timeboxBody(13.5, weight: .medium)).foregroundStyle(Color.ink)
                            Text("A dot means time was recorded. Tap any date to open Day.")
                                .font(.timeboxBody(13.5)).foregroundStyle(Color.muted)
                            Button(listTitle) { showingHelp = false; showingSaved = true }
                                .frame(minHeight: 44)
                        }
                        .frame(idealWidth: 258, maxWidth: 288).padding(16)
                        .presentationCompactAdaptation(.popover)
                    }
                }
                .padding(.horizontal, 12)
            }
            .refreshable { await load() }
        }
        .insightTitle(highlight == nil ? "Chronicle" : "Contributing days",
                      showing: dates.label(month, "MMMM yyyy"), nested: highlight != nil)
        .navigationDestination(item: $selectedDay) { ReportDay($0) }
        .sheet(isPresented: $showingSaved) {
            NavigationStack {
                List {
                    if listedDays.isEmpty { Text("No saved days this month").foregroundStyle(Color.muted) }
                    ForEach(listedDays, id: \.insightDate) { item in
                        if let date = dates.date(item.insightDate) {
                            Button { showingSaved = false; selectedDay = date } label: {
                                HStack {
                                    Text(date, format: .dateTime.weekday().day().month()).foregroundStyle(Color.ink)
                                    Spacer()
                                    if let seconds = contributing[item.insightDate]?.double {
                                        Text(InsightLabel.duration(seconds)).foregroundStyle(Color.actual)
                                    } else {
                                        Text("\(item["planned_count"].int ?? 0) planned").foregroundStyle(Color.planned)
                                        Text("\(item["actual_count"].int ?? 0) actual").foregroundStyle(Color.actual)
                                    }
                                    if item["has_completion"] == true {
                                        Image(systemName: "checkmark").accessibilityLabel("Completed")
                                    }
                                }.font(.timeboxBody(14))
                            }
                        }
                    }
                }
                .navigationTitle(listTitle).navigationBarTitleDisplayMode(.inline)
                .toolbar { Button("Done") { showingSaved = false } }
            }
        }
        .assistantContext(rows: context, selected: contributing.keys.sorted(), date: dates.key(month))
        .onChange(of: assistantAnchor, initial: true) { _, anchor in
            if let anchor, highlight == nil { month = dates.start(anchor, unit: "month") }
        }
        .task(id: key + planner.insightRevision) { await load() }
    }

    private var listingAll: Bool { highlight == nil || clearedHighlight }
    private var listTitle: String { listingAll ? "Saved days" : "Contributing days" }
    private var listedDays: [JSON] {
        days.reversed().filter { listingAll || contributing[$0.insightDate] != nil }
    }

    private func highlightedSummary(_ highlight: JSON) -> some View {
        let path = highlight["path"].string ?? "Contributing days"
        let segments = path.split(separator: "/")
        let parent = segments.dropLast().joined(separator: " / ")
        let hierarchy = (path.hasSuffix("/") ? "Directly under " : "") + (parent.isEmpty ? "" : parent + " / ")
        let leaf = String(segments.last ?? "")
        let count = contributing.count
        let duration = InsightLabel.trendDuration(highlight["duration_seconds"].double ?? 0)
        let frequency = range.map { "\(count) of " + $0.days } ?? "\(count) \(count == 1 ? "day" : "days")"
        return HStack(spacing: 12) {
            Color.actual.frame(width: 2)
            VStack(alignment: .leading, spacing: 0) {
                HStack {
                    Button { dismiss() } label: { Text("Trends").underline() }.frame(minHeight: 44)
                    if let range { Text("›  " + range.label) }
                    Spacer()
                    Button("Clear") { clearedHighlight = true }.frame(minHeight: 44)
                }.font(.timeboxBody(12)).foregroundStyle(Color.muted)
                Text("\(Text(hierarchy).foregroundStyle(Color.muted))\(Text(leaf).fontWeight(.medium)) on \(frequency), \(duration) in total.")
                    .font(.timeboxBody(17, weight: .light)).lineSpacing(3).foregroundStyle(Color.ink)
            }
        }
        .fixedSize(horizontal: false, vertical: true)
        .padding(.horizontal, 12).padding(.bottom, 12)
    }

    private var calendar: some View {
        let grid = dates.monthCells(month)
        let rows = Dictionary(days.map { ($0.insightDate, $0) }, uniquingKeysWith: { _, last in last })
        return LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 4), count: 7), spacing: 4) {
            ForEach(0..<7, id: \.self) { index in
                Text(grid[index], format: .dateTime.weekday(.abbreviated))
                    .textCase(.uppercase).tracking(0.8).font(.timeboxBody(9, weight: .semibold))
                    .lineLimit(1).minimumScaleFactor(0.75).foregroundStyle(Color.muted)
                    .padding(.vertical, 2).padding(.bottom, 2).accessibilityHidden(true)
            }
            ForEach(grid, id: \.self) { date in
                dayCell(date, item: rows[dates.key(date)] ?? .null)
            }
        }
        .contentShape(Rectangle())
        .simultaneousGesture(DragGesture(minimumDistance: 30).onEnded { gesture in
            let dx = gesture.translation.width
            if abs(dx) > max(50, abs(gesture.translation.height)) { move(dx < 0 ? 1 : -1) }
        })
    }

    private func dayCell(_ date: Date, item: JSON) -> some View {
        let day = dates.key(date)
        let inMonth = day.hasPrefix(key)
        let today = date == dates.today && inMonth
        let highlighted = contributing[day] != nil
        let planned = item["planned_count"].int ?? 0
        let actual = item["actual_count"].int ?? 0
        let recorded = actual > 0 || (contributing[day]?.double ?? 0) > 0
        let background: Color = highlighted ? .selected : !inMonth ? .clear : item.isNull ? .gray.opacity(0.06) : .card
        let shape = RoundedRectangle(cornerRadius: 10)
        return Button { selectedDay = date } label: {
            VStack(alignment: .leading, spacing: 0) {
                Text(date, format: .dateTime.day())
                    .font(.heading(14, weight: inMonth ? .light : .regular))
                    .tracking(-0.14)
                    .lineLimit(1).minimumScaleFactor(0.7)
                    .foregroundStyle(today ? Color.planned : inMonth ? .ink : .muted)
                Spacer(minLength: 1)
                if recorded && inMonth {
                    Circle().fill(Color.ink).frame(width: 5, height: 5)
                        .frame(maxWidth: .infinity)
                }
            }
            .padding(.horizontal, 6).padding(.top, 6).padding(.bottom, 5)
            .frame(maxWidth: .infinity, minHeight: 52, alignment: .topLeading)
            .background(background, in: shape)
            .overlay { if today { shape.strokeBorder(Color.planned, lineWidth: 1.5) } }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain).accessibilityIdentifier(day)
        .accessibilityLabel(date.formatted(Date.FormatStyle(date: .complete, time: .omitted,
                                                           calendar: dates.clock.calendar, timeZone: dates.clock.calendar.timeZone)))
        .accessibilityValue([today ? "Today" : nil, planned > 0 ? "\(planned) planned" : nil,
                             actual > 0 ? "\(actual) actual" : nil,
                             InsightDates.recordingStatus(day, recorded: recorded, loadedMonth: report.value["month"].string),
                             item["has_completion"] == true ? "Completed" : nil,
                             highlighted ? "Contributing day" : nil].compactMap { $0 }.joined(separator: ", "))
    }

    private var canAdvance: Bool { dates.shifted(month, by: 1, unit: "month") <= dates.today }
    private func move(_ step: Int) {
        guard step < 0 || canAdvance else { return }
        month = dates.shifted(month, by: step, unit: "month")
    }
    private func load() async {
        await report.load(planner, "days/chronicle", query: [.init(name: "month", value: key)])
    }
}

private extension JSON {
    var insightDate: String { self["date"].string ?? "" }
}

struct TrendsView: View {
    let planner: PlannerStore
    @Environment(\.assistantAnchor) private var assistantAnchor
    @Environment(PlannerPages.self) private var pages
    @State private var report = InsightReport()

    private var dates: InsightDates { planner.insightDates }
    private var context: [JSON] {
        report.value["types"].array.map { ["id": $0["path"], "label": $0["name"]] }
    }
    private var first: Date { dates.date(report.value["start"].string) ?? pages.trends.anchor ?? dates.today }
    private var from: Date { pages.trends.start ?? dates.start(dates.today, unit: "week") }
    private var until: Date { pages.trends.end ?? dates.today }
    private var query: [URLQueryItem] {
        var result = [URLQueryItem(name: "period", value: pages.trends.period)]
        if pages.trends.period == "custom" {
            result.append(.init(name: "start", value: dates.key(from)))
            result.append(.init(name: "end", value: dates.key(until)))
        } else if let anchor = pages.trends.anchor { result.append(.init(name: "anchor", value: dates.key(anchor))) }
        return result
    }

    @Environment(\.dynamicTypeSize) private var typeSize
    @State private var choosingDays = false
    @State private var draftStart = Date.now
    @State private var draftEnd = Date.now

    private var period: String { pages.trends.period }
    private var last: Date { dates.date(report.value["end"].string) ?? first }
    private var current: Bool {
        dates.start(pages.trends.anchor ?? dates.today, unit: period) == dates.start(dates.today, unit: period)
    }
    private var rangeTitle: String {
        if period == "custom" { return dates.rangeTitle(from, until, period: period) }
        return report.value.isNull ? "…" : dates.rangeTitle(first, last, period: period)
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                VStack(alignment: .leading, spacing: 8) {
                    rangeHeading
                    HStack(spacing: 0) { rangeControls }
                }
                periods
                Button("App Activity") { pages.selection = .appActivity }
                    .font(.timeboxBody(13.5, weight: .medium)).foregroundStyle(Color.planned)
                    .frame(minHeight: 44).accessibilityIdentifier("trends.appActivity")
                InsightStatus(report: report, planner: planner, retry: load)
                if !report.value.isNull {
                    if report.value["types"].array.isEmpty, report.issue == nil { empty }
                    else if !report.value["types"].array.isEmpty { breakdown }
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.horizontal, 20).padding(.top, 8).padding(.bottom, 32)
        }
        .insightTitle("Trends")
        .navigationDestination(for: String.self) { path in
            if let row = trendRows.first(where: { $0.id == path }) {
                let kind = period == "custom" ? "Custom range" : period.capitalized
                let label = dates.rangeTitle(first, last, period: period, full: true)
                ChronicleView(planner: planner, highlight: row.item,
                              range: (kind + " · " + label, dates.dayCount(first, last)))
            } else {
                ContentUnavailableView("No recorded time in this period", systemImage: "clock")
            }
        }
        .assistantContext(rows: context, date: report.value["start"].string, end: report.value["end"].string)
        .onChange(of: assistantAnchor, initial: true) { _, date in
            if let date {
                pages.trends.period = "week"
                pages.trends.anchor = min(date, dates.today)
            }
        }
        .sheet(isPresented: $choosingDays) { customRange }
        .task(id: query.description + planner.insightRevision) { await load() }
        .refreshable { await load() }
    }

    private var periods: some View {
        let columns = Array(repeating: GridItem(.flexible(), spacing: 0), count: typeSize.isAccessibilitySize ? 2 : 4)
        return LazyVGrid(columns: columns, spacing: 0) {
            ForEach(["day", "week", "month", "custom"], id: \.self) { option in
                let selected = period == option
                Button {
                    if option == "custom", pages.trends.start == nil {
                        pages.trends.start = first
                        pages.trends.end = min(dates.date(report.value["end"].string) ?? dates.today, dates.today)
                    }
                    pages.trends.expanded = []
                    pages.trends.period = option
                } label: {
                    Text(option.capitalized).font(.timeboxBody(13)).tracking(0.25)
                        .lineLimit(1).minimumScaleFactor(0.75)
                        .foregroundStyle(selected ? Color.ink : .muted)
                        .frame(maxWidth: .infinity, minHeight: 40)
                        .background(selected ? Color.highest : .clear, in: Capsule())
                        .frame(minHeight: 44).contentShape(Rectangle())
                }
                .buttonStyle(.plain).accessibilityAddTraits(selected ? .isSelected : [])
                .disabled(option == "custom" && report.value.isNull && pages.trends.start == nil)
            }
        }
        .padding(.horizontal, 4).padding(.vertical, 2)
        .background(Color.card, in: .rect(cornerRadius: 24))
        .accessibilityIdentifier("trends.periods")
    }

    @ViewBuilder private var rangeControls: some View {
        let custom = period == "custom"
        let name = period == "day" ? "Today" : "This " + period
        let title = custom ? "Choose days" : current ? name : "Go to " + name.lowercased()
        Button {
            if custom {
                (draftStart, draftEnd) = dates.throughToday(from, until)
                choosingDays = true
            } else { pages.trends.anchor = nil }
        } label: {
            HStack(spacing: 7) {
                Image(systemName: custom ? "calendar" : current ? "checkmark" : "calendar")
                    .font(.system(size: 15, weight: .medium))
                    .foregroundStyle(custom ? Color.ink : current ? .planned : .onAccent)
                Text(title).font(.timeboxBody(13.5, weight: .medium))
                    .foregroundStyle(custom || current ? Color.ink : .onAccent)
                    .multilineTextAlignment(.center)
            }
            .padding(.horizontal, 10)
            .frame(minWidth: custom ? 130 : 156, minHeight: 42)
            .background(custom ? Color.clear : current ? .planSurface : .planned, in: Capsule())
            .overlay { Capsule().strokeBorder(custom ? Color.grid : current ? .planBorder : .clear) }
            .frame(minHeight: 48).contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("trends.current")
        if !custom {
            Spacer(minLength: 4)
            arrow(-1, enabled: !report.value.isNull)
            arrow(1, enabled: !report.value.isNull && dates.shifted(first, by: 1, unit: period) <= dates.today)
        }
    }

    private func arrow(_ step: Int, enabled: Bool) -> some View {
        Button { pages.trends.anchor = dates.shifted(first, by: step, unit: period) } label: {
            Image(systemName: step < 0 ? "chevron.left" : "chevron.right")
                .font(.system(size: 16, weight: .medium))
                .foregroundStyle(enabled ? Color.ink : .muted)
                .frame(width: 44, height: 44).contentShape(Rectangle())
        }
        .buttonStyle(.plain).disabled(!enabled)
        .accessibilityLabel((step < 0 ? "Previous " : "Next ") + period)
    }

    private var rangeHeading: some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(rangeTitle).font(.timeboxBody(18, weight: .light)).foregroundStyle(Color.ink)
            if period == "custom" {
                Text(dates.dayCount(from, until)).font(.timeboxBody(12)).foregroundStyle(Color.muted)
            }
        }.padding(.leading, period == "custom" ? 12 : 2)
    }

    private var customRange: some View {
        NavigationStack {
            Form {
                DatePicker("First day", selection: $draftStart, in: ...draftEnd, displayedComponents: .date)
                DatePicker("Last day", selection: $draftEnd, in: draftStart...max(draftStart, dates.today), displayedComponents: .date)
                Button("Show " + dates.dayCount(draftStart, draftEnd)) {
                    pages.trends.start = draftStart
                    pages.trends.end = draftEnd
                    choosingDays = false
                }.frame(maxWidth: .infinity, minHeight: 44)
            }
            .navigationTitle("Choose days").navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { choosingDays = false } }
            }
        }
        .presentationDetents([.medium, .large])
    }

    private var emptyTitle: String {
        let lastPeriod = dates.shifted(dates.start(dates.today, unit: period), by: -1, unit: period)
        if period == "custom" { return "No time recorded in this range" }
        if current { return period == "day" ? "No time recorded today" : "No time recorded this " + period }
        if first == lastPeriod { return period == "day" ? "No time recorded yesterday" : "No time recorded last " + period }
        return period == "day" ? "No time recorded on the selected day" : "No time recorded in the selected " + period
    }

    @ViewBuilder private var empty: some View {
        let firstUse = report.value["has_recorded_time"] == false
        TimeboxEmptyState(icon: "chart.line.uptrend.xyaxis",
                          title: firstUse ? "See where your time goes" : emptyTitle,
                          detail: firstUse ? "Track time in Day to see your breakdown by task type."
                                           : "Try another date range to explore your recorded time.") {
            if firstUse {
                NavigationLink("Go to Day") { ReportDay(dates.today) }
                    .buttonStyle(TimeboxPrimaryButton())
            }
        }
    }

    private var trendRows: [TrendRow] {
        TrendRow.rows(report.value["types"].array, expanded: pages.trends.expanded)
    }

    @ViewBuilder private var breakdown: some View {
        let total = report.value["duration_seconds"].double ?? 0
        let zone = report.value["timezone"].string ?? dates.clock.calendar.timeZone.identifier
        VStack(alignment: .leading, spacing: 4) {
            Text(InsightLabel.trendDuration(total)).font(.timeboxBody(38, weight: .light))
                .tracking(0.6).foregroundStyle(Color.ink)
            Text(zone).font(.timeboxBody(12)).tracking(0.35)
                .foregroundStyle(Color.muted).frame(minHeight: 18)
        }
        .padding(.bottom, 4)
        VStack(spacing: 0) {
            if !typeSize.isAccessibilitySize {
                HStack(spacing: 0) {
                    Text("Task Type").frame(maxWidth: .infinity, alignment: .leading)
                    Text("Share").frame(width: 110, alignment: .leading)
                    Text("Time").frame(width: 64, alignment: .trailing)
                }
                .font(.timeboxBody(12)).foregroundStyle(Color.muted).frame(minHeight: 20).padding(.bottom, 8)
            }
            let rows = trendRows
            let grouped = rows.contains(where: \.hasChildren)
            ForEach(rows) { row in
                Color.card.frame(height: 1)
                trendLine(row, total: total, grouped: grouped)
            }
            Color.card.frame(height: 1)
        }
    }

    private func trendLine(_ row: TrendRow, total: Double, grouped: Bool) -> some View {
        let seconds = row.item["duration_seconds"].double ?? 0
        let fraction = total > 0 ? min(1, max(0, seconds / total)) : 0
        let top = row.depth == 0
        let direct = row.id.hasSuffix("/")
        let name = row.item["name"].string ?? row.id
        let open = pages.trends.expanded.contains(row.id)
        let height: CGFloat = top ? 52 : 44
        let large = typeSize.isAccessibilitySize
        let layout = large ? AnyLayout(VStackLayout(alignment: .leading, spacing: 0)) : AnyLayout(HStackLayout(spacing: 0))
        let label = HStack(spacing: 0) {
            ForEach(0..<min(4, row.depth), id: \.self) { _ in
                Color.hairline.frame(width: 1, height: height).frame(width: 18)
            }
            if row.hasChildren || (!large && grouped) {
                Image(systemName: open ? "chevron.down" : "chevron.right")
                    .font(.system(size: 12, weight: .medium)).foregroundStyle(Color.muted)
                    .frame(width: 22, alignment: .leading).opacity(row.hasChildren ? 1 : 0)
                    .accessibilityHidden(true)
            }
            Text(name).font(.timeboxBody(top ? 15 : 13, weight: top ? .medium : .regular))
                .italic(direct).foregroundStyle(direct ? Color.muted : .ink)
                .lineLimit(large ? nil : 1).frame(maxWidth: .infinity, alignment: .leading)
            Capsule().fill(Color.card)
                .overlay(alignment: .leading) {
                    Rectangle().fill(top ? Color.ink : .muted).frame(width: 48 * fraction)
                }
                .frame(width: 48, height: top ? 8 : 5).clipShape(Capsule())
                .padding(.trailing, 8).accessibilityHidden(true)
        }
        .frame(minHeight: height).contentShape(Rectangle())

        return layout {
            if row.hasChildren {
                Button {
                    if !pages.trends.expanded.insert(row.id).inserted { pages.trends.expanded.remove(row.id) }
                } label: { label }
                .accessibilityLabel((open ? "Collapse " : "Expand ") + name)
            } else {
                NavigationLink(value: row.id) { label }
                    .accessibilityHint("Show contributing days")
            }
            NavigationLink(value: row.id) {
                HStack(spacing: large ? 12 : 0) {
                    Text(fraction, format: .percent.precision(.fractionLength(1)))
                        .font(.timeboxBody(12)).foregroundStyle(Color.muted)
                        .frame(width: large ? nil : 54, alignment: .trailing)
                    Text(InsightLabel.trendDuration(seconds)).foregroundStyle(Color.ink)
                        .font(.timeboxBody(top ? 14 : 13, weight: top ? .medium : .regular))
                        .frame(width: large ? nil : 64, alignment: .trailing)
                }
                .lineLimit(large ? nil : 1).minimumScaleFactor(0.75)
                .frame(minHeight: height).contentShape(Rectangle())
            }
            .accessibilityHint("Show contributing days for \(name)")
        }
        .buttonStyle(.plain)
    }

    private func load() async { await report.load(planner, "trends", query: query) }
}
