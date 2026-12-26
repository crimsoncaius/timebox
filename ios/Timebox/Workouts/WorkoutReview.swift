import Foundation
import TimeboxCore

/// The exact saved version a person reviews before retrying a held change.
/// A later sync never replaces `seen`, so Retry approves only what was on screen.
struct WorkoutReview: Identifiable {
    struct Row: Identifiable, Equatable {
        let label: String
        let latest: String
        let pending: String
        var id: String { label }
    }

    let change: WorkoutChange
    let seen: WorkoutSnapshot
    var id: String { change.id }
    private var command: JSON { change.command }
    private var session: WorkoutSession? { command["workout"].string.flatMap(seen.workout) }
    private var exercise: WorkoutExercise? { session?.exercises.first { $0.id == command["exercise"].string } }

    var canRetry: Bool { seen.enabled || change.action == "configure" }

    func outdated(by latest: WorkoutSnapshot) -> Bool {
        var reviewed = change
        reviewed.baseline = seen.guardFor(command)
        return seen.enabled != latest.enabled || !reviewed.matches(latest.guardFor(command))
    }

    /// The work the person saw when they confirmed a deletion. Older queued discards kept only exercises.
    private var before: WorkoutSession? {
        guard change.action == "discard", case .object = change.baseline else { return nil }
        return WorkoutSession(fields: change.baseline)
    }

    var target: String? {
        guard let known = session ?? before else { return nil }
        let name = command["exercise"].string.map { seen.definition($0).name }
        let date = known.fields["start"].isNull ? nil : seen.recordDate(known.fields["start"])
        return [name, known.name, date].compactMap { $0 }.joined(separator: " · ")
    }

    var notice: String? {
        if !canRetry { return "Enable Workouts to see the latest saved version." }
        if !command["workout"].isNull && session == nil { return "This workout is no longer available." }
        return nil
    }

    var overwritten: String? {
        if rows.isEmpty { return nil }
        let labels = rows.filter { $0.latest != $0.pending }.map(\.label)
        return labels.isEmpty ? "Both versions match." : "Retry will overwrite: \(labels.joined(separator: ", "))."
    }

    var contents: [WorkoutContents] {
        if change.action == "discard", let session { return seen.contents(of: session, before: before) }
        if change.action == "remove", let exercise {
            return [seen.contents(of: exercise, before: change.baseline.array.first.map(WorkoutExercise.init), compared: true)]
        }
        return []
    }

    var effect: String {
        let name = command["name"].string ?? "Workout"
        func exerciseName(_ id: JSON) -> String { seen.definition(id.string ?? "").name }
        switch change.action {
        case "discard":
            return command["delete_time"].bool == true
                ? "Discard and delete time. Retrying will delete this workout and permanently delete its recorded time."
                : "Discard and keep time. Retrying will delete this workout. Its recorded time will stay in Day."
        case "remove":
            return "Retrying will remove \(exerciseName(command["exercise"])) with all its sets and notes from this workout."
        case "delete": return "Retrying will delete this set."
        case "start":
            return (seen.current == nil ? "Retrying will start " : "Retrying will switch the Current Activity to ") + name + "."
        case "historical":
            return "Retrying will log \(name), \(seen.recordDate(command["start"])) – \(seen.recordDate(command["end"]))."
        case "finish": return "Retrying will finish this workout."
        case "log":
            let mode = seen.definition(command["exercise"].string ?? "").mode
            let sets = command["sets"].array.map { WorkoutSet(fields: $0).reviewDetails(for: mode) }
            return "Retrying will add \(sets.joined(separator: "; "))."
        case "add":
            let ids = command["exercises"].array.isEmpty ? [command["exercise"]] : command["exercises"].array
            return "Retrying will add \(ids.map(exerciseName).joined(separator: ", "))."
        case "create": return "Retrying will create the exercise \(command["custom"]["name"].string ?? "")."
        case "merge":
            let other = command["other"].string.flatMap(seen.workout)
            let label = other.map { "\($0.name), \(seen.recordDate($0.fields["start"]))" } ?? "another workout"
            return "Retrying will merge this workout with \(label)."
        case "relink":
            return command["restore_type"].bool == true ? "Retrying will restore the linked Task Type."
                : "Retrying will attach the chosen recorded time to this workout."
        default: return "Retrying will replace the latest saved values with your change."
        }
    }

    /// Every field the change replaces beside the latest saved value.
    var rows: [Row] {
        // A disabled snapshot omits workouts, so it cannot show whether an entry still exists.
        guard canRetry else { return [] }
        switch change.action {
        case "edit", "delete":
            let mode = seen.definition(command["exercise"].string ?? "").mode
            let saved = exercise?.sets.first { $0.id == command["set_id"].string }
            let pending = change.action == "edit" ? command["sets"].array.first.map(WorkoutSet.init) : nil
            func row(_ label: String, _ value: (WorkoutSet) -> String) -> Row {
                Row(label: label, latest: saved.map(value) ?? "Set removed", pending: pending.map(value) ?? "Delete set")
            }
            return [
                row("Set") { $0.reviewMeasurement(for: mode) },
                row("Set type") { $0.fields["kind"].string ?? "working" },
                row("Completed") { Self.yesNo($0.fields["done"].bool ?? true) },
                row("Set notes") { Self.text($0.fields["notes"]) }
            ]
        case "update":
            let updatesExercise = !command["exercise"].isNull
            guard let session, !updatesExercise || exercise != nil else { return [] }
            var result: [Row] = []
            if let name = command["name"].string { result.append(Row(label: "Workout name", latest: session.name, pending: name)) }
            if !command["notes"].isNull {
                result.append(Row(label: updatesExercise ? "Exercise notes" : "Workout notes",
                                  latest: Self.text(updatesExercise ? exercise?.fields["notes"] ?? .null : session.fields["notes"]),
                                  pending: Self.text(command["notes"])))
            }
            if let partial = command["partial"].bool {
                result.append(Row(label: "Partial workout", latest: Self.yesNo(session.partial), pending: Self.yesNo(partial)))
            }
            return result
        case "move":
            guard let index = session?.exercises.firstIndex(where: { $0.id == command["exercise"].string }),
                  let position = command["position"].int else { return [] }
            return [Row(label: "Position", latest: String(index + 1), pending: String(position + 1))]
        case "configure":
            let patch = command["settings"]
            var result: [Row] = []
            if let enabled = patch["enabled"].bool {
                result.append(Row(label: "Workouts enabled", latest: Self.yesNo(seen.enabled), pending: Self.yesNo(enabled)))
            }
            if let type = patch["create_type"].string {
                result.append(Row(label: "Task Type", latest: setting("task_type_ids", seen.settings), pending: type))
            }
            return result + Self.settingLabels.filter { patch.object[$0.0] != nil }.map { key, label in
                Row(label: label, latest: setting(key, seen.settings), pending: setting(key, patch))
            }
        default: return []
        }
    }

    private static let settingLabels = [
        ("task_type_ids", "Linked Task Types"), ("unit", "Weight unit"), ("names", "Workout shortcuts"),
        ("rest_seconds", "Rest (seconds)"), ("auto_rest", "Start rest after a set"),
        ("rest_overrides", "Exercise rest overrides"), ("increment", "Weight increment"), ("habit_id", "Habit"),
        ("habit_minutes", "Minimum workout minutes"), ("habit_time_only", "Count workouts without sets")
    ]

    private func setting(_ key: String, _ settings: JSON) -> String {
        func named(_ choices: JSON, _ id: Int) -> String {
            choices.array.first { $0.id == id }?["name"].string ?? "#\(id)"
        }
        func listed(_ values: [String]) -> String { values.isEmpty ? "None" : values.joined(separator: ", ") }
        let value = settings[key]
        switch key {
        case "task_type_ids": return listed(value.array.compactMap(\.int).map { named(seen.fields["types"], $0) })
        case "names": return listed(value.array.compactMap(\.string))
        case "rest_overrides":
            return listed(value.object.sorted { $0.key < $1.key }.map { "\(seen.definition($0.key).name) \($0.value.int ?? 0) s" })
        case "habit_id": return value.int.map { named(seen.fields["habits"], $0) } ?? "No Habit"
        default:
            if let flag = value.bool { return Self.yesNo(flag) }
            return value.string ?? value.double.map { $0.formatted(.number.precision(.fractionLength(0...3))) } ?? "None"
        }
    }

    private static func yesNo(_ value: Bool) -> String { value ? "Yes" : "No" }
    private static func text(_ value: JSON) -> String {
        let text = (value.string ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        return text.isEmpty ? "None" : text
    }
}

/// One group of work that a deletion removes, ready to show or compare.
struct WorkoutContents: Identifiable, Equatable {
    let id: String
    let title: String
    let lines: [String]
}

extension WorkoutSet {
    func reviewMeasurement(for mode: WorkoutMode) -> String {
        var normalized = self
        if let weight = fields["weight"].string.flatMap({ Decimal(string: $0, locale: Locale(identifier: "en_US_POSIX")) }) {
            normalized.fields["weight"] = .string("\(weight)")
        }
        return normalized.measurement(for: mode)
    }

    func reviewDetails(for mode: WorkoutMode) -> String {
        let notes = (fields["notes"].string ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        return [reviewMeasurement(for: mode), fields["kind"].string ?? "working",
                fields["done"].bool ?? true ? "Completed" : "Not completed", notes.isEmpty ? "" : "Notes: \(notes)"]
            .filter { !$0.isEmpty }.joined(separator: " · ")
    }
}

extension WorkoutSnapshot {
    func recordDate(_ value: JSON) -> String {
        guard let date = TrackingTime.parse(value) else { return "now" }
        return WorkoutDates(calendar: calendar).format(date, .dateTime.day().month().year().hour().minute())
    }

    /// `compared` flags work that is new or changed since `before`, the version originally confirmed.
    func contents(of exercise: WorkoutExercise, before: WorkoutExercise? = nil, compared: Bool = false) -> WorkoutContents {
        let mode = definition(exercise.id).mode
        let previous = before?.sets ?? []
        var lines: [String] = []
        let notesChanged = compared && !WorkoutChange.sameNotes(exercise.fields["notes"], before?.fields["notes"] ?? .null)
        if !exercise.notes.isEmpty || notesChanged {
            lines.append((notesChanged ? "Changed · " : "") + "Notes: \(exercise.notes.isEmpty ? "None" : exercise.notes)")
        }
        if exercise.sets.isEmpty { lines.append("No sets") }
        for (index, set) in exercise.sets.enumerated() {
            let earlier = previous.first { $0.id == set.id }
            let flag = !compared ? "" : earlier.map { WorkoutChange.sameSet(set.fields, $0.fields) ? "" : "Changed · " } ?? "New · "
            lines.append("\(index + 1). \(flag)\(set.reviewDetails(for: mode))")
        }
        lines += previous.filter { old in !exercise.sets.contains { $0.id == old.id } }
            .map { "Already removed · \($0.reviewDetails(for: mode))" }
        return WorkoutContents(id: exercise.id, title: (compared && before == nil ? "New · " : "") + definition(exercise.id).name, lines: lines)
    }

    func contents(of session: WorkoutSession, before: WorkoutSession? = nil, now: Date = .now) -> [WorkoutContents] {
        func flag(_ same: (WorkoutSession) -> Bool) -> String { before.map { same($0) ? "" : "Changed · " } ?? "" }
        let status = session.active ? "Active" : session.detached ? "Disconnected" : "Finished"
        var lines = [
            flag { $0.fields["status"] == session.fields["status"] && $0.partial == session.partial } + status
                + (session.partial ? " · Partial" : ""),
            flag { WorkoutChange.sameIntervals(session.fields, $0.fields) }
                + "Recorded time: \(TrackingLabel.runningTime(session.elapsed(at: now)))"
        ]
        lines += session.intervals.map { "\(recordDate($0["start"])) – \(recordDate($0["end"]))" }
        let notes = session.fields["notes"].string ?? ""
        if !notes.isEmpty || before?.fields["notes"].string?.isEmpty == false {
            lines.append(flag { WorkoutChange.sameNotes(session.fields["notes"], $0.fields["notes"]) } + "Notes: \(notes.isEmpty ? "None" : notes)")
        }
        if session.exercises.isEmpty { lines.append("No exercises") }
        lines += (before?.exercises ?? []).filter { old in !session.exercises.contains { $0.id == old.id } }
            .map { "Already removed · \(definition($0.id).name)" }
        let title = flag { $0.name == session.name } + session.name
        return [WorkoutContents(id: "workout", title: title, lines: lines)] + session.exercises.map { exercise in
            contents(of: exercise, before: before?.exercises.first { $0.id == exercise.id }, compared: before != nil)
        }
    }
}
