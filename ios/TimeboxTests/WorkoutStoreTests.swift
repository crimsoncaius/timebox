import Foundation
import Synchronization
import Testing
import TimeboxCore
@testable import Timebox

private final class WorkoutFixture: AuthenticatedAccountFixture, @unchecked Sendable {
    struct Server {
        var online = true
        var snapshot: JSON = [
            "revision": 1, "enabled": true, "settings": ["unit": "kg", "task_type_ids": [12]],
            "current": .null, "timezone": "UTC", "plans": [], "types": [["id": 12, "name": "exercise/gym"]],
            "library": [
                "bench": ["name": "Bench Press", "mode": "total"],
                "press": ["name": "Shoulder Press", "mode": "per hand"]
            ],
            "workouts": [:]
        ]
        var submissions: [JSON] = []
    }

    static let server = Mutex(Server())

    override func receive(_ url: URL, body: JSON) {
        guard url.path == "/activity/workouts" else { return respond([:], 503) }
        let result = Self.server.withLock { state -> (Int, JSON) in
            guard state.online else { return (503, ["detail": "Offline"]) }
            if body.isNull {
                if state.snapshot["enabled"] == true { return (200, state.snapshot) }
                var hidden = state.snapshot
                hidden["workouts"] = [:]
                hidden["library"] = [:]
                hidden["current"] = .null
                return (200, hidden)
            }
            state.submissions.append(body)
            guard state.snapshot["enabled"] == true || body["action"] == "configure" else {
                return (403, ["detail": "Enable Workouts in Settings under Plugins first."])
            }
            guard body["revision"] == state.snapshot["revision"] else {
                return (409, ["detail": "Workout changed"])
            }
            var projected = WorkoutSnapshot(fields: state.snapshot)
            projected.project(body)
            for session in projected.workouts where !session.detached {
                var confirmed = session.fields
                confirmed["activity"] = 42
                confirmed["intervals"] = .array(session.intervals.map { interval in
                    var row = interval
                    row["id"] = 42
                    for key in ["start", "end"] { row[key] = Self.offsetTimestamp(row[key]) }
                    return row
                })
                confirmed["exercises"] = .array(session.exercises.map { exercise in
                    var row = exercise.fields
                    row["sets"] = .array(exercise.sets.map { set in
                        var confirmed = set.fields
                        confirmed["completed"] = Self.offsetTimestamp(confirmed["completed"])
                        for key in ["left_reps", "right_reps", "seconds"] where confirmed.object[key] == nil {
                            confirmed[key] = .null
                        }
                        if confirmed["notes"].isNull { confirmed["notes"] = "" }
                        return confirmed
                    })
                    return row
                })
                projected.fields["workouts"][session.id] = confirmed
            }
            projected.fields["revision"] = .int(projected.revision + 1)
            state.snapshot = projected.fields
            return (200, state.snapshot)
        }
        respond(result.1, result.0)
    }

    private static func offsetTimestamp(_ value: JSON) -> JSON {
        guard let text = value.string, text.hasSuffix("Z") else { return value }
        return .string(String(text.dropLast()) + "+00:00")
    }
}

@Suite(.serialized)
@MainActor
struct WorkoutStoreTests {
    @Test func offlinePushRestartsAndFinishesInOrderThenShowsCorrectedComparison() async throws {
        WorkoutFixture.server.withLock { $0 = WorkoutFixture.Server() }
        let session = await syntheticAccountSession(protocolClass: WorkoutFixture.self)
        let account = try #require(session.active)
        let storage = try AccountStorage(origin: account.origin, id: account.id)
        let tracking = TrackingStore(account: account, storage: storage)
        defer {
            storage.close()
            try? AccountStorage.erase(origin: account.origin, id: account.id)
            withExtendedLifetime(session) {}
        }
        let store = WorkoutStore(account: account, storage: storage, tracking: tracking)
        await store.refresh()
        #expect(store.snapshot.enabled)
        WorkoutFixture.server.withLock { $0.online = false }
        let start = Date(timeIntervalSince1970: 1_790_000_000)
        let first = try #require(store.submit(["action": "start", "name": "Push", "expected_current": .null], at: start))
        let sets: [(String, Int, [Int])] = [("bench", 70, [10, 9, 8]), ("press", 20, [10, 9])]
        store.submit(["action": "add", "workout": .string(first), "exercises": ["bench", "press"]], at: start)
        for (exercise, weight, reps) in sets {
            for (offset, count) in reps.enumerated() {
                store.submit(log(first, exercise, weight, count), at: start.addingTimeInterval(Double(60 * offset)))
            }
        }
        await store.refresh()
        #expect(store.snapshot.active?.sets == 5)
        #expect(store.pending.count == 7)
        store.close()

        let reopened = WorkoutStore(account: account, storage: storage, tracking: tracking)
        await reopened.refresh()
        #expect(reopened.snapshot.active?.id == first)
        #expect(reopened.snapshot.active?.elapsed(at: start.addingTimeInterval(360)) == 360)
        reopened.submit(["action": "finish", "workout": .string(first)], at: start.addingTimeInterval(1_200))
        #expect(reopened.snapshot.active == nil)
        WorkoutFixture.server.withLock { $0.online = true }
        await reopened.refresh()
        #expect(reopened.pending.isEmpty)
        #expect(reopened.snapshot.workout(first)?.duration == 1_200)

        let later = start.addingTimeInterval(86_400)
        let repeatID = try #require(reopened.submit(["action": "start", "name": "Push", "repeat": .string(first)],
                                                   at: later))
        let repeated = try #require(reopened.snapshot.workout(repeatID))
        #expect(repeated.exercises.map(\.id) == ["bench", "press"])
        #expect(repeated.sets == 0)
        let prior = try #require(reopened.snapshot.previous("bench", before: repeated))
        #expect(prior.sets.compactMap { $0.fields["reps"].int } == [10, 9, 8])

        for (offset, count) in [10, 10, 9].enumerated() {
            reopened.submit(log(repeatID, "bench", 70, count), at: later.addingTimeInterval(Double(offset * 60)))
        }
        let next = try #require(reopened.snapshot.workout(repeatID)?.exercises.first)
        let before = WorkoutMetrics(exercise: prior, mode: .total, unit: "kg")
        let after = WorkoutMetrics(exercise: next, mode: .total, unit: "kg")
        #expect(after.reps - before.reps == 2)
        #expect((after.volume ?? 0) - (before.volume ?? 0) == 140)
        let press = try #require(reopened.snapshot.workout(first)?.exercises.last)
        #expect(WorkoutMetrics(exercise: press, mode: .perHand, unit: "kg").volume == 760)
        await reopened.refresh()

        WorkoutFixture.server.withLock { state in
            var exercises = state.snapshot["workouts"][first]["exercises"].array
            var bench = exercises[0]["sets"].array
            bench[1]["reps"] = 10
            exercises[0]["sets"] = .array(bench)
            state.snapshot["workouts"][first]["exercises"] = .array(exercises)
            state.snapshot["revision"] = .int((state.snapshot["revision"].int ?? 0) + 1)
        }
        await reopened.refresh()
        let corrected = try #require(reopened.snapshot.previous("bench", before: repeated))
        let correctedMetrics = WorkoutMetrics(exercise: corrected, mode: .total, unit: "kg")
        #expect(after.reps - correctedMetrics.reps == 1)
        #expect((after.volume ?? 0) - (correctedMetrics.volume ?? 0) == 70)
        reopened.close()
    }

    @Test func reenableOnThisDeviceSavesHeldSetsAfterAnotherDeviceDisables() async throws {
        try await withStore { store in
            let workout = try #require(store.submit(["action": "start", "name": "Push", "expected_current": .null]))
            store.submit(["action": "add", "workout": .string(workout), "exercises": ["bench"]])
            await store.refresh()
            #expect(store.pending.isEmpty)

            WorkoutFixture.server.withLock { $0.online = false }
            let logID = try #require(store.submit(log(workout, "bench", 70, 10)))
            await store.refresh()
            WorkoutFixture.server.withLock {
                $0.online = true
                $0.snapshot["enabled"] = false
                $0.snapshot["revision"] = .int(($0.snapshot["revision"].int ?? 0) + 1)
                $0.submissions.removeAll()
            }
            await store.refresh()
            #expect(!store.snapshot.enabled)
            #expect(store.pending.map(\.id) == [logID])
            #expect(store.pending.first?.rejection == nil)

            store.submit(["action": "configure", "settings": ["enabled": true, "task_type_ids": [12]]])
            await store.refresh()
            #expect(store.snapshot.enabled)
            #expect(store.pending.isEmpty)
            #expect(store.snapshot.workout(workout)?.sets == 1)
            let submitted = WorkoutFixture.server.withLock { $0.submissions }
            #expect(submitted.map { $0["action"] } == ["configure", "log"])
            #expect(submitted.last?["operation_id"].string == logID)
        }
    }

    @Test func offlineRemoveDiscardAndMergeAcceptServerSetAndIntervalFormats() async throws {
        try await withStore { store in
            WorkoutFixture.server.withLock { $0.online = false }
            let date = Date(timeIntervalSince1970: 1_790_000_000)
            @MainActor func historical(_ name: String, start: Int) throws -> String {
                try #require(store.submit([
                    "action": "historical", "name": .string(name),
                    "start": date.addingTimeInterval(Double(start)).workoutTimestamp,
                    "end": date.addingTimeInterval(Double(start + 600)).workoutTimestamp
                ]))
            }
            @MainActor func addAndLog(_ workout: String, exercise: String) {
                store.submit(["action": "add", "workout": .string(workout), "exercise": .string(exercise)])
                store.submit(log(workout, exercise, 70, 10))
            }
            let emptied = try historical("Remove exercise", start: 0)
            addAndLog(emptied, exercise: "bench")
            store.submit(["action": "remove", "workout": .string(emptied), "exercise": "bench"])
            let discarded = try historical("Discard workout", start: 900)
            addAndLog(discarded, exercise: "bench")
            store.submit(["action": "discard", "workout": .string(discarded), "delete_time": true])
            let earlier = try historical("Earlier", start: 1_800)
            addAndLog(earlier, exercise: "bench")
            let newer = try historical("Later", start: 2_700)
            addAndLog(newer, exercise: "press")
            store.submit(["action": "merge", "workout": .string(earlier), "other": .string(newer)])
            await store.refresh()

            WorkoutFixture.server.withLock { $0.online = true }
            await store.refresh()
            #expect(store.pending.isEmpty)
            #expect(store.snapshot.workout(emptied)?.exercises.isEmpty == true)
            #expect(store.snapshot.workout(discarded) == nil)
            #expect(store.snapshot.workout(newer) == nil)
            #expect(store.snapshot.workout(earlier)?.sets == 2)
            #expect(store.snapshot.workout(earlier)?.duration == 1_200)
        }
    }

    @Test func offlineRemoveRetainsAnExerciseEditedOnAnotherDevice() async throws {
        try await withStore { store in
            let workout = try #require(store.submit(["action": "start", "name": "Push", "expected_current": .null]))
            store.submit(["action": "add", "workout": .string(workout), "exercise": "bench"])
            store.submit(log(workout, "bench", 70, 10))
            await store.refresh()
            #expect(store.pending.isEmpty)

            WorkoutFixture.server.withLock { $0.online = false }
            store.submit(["action": "remove", "workout": .string(workout), "exercise": "bench"])
            await store.refresh()
            WorkoutFixture.server.withLock {
                var exercises = $0.snapshot["workouts"][workout]["exercises"].array
                var sets = exercises[0]["sets"].array
                sets[0]["reps"] = 12
                exercises[0]["sets"] = .array(sets)
                $0.snapshot["workouts"][workout]["exercises"] = .array(exercises)
                $0.snapshot["revision"] = .int(($0.snapshot["revision"].int ?? 0) + 1)
                $0.online = true
            }
            await store.refresh()
            #expect(store.pending.first?.rejection != nil)
            #expect(store.snapshot.workout(workout)?.exercises.first?.sets.first?.fields["reps"] == 12)
        }
    }

    private func withStore(_ test: (WorkoutStore) async throws -> Void) async throws {
        WorkoutFixture.server.withLock { $0 = WorkoutFixture.Server() }
        let session = await syntheticAccountSession(protocolClass: WorkoutFixture.self)
        let account = try #require(session.active)
        let storage = try AccountStorage(origin: account.origin, id: account.id)
        let tracking = TrackingStore(account: account, storage: storage)
        let store = WorkoutStore(account: account, storage: storage, tracking: tracking)
        defer {
            store.close()
            tracking.close()
            storage.close()
            try? AccountStorage.erase(origin: account.origin, id: account.id)
            withExtendedLifetime(session) {}
        }
        await store.refresh()
        try await test(store)
    }

    @Test func workoutShortcutCanBePinnedHiddenAndRemovedFromDisabledNavigation() {
        let original = ShortcutLayout()
        var enabled = original.workoutsEnabled(true)
        #expect(enabled.pinned == original.pinned)
        #expect(enabled.more.contains(.workouts))
        enabled.move(.workouts, to: .pinned)
        #expect(enabled.pinned.first == .workouts)
        let disabled = enabled.workoutsEnabled(false)
        #expect(!disabled.rows.contains(.destination(.workouts)))
        #expect(disabled.pinned.count == 3)
        enabled.move(.workouts, to: .hidden)
        #expect(enabled.workoutsEnabled(true).hidden.contains(.workouts))
    }

    @Test func historyUsesClosedWorkoutsAndTheSelectedReportingDate() throws {
        let snapshot = WorkoutSnapshot(fields: [
            "timezone": "Asia/Singapore",
            "workouts": [
                "active": ["id": "active", "status": "active", "start": "2026-12-26T01:00:00Z"],
                "closed": ["id": "closed", "status": "finished", "start": "2026-12-25T17:00:00Z"],
                "previous": ["id": "previous", "status": "finished", "start": "2026-12-25T14:00:00Z"]
            ]
        ])
        let date = try #require(TrackingTime.parse("2026-12-26T03:00:00Z"))
        #expect(snapshot.history().map(\.id) == ["closed", "previous"])
        #expect(snapshot.history(on: date).map(\.id) == ["closed"])
    }

    @Test func monthGridStartsOnMondayAndUsesOnlyNeededWeeks() throws {
        let calendar = WorkoutSnapshot(fields: ["timezone": "Asia/Singapore"]).calendar
        let dates = WorkoutDates(calendar: calendar)
        let shortMonth = try #require(TrackingTime.parse("2021-02-15T00:00:00Z"))
        let longMonth = try #require(TrackingTime.parse("2026-08-15T00:00:00Z"))
        let middleMonth = try #require(TrackingTime.parse("2026-12-15T00:00:00Z"))
        #expect(dates.month(containing: shortMonth).count == 28)
        #expect(dates.month(containing: middleMonth).count == 35)
        #expect(dates.month(containing: longMonth).count == 42)
        let first = try #require(dates.month(containing: longMonth).first)
        #expect(calendar.component(.weekday, from: first) == 2)
        #expect(calendar.component(.month, from: first) == 7)
        #expect(calendar.component(.day, from: first) == 27)
    }

    @Test func pastWorkoutDefaultsToNineInTheReportingZone() throws {
        let calendar = WorkoutSnapshot(fields: ["timezone": "Asia/Singapore"]).calendar
        let dates = WorkoutDates(calendar: calendar)
        let selected = try #require(TrackingTime.parse("2026-12-24T17:00:00Z"))
        let now = try #require(TrackingTime.parse("2026-12-26T00:00:00Z"))
        let range = dates.historicalRange(on: selected, now: now)
        #expect(calendar.isDate(selected, inSameDayAs: range.start))
        #expect(calendar.component(.hour, from: range.start) == 9)
        #expect(calendar.component(.hour, from: range.end) == 10)
        #expect(dates.historicalRange(on: now, now: now).start == now.addingTimeInterval(-3600))
        #expect(dates.historicalRange(on: now.addingTimeInterval(86400), now: now).end == now)
    }

    @Test func exerciseUsageAndRepeatsRequireAWorkingSetInAClosedWorkout() {
        let workout: (String, String, JSON) -> JSON = { id, status, sets in
            ["id": .string(id), "status": .string(status), "start": "2026-12-20T00:00:00Z",
             "exercises": [["id": "bench", "sets": sets]]]
        }
        let working: JSON = [["id": "1", "done": true, "kind": "working"]]
        let snapshot = WorkoutSnapshot(fields: ["workouts": [
            "active": workout("active", "active", working),
            "recorded": workout("recorded", "finished", working),
            "repeat": workout("repeat", "finished", []),
            "warmup": workout("warmup", "finished", [["id": "2", "done": true, "kind": "warm-up"]]),
            "unfinished": workout("unfinished", "finished", [["id": "3", "done": false, "kind": "working"]])
        ]])
        #expect(snapshot.exerciseHistory("bench").map(\.workout.id) == ["recorded"])
        #expect(snapshot.workouts.filter(\.canRepeat).map(\.id) == ["recorded"])
    }

    @Test func chartOnlyOffersMeasuresRelevantToTheExercise() {
        #expect(WorkoutChartMetric.available(for: .seconds) == [.duration, .sets, .frequency])
        #expect(WorkoutChartMetric.available(for: .bodyweight) == [.reps, .sets, .frequency])
        #expect(WorkoutChartMetric.available(for: .assisted) == [.weightReps, .reps, .sets, .frequency])
        #expect(WorkoutChartMetric.available(for: .added) == [.load, .weightReps, .reps, .sets, .frequency])
        #expect(WorkoutChartMetric.available(for: .perHand).first == .load)
        #expect(WorkoutChartMetric.duration.valueLabel(60, weightUnit: "kg") == "60 s")
    }

    @Test func quickRepeatKeepsTheNewestWorkoutForEachNameAndHidesDuringTracking() {
        func workout(_ id: String, _ name: String, _ start: JSON, _ status: JSON = "finished") -> JSON {
            ["id": .string(id), "name": .string(name), "status": status, "start": start,
             "exercises": [["id": "bench", "sets": [["id": "set", "done": true, "reps": 10]]]]]
        }
        var snapshot = WorkoutSnapshot(fields: ["workouts": [
            "a": workout("a", " Push ", "2026-12-20T00:00:00Z"),
            "b": workout("b", "push", "2026-12-19T00:00:00Z"),
            "c": workout("c", "Pull", "2026-12-18T00:00:00Z"),
            "d": workout("d", "Legs", "2026-12-17T00:00:00Z"),
            "e": workout("e", "Arms", "2026-12-16T00:00:00Z")
        ]])
        #expect(snapshot.quickRepeats().map(\.id) == ["a", "c", "d"])
        snapshot.fields["workouts"]["live"] = workout("live", "Push", "2026-12-21T00:00:00Z", "active")
        #expect(snapshot.quickRepeats().isEmpty)
    }

    @Test func historyTopSetsRespectTheExerciseModeAndKeepOriginalMeasurements() throws {
        let exercise = WorkoutExercise(fields: ["id": "lift", "sets": [
            ["id": "warmup", "weight": "120", "unit": "kg", "reps": 8, "kind": "warm-up", "done": true],
            ["id": "unfinished", "weight": "150", "unit": "kg", "reps": 15, "done": false],
            ["id": "pounds", "weight": "170", "unit": "lb", "left_reps": 7, "done": true],
            ["id": "kilos", "weight": "75", "unit": "kg", "left_reps": 10, "right_reps": 10, "done": true]
        ]])
        #expect(exercise.workingSets.count == 2)
        let heaviest = try #require(exercise.topSet(in: .unilateral, unit: "kg"))
        #expect(heaviest.id == "pounds")
        #expect(heaviest.measurement(for: .unilateral, compact: true) == "170 lb × 7 L / – R")
        #expect(exercise.topSet(in: .assisted, unit: "kg")?.id == "kilos")

        let tied = WorkoutExercise(fields: ["id": "row", "sets": [
            ["id": "one", "weight": "70", "unit": "kg", "left_reps": 11, "done": true],
            ["id": "both", "weight": "70", "unit": "kg", "left_reps": 8, "right_reps": 7, "done": true]
        ]])
        #expect(tied.topSet(in: .unilateral, unit: "kg")?.id == "both")
        let timed = WorkoutExercise(fields: ["id": "plank", "sets": [
            ["id": "long", "seconds": 60, "done": true],
            ["id": "short", "seconds": 30, "done": true]
        ]])
        #expect(timed.topSet(in: .seconds, unit: "kg")?.id == "long")
    }

    @Test func currentWarmupsAndUnfinishedSetsKeepPreviousWorkingSetOrdinals() throws {
        let comparable: JSON = [
            ["id": "past-warm", "done": true, "kind": "warm-up"],
            ["id": "past-first", "done": true, "kind": "working"],
            ["id": "past-second", "done": true, "kind": "drop"]
        ]
        func workout(_ id: String, _ date: JSON, _ sets: JSON) -> JSON {
            ["id": .string(id), "start": date, "status": "finished",
             "exercises": [["id": "bench", "sets": sets]]]
        }
        let snapshot = WorkoutSnapshot(fields: ["workouts": [
            "past": workout("past", "2026-12-17T00:00:00Z", comparable),
            "warmup": workout("warmup", "2026-12-18T00:00:00Z", [["id": "warm-only", "done": true, "kind": "warm-up"]]),
            "same-day-same-time": workout("same-day-same-time", "2026-12-20T00:00:00Z", [["id": "same-time", "done": true]]),
            "current": workout("current", "2026-12-20T00:00:00Z", [
                ["id": "warm", "done": true, "kind": "warm-up"],
                ["id": "new-first", "done": true, "kind": "working"],
                ["id": "draft", "done": false, "kind": "working"],
                ["id": "new-second", "done": true, "kind": "failure"]
            ])
        ]])
        let workout = try #require(snapshot.workout("current"))
        let exercise = try #require(workout.exercises.first)
        let prior = try #require(snapshot.previous("bench", before: workout))
        let matched = exercise.workingSetMatches(previous: prior.workingSets)
        #expect(matched.map { $0?.id } == [nil, "past-first", nil, "past-second"])
    }

    @Test func summaryVolumeSkipsUnsupportedModesAndChartShowsOnlyComparableChanges() throws {
        let snapshot = WorkoutSnapshot(fields: [
            "library": ["bench": ["mode": "total"], "machine": ["mode": "assisted"]],
            "workouts": ["push": ["id": "push", "exercises": [
                ["id": "bench", "sets": [["id": "a", "weight": "70", "unit": "kg", "reps": 10, "done": true],
                                       ["id": "b", "weight": "40", "unit": "kg", "reps": 10, "done": true, "kind": "warm-up"]]],
                ["id": "machine", "sets": [["id": "c", "weight": "70", "unit": "kg", "reps": 10, "done": true]]]
            ]]]
        ])
        let workout = try #require(snapshot.workout("push"))
        #expect(snapshot.volume(for: workout) == 700)
        #expect(workout.sets == 3)
        #expect(WorkoutChartMetric.volume.change(from: 700, to: 770, weightUnit: "kg") == "+70 kg vs previous")
        #expect(WorkoutChartMetric.volume.change(from: 770, to: 700, weightUnit: "kg") == "-70 kg vs previous")
        #expect(WorkoutChartMetric.volume.change(from: 700, to: 700, weightUnit: "kg") == "No change")
        #expect(WorkoutChartMetric.volume.change(from: nil, to: 700, weightUnit: "kg") == nil)
    }

    @Test func modeSpecificLoadLabelsAndMeasurementsDistinguishAddedWeightAndAssistance() {
        let set = WorkoutSet(fields: ["weight": "20", "unit": "kg", "reps": 8, "done": true])
        #expect(WorkoutMode.assisted.loadLabel == "Assistance")
        #expect(WorkoutMode.perHand.loadLabel == "Weight per hand")
        #expect(WorkoutMode.added.loadLabel == "Added weight")
        #expect(set.measurement(for: .assisted, compact: true) == "20 kg assist × 8")
        #expect(set.measurement(for: .added, compact: true) == "+20 kg × 8")
        #expect(set.measurement(for: .perHand, compact: true) == "20 kg / hand × 8")
    }

    @Test func copyFromPreviousOrConfirmSuggestionCreatesACleanWorkingSet() {
        let prior = WorkoutSet(fields: ["id": "old", "weight": "34", "unit": "lb", "left_reps": 8,
                                        "kind": "failure", "notes": "Pause at the top", "done": true,
                                        "completed": "2026-12-20T00:00:00Z"])
        let draft = prior.workingDraft
        #expect(draft.fields["id"].isNull)
        #expect(draft.fields["completed"].isNull)
        #expect(draft.fields["weight"] == "34")
        #expect(draft.fields["unit"] == "lb")
        #expect(draft.fields["left_reps"] == 8)
        #expect(draft.working)
        #expect(draft.fields["notes"] == "")

        let saved = draft.input
        #expect(UUID(uuidString: saved["id"].string ?? "") != nil)
        #expect(saved["kind"] == "working" && saved["notes"] == "")
        #expect(prior.fields["kind"] == "failure" && prior.fields["notes"] == "Pause at the top")
    }

    @Test func progressIncludesTheEntireFirstReportingDayAndPreservesThousandths() throws {
        let calendar = WorkoutSnapshot(fields: ["timezone": "Asia/Singapore"]).calendar
        let dates = WorkoutDates(calendar: calendar)
        let now = try #require(TrackingTime.parse("2026-12-25T13:30:00Z"))
        let first = try #require(TrackingTime.parse("2026-09-24T16:00:00Z"))
        #expect(dates.progressStart(months: 3, now: now) == first)
        #expect(dates.progressStart(months: 0, now: now) == .distantPast)
        #expect(WorkoutChartMetric.load.valueLabel(70.001, weightUnit: "kg") == "70.001 kg")
        #expect(WorkoutChartMetric.load.change(from: 70, to: 70.001, weightUnit: "kg") == "+0.001 kg vs previous")
        #expect(WorkoutChartMetric.reps.change(from: 10, to: 11, weightUnit: "kg") == "+1 rep vs previous")
        #expect(WorkoutChartMetric.sets.change(from: 3, to: 2, weightUnit: "kg") == "-1 set vs previous")
        #expect(WorkoutChartMetric.frequency.valueLabel(1, weightUnit: "kg") == "1 workout")
    }

    @Test func chartBarsKeepDistinctWorkoutsAndWeeksUseMondayAndTheLatestWorkout() throws {
        let calendar = WorkoutSnapshot(fields: ["timezone": "Asia/Singapore"]).calendar
        let dates = WorkoutDates(calendar: calendar)
        let monday = try #require(TrackingTime.parse("2026-12-20T16:00:00Z"))
        let morning = try #require(TrackingTime.parse("2026-12-22T01:00:00Z"))
        let evening = try #require(TrackingTime.parse("2026-12-22T12:00:00Z"))
        let nextMonday = try #require(TrackingTime.parse("2026-12-27T16:00:00Z"))
        let first = WorkoutChartPoint(id: "morning", date: morning, value: 3)
        let second = WorkoutChartPoint(id: "evening", date: evening, value: 5)
        #expect(calendar.isDate(first.date, inSameDayAs: second.date))
        #expect(first.category(for: .sets) != second.category(for: .sets))

        let weeks = dates.weeklyFrequency([second, first, WorkoutChartPoint(id: "next", date: nextMonday, value: 4)])
        #expect(weeks.map(\.date) == [monday, nextMonday])
        #expect(weeks.map(\.value) == [2, 1])
        #expect(weeks.map(\.id) == ["evening", "next"])
        let originalWeekKey = dates.weeklyFrequency([first]).first?.category(for: .frequency)
        #expect(weeks.first?.category(for: .frequency) == originalWeekKey)
    }

    private func log(_ workout: String, _ exercise: String, _ weight: Int, _ reps: Int) -> JSON {
        ["action": "log", "workout": .string(workout), "exercise": .string(exercise),
         "sets": [["id": .string(UUID().uuidString.lowercased()), "weight": .string(String(weight)),
                   "reps": .int(reps), "unit": "kg", "kind": "working", "done": true]]]
    }
}
