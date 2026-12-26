import SwiftUI

enum Destination: String, CaseIterable, Codable, Identifiable {
    case day, battlePlan, calendar, trends, appActivity, habits, workouts, recurring, goals, conversation, history, types, settings

    var id: String { rawValue }

    var title: String {
        switch self {
        case .day: "Day"
        case .battlePlan: "Tasks"
        case .calendar: "Calendar"
        case .trends: "Trends"
        case .appActivity: "App Activity"
        case .habits: "Habits"
        case .workouts: "Workouts"
        case .recurring: "Recurring Tasks"
        case .goals: "Time Goals"
        case .conversation: "Conversation"
        case .history: "Change History"
        case .types: "Task Types"
        case .settings: "Settings"
        }
    }

    var icon: String {
        switch self {
        case .day: "calendar.day.timeline.left"
        case .battlePlan: "checklist"
        case .calendar: "calendar"
        case .trends: "chart.xyaxis.line"
        case .appActivity: "iphone"
        case .habits: "checkmark.circle"
        case .workouts: "dumbbell"
        case .recurring: "repeat"
        case .goals: "flag"
        case .conversation: "bubble.left.and.bubble.right"
        case .history: "clock.arrow.circlepath"
        case .types: "tag"
        case .settings: "gearshape"
        }
    }
}

struct ShortcutLayout: Codable, Equatable {
    enum Group: String, CaseIterable { case pinned, more, hidden }

    enum Row: Hashable {
        case header(Group), destination(Destination), empty(Group)
    }

    func items(_ group: Group) -> [Destination] {
        switch group {
        case .pinned: pinned
        case .more: more
        case .hidden: hidden
        }
    }

    var rows: [Row] {
        Group.allCases.flatMap { group -> [Row] in
            let list = items(group)
            return [.header(group)] + (list.isEmpty ? [.empty(group)] : list.map(Row.destination))
        }
    }

    // One List lets the native reorder handle cross a section boundary.
    mutating func drop(from offsets: IndexSet, to target: Int) {
        let all = rows
        guard offsets.count == 1, let from = offsets.first, all.indices.contains(from),
              case .destination(let item) = all[from], target != from, target != from + 1 else { return }
        var section = Group.pinned
        var index = 0
        for (position, row) in all.prefix(target).enumerated() where position != from {
            switch row {
            case .header(let group): section = group; index = 0
            case .destination: index += 1
            case .empty: break
            }
        }
        // Moving a pin promotes the first More row, so later rows shift up.
        if section == .more, pinned.contains(item) { index = max(0, index - 1) }
        move(item, to: section, at: index)
    }

    static let pinLimit = 3
    private(set) var pinned: [Destination]
    private(set) var more: [Destination]
    private(set) var hidden: [Destination]

    init() {
        let defaults: [Destination] = [.day, .battlePlan, .calendar]
        pinned = defaults
        more = Destination.allCases.filter { $0 != .settings && $0 != .workouts && !defaults.contains($0) }
        hidden = []
    }

    init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        // Older layouts allowed fewer than three visible destinations.
        var assigned: Set<Destination> = [.settings]
        func unique(_ key: CodingKeys) throws -> [Destination] {
            try container.decode([String].self, forKey: key)
                .compactMap(Destination.init(rawValue:))
                .filter { assigned.insert($0).inserted }
        }
        let pins = try unique(.pinned)
        pinned = Array(pins.prefix(Self.pinLimit))
        hidden = try unique(.hidden)
        more = Array(pins.dropFirst(Self.pinLimit)) + (try unique(.more))
        // Existing shortcut layouts keep their order. Introduce the new page beside Trends.
        if let index = more.firstIndex(of: .trends), assigned.insert(.appActivity).inserted {
            more.insert(.appActivity, at: index + 1)
        }
        more += Destination.allCases.filter { $0 != .workouts && !assigned.contains($0) }
        while pinned.count < Self.pinLimit {
            pinned.append(more.isEmpty ? hidden.removeFirst() : more.removeFirst())
        }
    }

    func workoutsEnabled(_ enabled: Bool) -> Self {
        var updated = self
        if enabled {
            if !(pinned + more + hidden).contains(.workouts) {
                let index = more.firstIndex(of: .habits).map { $0 + 1 } ?? more.count
                updated.more.insert(.workouts, at: index)
            }
        } else {
            updated.pinned.removeAll { $0 == .workouts }
            updated.more.removeAll { $0 == .workouts }
            updated.hidden.removeAll { $0 == .workouts }
            while updated.pinned.count < Self.pinLimit {
                updated.pinned.append(updated.more.isEmpty ? updated.hidden.removeFirst() : updated.more.removeFirst())
            }
        }
        return updated
    }

    func preservingWorkoutShortcut(from previous: Self) -> Self {
        var updated = self
        for group in Group.allCases {
            if let index = previous.items(group).firstIndex(of: .workouts) {
                updated.move(.workouts, to: group, at: index)
                break
            }
        }
        // With More empty, a hidden destination stands in for the disabled Workouts pin.
        // Hide it again unless the user moved it or restored defaults.
        if previous.pinned.contains(.workouts), let substitute = previous.workoutsEnabled(false).pinned.last,
           previous.hidden.contains(substitute), pinned.last == substitute, self != Self() {
            updated.move(substitute, to: .hidden)
        }
        return updated
    }

    mutating func move(_ destination: Destination, to group: Group, at index: Int = 0) {
        guard destination != .settings else { return }
        if group != .pinned && pinned.contains(destination) {
            guard !more.isEmpty else { return }
            pinned.append(more.removeFirst())
        }
        pinned.removeAll { $0 == destination }
        more.removeAll { $0 == destination }
        hidden.removeAll { $0 == destination }
        switch group {
        case .pinned:
            pinned.insert(destination, at: min(index, pinned.count, Self.pinLimit - 1))
            if pinned.count > Self.pinLimit {
                more.insert(pinned.removeLast(), at: 0)
            }
        case .more:
            more.insert(destination, at: min(index, more.count))
        case .hidden:
            hidden.insert(destination, at: min(index, hidden.count))
        }
    }

    mutating func reorder(_ group: Group, from offsets: IndexSet, to index: Int) {
        switch group {
        case .pinned: pinned.move(fromOffsets: offsets, toOffset: index)
        case .more: more.move(fromOffsets: offsets, toOffset: index)
        case .hidden: hidden.move(fromOffsets: offsets, toOffset: index)
        }
    }
}
