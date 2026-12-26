import SwiftUI
import TimeboxCore

/// The key stays valid when a confirmed response reorders the rows. Resolve the
/// action against the currently shown state so a second tap can undo the first.
struct HabitEdit {
    let template: Int
    let item: Int?
    let date: String
    let week: String
    let action: HabitAction

    init?(_ grid: JSON, template: Int, item: Int?, date: String, removing: Bool) {
        guard let week = grid["week_start"].string,
              let series = grid["habits"].array.first(where: { $0["template_id"].int == template }) else { return nil }
        let child = item.flatMap { id in series["items"].array.first { $0["item_id"].int == id } }
        guard item == nil || child != nil,
              !removing || (item == nil && series["mode"] == "quota"),
              let day = (child ?? series)["days"].array.first(where: { $0["date"].string == date }),
              let action = HabitAction(series: series, item: child, day: day, removeSession: removing) else { return nil }
        self.template = template
        self.item = item
        self.date = date
        self.week = week
        self.action = action
    }

    func applying(to grid: JSON) -> JSON {
        var rows = grid["habits"].array
        guard grid["week_start"].string == week, let today = grid["today"].string,
              let i = rows.firstIndex(where: { $0["template_id"].int == template }) else { return grid }
        var series = rows[i]
        var children = series["items"].array
        let child = item.flatMap { id in children.firstIndex { $0["item_id"].int == id } }
        guard item == nil || child != nil else { return grid }
        var row = child.map { children[$0] } ?? series
        var days = row["days"].array
        guard let d = days.firstIndex(where: { $0["date"].string == date && $0["tickable"] == true }) else { return grid }
        let quota = child == nil && series["mode"] == "quota"
        let daily = series["frequency"] == "daily"
        let delta = action.remove ? -1 : 1
        let state: JSON
        if quota {
            let count = (days[d]["count"].int ?? 0) + delta
            guard count >= 0 else { return grid }
            days[d]["count"] = .int(count)
            if daily {
                let target = days[d]["target"].int ?? series["quota_count"].int ?? 0
                if target > 0 && count >= target { state = "met" }
                else if date == today { state = "open" }
                else { state = count > 0 ? "partial" : "missed" }
            } else {
                state = count > 0 ? "count" : date == today ? "open" : "empty"
            }
        } else {
            state = action.remove ? (date == today ? "open" : "missed") : "met"
        }
        days[d]["state"] = state
        row["days"] = .array(days)
        var total = row["total"]
        let target = total["target"].int ?? 0
        if quota && !daily {
            // A week spanning two months shows the total for only one month.
            if total["month"].string.map({ $0.prefix(7) == date.prefix(7) }) ?? true {
                let done = max(0, (total["done"].int ?? 0) + delta)
                total["done"] = .int(done)
                if target > 0 && done >= target { total["tone"] = "met" }
                else if total["tone"] == "met" { total["tone"] = "open" }
            }
        } else {
            let done = days.filter { $0["state"] == "met" }.count
            let ended = (days.last?["date"].string ?? today) < today
            total["done"] = .int(done)
            total["tone"] = target > 0 && done >= target ? "met" : ended ? "missed" : "open"
        }
        row["total"] = total
        if let child {
            children[child] = row
            series["items"] = .array(children)
            rows[i] = series
        } else { rows[i] = row }
        return grid.merging(["habits": .array(rows)])
    }
}

@MainActor @Observable
final class HabitWeekModel {
    let read = RoutineRead()
    private(set) var selection: String?
    private var edits = [HabitEdit]()
    private let fetch: @MainActor (String?) async throws -> JSON
    private let save: @MainActor (HabitAction) async throws -> JSON
    private let refreshTracking: @MainActor () async -> Void
    var message: String?

    init(fetch: @escaping @MainActor (String?) async throws -> JSON,
         save: @escaping @MainActor (HabitAction) async throws -> JSON,
         refreshTracking: @escaping @MainActor () async -> Void = {}) {
        self.fetch = fetch
        self.save = save
        self.refreshTracking = refreshTracking
    }

    var shown: JSON { edits.reduce(read.value) { $1.applying(to: $0) } }
    var pending: Set<String> { Set(edits.map(\.action.path)) }

    func load(_ requested: String?) async {
        guard !Task.isCancelled else { return }
        // An automatic refresh during a save could already contain that tick.
        // Its response must not be combined with the same optimistic edit again.
        if selection == requested, !read.value.isNull,
           edits.contains(where: { $0.week == read.value["week_start"].string }) { return }
        selection = requested
        await read.load(selection: requested) { try await fetch(requested) }
    }

    func record(_ template: Int, item: Int? = nil, date: String, removing: Bool = false, selection: String?) {
        guard self.selection == selection,
              let edit = HabitEdit(shown, template: template, item: item, date: date, removing: removing) else { return }
        if read.loading { read.replace(read.value) }
        edits.append(edit)
        if edits.count == 1 { Task { await drain() } }
    }

    private func drain() async {
        var reload = false
        while let edit = edits.first {
            do {
                let response = try await save(edit.action)
                if response["week_start"].string == edit.week && read.value["week_start"].string == edit.week {
                    read.replace(response)
                } else if read.value["week_start"].string == edit.week ||
                            (read.value.isNull && (selection == nil || selection == edit.week)) {
                    reload = true
                }
            } catch {
                message = DayIssue.explain(error)
                reload = true
            }
            edits.removeFirst()
        }
        if reload { await load(selection) }
        await refreshTracking()
    }
}

struct HabitsView: View {
    let planner: PlannerStore
    let focus: JSON
    @Environment(\.assistantAnchor) private var assistantAnchor
    @AppStorage private var collapsed: Data
    @State private var model: HabitWeekModel
    @Environment(PlannerPages.self) private var pages
    @State private var panel: Panel?

    private enum Panel: Identifiable {
        case create, existing, edit(Int)
        var id: Int {
            switch self { case .create: -1; case .existing: -2; case .edit(let id): id }
        }
    }

    init(planner: PlannerStore, focus: JSON = .null) {
        self.planner = planner
        self.focus = focus
        _model = State(initialValue: HabitWeekModel(fetch: { week in
            let query = week.map { [URLQueryItem(name: "week", value: $0)] } ?? []
            return try await planner.request(.get, "habits", query: query)
        }, save: { action in
            try await planner.request(action.remove ? .delete : .post, action.path)
        }, refreshTracking: { await planner.tracking?.refresh() }))
        _collapsed = AppStorage(wrappedValue: Data(), "habit.closed.\(planner.account.id.uuidString)")
    }

    private var axis: DayAxis { DayAxis(clock: planner.clock) }
    private var read: RoutineRead { model.read }
    private var selection: String? { pages.habitsWeek.map { axis.clock.dateKey(for: axis.week($0)[0]) } }
    private var first: Date? { model.selection == selection ? axis.calendarDate(read.value["week_start"].string) : nil }
    private var current: Date { axis.week(axis.calendarDate(read.value["today"].string) ?? axis.clock.now)[0] }
    private var closed: Set<Int> { (try? JSONDecoder().decode(Set<Int>.self, from: collapsed)) ?? [] }
    private var rows: [JSON] { first == nil ? [] : model.shown["habits"].array }
    private var visibleHabits: [JSON] {
        let hidden = closed
        return rows.flatMap { series -> [JSON] in
            guard let id = series["template_id"].int else { return [] }
            var visible: [JSON] = []
            if series["tracked"] == true { visible.append(["id": .int(id), "label": series["title"]]) }
            if !hidden.contains(id) {
                for item in series["items"].array {
                    if let key = item["item_id"].int {
                        visible.append(["id": .string("\(id):\(key)"), "label": item["title"]])
                    }
                }
            }
            return visible
        }
    }

    @Environment(\.dynamicTypeSize) private var textSize
    @State private var help = false

    var body: some View {
        VStack(spacing: 0) {
            TimeboxTopBar("Habits") {}
            if let first { navigation(first) }
            GeometryReader { size in
                let stacked = textSize > .xLarge || size.size.width < 350
                ScrollViewReader { reader in
                    ScrollView {
                        LazyVStack(alignment: .leading, spacing: 0, pinnedViews: .sectionHeaders) {
                            RoutineReadStatus(read: read, retry: load)
                            if let first {
                                week(first, stacked: stacked)
                            }
                        }
                        .padding(.horizontal, 12).padding(.bottom, 24)
                        .frame(minHeight: size.size.height, alignment: .top)
                        .contentShape(Rectangle())
                    }
                    .simultaneousGesture(DragGesture(minimumDistance: 20).onEnded { value in
                        let x = value.translation.width
                        guard let first, abs(x) > 55, abs(x) > abs(value.translation.height) else { return }
                        shiftWeek(from: first, offset: x > 0 ? -7 : 7)
                    })
                    .refreshable { await load() }
                    .onChange(of: first, initial: true) { _, _ in
                        if focus.id > 0 { reader.scrollTo(focus.id, anchor: .center) }
                    }
                }
            }
        }
        .background(Color.paper.ignoresSafeArea())
        .navigationTitle("Habits").toolbar(.hidden, for: .navigationBar)
        .onChange(of: assistantAnchor, initial: true) { _, date in if let date { pages.habitsWeek = date } }
        .assistantContext(habits: visibleHabits, date: first == current ? read.value["today"].string : first.map(axis.clock.dateKey))
        .sheet(item: $panel, onDismiss: { Task { await load() } }) { selection in
            NavigationStack {
                switch selection {
                case .create: RecurringEditor(planner: planner, trackExisting: { panel = .existing })
                case .edit(let id): RecurringEditor(planner: planner, id: id, habit: true)
                case .existing: HabitPicker(planner: planner) { panel = .create }
                }
            }
        }
        .task(id: (selection ?? "") + axis.zone.identifier + String(planner.revision)) {
            while !Task.isCancelled {
                await load()
                do { try await Task.sleep(for: .seconds(60)) } catch { return }
            }
        }
        .alert("Habit change", isPresented: Binding(get: { model.message != nil }, set: { if !$0 { model.message = nil } })) {
            Button("OK") { model.message = nil }
        } message: { Text(model.message ?? "") }
    }

    @ViewBuilder private func week(_ first: Date, stacked: Bool) -> some View {
        let habits = rows
        if habits.isEmpty && first == current {
            TimeboxEmptyState(icon: "checkmark", title: "Start your first habit",
                              detail: "Choose how often you want to do it and see your progress each week.") {
                addButtons(empty: true)
            }
            .padding(.horizontal, -8)
        } else {
            Section {
                if habits.isEmpty {
                    Text("No habits were active this week.")
                        .font(.timeboxBody(12)).foregroundStyle(Color.muted).padding(.vertical, 16)
                } else {
                    ForEach(habits.indices, id: \.self) { index in
                        group(habits[index], stacked: stacked).id(habits[index]["template_id"].int ?? 0)
                    }
                    Button("Record habits", systemImage: "info.circle") { help = true }
                        .labelStyle(.iconOnly).font(.system(size: 20))
                        .foregroundStyle(Color.muted).frame(width: 48, height: 48)
                        .popover(isPresented: $help) {
                            VStack(alignment: .leading, spacing: 12) {
                                Text("Record habits").font(.timeboxBody(13.5, weight: .medium))
                                Text("Tap a day to record it. Long-press a quota day to remove a session.")
                                    .font(.timeboxBody(13.5)).foregroundStyle(Color.muted)
                            }
                            .padding(16).frame(maxWidth: 290)
                            .presentationCompactAdaptation(.popover)
                        }
                }
                VStack(alignment: .leading, spacing: 0) { addButtons(empty: false) }
                    .padding(.top, 16)
            } header: {
                dates(first, stacked: stacked)
            }
        }
    }

    @ViewBuilder private func addButtons(empty: Bool) -> some View {
        Button { panel = .create } label: {
            HStack(spacing: 7) {
                if !empty { Image(systemName: "plus").accessibilityHidden(true) }
                Text("Add habit")
            }
        }
        .buttonStyle(TimeboxPrimaryButton(height: empty ? 48 : 44))
        .accessibilityIdentifier("habits.add")
        Button { panel = .existing } label: {
            Text("Track a recurring task or checklist item")
                .font(.timeboxBody(13.5, weight: .medium)).foregroundStyle(Color.muted)
                .padding(.horizontal, 12).frame(minHeight: 48).contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("habits.existing")
    }

    private func canShift(from first: Date, offset: Int) -> Bool {
        let earliest = axis.calendarDate(read.value["earliest_week_start"].string) ?? first
        return offset < 0 ? first > earliest : first < current
    }

    private func shiftWeek(from first: Date, offset: Int) {
        if canShift(from: first, offset: offset) { pages.habitsWeek = axis.shift(first, by: offset) }
    }

    private func weekButton(_ first: Date, offset: Int) -> some View {
        let enabled = canShift(from: first, offset: offset)
        return Button { shiftWeek(from: first, offset: offset) } label: {
            Image(systemName: offset < 0 ? "chevron.left" : "chevron.right")
                .font(.system(size: 13, weight: .semibold))
                .foregroundStyle(enabled ? Color.ink : .muted.opacity(0.4))
                .frame(width: 36, height: 36).background(Color.card, in: Circle())
                .frame(width: 44, height: 44).contentShape(Rectangle())
        }
        .buttonStyle(.plain).disabled(!enabled)
        .accessibilityLabel(offset < 0 ? "Previous week" : "Next week")
    }

    private func navigation(_ first: Date) -> some View {
        HStack(spacing: 4) {
            weekButton(first, offset: -7)
            Button { pages.habitsWeek = nil } label: {
                Text(first == current ? "This week" :
                        "\(axis.routineDate(first)) – \(axis.routineDate(axis.shift(first, by: 6)))")
                    .font(.heading(15)).tracking(-0.15).foregroundStyle(Color.ink)
                    .frame(maxWidth: .infinity, minHeight: 36)
                    .background(Color.card, in: RoundedRectangle(cornerRadius: 12))
                    .frame(minHeight: 44).contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            weekButton(first, offset: 7)
        }
        .padding(.horizontal, 8).padding(.bottom, 10)
    }

    // Keep the seven dates and all subrows aligned. At larger text sizes,
    // move the name and total above the grid so the cells remain usable.
    private static let titleWidth: CGFloat = 89
    private static let totalWidth: CGFloat = 47

    private func dates(_ first: Date, stacked: Bool) -> some View {
        HStack(alignment: .bottom, spacing: 3) {
            if !stacked { Color.clear.frame(width: Self.titleWidth, height: 1) }
            ForEach(axis.week(first), id: \.self) { date in
                let today = axis.clock.dateKey(for: date) == read.value["today"].string
                VStack(spacing: 1) {
                    Text(date, format: .dateTime.weekday(.abbreviated))
                        .textCase(.uppercase).tracking(0.7)
                        .font(.timeboxBody(9, weight: .semibold))
                        .foregroundStyle(today ? Color.planned : .muted)
                    Text(date, format: .dateTime.day())
                        .font(.timeboxBody(13.5, weight: today ? .bold : .regular))
                        .foregroundStyle(today ? Color.planned : .ink)
                }
                .lineLimit(1).minimumScaleFactor(0.65)
                .frame(minWidth: 0, maxWidth: .infinity)
            }
            if !stacked {
                Text("WEEK").font(.timeboxBody(9, weight: .semibold)).tracking(0.7)
                    .foregroundStyle(Color.muted).frame(width: Self.totalWidth, alignment: .trailing)
            }
        }
        .environment(\.timeZone, axis.zone)
        .dynamicTypeSize(...DynamicTypeSize.xxLarge)
        .padding(.bottom, 6).background(Color.paper)
    }

    private func group(_ habit: JSON, stacked: Bool) -> some View {
        let id = habit["template_id"].int ?? 0
        let items = habit["items"].array
        let expanded = !items.isEmpty && (!closed.contains(id) || focus.id == id)
        let tracked = habit["tracked"] != false
        return VStack(alignment: .leading, spacing: 4) {
            if tracked && !stacked {
                HStack(spacing: 3) {
                    heading(habit, expanded: expanded, stacked: false).frame(width: Self.titleWidth)
                    cells(habit, stacked: false)
                    total(habit["total"]).frame(width: Self.totalWidth, alignment: .trailing)
                }
            } else {
                heading(habit, expanded: expanded, stacked: true)
                if tracked { HStack(spacing: 3) { cells(habit, stacked: true) } }
            }
            if expanded {
                VStack(spacing: 4) {
                    ForEach(items.indices, id: \.self) { index in
                        let item = items[index]
                        if stacked {
                            HStack {
                                itemName(item, template: id, stacked: true)
                                Spacer()
                                total(item["total"])
                            }
                            HStack(spacing: 3) { cells(habit, item: item, stacked: true) }
                        } else {
                            HStack(spacing: 3) {
                                itemName(item, template: id, stacked: false)
                                    .frame(width: Self.titleWidth, alignment: .leading)
                                cells(habit, item: item, stacked: false)
                                total(item["total"]).frame(width: Self.totalWidth, alignment: .trailing)
                            }
                        }
                    }
                }
                .overlay(alignment: .leading) {
                    if !stacked { Color.grid.frame(width: 2).padding(.leading, 4) }
                }
            }
        }
        .padding(.bottom, expanded || stacked ? 8 : 6)
    }

    private func itemName(_ item: JSON, template: Int, stacked: Bool) -> some View {
        Button { panel = .edit(template) } label: {
            Text(item["title"].string ?? "Item")
                .font(.timeboxBody(stacked ? 13 : 11)).foregroundStyle(Color.muted)
                .lineLimit(stacked ? nil : 1).padding(.leading, 12).frame(minHeight: 30)
        }
        .buttonStyle(.plain)
    }

    private func heading(_ habit: JSON, expanded: Bool, stacked: Bool) -> some View {
        let id = habit["template_id"].int ?? 0
        let tracked = habit["tracked"] != false
        return HStack(spacing: 0) {
            Button { panel = .edit(id) } label: {
                VStack(alignment: .leading, spacing: 2) {
                    Text(habit["title"].string ?? "Habit")
                        .font(.timeboxBody(13.5, weight: .medium)).foregroundStyle(tracked ? Color.ink : .muted)
                        .lineLimit(stacked ? nil : 2)
                    Text(cadence(habit, expanded: expanded))
                        .font(.timeboxBody(10)).foregroundStyle(Color.muted)
                        .lineLimit(stacked ? nil : 1)
                }
                .multilineTextAlignment(.leading)
                .frame(maxWidth: .infinity, minHeight: 40, alignment: .leading)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain).accessibilityHint("Edit recurring task and Habit tracking")
            if stacked && tracked { total(habit["total"]) }
            if !habit["items"].array.isEmpty {
                Button {
                    var ids = closed
                    if expanded { ids.insert(id) } else { ids.remove(id) }
                    collapsed = (try? JSONEncoder().encode(ids)) ?? Data()
                } label: {
                    Image(systemName: expanded ? "chevron.up" : "chevron.down")
                        .font(.system(size: 12, weight: .medium)).foregroundStyle(Color.muted)
                        .frame(width: stacked ? 44 : 24, height: 40)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityLabel(expanded ? "Hide Checklist Items" : "Show Checklist Items")
                .accessibilityValue(habit["title"].string ?? "")
            }
        }
    }

    private func cadence(_ habit: JSON, expanded: Bool) -> String {
        let interval = habit["interval"].int ?? 1
        let frequency = habit["frequency"].string ?? "daily"
        let unit = frequency == "daily" ? "day" : frequency == "weekly" ? "week" : "month"
        var text: String
        if habit["mode"] == "quota" {
            text = "\(habit["quota_count"].int ?? 0)× \(unit)"
        } else if frequency == "weekly" {
            let names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
            text = habit["weekdays"].array.compactMap(\.int).sorted().filter { names.indices.contains($0) }
                .map { names[$0] }.joined(separator: " · ")
            if interval > 1 { text += " · \(interval) wk" }
        } else if frequency == "monthly" {
            text = "Day \(habit["month_day"].int ?? 1)" + (interval > 1 ? " · \(interval) mo" : " monthly")
        } else {
            text = interval > 1 ? "Every \(interval) days" : "Daily"
        }
        let count = habit["items"].array.count
        if count > 0 && !expanded { text += count == 1 ? " · 1 item" : " · \(count) items" }
        if habit["tracked"] == false { text += " · routine not tracked" }
        return text
    }

    private func total(_ value: JSON) -> some View {
        let tone = value["tone"].string
        let month = axis.calendarDate(value["month"].string)
        let unit = month.map { "in " + axis.routineMonth($0) }
            ?? value["unit"].string ?? "days"
        let done = value["done"].int ?? 0
        let target = value["target"].int ?? 0
        return VStack(alignment: .trailing, spacing: 0) {
            Text("\(done)/\(target)").font(.timeboxBody(12, weight: tone == "met" ? .bold : .regular))
                .foregroundStyle(tone == "met" ? Color.actual : tone == "missed" ? .muted : .ink)
            Text(unit).font(.timeboxBody(9)).foregroundStyle(Color.muted)
        }
        .lineLimit(1).minimumScaleFactor(0.65)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("\(done) of \(target) \(unit)")
    }

    @ViewBuilder private func cells(_ series: JSON, item: JSON? = nil, stacked: Bool) -> some View {
        let row = item ?? series
        let days = row["days"].array
        let pending = model.pending
        ForEach(days.indices, id: \.self) { index in
            let day = days[index]
            let action = HabitAction(series: series, item: item, day: day)
            let remove = HabitAction(series: series, item: item, day: day, removeSession: true)
            let quota = series["mode"] == "quota" && item == nil
            let dailyTarget = quota && series["frequency"] == "daily"
                ? (day["target"].int ?? series["quota_count"].int) : nil
            let saving = action.map { pending.contains($0.path) } ?? false
            Button { record(series, item, day) } label: {
                HabitCell(day: day, dailyTarget: dailyTarget, pending: saving, height: stacked ? 44 : item == nil ? 40 : 30)
            }
            .buttonStyle(.plain)
            .disabled(action == nil)
            .overlay {
                if focus["id"] == series["template_id"], focus["date"] == day["date"],
                   focus["item_id"] == (item?["item_id"] ?? .null) {
                    RoundedRectangle(cornerRadius: 8).strokeBorder(Color.planned, lineWidth: 2)
                        .allowsHitTesting(false)
                }
            }
            .contextMenu {
                if quota, action != nil {
                    let count = day["count"].int ?? 0
                    Text(count == 1 ? "1 session" : "\(count) sessions")
                    Button("Add one session", systemImage: "plus") { record(series, item, day) }
                    Button("Remove one session", systemImage: "minus") { record(series, item, day, removing: true) }
                        .disabled(remove == nil)
                }
            }
            .accessibilityLabel(Self.cellLabel(row, day: day, dailyTarget: dailyTarget))
            .accessibilityValue(saving ? "Saving" : "")
            .accessibilityIdentifier(action?.path ?? "habits.ineligible")
            .accessibilityActions {
                if quota, remove != nil {
                    Button("Remove one session") { record(series, item, day, removing: true) }
                }
            }
        }
    }

    static func cellLabel(_ row: JSON, day: JSON, dailyTarget: Int?) -> String {
        let state = (day["state"].string ?? "").replacingOccurrences(of: "_", with: " ")
        let count = day["count"].int ?? 0
        let detail: String
        if let dailyTarget, ["missed", "met", "partial", "open"].contains(state) {
            detail = "\(state == "partial" ? "missed" : state), \(count) of \(dailyTarget)"
        } else {
            detail = switch state {
            case "count": count == 1 ? "1 session" : "\(count) sessions"
            case "empty": "no sessions"
            case "met": "done"
            default: state
            }
        }
        return "\(row["title"].string ?? ""), \(day["date"].string ?? ""), \(detail)"
    }

    private func load() async {
        await model.load(selection)
    }

    private func record(_ series: JSON, _ item: JSON?, _ day: JSON, removing: Bool = false) {
        guard let template = series["template_id"].int, let date = day["date"].string else { return }
        model.record(template, item: item?["item_id"].int, date: date, removing: removing, selection: selection)
    }
}

private struct HabitCell: View {
    let day: JSON
    let dailyTarget: Int?
    let pending: Bool
    let height: CGFloat
    @State private var slow = false

    var body: some View {
        let state = day["state"].string ?? ""
        let filled = state == "met" || state == "count"
        let shape = RoundedRectangle(cornerRadius: 10)
        let fill: Color = switch state {
        case "met", "count": .actual
        case "partial": .actual.opacity(0.3)
        case "missed", "empty": .card
        default: .clear
        }
        ZStack {
            shape.fill(fill)
            if let dailyTarget, ["missed", "met", "partial", "open"].contains(state) {
                Text("\(day["count"].int ?? 0)/\(dailyTarget)")
                    .font(.timeboxBody(11, weight: filled ? .bold : .medium))
                    .foregroundStyle(filled ? Color.onActual : state == "missed" ? .muted : .ink)
                    .lineLimit(1).minimumScaleFactor(0.5)
            } else {
                switch state {
                case "met":
                    Image(systemName: "checkmark").font(.system(size: 13, weight: .semibold)).foregroundStyle(Color.onActual)
                case "count":
                    Text(day["count"].int ?? 0, format: .number)
                        .font(.timeboxBody(14, weight: .bold)).foregroundStyle(Color.onActual)
                        .lineLimit(1).minimumScaleFactor(0.5)
                case "missed":
                    Image(systemName: "xmark").font(.system(size: 10, weight: .medium)).foregroundStyle(Color.muted)
                case "excused": Rectangle().fill(Color.grid).frame(width: 10, height: 1.5)
                case "not_due": Circle().fill(Color.grid).frame(width: 3, height: 3)
                default: EmptyView()
                }
            }
        }
        .frame(minWidth: 0, maxWidth: .infinity, minHeight: height, maxHeight: height)
        .overlay {
            if state == "open" { shape.strokeBorder(Color.planned, lineWidth: 1.5) }
            if state == "upcoming" { shape.strokeBorder(Color.grid, lineWidth: 1) }
        }
        .contentShape(Rectangle())
        .opacity(slow ? 0.6 : 1)
        .task(id: pending) {
            slow = false
            if pending {
                do { try await Task.sleep(for: .seconds(1)) } catch { return }
                slow = true
            }
        }
    }
}

private struct HabitPicker: View {
    let planner: PlannerStore
    let createHabit: () -> Void
    @Environment(\.dismiss) private var dismiss
    @Environment(\.dynamicTypeSize) private var typeSize
    @State private var read = RoutineRead()
    @State private var status = "active"
    @State private var busy = false
    @State private var message: String?

    var body: some View {
        let series = read.value.array.filter { $0["status"].string == status }
        let candidates = series.filter { row in
            row["track_as_habit"] != true || row["checklist_items"].array.contains { $0["track_as_habit"] != true }
        }
        VStack(alignment: .leading, spacing: 12) {
            Text("Track an existing task")
                .font(.heading(27, weight: .ultraLight)).tracking(-1.2).accessibilityAddTraits(.isHeader)
            Text("Choose a recurring task or checklist item. Past completions count.")
                .font(.timeboxBody(12)).foregroundStyle(Color.muted)
            Picker("Status", selection: $status) {
                Text("Active").tag("active")
                Text("Paused").tag("paused")
            }.pickerStyle(.segmented)
            RoutineReadStatus(read: read, retry: load)
            if let message { Text(message).foregroundStyle(Color.nowLine) }
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 0) {
                    if candidates.isEmpty, !read.value.isNull, !read.loading, read.problem == nil {
                        TimeboxEmptyState(icon: "checkmark",
                            title: series.isEmpty ? "No \(status) routines" : "Everything is already tracked",
                            detail: series.isEmpty ? "Create a new habit to start tracking it."
                                : "Every \(status) routine and checklist item is already a habit.") {
                            Button("Create habit", action: createHabit).buttonStyle(TimeboxPrimaryButton())
                        }
                    }
                    ForEach(candidates, id: \.id) { row in candidate(row) }
                    if !candidates.isEmpty {
                        Text("Tracking a whole series includes all its checklist items.")
                            .font(.timeboxBody(12)).foregroundStyle(Color.muted).padding(.top, 16)
                    }
                }
            }
            Button("Cancel") { dismiss() }
                .font(.timeboxBody(14, weight: .medium)).foregroundStyle(Color.muted)
                .frame(maxWidth: .infinity, minHeight: 44)
        }
        .padding(.horizontal, 20).padding(.top, 22)
        .background(Color.field.ignoresSafeArea())
        .foregroundStyle(Color.ink)
        .presentationDragIndicator(.visible)
        .presentationDetents(typeSize.isAccessibilitySize ? [.large] : [.medium, .large])
        .interactiveDismissDisabled(busy)
        .disabled(busy)
        .toolbar(.hidden, for: .navigationBar)
        .task(id: status) { message = nil; await load() }
    }

    @ViewBuilder private func candidate(_ row: JSON) -> some View {
        let title = row["title"].string ?? "Recurring task"
        let tracked = row["track_as_habit"] == true
        let items = row["checklist_items"].array
        Button {
            track(row, values: ["track_as_habit": true])
        } label: {
            HStack {
                VStack(alignment: .leading, spacing: 4) {
                    Text(title).font(.timeboxBody(13.5))
                    Text((row["cadence"].string ?? "") + (tracked ? " · tracked" : ""))
                        .font(.timeboxBody(12)).foregroundStyle(Color.muted)
                }
                Spacer()
                if !tracked { Image(systemName: "plus").foregroundStyle(Color.muted).accessibilityHidden(true) }
            }
            .padding(.vertical, 12).padding(.horizontal, 4).contentShape(Rectangle())
        }
        .buttonStyle(.plain).disabled(tracked)
        .accessibilityHint("Track this recurring task as a habit")
        ForEach(items.filter { $0["track_as_habit"] != true }, id: \.id) { item in
            Button {
                let ids = items.filter { $0["track_as_habit"] == true || $0.id == item.id }.map { $0["id"] }
                track(row, values: ["habit_checklist_item_ids": .array(ids)])
            } label: {
                HStack {
                    Text(item["title"].string ?? "Checklist item").font(.timeboxBody(12))
                    Spacer()
                    Image(systemName: "plus").font(.system(size: 14)).foregroundStyle(Color.muted).accessibilityHidden(true)
                }
                .padding(.leading, 20).padding(.trailing, 4).frame(minHeight: 44).contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityHint("Track this item from \(title) as a habit")
        }
    }

    private func load() async {
        await read.load(planner, "recurring-templates", query: [.init(name: "status", value: status)])
    }

    private func track(_ row: JSON, values: JSON) {
        busy = true
        Task {
            defer { busy = false }
            do {
                try await planner.request(.patch, "recurring-templates/\(row.id)", body: values)
                dismiss()
            } catch { message = DayIssue.explain(error) }
        }
    }
}
