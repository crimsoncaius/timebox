import SwiftUI
import TimeboxCore

struct AssistantReadCard: View {
    let card: JSON
    let session: AssistantSession
    @Environment(\.openPlannerDay) private var openDay
    @Environment(PlannerPages.self) private var pages
    @State private var expanded = false

    private var zone: TimeZone { TimeZone(identifier: card["reporting_timezone"].string ?? "") ?? .gmt }
    private var dates: InsightDates { session.planner.insightDates }
    private var lane: String { card["lane"].string ?? "planned" }
    private var isReport: Bool { card["schema_version"] == 3 }
    private var title: String {
        if card["kind"] == "tasks" { return "Saved Tasks" }
        return (isReport ? "Time by Task Type" : "Blocks") + " · " + lane.capitalized
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(title).font(.headline).accessibilityAddTraits(.isHeader)
            if let at = TrackingTime.parse(card["read_at"]) {
                Text("Read \(stamp(at)) · \(zone.identifier)").font(.caption).foregroundStyle(.secondary)
            }
            if card["kind"] == "tasks" { tasks }
            else { activity }
        }
        .buttonStyle(.borderless)
        .padding(14).background(Color.planSurface, in: RoundedRectangle(cornerRadius: 14))
    }

    @ViewBuilder private var activity: some View {
        Text(isReport ? InsightLabel.range(card) : card["date"].string ?? "")
        if let path = card["task_type"].string { Text("Task Type · \(path)").font(.footnote) }
        if !card["weekdays"].array.isEmpty {
            let symbols = dates.clock.calendar.shortWeekdaySymbols
            let days = card["weekdays"].array.compactMap(\.int).filter { (0...6).contains($0) }
            Text(days.map { symbols[($0 + 1) % 7] }.joined(separator: " · ")).font(.footnote)
        }
        if card["recurring_not_materialized"] == true { Text("Some recurring work hasn’t been generated yet.").font(.footnote) }
        if let reason = card["actual_unavailable_reason"].string { Text(reason).font(.footnote) }
        if isReport {
            if lane != "planned", let read = TrackingTime.parse(card["read_at"]),
               let start = card["start"].string, let end = card["end"].string,
               start <= end, (start...end).contains(ReportingClock(timeZone: zone).dateKey(for: read)) {
                Text("Actual time stops at the read time.").font(.footnote)
            }
            SnapshotTypes(report: AssistantTypeReport(card))
        } else {
            let blocks = card["blocks"].array
            if blocks.isEmpty { Text("No \(lane) Blocks for this date.").font(.footnote) }
            ForEach(blocks.indices.prefix(expanded ? blocks.count : 3), id: \.self) { index in
                block(blocks[index])
            }
            showAll(blocks.count, label: "Blocks")
        }
        switch AssistantSnapshotLink(card, dates: dates) {
        case let .day(date):
            Button("Open Day", systemImage: "calendar") { openDay(date) }
        case let .trends(start, end):
            if let last = card["end"].string, last > dates.clock.today {
                Text("Trends shows recorded time through Today.").font(.footnote)
            }
            let future = (card["start"].string ?? "") > dates.clock.today
            Button(future ? "Open Today in Trends" : "Open Trends", systemImage: "chart.xyaxis.line") {
                pages.trends = .init(period: "custom", start: start, end: end)
                session.navigate?("trends", nil)
            }
        case nil: EmptyView()
        }
    }

    private func block(_ row: JSON) -> some View {
        let actual = row["lane"] == "actual"
        let inside = row["minutes_in_date"].int ?? 0
        let total = row["duration_minutes"].int ?? inside
        let title = [row["name"], row["task_title"], row["task_type"]].compactMap(\.string).first { !$0.isEmpty }
        return VStack(alignment: .leading, spacing: 3) {
            Text(title ?? "Activity").font(.subheadline.weight(.medium))
            if let start = TrackingTime.parse(row["start_at"]), let end = TrackingTime.parse(row["end_at"]) {
                Text((actual ? "Actual" : "Planned") + " · " + stamp(start) + " – " + stamp(end))
                    .monospacedDigit().foregroundStyle(actual ? Color.actual : Color.planned)
            }
            let duration = "\(total) min" + (inside == total ? "" : " total · \(inside) min this day")
            Text([row["task_type"].string, duration, row["running"] == true ? "Running at read time" : nil]
                .compactMap { $0 }.joined(separator: " · "))
            if !row["google_calendar"].isNull {
                Text("Google Calendar" + (row["google_calendar"]["calendar"].string.map { " · " + $0 } ?? ""))
            }
        }.font(.footnote).accessibilityElement(children: .combine)
    }

    @ViewBuilder private var tasks: some View {
        let rows = card["rows"].array
        if let at = TrackingTime.parse(card["query_at"]), at != TrackingTime.parse(card["read_at"]) {
            Text("Membership as of \(stamp(at))").font(.caption)
        }
        let count = card["matching_count"].int.map { "\($0) matches" } ?? "Total unknown"
        Text((card["count_relation"] == "at_least" ? "At least " : "") + count + " · \(rows.count) loaded")
        if card["completeness"] == "partial" { Text("Partial results. Some matching Tasks are missing.").font(.footnote) }
        if !card["next_cursor"].isNull { Text("Ask for the next page to see more saved results.").font(.footnote) }
        if rows.isEmpty {
            Text(card["count_relation"] == "exact" && card["completeness"] == "complete"
                 ? "No saved Tasks matched this read." : "No rows loaded. The result is incomplete.")
        }
        ForEach(rows.indices.prefix(expanded ? rows.count : 3), id: \.self) { index in
            Divider()
            SnapshotTask(row: rows[index], planner: session.planner, zone: zone)
        }
        showAll(rows.count, label: "Tasks")
        ForEach(card["limitations"].array.compactMap(\.string), id: \.self) { item in
            Text(limitation(item)).font(.caption).foregroundStyle(.secondary)
        }
    }

    private func limitation(_ key: String) -> String {
        switch key {
        case "saved_only": "Only saved occurrences and Sessions are included. Other recurring work may be due."
        case "unverified_readiness": "Ready to Plan was unverified at read time."
        case "query_limit": "Search limit reached. Narrow the request for complete coverage."
        case "payload_limit": "Some details could not fit. Ask for a narrower read."
        default: "Some saved identities are unavailable."
        }
    }
    @ViewBuilder private func showAll(_ count: Int, label: String) -> some View {
        if count > 3 {
            Button(expanded ? "Show fewer" : "Show all \(count) loaded \(label)") { expanded.toggle() }
        }
    }
    private func stamp(_ date: Date) -> String {
        date.formatted(Date.FormatStyle(date: .abbreviated, time: .shortened, timeZone: zone))
    }
}

private struct SnapshotTypes: View {
    let report: AssistantTypeReport
    @State private var expanded = Set<String>()

    var body: some View {
        let rows = report.visible(expanded: expanded)
        if rows.isEmpty { Text("No stored time for this selection.").font(.footnote) }
        ForEach(rows) { row in
            VStack(alignment: .leading, spacing: 5) {
                if row.expandable {
                    Button {
                        if !expanded.insert(row.id).inserted { expanded.remove(row.id) }
                    } label: {
                        HStack {
                            Text(row.name)
                            Spacer()
                            Image(systemName: expanded.contains(row.id) ? "chevron.up" : "chevron.down")
                        }.frame(minHeight: 44)
                    }.accessibilityValue(expanded.contains(row.id) ? "Expanded" : "Collapsed")
                } else { Text(row.name) }
                if let actual = row.actual { bar(actual, total: report.actual, label: "actual", color: .actual) }
                if let planned = row.planned { bar(planned, total: report.planned, label: "planned", color: .planned) }
                if let a = row.actual, let p = row.planned {
                    Text(p == 0 ? "Not planned" : (a < p ? "−" : "+") + InsightLabel.duration(abs(a - p)) + " vs plan")
                        .font(.caption).foregroundStyle(.secondary)
                }
            }.padding(.leading, CGFloat(min(row.depth, 3)) * 12)
        }
    }

    private func bar(_ value: Double, total: Double, label: String, color: Color) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            let fraction = total > 0 ? value / total : 0
            Text("\(InsightLabel.duration(value)) \(label) · \(fraction.formatted(.percent.precision(.fractionLength(0)))) of \(label) time")
                .font(.footnote).foregroundStyle(color)
            if value > 0 {
                ProgressView(value: min(value, report.maximum), total: report.maximum).tint(color).accessibilityHidden(true)
            }
        }
    }
}

private struct SnapshotTask: View {
    let row: JSON
    let planner: PlannerStore
    let zone: TimeZone
    @State private var open = false

    private var name: String { row["title"].string ?? "Task #\(row.id)" }
    private func timestamp(_ value: JSON) -> String? {
        TrackingTime.parse(value).map {
            $0.formatted(Date.FormatStyle(date: .abbreviated, time: .shortened, timeZone: zone)) + " · " + zone.identifier
        }
    }
    private var details: JSON {
        let keys: Set<String> = ["id", "kind", "lifecycle", "relevance", "state", "position",
                                 "urgency", "importance", "parent_id", "series_id", "period", "quota",
                                 "subtasks", "subtasks_count", "matched_subtask_ids", "planned_dates",
                                 "planned_dates_complete"]
        var data = row.object.filter { keys.contains($0.key) && !$0.value.isNull }
        if let path = row["task_type"]["path"].string { data["task_type"] = .string(path) }
        if let reminder = timestamp(row["reminder_at"]) { data["reminder"] = .string(reminder) }
        if row["completion_precision"] == "date" { data["completed"] = row["completion_local_date"] }
        else if let completed = timestamp(row["completed_at"]) { data["completed"] = .string(completed) }
        return .object(data)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(name).font(.subheadline.weight(.semibold))
            if row["availability"] == "available" {
                if let project = row["project"]["name"].string { Text(project).font(.footnote) }
                if let deadline = row.object["deadline"] {
                    let due = deadline["date"].string ?? timestamp(deadline["instant"])
                    Text(due.map { "Due " + $0 } ?? "No deadline").font(.footnote)
                }
                if row["blocked"] == true { Text(row["blocking_reason"].string.map { "Blocked · " + $0 } ?? "Blocked") }
                else if let ready = row["ready_to_plan"].bool { Text(ready ? "Ready to Plan" : "Not ready to plan").font(.footnote) }
                DisclosureGroup("Saved details") {
                    ReviewFields(value: details)
                    ForEach(row["sessions"].array, id: \.id) { session in
                        SnapshotTask(row: session, planner: planner, zone: zone)
                    }
                    if !row["subtasks_next_cursor"].isNull || !row["sessions_next_cursor"].isNull {
                        Text("Ask for the next page to see more saved children.").font(.footnote)
                    }
                }
            } else { Text("Details couldn’t be verified at read time.").font(.footnote) }
            Button("Open current Task", systemImage: "arrow.up.right") { open = true }
                .accessibilityLabel("Open current Task \(name), ID \(row.id)")
                .disabled(row.id <= 0)
        }
        .sheet(isPresented: $open) {
            NavigationStack {
                if let live = planner.tasks.first(where: { $0.id == row.id }) {
                    if live["recurrence_kind"] == "quota_parent" { RecurringOccurrenceView(planner: planner, task: live) }
                    else { TaskEditor(planner: planner, original: live, project: live["project_id"].int, column: .of(live)) }
                } else {
                    ContentUnavailableView {
                        Label("Task unavailable", systemImage: "list.bullet")
                    } description: {
                        Text("The Task is no longer in Tasks. The saved snapshot is unchanged.")
                    } actions: {
                        Button("Refresh") { Task { await planner.refresh() } }
                        Button("Done") { open = false }
                    }
                }
            }
        }
    }
}
