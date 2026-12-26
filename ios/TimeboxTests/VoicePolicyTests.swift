import AppIntents
import Foundation
import Testing
import TimeboxCore
@testable import Timebox

struct VoicePolicyTests {
    @Test @MainActor func quickLaunchExpiresAcrossSuspensionAndCanBeConsumedOnlyOnce() {
        var clock = ContinuousClock.now
        let launch = QuickTrackingLaunch(now: { clock })
        #expect(!launch.pending)
        launch.pending = true
        clock += .seconds(59)
        #expect(launch.pending)
        clock += .seconds(1)
        #expect(!launch.pending)
        launch.pending = true
        #expect(launch.pending)
        launch.pending = false
        #expect(!launch.pending)
    }

    @Test @MainActor func controlRequiresAuthenticationAndCannotWaitAcrossFreshSignIn() async throws {
        #expect(QuickTrackingIntent.authenticationPolicy == .requiresLocalDeviceAuthentication)
        #expect(QuickTrackingIntent.openAppWhenRun)
        let session = await syntheticAccountSession()
        #expect(session.canResumeQuickLaunch)
        session.signOut()
        #expect(!session.canResumeQuickLaunch)
        let store = DisposableCredential()
        let app = AccountSession(deployment: AccountDeployment(port: 18290), storage: store)
        #expect(app.canResumeQuickLaunch)
        await app.restore()
        #expect(app.phase == .signedOut && !app.canResumeQuickLaunch)
    }

    @Test func builtInHintsNeverIncludeAccountContentUnlessOptedIn() {
        let records: [JSON] = [["name": "Working on iOS", "note": "Private note",
                               "task": ["title": "Review prototype", "description": "Private description"]]]
        let types: [JSON] = [["name": "Writing"], ["name": "writing"], ["name": "a\nb"],
                             ["name": "a\u{00a0}b"], ["name": "a\u{2028}b"]]
        let tasks: [JSON] = (1...50).map { ["title": .string("Task \($0)")] }
        let defaults = VoicePolicy.hints(personal: false, records: records, types: types, tasks: tasks)
        #expect(defaults.contains("Timebox"))
        #expect(!defaults.contains("Working on iOS"))
        let terms = VoicePolicy.hints(personal: true, records: records, types: types, tasks: tasks)
        #expect(terms.count == 40)
        #expect(terms.contains("Review prototype"))
        #expect(!terms.contains("Private note"))
        #expect(!terms.contains("Private description"))
        #expect(!terms.contains("writing"))
        #expect(!terms.contains("a\nb"))
        #expect(!terms.contains("a\u{00a0}b"))
        #expect(!terms.contains("a\u{2028}b"))
    }

    @Test func clarificationAndNoChangeBelongToResolvedHistory() {
        var attempt = QuickAttempt(endpoint: "https://timebox.test", device: "one", date: .now, command: "Read")
        attempt.noChange(["clarification": true, "message": "Which Task?"])
        #expect(!attempt.pending)
        #expect(attempt.report["reason"] == "Which Task?")
        attempt.noChange(["message": "No tracking change requested."])
        #expect(!attempt.pending)
        attempt.noChange(["message": "No matching Task Type."])
        #expect(attempt.pending)
        #expect(attempt.report["retryable"] == false)
        let recordedRevision = attempt.revision
        attempt.noChange(["message": "No matching Task Type."])
        #expect(attempt.revision == recordedRevision)
    }

    @Test func retryRequiresTheExactPendingCommandFromTheServer() {
        var attempt = QuickAttempt(endpoint: "https://timebox.test", device: "one", date: now, command: "Start work")
        _ = attempt.prepare(current: nil)
        attempt.mark("failed", reason: "Offline", stage: "interpretation", retryable: true)
        var reply = attempt.report
        reply["dismissed"] = false
        reply["retry_window_seconds"] = 900
        #expect(attempt.matchesRetry(reply))
        let invalid: [String: JSON] = ["device_id": "two", "status": "recorded", "command": "Stop",
            "revision": 5, "request_ids": [], "id": "other", "dismissed": true, "retryable": false,
            "retry_window_seconds": 0]
        for (field, value) in invalid {
            var changed = reply
            changed[field] = value
            #expect(!attempt.matchesRetry(changed))
        }
    }

    @Test func conflictingSpeechNeverExecutesAutomatically() {
        func conflict(_ first: String, _ alternate: String) -> Bool {
            VoicePolicy.conflict(first, alternatives: [.init(text: alternate, confidence: 0.8)], cloud: true) != nil
        }
        #expect(conflict("start tracking", "stop tracking"))
        #expect(conflict("start tracking", "do not start tracking"))
        #expect(conflict("track reading fifteen minutes ago", "track reading fifty minutes ago"))
        #expect(!conflict("track writing 15 minutes ago", "track writing fifteen minutes ago"))
        #expect(!conflict("11:40 PM", "1140 PM"))
        #expect(!conflict("three thirty PM", "3:30p.m."))
        #expect(!conflict("9 15 am to 9 50 a.m.", "9:15 A-M to 9:50 A-M"))
        #expect(!conflict("twenty-five minutes ago", "25 mins ago"))
        #expect(conflict("at 3:05 p.m.", "at 3:05 a.m."))
        #expect(conflict("15 minutes ago", "15 minutes later"))
        #expect(VoicePolicy.conflict("stop programming on the task time box", alternatives: [], cloud: false) != nil)
        #expect(VoicePolicy.conflict("stop tracking apples", alternatives: [], cloud: false) != nil)
        #expect(VoicePolicy.conflict("stop tracking now", alternatives: [], cloud: false) == nil)
        let joined: [VoicePolicy.Reading] = [.init(text: "open time box", confidence: 0.91),
                                             .init(text: "open Timebox", confidence: 0.88)]
        #expect(VoicePolicy.preferred(joined, hints: ["Timebox"]) == "open Timebox")
        #expect(VoicePolicy.preferred([.init(text: "open time box", confidence: nil), joined[1]],
                                      hints: ["Timebox"]) == "open time box")
        #expect(VoicePolicy.maximumBytes == 960_000)
    }

    private let now = Date(timeIntervalSince1970: 1_798_000_000)
    private let zone = TimeZone(identifier: "Asia/Singapore")!
    private let types: [JSON] = [["id": 7, "name": "Work"]]
    private var result: JSON {
        ["question": "Start work", "request_id": .string(UUID().uuidString.lowercased()),
         "action": "track", "timing": "now", "received_at": TrackingTime.stamp(now),
         "timezone": .string(zone.identifier), "effective_at": TrackingTime.stamp(now), "task_type_id": 7]
    }

    private func decision(_ result: JSON, records: [JSON] = []) throws -> QuickDecision {
        try QuickDecision(result: result, current: records.first { $0["end_at"].isNull }, records: records,
                          types: types, now: now, zone: zone)
    }

    @Test func earlierQuickStartUsesTheGuardedEditOnlyInAGap() throws {
        let current: JSON = ["id": 4, "task_type_id": 7, "start_at": TrackingTime.stamp(now.addingTimeInterval(-900)),
                             "note": "Keep this", "planned_block_id": 15]
        var value = result
        value["timing"] = "extract"
        value["effective_at"] = TrackingTime.stamp(now.addingTimeInterval(-1200))
        var previous: JSON = ["id": 3, "task_type_id": 7, "start_at": TrackingTime.stamp(now.addingTimeInterval(-1800)),
                              "end_at": value["effective_at"]]
        let edit = try decision(value, records: [previous, current])
        #expect(edit.kind == .edit)
        let fields = edit.fields(result: value, target: current)
        var journal = TrackingJournal(account: UUID(), origin: URL(string: "https://example.test")!)
        try journal.accept(["protocol": "activity-online-v1", "server_at": TrackingTime.stamp(now),
                            "full_snapshot": true, "offline_ready": true, "records": [previous, current],
                            "cursor": 1, "task_types": .array(types)], wall: now)
        let id = try #require(value["request_id"].string.flatMap(UUID.init(uuidString:)))
        try journal.append(#require(edit.kind), now: now, target: current, start: edit.at, fields: fields, operation: id)
        #expect(journal.first?["target_source"] == "baseline:4")
        #expect(journal.first?["target_start_at"] == current["start_at"])
        #expect(journal.timeline.current?["id"] == 4)
        #expect(journal.timeline.current?["note"] == "Keep this")
        #expect(journal.timeline.current?["planned_block_id"] == 15)
        #expect(journal.timeline.current?["start_at"] == value["effective_at"])
        previous["end_at"] = current["start_at"]
        #expect(try decision(value, records: [previous, current]).kind == .switch)
    }

    @Test func explicitRetryRequiresOriginalDeviceServerAndReconciledJournal() throws {
        var entry = QuickAttempt(endpoint: "https://timebox.test", device: "one", date: now, command: "Start reading")
        let first = entry.prepare(current: nil)
        #expect(entry.prepare(current: ["task_type_id": 7]) == first)
        #expect(entry.requestIDs.count == 1)
        entry.mark("failed", reason: "Offline", stage: "interpretation", retryable: true, history: true)
        let persisted = try JSONDecoder().decode(QuickAttempt.self, from: JSONEncoder().encode(entry))
        func eligible(_ origin: String = "https://timebox.test", device: String = "one", delay: TimeInterval = 0,
                      recorded: Bool = false) -> Bool {
            persisted.eligible(origin: origin, device: device, now: now.addingTimeInterval(delay), zone: zone,
                               hasOperation: { _ in recorded })
        }
        #expect(eligible())
        #expect(!eligible("https://another.test"))
        #expect(!eligible(device: "two"))
        #expect(!eligible(delay: 901))
        #expect(!eligible(recorded: true))
        #expect(persisted.report["history"].array.count == 1)
        let day = try Date("2026-12-20T16:00:00Z", strategy: .iso8601)
        #expect(!QuickDecision.withinWindow(day.addingTimeInterval(-1), now: day, timeZone: zone, seconds: 900))
    }

    @Test func interpretedCommandUsesOneOperationIDAndSupportsGuardedUndo() throws {
        let value = result
        let review = try decision(value)
        #expect(!review.requiresReview)
        #expect(review.kind == .start)
        let id = try #require(value["request_id"].string)
        var journal = TrackingJournal(account: UUID(), origin: URL(string: "https://example.test")!)
        try journal.accept(["protocol": "activity-online-v1", "server_at": TrackingTime.stamp(now),
                            "full_snapshot": true, "offline_ready": true, "start_history_ready": true,
                            "records": [], "cursor": 0, "task_types": .array(types)], wall: now)
        let fields = review.fields(result: value, target: nil)
        try journal.append(.start, now: now, start: review.at, fields: fields, operation: UUID(uuidString: id)!)
        #expect(journal.first?["quick_tracking_id"] == .string(id))
        #expect(journal.first?["selection_snapshot"] == true)
        #expect(journal.first?["effective"]["at"] == value["effective_at"])
        #expect(journal.undoID == id)
        #expect(throws: TrackingError.self) {
            try journal.append(.switch, now: now, target: journal.timeline.current, start: review.at, fields: fields,
                               operation: UUID(uuidString: id)!)
        }
        try journal.append(.undoSwitch, now: now.addingTimeInterval(5), target: journal.timeline.current)
        #expect(journal.timeline.current == nil)
    }

    @Test func backdatedWorkRequiresReviewAndNeverOverwritesAnOccupiedGap() throws {
        var value = result
        value["effective_at"] = TrackingTime.stamp(now.addingTimeInterval(-600))
        value["effective_end"] = TrackingTime.stamp(now.addingTimeInterval(-60))
        let add = try decision(value)
        #expect(add.requiresReview)
        #expect(add.kind == .add)
        let current: JSON = ["task_type_id": 7, "id": 4, "start_at": TrackingTime.stamp(now.addingTimeInterval(-900)),
                             "note": "Keep this", "planned_block_id": 15]
        #expect(throws: TrackingError.self) { try decision(value, records: [current]) }
        value["effective_end"] = .null
        value["timing"] = "extract"
        let edit = try decision(value, records: [current])
        #expect(edit.kind == .edit)
        let body = edit.fields(result: value, target: current)
        #expect(body["planned_block_id"] == 15)
        #expect(body["note"] == "Keep this")
        value["action"] = "stop"
        #expect(try decision(value).kind == nil)
        #expect(try decision(value, records: [current]).kind == .stop)
        value["timezone"] = "America/New_York"
        #expect(throws: TrackingError.self) { try decision(value, records: [current]) }
    }
}
