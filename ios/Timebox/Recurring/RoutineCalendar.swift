import SwiftUI
import TimeboxCore

struct RoutineCalendar: View {
    let planner: PlannerStore
    let id: Int
    @Environment(\.openPlannerDay) private var openPlannerDay
    @State private var read = RoutineRead()
    @State private var requested: String?
    @State private var selected: Date?
    private var axis: DayAxis { DayAxis(clock: planner.clock) }
    private var month: Date { axis.calendarDate(read.value["month"].string) ?? axis.clock.now }

    var body: some View {
        List {
            RoutineReadStatus(read: read, retry: load)
            if read.value["has_dates"] == false {
                Text("No completed tasks yet").foregroundStyle(Color.muted)
                    .listRowBackground(Color.field)
            } else if !read.value.isNull {
                Section {
                    HStack {
                        move(-1, limit: "first_month")
                        Spacer()
                        Text(month, format: .dateTime.month(.wide).year())
                            .font(.timeboxBody(13.5, weight: .medium)).accessibilityAddTraits(.isHeader)
                        Spacer()
                        move(1, limit: "last_month")
                    }
                    .buttonStyle(.borderless)
                    grid
                    HStack {
                        Label("Completed", systemImage: "checkmark.circle.fill").foregroundStyle(Color.actual)
                        Spacer()
                        Label("Upcoming", systemImage: "circle.fill").foregroundStyle(Color.muted)
                    }.font(.timeboxBody(12))
                    if let selected {
                        Button { openPlannerDay(selected) } label: {
                            Label {
                                Text("Open Day · \(selected, format: .dateTime.month().day())")
                            } icon: { Image(systemName: "arrow.right.circle") }
                        }
                    }
                }
                .listRowBackground(Color.field)
                .listRowSeparator(.hidden)
                Section("Completions") {
                    let completed = read.value["completed"].array.filter { row in
                        guard let selected else { return true }
                        return row["date"].string == axis.clock.dateKey(for: selected)
                    }
                    if completed.isEmpty { Text("No completions").foregroundStyle(Color.muted) }
                    ForEach(completed, id: \.id) { task in
                        NavigationLink {
                            RecurringOccurrenceView(planner: planner, task: task)
                        } label: {
                            LabeledContent(task["title"].string ?? "Task", value: task["date"].string ?? "")
                        }
                    }
                }
                .listRowBackground(Color.field)
            }
        }
        .font(.timeboxBody(13.5))
        .listStyle(.plain).scrollContentBackground(.hidden)
        .background(Color.field.ignoresSafeArea())
        .environment(\.timeZone, axis.zone)
        .navigationTitle("Calendar").navigationBarTitleDisplayMode(.inline)
        .task(id: (requested ?? "") + String(planner.revision)) { await load() }
    }

    private func move(_ direction: Int, limit: String) -> some View {
        Button(direction < 0 ? "Previous month" : "Next month", systemImage: direction < 0 ? "chevron.left" : "chevron.right") {
            if let target = axis.calendar.date(byAdding: .month, value: direction, to: month) {
                selected = nil
                requested = axis.clock.dateKey(for: target)
            }
        }
        .labelStyle(.iconOnly)
        .frame(width: 44, height: 44)
        .disabled(read.loading || read.value[limit] == read.value["month"])
    }

    private var grid: some View {
        let count = axis.calendar.range(of: .day, in: .month, for: month)?.count ?? 0
        let offset = (axis.calendar.component(.weekday, from: month) + 5) % 7
        let upcoming = Set(read.value["upcoming"].array.compactMap(\.string))
        let completions = Dictionary(grouping: read.value["completed"].array, by: { $0["date"].string ?? "" })
        return LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 0), count: 7), spacing: 4) {
            ForEach(axis.week(month), id: \.self) { date in
                Text(date, format: .dateTime.weekday(.narrow)).font(.timeboxBody(13.5)).foregroundStyle(Color.muted)
            }
            ForEach((-offset)..<0, id: \.self) { _ in Color.clear.frame(height: 44) }
            ForEach(0..<count, id: \.self) { i in
                let date = axis.shift(month, by: i)
                let key = axis.clock.dateKey(for: date)
                day(date, number: i + 1, key: key, count: completions[key]?.count ?? 0,
                    upcoming: upcoming.contains(key))
            }
        }
    }

    private func day(_ date: Date, number: Int, key: String, count: Int, upcoming: Bool) -> some View {
        let today = read.value["today"].string == key
        let label = [key, today ? "today" : nil, count > 0 ? "\(count) completed" : nil, upcoming ? "upcoming" : nil]
            .compactMap { $0 }.joined(separator: ", ")
        return Button { selected = selected == date ? nil : date } label: {
            VStack(spacing: 0) {
                Text(number, format: .number).font(.timeboxBody(13.5))
                if count > 1 || upcoming {
                    Text(count > 1 ? "×\(count)" : "•").font(.timeboxBody(12))
                }
            }
            .lineLimit(1).minimumScaleFactor(0.6)
            .dynamicTypeSize(...DynamicTypeSize.xxLarge)
            .foregroundStyle(count > 0 ? Color.onActual : .ink)
            .frame(maxWidth: 44, minHeight: 44)
            .background(count > 0 ? Color.actual : .clear, in: Circle())
            .overlay {
                if selected == date { Circle().strokeBorder(Color.ink, lineWidth: 2) }
                else if today { Circle().strokeBorder(Color.muted, lineWidth: 1) }
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.borderless)
        .accessibilityLabel(label)
        .accessibilityAddTraits(selected == date ? .isSelected : [])
    }

    private func load() async {
        await read.load(planner, "recurring-templates/\(id)/calendar",
                        query: requested.map { [.init(name: "month", value: $0)] } ?? [])
    }
}
