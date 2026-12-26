import AudioToolbox
import Foundation
import Observation
import TimeboxCore
import UserNotifications

struct WorkoutRest: Codable, Equatable {
    let workout: String
    var deadline: Date
}

struct WorkoutJournal: Codable {
    var confirmed: JSON?
    var pending: [WorkoutChange] = []
    var rest: WorkoutRest?
    var lastSet: JSON?

    var snapshot: WorkoutSnapshot {
        var current = WorkoutSnapshot(fields: confirmed ?? .null)
        for change in pending {
            guard change.rejection == nil, current.enabled || change.enablesWorkouts else { break }
            current.project(change.command)
        }
        return current
    }
}

@MainActor @Observable
final class WorkoutStore {
    private let storage: AccountStorage
    private let account: ActiveAccount
    private let tracking: TrackingStore
    private var journal = WorkoutJournal()
    private var syncTask: Task<Void, Never>?
    private var restTask: Task<Void, Never>?
    private var recovered = false
    private var closed = false
    private var reload = false
    private(set) var issue: String?
    var linkedRequest: String?
    var rest: WorkoutRest? { journal.rest }
    var lastSet: JSON? { journal.lastSet }
    private(set) var snapshot = WorkoutSnapshot(fields: .null)
    var loaded: Bool { journal.confirmed != nil }
    var pending: [WorkoutChange] { journal.pending }
    var syncing: Bool { syncTask != nil }
    var notificationID: String { "workout-rest-\(account.id)" }

    init(account: ActiveAccount, storage: AccountStorage, tracking: TrackingStore) {
        self.account = account
        self.storage = storage
        self.tracking = tracking
    }

    private func recover() throws {
        guard !recovered else { return }
        if let data = try storage.read("workouts-v2") {
            journal = try JSONDecoder().decode(WorkoutJournal.self, from: data)
            snapshot = journal.snapshot
        } else if let data = try storage.read("gym-command-v1") {
            let command = try JSONDecoder().decode(JSON.self, from: data)
            try save(WorkoutJournal(pending: [WorkoutChange(command: command, baseline: .null)]))
        }
        recovered = true
        scheduleRest()
    }

    private func save(_ next: WorkoutJournal) throws {
        guard !closed else { throw CancellationError() }
        try storage.write(JSONEncoder().encode(next), for: "workouts-v2")
        journal = next
        snapshot = next.snapshot
    }

    func request(_ id: String) { linkedRequest = id }

    /// Pass the snapshot a person confirmed in `seen` when the screen could have gone stale since.
    @discardableResult
    func submit(_ fields: JSON, id: String = UUID().uuidString.lowercased(), at: Date = .now,
                seen: WorkoutSnapshot? = nil) -> String? {
        do {
            try recover()
            guard loaded, !closed else { return nil }
            var next = journal
            var command = fields
            command["operation_id"] = .string(id)
            command["at"] = at.workoutTimestamp
            if command["action"] == "log", command["sets"].array.contains(where: { $0["id"].isNull }) {
                command["sets"] = .array(command["sets"].array.map { proposed in
                    var entry = proposed
                    if entry["id"].isNull { entry["id"] = .string(UUID().uuidString.lowercased()) }
                    return entry
                })
            }
            let source = WorkoutSnapshot(fields: next.confirmed ?? .null)
            let enabling = command["action"] == "configure" && command["settings"]["enabled"] == true
            let first = next.pending.first
            let unblocksSync = enabling && !source.enabled &&
                (first?.enablesWorkouts != true || first?.rejection != nil)
            // An open set editor holds the version it loaded. A sync since then is a conflict to review.
            let expected = command["expected_set"]
            let baseline = expected.isNull ? (seen ?? (unblocksSync ? source : snapshot)).guardFor(command) : expected
            let change = WorkoutChange(command: command, baseline: baseline)
            if unblocksSync { next.pending.insert(change, at: 0) }
            else { next.pending.append(change) }
            if command["action"] == "log",
               let workout = command["workout"].string, let set = command["sets"].array.last,
               set["done"].bool != false, let setID = set["id"].string {
                next.lastSet = ["workout": .string(workout), "exercise": command["exercise"], "set_id": .string(setID)]
                if snapshot.settings["auto_rest"].bool == true, snapshot.workout(workout)?.active == true {
                    let duration = restDuration(for: command["exercise"].string)
                    next.rest = WorkoutRest(workout: workout, deadline: at.addingTimeInterval(Double(duration)))
                }
            }
            if command["action"] == "finish" || command["action"] == "discard" {
                if next.rest?.workout == command["workout"].string { next.rest = nil }
            }
            if command["action"] == "configure" && command["settings"]["enabled"].bool == false {
                next.rest = nil
            }
            try save(next)
            scheduleRest()
            schedule()
            return id
        } catch {
            issue = message(error)
            return nil
        }
    }

    func review(_ change: WorkoutChange) -> WorkoutReview? {
        journal.confirmed.map { WorkoutReview(change: change, seen: WorkoutSnapshot(fields: $0)) }
    }

    func outdated(_ review: WorkoutReview) -> Bool {
        review.outdated(by: WorkoutSnapshot(fields: journal.confirmed ?? .null))
    }

    /// Sends the change only while the saved work still matches the reviewed version. Otherwise it is held again.
    func retry(_ review: WorkoutReview) {
        guard let first = journal.pending.first, first.id == review.id, first.rejection != nil else { return }
        do {
            var next = journal
            let source = review.seen
            var updated = next.pending[0]
            updated.rejection = nil
            updated.baseline = source.guardFor(updated.command)
            var fields = updated.command.object
            fields.removeValue(forKey: "revision")
            // A reviewed deletion is newer than the Day correction that held it.
            if updated.action == "discard", fields["delete_time"] == true {
                fields["at"] = Date.now.workoutTimestamp
            }
            if fields["expected_set"] != nil { fields["expected_set"] = updated.baseline }
            if updated.action == "start", fields["expected_current"] != nil {
                fields["expected_current"] = source.fields["current"]
            }
            updated.command = .object(fields)
            next.pending[0] = updated
            try save(next)
            schedule()
        } catch { issue = message(error) }
    }

    func discard(_ change: WorkoutChange) {
        guard journal.pending.first?.id == change.id, change.rejection != nil else { return }
        do {
            var next = journal
            next.pending.removeFirst()
            if change.command["sets"].array.contains(where: { $0["id"] == next.lastSet?["set_id"] }) {
                next.lastSet = nil
                if next.rest?.workout == change.command["workout"].string { next.rest = nil }
            }
            try save(next)
            scheduleRest()
            schedule()
        } catch { issue = message(error) }
    }

    func undoSet(in workout: String) {
        guard let last = journal.lastSet, last["workout"].string == workout else { return }
        let exercise = snapshot.workout(workout)?.exercises.first { $0.id == last["exercise"].string }
        guard let set = exercise?.sets.first(where: { $0.id == last["set_id"].string }) else { return }
        if submit(["action": "delete", "workout": last["workout"], "exercise": last["exercise"],
                   "set_id": last["set_id"], "expected_set": set.fields]) != nil {
            var next = journal
            next.lastSet = nil
            if next.rest?.workout == workout { next.rest = nil }
            do { try save(next); scheduleRest() } catch { issue = message(error) }
        }
    }

    func exportCSV() async throws -> Data {
        try await account.data(TimeboxRequest(.get, "activity/workouts/export.csv"))
    }

    func refresh() async {
        reload = true
        schedule()
        await syncTask?.value
    }

    func observe() async {
        while !Task.isCancelled && !closed {
            await refresh()
            do { try await Task.sleep(for: .seconds(snapshot.enabled ? 6 : 30)) }
            catch { return }
        }
    }

    func close() {
        closed = true
        syncTask?.cancel()
        restTask?.cancel()
        UNUserNotificationCenter.current().removePendingNotificationRequests(withIdentifiers: [notificationID])
        journal = WorkoutJournal()
        snapshot = journal.snapshot
    }

    private func schedule() {
        guard syncTask == nil, !closed else { return }
        syncTask = Task { [weak self] in
            guard let self else { return }
            defer { syncTask = nil }
            do {
                try recover()
                repeat {
                    if reload || journal.confirmed == nil {
                        reload = false
                        try await fetch()
                    }
                    while let first = journal.pending.first, first.rejection == nil,
                          journal.confirmed?["enabled"] == true || first.enablesWorkouts {
                        guard try await send(first) else { break }
                    }
                } while reload
                issue = nil
            } catch is CancellationError {
                return
            } catch { issue = message(error) }
        }
    }

    private func fetch() async throws {
        let data = try await account.data(TimeboxRequest(.get, "activity/workouts"))
        var next = journal
        next.confirmed = try JSONDecoder().decode(JSON.self, from: data)
        try save(next)
    }

    private func send(_ first: WorkoutChange) async throws -> Bool {
        var change = first
        if change.action == "discard", change.command["revision"].isNull {
            // Editing recorded time in Day leaves the Workouts revision alone, so the server can't catch it.
            try await fetch()
            guard journal.pending.first?.id == first.id, journal.confirmed?["enabled"] == true else { return true }
        }
        let source = WorkoutSnapshot(fields: journal.confirmed ?? .null)
        if change.command["revision"].isNull {
            let latest = source.guardFor(change.command)
            guard change.matches(latest) else {
                try reject("This workout changed on another device. Review your saved change.")
                return false
            }
            if change.command.object["expected_set"] != nil { change.command["expected_set"] = latest }
            change.command["revision"] = .int(source.revision)
            var next = journal
            next.pending[0] = change
            try save(next)
        }
        do {
            let request = TimeboxRequest(.post, "activity/workouts", body: try JSONEncoder().encode(change.command))
            let data = try await account.data(request)
            var next = journal
            next.confirmed = try JSONDecoder().decode(JSON.self, from: data)
            next.pending.removeFirst()
            try save(next)
            if ["start", "finish", "discard", "historical", "merge", "relink"].contains(change.action) {
                await tracking.refresh()
            }
            return true
        } catch let failure as HTTPFailure where failure.kind == .conflict {
            try await fetch()
            let current = WorkoutSnapshot(fields: journal.confirmed ?? .null)
            guard current.enabled || change.enablesWorkouts else { return false }
            let latest = current.guardFor(change.command)
            if change.command["revision"].int != current.revision && change.matches(latest) {
                var next = journal
                var fields = change.command.object
                fields.removeValue(forKey: "revision")
                next.pending[0].command = .object(fields)
                try save(next)
                return true
            }
            try reject(failure.detail ?? "This workout changed. Review your saved change.")
            return false
        } catch let failure as HTTPFailure where failure.kind == .forbidden && !change.enablesWorkouts {
            try await fetch()
            guard journal.confirmed?["enabled"] == true else { return false }
            try reject(failure.detail ?? "Timebox couldn’t save this change. Review the entry and retry.")
            return false
        } catch let failure as HTTPFailure where (400..<500).contains(failure.status) &&
            failure.kind != .unauthorized && failure.kind != .upgradeRequired && failure.status != 429 {
            try reject(failure.detail ?? "Timebox couldn’t save this change. Review the entry and retry.")
            return false
        }
    }

    private func reject(_ message: String) throws {
        var next = journal
        next.pending[0].rejection = message
        try save(next)
    }

    private func message(_ error: Error) -> String {
        (error as? HTTPFailure)?.detail ?? (error as? LocalizedError)?.errorDescription ?? "Couldn’t sync Workouts."
    }

    func restDuration(for exercise: String?) -> Int {
        if let exercise, let override = snapshot.settings["rest_overrides"][exercise].int { return override }
        return snapshot.settings["rest_seconds"].int ?? 90
    }

    func beginRest(workout: String, exercise: String? = nil) {
        setRest(WorkoutRest(workout: workout, deadline: .now.addingTimeInterval(Double(restDuration(for: exercise)))))
    }

    func changeRest(by seconds: Int) {
        guard var rest else { return }
        rest.deadline = rest.deadline.addingTimeInterval(Double(seconds))
        setRest(rest)
    }

    func setRest(_ rest: WorkoutRest?) {
        do {
            var next = journal
            next.rest = rest
            try save(next)
            scheduleRest()
        } catch { issue = message(error) }
    }

    func scheduleRest() {
        restTask?.cancel()
        guard let rest else {
            UNUserNotificationCenter.current().removePendingNotificationRequests(withIdentifiers: [notificationID])
            return
        }
        let seconds = rest.deadline.timeIntervalSinceNow
        guard seconds > 0 else { return }
        let sound = UserDefaults.standard.bool(forKey: "workouts.rest.sound")
        let vibration = UserDefaults.standard.bool(forKey: "workouts.rest.vibration")
        let center = UNUserNotificationCenter.current()
        center.removePendingNotificationRequests(withIdentifiers: [notificationID])
        restTask = Task { [weak self] in
            if sound || vibration, let self {
                let content = UNMutableNotificationContent()
                content.title = "Rest complete"
                if sound { content.sound = .default }
                let trigger = UNTimeIntervalNotificationTrigger(timeInterval: max(1, seconds), repeats: false)
                try? await center.add(UNNotificationRequest(identifier: notificationID, content: content, trigger: trigger))
            }
            do { try await Task.sleep(for: .seconds(seconds)) } catch { return }
            if sound { AudioServicesPlaySystemSound(1007) }
            if vibration { AudioServicesPlaySystemSound(kSystemSoundID_Vibrate) }
        }
    }
}
