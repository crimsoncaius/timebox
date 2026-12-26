import Foundation
import TimeboxCore

/// An open settings form. `seen` holds the saved value each field was edited from.
/// Submitting against it keeps a newer choice from another device for review.
struct WorkoutSettingsDraft {
    static let restRange = 0...86_400
    static let habitRange = 0...1_440

    private(set) var seen: JSON
    var create: Bool
    var types: [Int]
    var unit: String
    var names: String
    var increment: String
    var rest: String
    var autoRest: Bool
    var overrides: [String: String]
    var habit: Int?
    var habitMinutes: String
    var habitTimeOnly: Bool

    init(_ settings: JSON) {
        seen = settings
        types = settings["task_type_ids"].array.compactMap(\.int)
        create = types.isEmpty
        unit = settings["unit"].string ?? "kg"
        names = settings["names"].array.compactMap(\.string).joined(separator: ", ")
        increment = (settings["increment"].double ?? 2.5)
            .formatted(.number.grouping(.never).locale(Locale(identifier: "en_US_POSIX")))
        rest = String(settings["rest_seconds"].int ?? 90)
        autoRest = settings["auto_rest"].bool ?? false
        overrides = settings["rest_overrides"].object.compactMapValues { $0.int.map { String($0) } }
        habit = settings["habit_id"].int
        habitMinutes = String(settings["habit_minutes"].int ?? 20)
        habitTimeOnly = settings["habit_time_only"].bool ?? true
    }

    /// Shows newer saved values in untouched fields. Edited fields keep both the draft and the value it started from.
    mutating func follow(_ latest: JSON) {
        guard !latest.isNull, latest != seen else { return }
        if seen.isNull { self = Self(latest); return }
        let opened = Self(seen)
        let next = Self(latest)
        func update<Value: Equatable>(_ key: String?, _ field: WritableKeyPath<Self, Value>, in draft: inout Self) {
            guard draft[keyPath: field] == opened[keyPath: field] else { return }
            draft[keyPath: field] = next[keyPath: field]
            if let key { draft.seen[key] = latest[key] }
        }
        update(nil, \.create, in: &self)
        update("task_type_ids", \.types, in: &self)
        update("unit", \.unit, in: &self)
        update("names", \.names, in: &self)
        update("increment", \.increment, in: &self)
        update("rest_seconds", \.rest, in: &self)
        update("auto_rest", \.autoRest, in: &self)
        update("rest_overrides", \.overrides, in: &self)
        update("habit_id", \.habit, in: &self)
        update("habit_minutes", \.habitMinutes, in: &self)
        update("habit_time_only", \.habitTimeOnly, in: &self)
    }

    static func number(_ text: String, in range: ClosedRange<Int>) -> Int? {
        Int(text).flatMap { range.contains($0) ? $0 : nil }
    }

    /// The value one tap away, stopping at the ends of the range. Nil disables that direction.
    static func stepped(_ text: String, by step: Int, in range: ClosedRange<Int>) -> String? {
        guard let value = number(text, in: range) else { return nil }
        let next = min(max(value + step, range.lowerBound), range.upperBound)
        return next == value ? nil : String(next)
    }

    private var shortcuts: [String] {
        names.split(separator: ",").map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }.filter { !$0.isEmpty }
    }
    private var parsedIncrement: Double? {
        Double(increment.replacingOccurrences(of: ",", with: ".")).flatMap { $0 > 0 && $0 <= 10_000 ? $0 : nil }
    }

    var enableAllowed: Bool { create || !types.isEmpty }
    var valid: Bool {
        !types.isEmpty && parsedIncrement != nil && Self.number(rest, in: Self.restRange) != nil &&
            overrides.values.allSatisfy { Self.number($0, in: Self.restRange) != nil } &&
            (habit == nil || Self.number(habitMinutes, in: Self.habitRange) != nil) &&
            shortcuts.count <= 50 && shortcuts.allSatisfy { $0.unicodeScalars.count <= 100 }
    }

    private var values: [String: JSON] {
        var values: [String: JSON] = [
            "task_type_ids": .array(types.map(JSON.int)), "unit": .string(unit),
            "names": .array(shortcuts.map(JSON.string)), "auto_rest": .bool(autoRest),
            "rest_overrides": .object(overrides.compactMapValues { Self.number($0, in: Self.restRange).map(JSON.int) }),
            "habit_id": habit.map(JSON.int) ?? .null, "habit_time_only": .bool(habitTimeOnly)
        ]
        // The server's whole numbers decode as integers, so match them to avoid a false conflict.
        values["increment"] = parsedIncrement.map { value in Int(exactly: value).map(JSON.int) ?? .double(value) }
        values["rest_seconds"] = Self.number(rest, in: Self.restRange).map(JSON.int)
        values["habit_minutes"] = Self.number(habitMinutes, in: Self.habitRange).map(JSON.int)
        return values
    }

    var changes: JSON {
        let opened = Self(seen).values
        return .object(values.filter { opened[$0.key] != $0.value })
    }

    var enabling: JSON {
        var settings: JSON = ["enabled": true, "unit": .string(unit)]
        if create { settings["create_type"] = "exercise/gym" }
        else { settings["task_type_ids"] = .array(types.map(JSON.int)) }
        return settings
    }

    func baseline(_ snapshot: WorkoutSnapshot) -> WorkoutSnapshot {
        var snapshot = snapshot
        snapshot.fields["settings"] = seen
        return snapshot
    }
}
