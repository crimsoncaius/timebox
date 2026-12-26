import DeviceActivity
import FamilyControls
import SwiftUI
import TimeboxCore

struct AppActivitySelection {
    enum Tab: String, CaseIterable {
        case overview = "Overview", timeline = "Timeline", apps = "Apps"

        var surface: UsageSurface {
            switch self {
            case .overview: .overview
            case .timeline: .timeline
            case .apps: .apps
            }
        }
    }

    var tab = Tab.overview
    var date: Date?

    mutating func select(_ newDate: Date, clock: ReportingClock) {
        let today = clock.calendar.startOfDay(for: clock.now)
        date = newDate < today ? clock.calendar.startOfDay(for: newDate) : nil
    }
}

extension AuthorizationStatus {
    var allowsAppActivity: Bool {
        if #available(iOS 26.4, *), self == .approvedWithDataAccess { return true }
        return self == .approved
    }
}

/// The host knows only the picker tokens. All reported apps and durations stay in the extension.
struct ScreenTimeReport: View {
    let surface: UsageSurface
    let interval: DateInterval

    var body: some View {
        if let tokens = appExclusions.tokens {
            let context = surface.reportContext(customized: !tokens.isEmpty)
            DeviceActivityReport(.init(context), filter: DeviceActivityFilter(
                segment: .hourly(during: interval), devices: .init([.iPhone])
            ))
            .id(interval)
            .id(surface)
            .id(tokens)
            .privacySensitive()
        } else if surface != .lane && surface != .total {
            Text("Couldn’t load excluded apps. Reopen App Activity and try again.")
                .font(.subheadline).foregroundStyle(.secondary)
        }
    }
}

struct AppActivityView: View {
    let clock: ReportingClock
    let tracking: TrackingStore?
    @Binding var selection: AppActivitySelection
    let customize: () -> Void

    @Environment(\.openPlannerDay) private var openDay
    @ObservedObject private var authorization = AuthorizationCenter.shared
    @State private var requesting = false
    @State private var failed = false
    @State private var choosingDay = false
    @State private var settings = false
    @State private var editingExclusions = false
    @State private var pendingCustomize = false
    private var axis: DayAxis { DayAxis(clock: clock) }
    private var today: Date { axis.day(clock.now) }
    private var date: Date { min(selection.date ?? today, today) }
    private var day: DateInterval { clock.dayInterval(containing: date) }
    private var approved: Bool { authorization.authorizationStatus.allowsAppActivity }

    var body: some View {
        VStack(spacing: 0) {
            TimeboxTopBar("App Activity") {
                Button { settings = true } label: {
                    Image(systemName: "slider.horizontal.3").font(.system(size: 19, weight: .semibold))
                        .frame(width: 44, height: 44).foregroundStyle(Color.muted).contentShape(Circle())
                }
                .accessibilityLabel("App Activity settings").accessibilityIdentifier("appActivity.settings")
            }
            if approved { activity } else { permission }
        }
        .background(Color.paper)
        .navigationTitle("App Activity").navigationBarTitleDisplayMode(.inline)
        .toolbar(.hidden, for: .navigationBar)
        .sheet(isPresented: $choosingDay) {
            TimeboxDatePickerSheet(kicker: "App Activity", initial: date, clock: clock,
                                   maxDay: CalendarDay(today, clock: clock),
                                   picks: DatePickerCalendar.recentPicks(today: CalendarDay(today, clock: clock))) {
                selection.select($0.start(in: clock), clock: clock)
            }
        }
        .sheet(isPresented: $settings, onDismiss: {
            if pendingCustomize { pendingCustomize = false; customize() }
        }) {
            NavigationStack {
                Form {
                    Section {
                        AppActivityDayToggle(title: "Show apps in Day")
                    } footer: {
                        Text("See hourly app usage beside Planned and Actual. Only time you log counts as recorded time.")
                    }
                    ExcludedAppsSetting(editing: $editingExclusions)
                    Section {
                        Button("Customize shortcuts") {
                            pendingCustomize = true
                            settings = false
                        }
                        LabeledContent("Screen Time access", value: approved ? "Allowed" : "Off")
                    } footer: {
                        Text("Manage access in Settings → Screen Time. Your iPhone controls how much history is available. Timebox doesn’t store or sync it.")
                    }
                }
                .navigationTitle("App Activity").navigationBarTitleDisplayMode(.inline)
                .toolbar { Button("Done") { settings = false } }
            }
            .presentationDetents([.height(520), .large])
            .sheet(isPresented: $editingExclusions) { ExcludedAppsEditor() }
        }
    }

    private var permission: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                Text("See time spent in other apps and your busiest hours. Usage stays on this device and won’t change your recorded time.")
                Text("Allow Screen Time access for Timebox to view your report.").foregroundStyle(Color.muted)
                if failed || authorization.authorizationStatus == .denied {
                    Text("Couldn’t load activity. Check Screen Time access in Settings and try again.")
                        .foregroundStyle(Color.error)
                }
                Button("View app usage") {
                    requesting = true
                    Task {
                        defer { requesting = false }
                        do {
                            try await AuthorizationCenter.shared.requestAuthorization(for: .individual)
                            failed = !approved
                        } catch { failed = true }
                    }
                }
                .buttonStyle(TimeboxPrimaryButton(fullWidth: true)).disabled(requesting)
                .accessibilityIdentifier("appActivity.request")
            }
            .font(.timeboxBody(14)).foregroundStyle(Color.ink)
            .padding(.horizontal, 20).padding(.top, 12)
        }
    }

    @ViewBuilder private var activity: some View {
        Picker("Report", selection: $selection.tab) {
            ForEach(AppActivitySelection.Tab.allCases, id: \.self) { Text($0.rawValue) }
        }
        .pickerStyle(.segmented).padding(.horizontal, 16)
        .accessibilityIdentifier("appActivity.tabs")
        HStack(spacing: 4) {
            shift(-1)
            Button { choosingDay = true } label: {
                HStack(spacing: 6) {
                    Text(dayTitle).font(.timeboxBody(13.5, weight: .medium))
                    Image(systemName: "chevron.down").font(.caption2)
                }.frame(minHeight: 44)
            }.accessibilityIdentifier("appActivity.date")
            shift(1).disabled(date == today)
        }
        .buttonStyle(.plain).padding(.vertical, 4)
        if Calendar.current.dateInterval(of: .day, for: date) != day {
            Text("Reporting day in \(axis.zone.identifier). Hours shown in iPhone time.")
                .font(.footnote).foregroundStyle(Color.muted).padding(.horizontal, 16)
        }
        ScreenTimeReport(surface: selection.tab.surface, interval: UsageWindow.reportWindow(day: day))
            .frame(maxWidth: .infinity, maxHeight: .infinity).padding(.horizontal, 20)
        if let tracking, selection.tab == .timeline {
            TrackingStatus(store: tracking).padding(.horizontal, 20)
        }
        HStack {
            if let tracking, selection.tab == .timeline, !tracking.gaps(on: date).isEmpty {
                Menu("Review gaps", systemImage: "clock.badge.plus") {
                    ForEach(tracking.gaps(on: date), id: \.start) { gap in
                        Button(axis.range(gap)) { tracking.showGap(gap, at: gap.start) }
                    }
                }.disabled(!tracking.ready).accessibilityIdentifier("appActivity.gaps")
                Spacer()
            }
            Group {
                if tracking != nil {
                    NavigationLink { ReportDay(date, previewApps: true) } label: {
                        Label("View in Day", systemImage: "calendar.day.timeline.left")
                    }
                } else {
                    Button("View in Day", systemImage: "calendar.day.timeline.left") { openDay(date) }
                }
            }
            .accessibilityIdentifier("appActivity.openDay")
        }
        .font(.timeboxBody(13.5, weight: .medium)).tint(Color.planned)
        .padding(.horizontal, 20).frame(minHeight: 44)
    }

    private var dayTitle: String {
        let dates = InsightDates(clock)
        if date == today { return "Today, " + dates.label(date, "d MMM") }
        if date == axis.shift(today, by: -1) { return "Yesterday, " + dates.label(date, "d MMM") }
        return dates.rangeTitle(date, date, period: "day")
    }

    private func shift(_ days: Int) -> some View {
        Button { selection.select(axis.shift(date, by: days), clock: clock) } label: {
            Image(systemName: days < 0 ? "chevron.left" : "chevron.right")
                .frame(width: 44, height: 44).contentShape(Rectangle())
        }
        .accessibilityLabel(days < 0 ? "Previous day" : "Next day")
    }
}

struct AppActivityDayToggle: View {
    let title: String
    @Binding private var preview: Bool
    @AppStorage("day.showAppActivity") private var enabled = false
    @ObservedObject private var authorization = AuthorizationCenter.shared
    @State private var requesting = false
    @State private var failed = false

    init(title: String = "App Activity", preview: Binding<Bool> = .constant(false)) {
        self.title = title
        _preview = preview
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Toggle(isOn: Binding(
                get: { (enabled || preview) && authorization.authorizationStatus.allowsAppActivity },
                set: { on in
                    preview = false
                    if !on || authorization.authorizationStatus.allowsAppActivity { enabled = on; return }
                    requesting = true
                    Task {
                        defer { requesting = false }
                        try? await AuthorizationCenter.shared.requestAuthorization(for: .individual)
                        enabled = authorization.authorizationStatus.allowsAppActivity
                        failed = !enabled
                    }
                }
            )) {
                HStack(spacing: 14) {
                    TimeboxIcon(.appActivity, size: 21).foregroundStyle(Color.muted)
                    Text(title)
                }
            }
            .tint(Color.planned).disabled(requesting)
            .accessibilityIdentifier("day.showAppActivity")
            if failed && !authorization.authorizationStatus.allowsAppActivity {
                Text("Allow Screen Time access in Settings and try again.")
                    .font(.footnote).foregroundStyle(Color.error)
            }
        }
    }
}

struct AppActivityEvidence: View {
    let interval: DateInterval
    let axis: DayAxis
    @ObservedObject private var authorization = AuthorizationCenter.shared

    var body: some View {
        if authorization.authorizationStatus.allowsAppActivity {
            let hours = UsageWindow.surroundingHours(interval)
            VStack(alignment: .leading, spacing: 6) {
                Text("App Activity").font(.timeboxBody(13.5, weight: .medium))
                Text("Hourly totals for \(axis.range(hours)). Usage can include time outside this block.")
                    .font(.timeboxBody(12)).foregroundStyle(Color.muted)
                ScreenTimeReport(surface: .evidence, interval: hours).frame(height: 92)
            }
            .padding(12).background(Color.card, in: RoundedRectangle(cornerRadius: 14))
        }
    }
}
