import DeviceActivity
import ExtensionKit
import FamilyControls
import ManagedSettings
import SwiftUI

@main
struct ActivityReport: DeviceActivityReportExtension {
    var body: some DeviceActivityReportScene {
        reports(customized: false)
        reports(customized: true)
    }

    @DeviceActivityReportBuilder
    private func reports(customized: Bool) -> some DeviceActivityReportScene {
        ReportScene(surface: .overview, customized: customized)
        ReportScene(surface: .timeline, customized: customized)
        ReportScene(surface: .apps, customized: customized)
        ReportScene(surface: .lane, customized: customized)
        ReportScene(surface: .total, customized: customized)
        ReportScene(surface: .evidence, customized: customized)
    }
}

typealias Summary = UsageSummary<ApplicationToken>
enum ActivityReportData {
    case usage(Summary?)
    case exclusionsUnavailable
}

nonisolated struct ReportScene: DeviceActivityReportScene {
    let surface: UsageSurface
    let customized: Bool
    var context: DeviceActivityReport.Context { .init(surface.reportContext(customized: customized)) }
    var content: (ActivityReportData) -> ReportView { { ReportView(surface: surface, data: $0) } }

    func makeConfiguration(representing data: DeviceActivityResults<DeviceActivityData>) async -> ActivityReportData {
        var excludedTokens = UsageExclusions.builtInTokens
        if customized {
            // Never substitute an unfiltered report if a saved selection is unavailable.
            guard let file = AppExclusionFile.shared(), let selected = try? file.read(ApplicationToken.self),
                  !selected.isEmpty else { return .exclusionsUnavailable }
            excludedTokens.formUnion(selected)
        }
        var summary: Summary?
        for await device in data {
            guard case .hourly(let window) = device.segmentInterval else { continue }
            if summary == nil { summary = Summary(window: window, excludedTokens: excludedTokens) }
            for await segment in device.activitySegments {
                for await category in segment.categories {
                    for await app in category.applications {
                        guard let token = app.application.token else { continue }
                        summary?.record(token, bundleID: app.application.bundleIdentifier,
                                        at: segment.dateInterval.start, duration: app.totalActivityDuration,
                                        pickups: app.numberOfPickups)
                    }
                }
            }
        }
        return .usage(summary)
    }
}

nonisolated struct ReportView: View {
    let surface: UsageSurface
    let data: ActivityReportData

    @MainActor var body: some View {
        if case .usage(let data?) = data, !data.apps.isEmpty {
            switch surface {
            case .lane:
                HourlyLane(summary: data)
            case .total:
                Text(Summary.duration(data.total)).font(.caption2).monospacedDigit().lineLimit(1)
            case .evidence:
                ScrollView {
                    VStack(spacing: 6) {
                        ForEach(data.rankedApps, id: \.key) { app in
                            HStack {
                                Label(app.key)
                                Spacer()
                                Text(Summary.duration(app.value)).monospacedDigit()
                            }.font(.subheadline).frame(minHeight: 28)
                        }
                    }
                }
            default:
                UsageReport(surface: surface, summary: data)
            }
        } else if surface != .lane && surface != .total {
            if case .exclusionsUnavailable = data {
                Text("Couldn’t load excluded apps. Reopen App Activity and try again.")
                    .font(.subheadline).foregroundStyle(.secondary)
            } else {
                Text(surface == .evidence ? "No app activity available for these hours." : "No app activity available for this day.")
                    .font(.subheadline).foregroundStyle(.secondary)
            }
        }
    }
}

private extension Summary {
    var rankedApps: [(key: ApplicationToken, value: TimeInterval)] {
        apps.sorted { $0.value > $1.value }
    }

    func hourLabel(_ start: Date) -> String {
        let calendar = Calendar.current
        let parts = calendar.dateComponents([.hour, .minute], from: start)
        let first = calendar.date(bySettingHour: parts.hour ?? 0, minute: parts.minute ?? 0, second: 0, of: start)
        let repeated = first.map { start.timeIntervalSince($0) > 60 } ?? false
        return String(format: "%02d:%02d", parts.hour ?? 0, parts.minute ?? 0) + (repeated ? "²" : "")
    }
}

/// Each neutral row spans one whole reported hour. The label carries the duration,
/// so a few minutes never appear as a precise block at the beginning of the hour.
private struct HourlyLane: View {
    let summary: Summary

    var body: some View {
        GeometryReader { geometry in
            let scale = geometry.size.height / summary.interval.duration
            ForEach(summary.hourStarts, id: \.self) { hour in
                if let apps = summary.buckets[hour], let top = apps.max(by: { $0.value < $1.value }) {
                    let height = scale * min(3600, summary.interval.end.timeIntervalSince(hour))
                    VStack(spacing: 4) {
                        HStack(spacing: 2) {
                            Label(top.key).labelStyle(.iconOnly)
                            if apps.count > 1 { Text("+\(apps.count - 1)").font(.caption2) }
                        }
                        Text(Summary.duration(apps.values.reduce(0, +))).font(.caption2.monospacedDigit())
                    }
                    .frame(maxWidth: .infinity, minHeight: max(1, height - 4), maxHeight: max(1, height - 4))
                    .background(.secondary.opacity(0.10), in: RoundedRectangle(cornerRadius: 6))
                    .clipped()
                    .offset(y: hour.timeIntervalSince(summary.interval.start) * scale + 2)
                }
            }
        }
    }
}

private struct UsageReport: View {
    let surface: UsageSurface
    let summary: Summary
    @State private var selected: ApplicationToken?
    @State private var selectedHour: Date?
    @State private var sortByPickups = false
    @State private var showAll = false

    private var ranking: [(key: ApplicationToken, value: TimeInterval)] {
        let rows = summary.rankedApps
        return sortByPickups ? rows.sorted { summary.pickups[$0.key, default: 0] > summary.pickups[$1.key, default: 0] } : rows
    }

    var body: some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 12) {
                if let selected {
                    detail(selected)
                } else if surface == .timeline {
                    Text("Screen Time reports hourly totals. Individual sessions aren’t available.")
                        .font(.footnote).foregroundStyle(.secondary)
                    timeline
                } else {
                    if surface == .overview {
                        overview
                    } else {
                        Picker("Sort apps by", selection: $sortByPickups) {
                            Text("Time").tag(false)
                            Text("Pickups").tag(true)
                        }.pickerStyle(.segmented)
                    }
                    let rows = ranking
                    ForEach(rows.prefix(surface == .overview && !showAll ? 4 : rows.count), id: \.key) { app in
                        appRow(app.key, duration: app.value)
                    }
                    if surface == .overview {
                        if summary.history.count == 7 {
                            Divider()
                            Text("Last 7 days").font(.headline)
                            weekChart(nil)
                        }
                        Text("Excludes Timebox, Settings and system navigation when identifiable.")
                            .font(.footnote).foregroundStyle(.secondary)
                    }
                }
            }.padding(.vertical, 6)
        }
        .id(selected)
    }

    private var overview: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack(alignment: .bottom) {
                VStack(alignment: .leading, spacing: 4) {
                    usageLabel
                    Text(Summary.duration(summary.total)).font(.system(size: 40, weight: .light))
                }
                Spacer()
                if summary.history.count > 1 {
                    let previous = summary.history[summary.history.count - 2].values.reduce(0, +)
                    if previous > 0 {
                        let difference = summary.total - previous
                        VStack(alignment: .trailing, spacing: 2) {
                            Text(difference == 0 ? "No change" :
                                 Summary.duration(abs(difference)) + (difference < 0 ? " less" : " more"))
                            Text("vs previous day").foregroundStyle(.secondary)
                        }.font(.caption)
                    }
                }
            }
            chart
            if let hour = selectedHour {
                HStack {
                    Text("\(summary.hourLabel(hour)) · \(Summary.duration(summary.buckets[hour]?.values.reduce(0, +) ?? 0))")
                        .font(.subheadline.weight(.medium))
                    Spacer()
                    Button("Clear") { selectedHour = nil }.font(.subheadline)
                }
                if let entries = summary.buckets[hour] {
                    ForEach(entries.sorted { $0.value > $1.value }, id: \.key) { entry in
                        appRow(entry.key, duration: entry.value, showMeter: false)
                    }
                }
            }
            HStack {
                Text("Most used").font(.headline)
                Spacer()
                if summary.apps.count > 4 {
                    Button(showAll ? "Show fewer" : "All apps") { showAll.toggle() }.font(.subheadline)
                }
            }
        }
    }

    private func appRow(_ app: ApplicationToken, duration: TimeInterval, showMeter: Bool = true) -> some View {
        Button {
            selected = app
        } label: {
            HStack(spacing: 12) {
                Label(app).labelStyle(.iconOnly)
                VStack(alignment: .leading, spacing: 5) {
                    Label(app).labelStyle(.titleOnly).lineLimit(1)
                    if showMeter && surface == .overview {
                        ProgressView(value: duration, total: summary.apps.values.max() ?? 1)
                            .tint(.secondary).accessibilityHidden(true)
                    } else if surface == .apps {
                        Text(pickupCount(app)).font(.caption).foregroundStyle(.secondary)
                    }
                }
                Spacer(minLength: 0)
                if surface == .apps && summary.history.count == 7 {
                    weekChart(app, compact: true).accessibilityHidden(true)
                }
                Text(Summary.duration(duration)).monospacedDigit()
                Image(systemName: "chevron.right").font(.caption).foregroundStyle(.secondary)
            }
            .font(.subheadline).frame(minHeight: 44).contentShape(Rectangle())
        }.buttonStyle(.plain)
    }

    private func pickupCount(_ app: ApplicationToken) -> String {
        let count = summary.pickups[app, default: 0]
        return count == 1 ? "1 pickup" : "\(count) pickups"
    }

    private func weekChart(_ app: ApplicationToken?, compact: Bool = false) -> some View {
        let totals = summary.dailyTotals(for: app)
        let peak = max(1, totals.compactMap { $0 }.max() ?? 0)
        return HStack(alignment: .bottom, spacing: compact ? 3 : 5) {
            ForEach(totals.indices, id: \.self) { index in
                let seconds = totals[index]
                let date = summary.days[index].start
                let label = seconds.map(Summary.duration) ?? "—"
                VStack(spacing: 5) {
                    if !compact {
                        Text(label).font(.caption2).lineLimit(1).minimumScaleFactor(0.75)
                    }
                    RoundedRectangle(cornerRadius: compact ? 2 : 4)
                        .fill(index == totals.count - 1 ? Color.blue : .secondary.opacity(0.3))
                        .frame(width: compact ? 4 : 22, height: seconds.map { max(2, $0 / peak * (compact ? 24 : 80)) } ?? 0)
                    if !compact { Text(date, format: .dateTime.weekday(.abbreviated)).font(.caption2) }
                }
                .frame(maxWidth: compact ? nil : .infinity)
                .accessibilityElement(children: .ignore)
                .accessibilityLabel("\(date.formatted(date: .abbreviated, time: .omitted)), \(label)")
            }
        }
    }

    private var chart: some View {
        let starts = summary.hourStarts
        return HStack(alignment: .bottom, spacing: 0) {
            ForEach(starts, id: \.self) { hour in
                let seconds = summary.buckets[hour]?.values.reduce(0, +) ?? 0
                Button {
                    selectedHour = selectedHour == hour ? nil : hour
                } label: {
                    Rectangle().fill(.secondary.opacity(0.06))
                        .overlay(alignment: .bottom) {
                            RoundedRectangle(cornerRadius: 3).fill(Color.blue.opacity(selectedHour == hour ? 1 : 0.72))
                                .frame(height: 110 * min(1, seconds / 3600))
                        }
                        .frame(height: 110)
                        .overlay(alignment: .bottomLeading) {
                            if Calendar.current.component(.hour, from: hour).isMultiple(of: 6) {
                                Text(String(summary.hourLabel(hour).prefix(2)))
                                    .font(.caption2).foregroundStyle(.secondary)
                                    .fixedSize().offset(y: 18)
                            }
                        }
                        .padding(.horizontal, 1)
                }
                .buttonStyle(.plain)
                .accessibilityLabel("\(summary.hourLabel(hour)), \(Summary.duration(seconds))")
            }
        }.padding(.bottom, 20)
    }

    @ViewBuilder private var timeline: some View {
        ForEach(summary.hourStarts.reversed(), id: \.self) { hour in
            if let entries = summary.buckets[hour] {
                VStack(alignment: .leading, spacing: 0) {
                    HStack {
                        Text(summary.hourLabel(hour))
                        Spacer()
                        Text(Summary.duration(entries.values.reduce(0, +)))
                    }.font(.subheadline.weight(.medium)).foregroundStyle(.secondary)
                    ForEach(entries.sorted { $0.value > $1.value }, id: \.key) { app in
                        appRow(app.key, duration: app.value, showMeter: false)
                    }
                    Divider()
                }
            }
        }
    }

    private var usageLabel: some View {
        Text("APP USAGE").font(.caption2.weight(.semibold)).tracking(1).foregroundStyle(.secondary)
    }

    @ViewBuilder private func detail(_ token: ApplicationToken) -> some View {
        Button { selected = nil } label: {
            Label("Back", systemImage: "chevron.left").frame(minHeight: 44)
        }
        Label(token).font(.title2)
        usageLabel
        HStack {
            Text(Summary.duration(summary.apps[token] ?? 0)).font(.largeTitle.weight(.light))
            Spacer()
            Text(pickupCount(token)).font(.subheadline).foregroundStyle(.secondary)
        }
        if summary.history.count == 7 {
            Text("Last 7 days").font(.headline)
            weekChart(token)
        }
        Text("Hourly usage").font(.headline)
        ForEach(summary.hourStarts, id: \.self) { hour in
            if let seconds = summary.buckets[hour]?[token] {
                HStack {
                    Text(summary.hourLabel(hour))
                    Spacer()
                    Text(Summary.duration(seconds))
                }.font(.subheadline).monospacedDigit()
            }
        }
    }
}
