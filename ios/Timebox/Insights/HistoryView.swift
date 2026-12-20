import SwiftUI
import TimeboxCore

@MainActor @Observable
final class HistoryPage {
    private(set) var items: [JSON] = []
    private(set) var before: String?
    private(set) var loading = false
    private(set) var issue: String?
    private var generation = UUID()
    private var selection: [URLQueryItem] = []

    func load(_ planner: PlannerStore, path: String, query: [URLQueryItem], more: Bool = false) async {
        let request = UUID()
        generation = request
        if query != selection { items = []; before = nil }
        selection = query
        var parameters = query
        if more, let before { parameters.append(.init(name: "before", value: before)) }
        issue = nil
        loading = true
        defer { if generation == request { loading = false } }
        do {
            let page = try await planner.request(.get, path, query: parameters)
            guard generation == request, !Task.isCancelled else { return }
            var seen = Set<String>()
            let combined = (more ? items : []) + page["items"].array
            items = combined.filter { seen.insert($0["id"].string ?? String($0.id)).inserted }
            before = page["next_before"].string ?? page["next_before"].int.map(String.init)
        } catch {
            if generation == request, !Task.isCancelled { issue = TrackingStore.message(error) }
        }
    }
}

struct HistoryView: View {
    let planner: PlannerStore
    let tracking: TrackingStore
    let taskID: Int?
    let openDay: (Date) -> Void
    @Environment(VoiceCapture.self) private var voice
    @Environment(\.retryQuickTracking) private var retryQuickTracking
    @State private var feed = HistoryPage()
    @State private var receipts = HistoryPage()
    @State private var earlier = HistoryPage()
    @Environment(PlannerPages.self) private var pages
    @State private var taskHistory = PlannerPages.History()
    private var selection: PlannerPages.History { taskID == nil ? pages.history : taskHistory }
    @State private var busy = false
    @State private var problem: String?
    @State private var selected: Review?

    private struct Review: Identifiable {
        let entry: JSON
        var id: Int { entry.id }
    }
    private static let sources = ["": "All sources", "manual": "You", "assistant": "Assistant", "mcp": "External agent",
                                  "quick_tracking": "Quick Tracking", "system": "System"]

    init(planner: PlannerStore, tracking: TrackingStore, taskID: Int? = nil, openDay: @escaping (Date) -> Void) {
        self.planner = planner
        self.tracking = tracking
        self.taskID = taskID
        self.openDay = openDay
    }

    private var query: [URLQueryItem] {
        var query = [URLQueryItem(name: "limit", value: "50")]
        if let taskID { query.append(.init(name: "task_id", value: String(taskID))) }
        if selection.pending { query.append(.init(name: "needs_review", value: "true")) }
        else {
            query.append(.init(name: "order", value: selection.order))
            if !selection.source.isEmpty { query.append(.init(name: "source", value: selection.source)) }
            if !selection.status.isEmpty { query.append(.init(name: "status", value: selection.status)) }
        }
        return query
    }

    private var rows: [JSON] {
        feed.items.filter { entry in
            if selection.pending { return entry["source"] == "mcp" && entry["needs_review"] == true }
            switch selection.status {
            case "needs_review": return entry["needs_review"] == true
            case "reviewed": return entry["needs_review"] == false && (entry["source"] == "mcp" || !entry["review_id"].isNull)
            case "failed": return entry["attempt_status"] == "failed"
            default: return true
            }
        }
    }

    @State private var showingFilters = false
    @State private var collapsedReviews = Set<Int>()
    // Source and status filters affect the activity list, never the inbox badge.
    @State private var inbox = ReviewSummary()
    private struct ReviewSummary {
        var external = Set<Int>()
        var recordings = 0
        var commands = 0
        var more = false
    }
    private var dates: InsightDates { planner.insightDates }
    private var filtered: Bool {
        !selection.source.isEmpty || !selection.status.isEmpty || selection.order == "oldest"
    }

    var body: some View {
        VStack(spacing: 8) {
            if taskID == nil {
                tabs
                Color.hairline.frame(height: 1)
            }
            if !selection.pending && (showingFilters || taskID != nil) {
                filters
                Color.hairline.frame(height: 1)
            }
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 0) {
                    if let problem { Text(problem).foregroundStyle(Color.nowLine) }
                    if busy { ProgressView() }
                    if selection.pending {
                        ForEach(voice.failures, id: \.attemptID) { failure in
                            command(failure, history: false).padding(.vertical, 16)
                            Color.hairline.frame(height: 1)
                        }
                        if tracking.needsReview {
                            Button("Review rejected activity") { tracking.showReview() }.frame(minHeight: 44)
                        }
                    }
                    ledger
                    pageFooter(feed) { await loadFeed(more: $0) }
                    if selection.pending { pendingRecordings }
                    if let emptyMessage {
                        Text(emptyMessage).font(.heading(15)).padding(.vertical, 32)
                    }
                    if selection.pending { commandHistory }
                }
                .padding(.bottom, 24)
            }
            .id(query)
            .refreshable { await refresh() }
        }
        .font(.timeboxBody(13.5)).foregroundStyle(Color.ink).padding(.horizontal, 20)
        .insightTitle(taskID == nil ? "Change History" : "Task history", nested: taskID != nil)
        .task(id: query.description + planner.insightRevision) { await refresh() }
        .sheet(item: $selected) { item in
            NavigationStack {
                RecordingReview(planner: planner, tracking: tracking, row: item.entry, openDay: openDay) { await refresh() }
            }
        }
    }

    private var emptyMessage: String? {
        guard rows.isEmpty, !feed.loading, feed.issue == nil, feed.before == nil else { return nil }
        if selection.pending {
            guard voice.failures.isEmpty, voice.pendingRecordings.isEmpty, !tracking.needsReview,
                  planner.pendingCorrectionIDs.isEmpty, receipts.items.isEmpty, !receipts.loading,
                  receipts.issue == nil, receipts.before == nil else { return nil }
            return "No saved changes to review"
        }
        if !selection.status.isEmpty { return "No changes match these filters" }
        if !selection.source.isEmpty { return "No changes from this source" }
        return taskID == nil ? "No changes recorded yet" : "No changes recorded for this task"
    }

    private var tabs: some View {
        HStack(spacing: 0) {
            tab("All changes", pending: false).padding(.trailing, 16)
            tab("Needs review", pending: true)
            Spacer(minLength: 0)
            if !selection.pending {
                Button {
                    showingFilters.toggle()
                } label: {
                    Image(systemName: "slider.horizontal.3").font(.system(size: 19))
                        .frame(width: 44, height: 44).contentShape(Rectangle())
                }
                .foregroundStyle(showingFilters || filtered ? Color.planned : Color.muted)
                .accessibilityLabel("History filters")
                .accessibilityValue(showingFilters ? "Expanded" : "Collapsed")
            }
        }
    }

    private var reviewBadge: String? {
        let known = Set(receipts.items.map(\.id)).union(planner.pendingCorrectionIDs).count
        let count = inbox.external.count + max(inbox.recordings, known) + max(inbox.commands, voice.failures.count)
            + voice.pendingRecordings.count
        guard count > 0 else { return nil }
        return String(count) + (inbox.more || receipts.before != nil ? "+" : "")
    }

    private func tab(_ label: String, pending: Bool) -> some View {
        let active = selection.pending == pending
        return Button {
            selection.pending = pending
            showingFilters = false
        } label: {
            HStack(spacing: 6) {
                Text(label)
                if pending, let reviewBadge { Text(reviewBadge).foregroundStyle(Color.planned) }
            }
            .foregroundStyle(active ? Color.ink : Color.muted)
            .font(.timeboxBody(13.5, weight: .medium)).frame(minHeight: 48)
            .overlay(alignment: .bottom) {
                if active { Color.ink.frame(height: 2) }
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain).accessibilityAddTraits(active ? .isSelected : [])
    }

    private var filters: some View {
        @Bindable var state = selection
        return HStack(spacing: 4) {
            ScrollView(.horizontal) {
                HStack(spacing: 8) {
                    filter("Source", value: $state.source, labels: Self.sources,
                           options: ["", "manual", "assistant", "quick_tracking", "mcp", "system"])
                    filter("Status", value: $state.status,
                           labels: ["": "Any status", "needs_review": "Needs review", "reviewed": "Reviewed", "failed": "Failed"],
                           options: ["", "needs_review", "reviewed", "failed"])
                }
            }
            .scrollIndicators(.hidden)
            let oldest = selection.order == "oldest"
            Button { selection.order = oldest ? "newest" : "oldest" } label: {
                Image(systemName: oldest ? "arrow.up" : "arrow.down").font(.system(size: 19))
                    .frame(width: 44, height: 44).contentShape(Rectangle())
            }
            .foregroundStyle(oldest ? Color.planned : Color.muted)
            .accessibilityLabel(oldest ? "Oldest first. Show newest first" : "Newest first. Show oldest first")
        }
    }

    private func filter(_ title: String, value: Binding<String>, labels: [String: String], options: [String]) -> some View {
        Menu {
            Picker(title, selection: value) {
                ForEach(options, id: \.self) { Text(labels[$0] ?? $0).tag($0) }
            }
        } label: {
            HStack(spacing: 6) {
                Text(labels[value.wrappedValue] ?? title).font(.timeboxBody(13.5, weight: .medium))
                Image(systemName: "chevron.down").font(.system(size: 11))
            }
            .foregroundStyle(Color.ink).padding(.horizontal, 8).frame(minHeight: 38)
            .overlay { RoundedRectangle(cornerRadius: 8).strokeBorder(Color.muted, lineWidth: 0.75) }
            .frame(minHeight: 44)
        }
        .accessibilityLabel(title).accessibilityValue(labels[value.wrappedValue] ?? "")
    }

    private func day(_ group: HistoryGroup) -> Date? {
        TrackingTime.parse(group.first["occurred_at"]).map { dates.clock.calendar.startOfDay(for: $0) }
    }

    private func dayHeading(_ day: Date) -> some View {
        let sameYear = dates.clock.calendar.isDate(day, equalTo: dates.today, toGranularity: .year)
        let title = day == dates.today ? "Today" :
            day == dates.shifted(dates.today, by: -1) ? "Yesterday" : dates.label(day, "EEEE")
        return HStack {
            Text(title).font(.timeboxBody(13.5, weight: .medium))
            Spacer()
            Text(dates.label(day, sameYear ? "MMM d" : "MMM d, yyyy"))
                .font(.timeboxBody(12)).foregroundStyle(Color.muted)
        }
        .padding(.top, 18).padding(.bottom, 4)
        .accessibilityElement(children: .combine).accessibilityAddTraits(.isHeader)
    }

    private var ledger: some View {
        let groups = HistoryGroup.group(rows)
        return ForEach(Array(groups.enumerated()), id: \.element.id) { index, group in
            if let date = day(group), index == 0 || date != day(groups[index - 1]) {
                dayHeading(date)
            }
            ledgerRow(group)
            Color.hairline.frame(height: 1)
        }
    }

    @ViewBuilder private func ledgerRow(_ group: HistoryGroup) -> some View {
        let item = group.first
        let expandable = !item["details"].array.isEmpty || !item["review_id"].isNull ||
            (item["source"] == "mcp" && item["needs_review"] == true) ||
            (!item["attempt_status"].isNull && taskID == nil)
        let expanded = selection.pending ? !collapsedReviews.contains(item.id) : selection.expanded.contains(item.id)
        let label = LedgerLabel(group: group, dates: dates, source: item["source"].string.flatMap { Self.sources[$0] } ?? "Change")
        if expandable && !(selection.pending && !group.blocks.isEmpty) {
            Button {
                if selection.pending {
                    if expanded { collapsedReviews.insert(item.id) } else { collapsedReviews.remove(item.id) }
                } else {
                    if expanded { selection.expanded.remove(item.id) } else { selection.expanded.insert(item.id) }
                }
            } label: { label }
            .buttonStyle(.plain).accessibilityValue(expanded ? "Expanded" : "Collapsed")
        } else {
            label
        }
        if expanded && expandable {
            if group.blocks.isEmpty { entryDetails(item) }
            else {
                PlannedChanges(group: group, dates: dates, busy: busy, openDay: openDay, acknowledge: acknowledge)
            }
        }
    }

    private func entryDetails(_ item: JSON) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            ForEach(Array(item["details"].array.enumerated()), id: \.offset) { _, line in
                Text(line.string ?? "").textSelection(.enabled).foregroundStyle(Color.muted)
            }
            if item["review_id"].int != nil {
                Button("Open recording review") { find(item) }.disabled(busy)
            }
            if !item["attempt_status"].isNull && taskID == nil {
                Button("Review commands") { selection.pending = true }
            }
            if item["source"] == "mcp", item["needs_review"] == true {
                Button("Mark reviewed") { acknowledge([item.id]) }.disabled(busy).buttonStyle(.bordered)
            }
        }
        .padding(.leading, 26).padding(.bottom, 12)
    }

    private var pendingRecordings: some View {
        VStack(alignment: .leading, spacing: 12) {
            ForEach(planner.pendingCorrectionIDs.sorted(), id: \.self) { id in
                Button("Check saved correction #\(id)") { find(["review_id": .int(id)]) }
                    .disabled(busy)
            }
            ForEach(voice.pendingRecordings, id: \.recordingID) { local in
                VStack(alignment: .leading, spacing: 6) {
                    Text(local["question"].string ?? local["block_name"].string ?? "Quick Tracking")
                    if let at = TrackingTime.parse(local["effective_at"]) {
                        Text(at, format: .dateTime.day().month().hour().minute()).font(.footnote)
                        Button("Open Day") { openDay(at) }
                    }
                    if local["rejected"] == true { Text("Couldn’t apply. Review the recording in Day.").foregroundStyle(Color.nowLine) }
                    else { Label("Waiting for sync", systemImage: "icloud.and.arrow.up").font(.footnote) }
                }
            }
            ForEach(receipts.items.filter { !planner.pendingCorrectionIDs.contains($0.id) }, id: \.id) { item in
                Button { selected = Review(entry: item) } label: {
                    VStack(alignment: .leading, spacing: 6) {
                        TrackingIntervalRow(row: item["record"].isNull ? item["receipt"]["record"] : item["record"])
                        if let question = item["receipt"]["question"].string {
                            Text("“\(question)”").font(.footnote).foregroundStyle(Color.muted)
                        }
                    }
                }
            }
            pageFooter(receipts) { await loadReceipts(more: $0) }
        }
    }

    private var commandHistory: some View {
        let local = voice.localHistory
        let waiting = Set(local.map(\.attemptID))
        let history = local + earlier.items.filter { !waiting.contains($0.attemptID) }
        return VStack(alignment: .leading, spacing: 12) {
            Button(selection.historyExpanded ? "Hide command history" : "Show command history") {
                selection.historyExpanded.toggle()
            }.frame(minHeight: 44)
            if selection.historyExpanded {
                ForEach(history, id: \.attemptID) { failure in
                    VStack(alignment: .leading, spacing: 6) {
                        command(failure, history: true)
                        if waiting.contains(failure.attemptID) {
                            Label("Waiting for sync", systemImage: "icloud.and.arrow.up").font(.footnote)
                        }
                    }
                }
                pageFooter(earlier) { await loadEarlier(more: $0) }
                if history.isEmpty && !earlier.loading && earlier.issue == nil {
                    Text("No past commands").foregroundStyle(Color.muted)
                }
            }
        }.onChange(of: selection.historyExpanded) { _, active in
            if active { Task { await loadEarlier(more: false) } }
        }
    }

    private func command(_ failure: JSON, history: Bool) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(failure["command"].string ?? "No transcript captured")
            if let at = TrackingTime.parse(failure["occurred_at"]) {
                Text(at, format: .dateTime.day().month().hour().minute()).font(.footnote)
            }
            Text(failure["reason"].string ?? "").foregroundStyle(Color.muted)
            if !failure["history"].array.isEmpty {
                DisclosureGroup("Attempt history") {
                    ForEach(Array(failure["history"].array.enumerated()), id: \.offset) { _, event in
                        if let at = TrackingTime.parse(event["at"]) {
                            Text(at, format: .dateTime.day().month().hour().minute()).font(.footnote)
                        }
                        Text(event["command"].string ?? "No transcript captured")
                        Text(event["reason"].string ?? "").font(.footnote)
                    }
                }
            }
            if let recorded = TrackingTime.parse(failure["recorded_at"]) ?? TrackingTime.parse(failure["occurred_at"]) {
                Button("Open Day") { openDay(recorded) }
            }
            if !history {
                if voice.canRetry(failure) {
                    Button("Retry command") { retryQuickTracking(failure) }
                } else if failure["device_id"].string != tracking.deviceID {
                    Text("Retry requires the originating phone.").font(.footnote)
                }
                SpeakAgainButton(voice: voice, failure: failure)
                Button("Dismiss") {
                    act { try await voice.dismissFailure(failure) }
                }.disabled(busy)
            }
        }
    }

    @ViewBuilder private func pageFooter(_ page: HistoryPage, request: @escaping (Bool) async -> Void) -> some View {
        if page.loading { ProgressView() }
        else if let issue = page.issue {
            Text(issue).foregroundStyle(.red)
            Button("Retry") { Task { await request(false) } }
        } else if page.before != nil {
            Button("Load more") { Task { await request(true) } }
        }
    }

    private func act(_ run: @escaping () async throws -> Void) {
        guard !busy else { return }
        busy = true
        problem = nil
        Task {
            defer { busy = false }
            do { try await run() } catch { problem = TrackingStore.message(error) }
            await refresh()
        }
    }

    private func acknowledge(_ ids: [Int]) {
        act {
            for id in ids {
                try await planner.request(.post, "change-history/\(id)/acknowledge")
                inbox.external.remove(id)
            }
        }
    }

    private func find(_ entry: JSON) {
        guard let id = entry["review_id"].int, id < Int.max else { return }
        act {
            for reviewed in [entry["needs_review"] != true, entry["needs_review"] == true] {
                let query = [URLQueryItem(name: "reviewed", value: String(reviewed)),
                             URLQueryItem(name: "before", value: String(id + 1))]
                let result = try await planner.request(.get, "assistant/reviews", query: query)
                if let item = result["items"].array.first(where: { $0.id == id }) {
                    selected = Review(entry: item)
                    return
                }
            }
            throw TrackingError("This recording is no longer available. Check Day for the current activity.")
        }
    }

    private func loadFeed(more: Bool) async {
        let requested = query
        await feed.load(planner, path: "change-history", query: requested, more: more)
        guard taskID == nil, !Task.isCancelled, requested == query, !feed.loading, feed.issue == nil,
              selection.pending || (selection.source.isEmpty && selection.status.isEmpty) else { return }
        let pending = feed.items.filter { $0["needs_review"] == true }
        inbox.external = Set(pending.filter { $0["source"] == "mcp" }.map(\.id))
        inbox.more = feed.before != nil
        if !selection.pending {
            inbox.recordings = pending.filter { !$0["review_id"].isNull }.count
            inbox.commands = pending.filter { !$0["attempt_status"].isNull }.count
        }
    }
    private func loadReceipts(more: Bool) async {
        await receipts.load(planner, path: "assistant/reviews", query: [.init(name: "reviewed", value: "false")], more: more)
    }
    private func loadEarlier(more: Bool) async {
        await earlier.load(planner, path: "assistant/quick-failures", query: [.init(name: "history", value: "true")], more: more)
    }
    private func refresh() async {
        await loadFeed(more: false)
        if selection.pending && !Task.isCancelled {
            await loadReceipts(more: false)
            await voice.refreshFailures()
            if !Task.isCancelled && selection.pending {
                if receipts.issue == nil { inbox.recordings = receipts.items.count }
                inbox.commands = voice.failures.count
            }
            if selection.historyExpanded { await loadEarlier(more: false) }
        }
    }
}

private extension JSON {
    var attemptID: String { self["id"].string ?? "" }
    var recordingID: String { self["request_id"].string ?? "" }
}

private struct LedgerLabel: View {
    let group: HistoryGroup
    let dates: InsightDates
    let source: String
    private var item: JSON { group.first }

    private var icon: String {
        switch item["source"].string {
        case "manual": "person"
        case "assistant": "sparkles"
        case "quick_tracking": "bolt"
        case "mcp": "cpu"
        default: "gearshape"
        }
    }

    private var status: (String, Color)? {
        if item["attempt_status"] == "failed" { return ("Failed", .nowLine) }
        if item["attempt_status"] == "uncertain" { return ("Uncertain", .planned) }
        if !group.pending.isEmpty { return ("\(group.pending.count) pending", .planned) }
        if item["needs_review"] == true { return ("Needs review", .planned) }
        if item["source"] == "mcp" || !item["review_id"].isNull { return ("Reviewed", .actual) }
        return nil
    }

    @ViewBuilder private var metadata: some View {
        let count = item["details"].array.count
        Text(source + (count > 1 ? " · \(count) changes" : "")).foregroundStyle(Color.muted)
        if let (label, color) = status {
            HStack(spacing: 5) {
                Circle().frame(width: 6, height: 6)
                Text(label).font(.timeboxBody(12, weight: .semibold))
            }.foregroundStyle(color)
        } else if item["source"] == "assistant" {
            Text("Confirmed").foregroundStyle(Color.muted)
        }
    }

    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            Image(systemName: icon).font(.system(size: 14)).foregroundStyle(Color.muted)
                .frame(width: 16, height: 17).accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 3) {
                let title = group.blocks.count > 1 ? "Added \(group.blocks.count) planned blocks" : item["summary"].string ?? "Change"
                Text(title).font(.timeboxBody(13.5)).lineSpacing(2)
                    .foregroundStyle(item["attempt_status"] == "failed" ? Color.nowLine : Color.ink)
                ViewThatFits(in: .horizontal) {
                    HStack(spacing: 5) { metadata }.fixedSize()
                    VStack(alignment: .leading, spacing: 3) { metadata }
                }
                .font(.timeboxBody(12))
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            if let at = TrackingTime.parse(item["occurred_at"]) {
                Text(dates.label(at, "HH:mm")).font(.timeboxBody(12)).monospacedDigit()
                    .foregroundStyle(Color.muted).fixedSize()
            }
        }
        .padding(.vertical, 12).contentShape(Rectangle())
        .accessibilityElement(children: .combine)
    }
}

private struct PlannedChanges: View {
    let group: HistoryGroup
    let dates: InsightDates
    let busy: Bool
    let openDay: (Date) -> Void
    let acknowledge: ([Int]) -> Void
    @State private var selected: Int?
    @State private var allDetails = false

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            ForEach(Array(group.blocks.enumerated()), id: \.element.id) { index, block in
                if let date = dates.date(block.date), index == 0 || block.date != group.blocks[index - 1].date {
                    Text(dates.label(date, "EEE, MMM d")).font(.timeboxBody(12)).foregroundStyle(Color.muted)
                        .padding(.top, index == 0 ? 2 : 12)
                }
                blockRow(block)
                Color.hairline.frame(height: 1)
            }
            HStack {
                Button(allDetails ? "Hide details" : "View details") {
                    allDetails.toggle()
                    selected = nil
                }.foregroundStyle(Color.muted).frame(minHeight: 44)
                Spacer(minLength: 8)
                let pending = group.pending
                if !pending.isEmpty {
                    Button(pending.count == 1 ? "Mark reviewed" : "Mark all \(pending.count) reviewed") {
                        acknowledge(pending)
                    }
                    .disabled(busy).buttonStyle(.borderedProminent)
                    .tint(.ink).foregroundStyle(Color.paper).buttonBorderShape(.capsule)
                }
            }
            .padding(.vertical, 8)
        }
    }

    private func blockRow(_ block: HistoryGroup.Block) -> some View {
        let open = selected == block.id
        return VStack(alignment: .leading, spacing: 0) {
            Button { selected = open ? nil : block.id } label: {
                HStack(spacing: 10) {
                    Text(block.time).monospacedDigit().font(.timeboxBody(12)).foregroundStyle(Color.muted)
                    Text(block.name).frame(maxWidth: .infinity, alignment: .leading)
                    if block.entry["needs_review"] != true {
                        Image(systemName: "checkmark").foregroundStyle(Color.actual).accessibilityLabel("Reviewed")
                    }
                    Image(systemName: open ? "chevron.up" : "chevron.right").font(.system(size: 12)).foregroundStyle(Color.muted)
                }
                .padding(.vertical, 8).frame(minHeight: 52).contentShape(Rectangle())
            }
            .buttonStyle(.plain).accessibilityValue(open ? "Expanded" : "Collapsed")
            if open || allDetails {
                let details = block.details.isEmpty ? block.entry["details"].array.first?.string ?? "" : block.details
                Text(details).font(.timeboxBody(12)).foregroundStyle(Color.muted)
                HStack(spacing: 16) {
                    if let day = dates.date(block.date) { Button("Open Day") { openDay(day) } }
                    if block.entry["needs_review"] == true && group.pending.count > 1 {
                        Button("Mark reviewed") { acknowledge([block.id]) }.disabled(busy)
                    }
                }.frame(minHeight: 44)
            }
        }
    }
}
