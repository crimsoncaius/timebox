import SwiftUI
import TimeboxCore

/// Report details are view-based links. Push Day on the same stack so Back
/// returns to the exact period and scroll position that opened it.
struct ReportDay: View {
    @Environment(DayModel.self) private var model
    @Environment(\.workoutStore) private var workouts
    @State private var date: Date
    private let previewApps: Bool

    init(_ date: Date, previewApps: Bool = false) {
        _date = State(initialValue: date)
        self.previewApps = previewApps
    }

    var body: some View {
        PlannerDayView(model: model, date: $date, previewApps: previewApps)
            .toolbar(.visible, for: .navigationBar)
            .navigationBarTitleDisplayMode(.inline)
            .navigationBarBackButtonHidden(model.planning)
            .toolbar {
                if let workouts, workouts.snapshot.enabled {
                    let snapshot = workouts.snapshot
                    let linked = snapshot.workouts.filter {
                        !$0.detached && snapshot.calendar.isDate($0.date, inSameDayAs: date)
                    }
                    if !linked.isEmpty {
                        ToolbarItem(placement: .topBarTrailing) {
                            Menu("Open workout", systemImage: "dumbbell") {
                                ForEach(linked) { session in
                                    NavigationLink(session.name) {
                                        WorkoutLinkedDetail(session: session.id, store: workouts)
                                    }
                                }
                            }
                        }
                    }
                }
            }
    }
}

extension PlannerStore {
    var insightDates: InsightDates { InsightDates(clock) }
    var insightRevision: String {
        "\(revision)-\(tracking?.snapshot["cursor"].int ?? -1)-\(clock.calendar.timeZone.identifier)-\(clock.today)"
    }
    var insightSyncPending: Bool { hasPendingChanges || tracking?.hasPendingChanges == true }
}

extension InsightDates {
    /// Android shows a fifth week even in a four-week February, and a sixth only if needed.
    func monthCells(_ month: Date) -> ArraySlice<Date> {
        let days = grid(containing: month)
        let sixth = clock.calendar.isDate(days[35], equalTo: month, toGranularity: .month)
        return days.prefix(sixth ? 42 : 35)
    }

    // Use the reporting calendar even if the phone is already on another day.
    func label(_ date: Date, _ format: String) -> String {
        let formatter = DateFormatter()
        formatter.locale = .current
        formatter.calendar = clock.calendar
        formatter.timeZone = clock.calendar.timeZone
        formatter.dateFormat = format
        return formatter.string(from: date)
    }

    func rangeTitle(_ start: Date, _ end: Date, period: String, full: Bool = false) -> String {
        if period == "month" { return label(start, "MMMM yyyy") }
        let calendar = clock.calendar
        let year = full || !calendar.isDate(end, equalTo: today, toGranularity: .year)
        if start == end { return label(start, full ? "d MMM yyyy" : (year ? "EEE d MMM yyyy" : "EEE d MMM")) }
        if (full || period == "custom") && !calendar.isDate(start, equalTo: end, toGranularity: .year) {
            return label(start, "d MMM yyyy") + " – " + label(end, "d MMM yyyy")
        }
        let last = label(end, year ? "d MMM yyyy" : "d MMM")
        if calendar.isDate(start, equalTo: end, toGranularity: .month) {
            return label(start, "d") + "–" + last
        }
        return label(start, "d MMM") + " – " + last
    }

    func dayCount(_ start: Date, _ end: Date) -> String {
        let count = (clock.calendar.dateComponents([.day], from: start, to: end).day ?? 0) + 1
        return count == 1 ? "1 day" : "\(count) days"
    }
}

extension View {
    /// Keep the system Back title even when the visible heading is the selected month.
    @ViewBuilder func insightTitle(_ title: String, showing heading: String? = nil, nested: Bool = false) -> some View {
        if nested {
            self.background(Color.paper)
                .navigationTitle(heading ?? title).navigationBarTitleDisplayMode(.inline)
                .toolbar(.visible, for: .navigationBar)
        } else {
            VStack(spacing: 0) {
                TimeboxTopBar(heading ?? title) { EmptyView() }
                self
            }
            .background(Color.paper).navigationTitle(title).navigationBarTitleDisplayMode(.inline)
            .toolbar(.hidden, for: .navigationBar)
        }
    }
}

enum InsightLabel {
    static func duration(_ seconds: Double?) -> String {
        let seconds = max(0, seconds ?? 0)
        if seconds > 0 && seconds < 60 { return "<1m" }
        let minutes = Int(seconds / 60)
        if minutes < 60 { return "\(minutes)m" }
        if minutes % 60 == 0 { return "\(minutes / 60)h" }
        return "\(minutes / 60)h \(minutes % 60)m"
    }
    static func trendDuration(_ seconds: Double) -> String {
        if seconds > 0 && seconds < 60 { return "<1m" }
        let minutes = Int(max(0, seconds) / 60)
        return "\(minutes / 60)h \(minutes % 60)m"
    }
    static func target(_ minutes: JSON) -> String { duration((minutes.double ?? 0) * 60) }
    static func range(_ data: JSON) -> String {
        let start = data["start"].string ?? ""
        let end = data["end"].string ?? ""
        return start == end ? start : "\(start) – \(end)"
    }
}

/// Retain the last good report while refreshing that selection. Prevent slow responses
/// to earlier date ranges or accounts from becoming the visible report.
@MainActor @Observable
final class InsightReport {
    private var read = ReportRead()
    var value: JSON { read.value }
    var loading: Bool { read.loading }
    var issue: String? { read.issue }
    var showsProgress: Bool { read.showsProgress }

    func load(_ planner: PlannerStore, _ path: String, query: [URLQueryItem] = []) async {
        let selection = path + planner.clock.calendar.timeZone.identifier + query.description
        let id = read.begin(selection: selection)
        do {
            let result = try await planner.request(.get, path, query: query)
            read.finish(id, result: Task.isCancelled ? nil : result)
        } catch {
            read.finish(id, issue: Task.isCancelled ? nil : TrackingStore.message(error))
        }
    }
}

struct InsightStatus: View {
    let report: InsightReport
    let planner: PlannerStore
    let retry: () async -> Void

    var body: some View {
        if report.showsProgress {
            HStack { Spacer(); ProgressView(); Spacer() }
        }
        if let issue = report.issue {
            HStack {
                Text(issue).foregroundStyle(Color.muted)
                Spacer()
                Button("Retry") { Task { await retry() } }
            }
        }
        if planner.insightSyncPending {
            Label("Totals update after saved changes sync", systemImage: "arrow.triangle.2.circlepath")
                .font(.footnote).foregroundStyle(Color.muted)
        }
    }
}

struct InsightPager: View {
    let title: String
    let previous: Bool
    let next: Bool
    var unit = "period"
    var filled = false
    let shift: (Int) -> Void
    let today: () -> Void

    var body: some View {
        HStack(spacing: 4) {
            arrow(-1, enabled: previous)
            Button(action: today) {
                Text(title)
                    .font(.heading(15)).tracking(-0.15).multilineTextAlignment(.center)
                    .frame(maxWidth: .infinity, minHeight: 36)
                    .background(filled ? Color.card : .clear, in: .rect(cornerRadius: 12))
                    .frame(minHeight: 44).contentShape(Rectangle())
            }
            .accessibilityIdentifier(unit == "month" ? "calendar.thisMonth" : "report.current." + unit)
            .accessibilityHint("Return to current \(unit)")
            arrow(1, enabled: next)
        }
        .foregroundStyle(Color.ink).buttonStyle(.plain)
    }

    private func arrow(_ step: Int, enabled: Bool) -> some View {
        Button { shift(step) } label: {
            Image(systemName: step < 0 ? "chevron.left" : "chevron.right")
                .font(.system(size: filled ? 13 : 16, weight: .semibold))
                .foregroundStyle(enabled ? Color.ink : Color.muted)
                .frame(width: 44, height: 44).contentShape(Rectangle())
        }
        .background { if filled { Circle().fill(Color.card).frame(width: 36, height: 36) } }
        .accessibilityLabel((step < 0 ? "Previous " : "Next ") + unit)
        .disabled(!enabled)
    }
}

struct ReportingZoneView: View {
    let planner: PlannerStore
    @Environment(\.dismiss) private var dismiss
    @State private var search = ""
    @State private var searching = false
    @State private var selected: String?
    @State private var saving = false
    @State private var issue: String?

    private var current: String { planner.tracking?.snapshot["reporting_timezone"].string ?? planner.clock.calendar.timeZone.identifier }
    private var zones: [String] {
        let query = search.replacingOccurrences(of: " ", with: "_")
        let candidates = ["UTC"] + TimeZone.knownTimeZoneIdentifiers.filter { $0.contains("/") }
        return candidates.filter { query.isEmpty || $0.localizedCaseInsensitiveContains(query) }
    }

    var body: some View {
        List {
            Section {
                LabeledContent("Current", value: current)
                Text("This shared zone sets the day for reports on all devices. Changing it regroups past activity and preserves recorded times and durations.")
                    .font(.footnote).foregroundStyle(Color.muted)
                if let issue { Text(issue).foregroundStyle(.red) }
            }
            ForEach(zones, id: \.self) { zone in
                Button {
                    selected = zone
                    searching = false
                } label: {
                    HStack {
                        Text(zone).foregroundStyle(Color.ink)
                        Spacer()
                        if (selected ?? current) == zone { Image(systemName: "checkmark") }
                    }
                }
            }
        }
        .searchable(text: $search, isPresented: $searching, prompt: "Search time zones")
        .navigationTitle("Reporting Time Zone").navigationBarTitleDisplayMode(.inline)
        .toolbar {
            if saving { ProgressView() }
            else {
                Button("Save") {
                    guard let selected else { return }
                    saving = true
                    Task {
                        defer { saving = false }
                        do {
                            let result = try await planner.request(.put, "activity/reporting-timezone",
                                                                   body: ["timezone": .string(selected)])
                            guard let zone = result["reporting_timezone"].string.flatMap(TimeZone.init(identifier:)) else {
                                throw URLError(.cannotParseResponse)
                            }
                            planner.account.updateTimeZone(zone)
                            await planner.tracking?.refresh()
                            dismiss()
                        } catch { issue = TrackingStore.message(error) }
                    }
                }
                .disabled(selected == nil || selected == current)
            }
        }
        .disabled(saving)
    }
}
