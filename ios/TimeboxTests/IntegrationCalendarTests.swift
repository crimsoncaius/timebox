import Foundation
import Testing
import TimeboxCore
@testable import Timebox

@MainActor
struct IntegrationCalendarTests {
    private let fixture: JSON = [
        "configured": true, "connected": true, "account": "synthetic",
        "selected": ["primary", "work"],
        "calendars": [["id": "work", "name": "Work"], ["id": "primary", "name": "Primary"]],
        "occurrences": [["id": "a", "status": "pending", "overlaps": [["id": 12]], "competing_ids": ["b"]],
                        ["id": "b", "status": "pending", "competing_ids": ["a"]],
                        ["id": "c", "status": "frozen"]]
    ]

    @Test func calendarTaskChoicesSearchAcrossTitleProjectAndSeries() {
        let session: JSON = ["id": 8, "title": "Morning run", "parent_id": 7,
                             "recurrence_kind": "quota_session", "recurring_template_title": "Marathon training"]
        let rows = CalendarTask.flatten([
            ["id": 1, "title": "Write notes", "project": ["name": "Launch review"]],
            ["id": 2, "title": "Write summary", "project_id": 41],
            ["id": 3, "title": "Finished", "status": "completed"],
            ["id": 4, "title": "Ordinary Subtask", "parent_id": 1],
            ["id": 5, "title": "Deleted", "deleted_at": "2026-12-18"],
            ["id": 6, "title": "Archived", "archived_at": "2026-12-18"],
            ["id": 7, "title": "Quota Tracker", "recurrence_kind": "quota_parent",
             "session_tasks": [session, ["id": 9, "title": "Done run", "parent_id": 7,
                                         "recurrence_kind": "quota_session", "status": "completed"]]],
            session,
            ["id": 10, "title": "Unassigned"]
        ], projects: [["id": 41, "name": "Published report"]])
        #expect(CalendarTask.matches(rows, query: "   ").map(\.id) == [1, 2, 8, 10])
        #expect(CalendarTask.matches(rows, query: "REVIEW   wrItE").map(\.id) == [1])
        #expect(CalendarTask.matches(rows, query: "summary\tPUBLISHED").map(\.id) == [2])
        #expect(CalendarTask.matches(rows, query: " train  RUN ").map(\.label) == ["Morning run · Marathon training"])
        #expect(CalendarTask.matches(rows, query: "run notes").isEmpty)
        #expect(CalendarTask.matches(rows, query: "no project").map(\.id) == [10])
        #expect(rows.first { $0.id == 3 }?.label == "Finished · No Project")
    }

    @Test func calendarMetadataRequiresResolvedSelectionsBeforePreview() async throws {
        let shown = try #require(fixture["occurrences"].array.first)
        let draft = CalendarMetadata(event: shown, taskID: -1, typeID: -2, note: "Private note")
        let tasks = CalendarTask.flatten([["id": 7, "recurrence_kind": "quota_parent",
            "session_tasks": [["id": 8, "title": "Run", "parent_id": 7, "recurrence_kind": "quota_session"]]]])
        let types: [JSON] = [["id": 45, "name": "exercise/run"]]
        #expect(throws: PlannerFailure.self) { try draft.command(tasks: tasks, types: types) { $0 } }
        #expect(throws: PlannerFailure.self) { try draft.command(tasks: tasks, types: types) { $0 == -1 ? 8 : 0 } }
        #expect(throws: PlannerFailure.self) { try draft.command(tasks: tasks, types: types) { $0 == -1 ? 7 : 45 } }
        let command = try draft.command(tasks: tasks, types: types) { $0 == -1 ? 8 : 45 }
        #expect(command == ["kind": "metadata", "id": "a", "task_id": 8, "task_type_id": 45, "note": "Private note"])
        var requests = 0
        let model = CalendarCoordinator { method, path, body, _ in
            if method == .get { return fixture }
            requests += 1
            #expect(path == "google-calendar/action")
            #expect(body == ["command": command])
            return ["fingerprint": "metadata-only", "applied": false, "before": [], "after": [], "state": fixture]
        }
        await model.load()
        await model.preview(command, reviewing: shown)
        let review = try #require(model.review)
        #expect(review.confirmation == ["command": command, "fingerprint": "metadata-only"])
        model.review = nil
        #expect(requests == 1 && model.state == fixture)
    }

    @Test func calendarMetadataPreservesExistingCompletedLinkUnlessExplicitlyCleared() throws {
        let event: JSON = ["id": "a", "task_id": 3, "task_type_id": 5]
        let rows = CalendarTask.flatten([["id": 3, "title": "Finished", "status": "completed"]])
        let preserved = CalendarMetadata(event: event, taskID: 3, typeID: 5, note: "Revised")
        let kept = try preserved.command(tasks: rows, types: []) { $0 }
        #expect(kept["task_id"] == 3 && kept["task_type_id"] == 5)
        let unlinked = CalendarMetadata(event: event, taskID: nil, typeID: nil, note: "")
        let cleared = try unlinked.command(tasks: rows, types: []) { $0 }
        #expect(cleared == ["kind": "metadata", "id": "a", "task_id": .null, "task_type_id": .null, "note": ""])
    }

    @Test func consentRequiresTheProviderAndSeparateWritePermission() async {
        let origin = URL(string: "https://api.example.test")!
        let base = "https://accounts.google.com/o/oauth2/v2/auth?state=synthetic&response_type=code" +
            "&code_challenge=proof&code_challenge_method=S256&redirect_uri=https%3A%2F%2Fapi.example.test%2Fgoogle-calendar%2Fcallback"
        let prefix = "https%3A%2F%2Fwww.googleapis.com%2Fauth%2Fcalendar."
        let reads = base + "&scope=" + prefix + "calendarlist.readonly+" + prefix + "events.readonly"
        let good = reads + "+" + prefix + "events.owned"
        #expect(CalendarCoordinator.googleURL(.string(reads), origin: origin)?.absoluteString == reads)
        let escaped = reads.replacingOccurrences(of: "+", with: "%20")
        #expect(CalendarCoordinator.googleURL(.string(escaped), origin: origin) != nil)
        #expect(CalendarCoordinator.googleURL(.string(base), origin: origin) == nil)
        #expect(CalendarCoordinator.googleURL(.string(good), origin: origin) == nil)
        #expect(CalendarCoordinator.googleURL(.string(reads), origin: origin, moves: true) == nil)
        for invalid in [good.replacingOccurrences(of: "https://", with: "http://"),
                        good + "+" + prefix + "events",
                        good.replacingOccurrences(of: "events.owned", with: "events"),
                        good + "&scope=other",
                        good.replacingOccurrences(of: "google.com", with: "google.com@other.test"),
                        good.replacingOccurrences(of: "google.com", with: "google.com.example.test"),
                        good.replacingOccurrences(of: "api.example.test", with: "another.test"),
                        good.replacingOccurrences(of: "S256", with: "plain"),
                        good + "&state=other", good + "#other"] {
            #expect(CalendarCoordinator.googleURL(.string(invalid), origin: origin, moves: true) == nil)
        }
        let model = CalendarCoordinator(origin: origin) { method, path, body, query in
            if method == .get { return fixture }
            #expect(path == "google-calendar/connect")
            #expect(method == .post)
            #expect(query == [URLQueryItem(name: "moves", value: "true")])
            #expect(body == nil)
            return ["url": .string(good)]
        }
        await model.load()
        let consent = await model.connect(moves: true)
        #expect(consent?.absoluteString == good)
        #expect(model.waitingForGoogle)
        await model.load()
        #expect(!model.waitingForGoogle)
    }

    @Test func transientReadFailuresPreservePriorSelectionAndDateScope() async {
        var attempt = 0
        weak var current: CalendarCoordinator?
        let model = CalendarCoordinator(day: "2026-12-20") { method, path, _, query in
            #expect(method == .get)
            #expect(path == "google-calendar")
            #expect(query == [URLQueryItem(name: "date", value: "2026-12-20")])
            attempt += 1; if attempt == 2 { throw URLError(.notConnectedToInternet) }
            if attempt == 3 {
                #expect(current?.busy == true)
                #expect(current?.unavailable == false && current?.error == nil)
                #expect(current?.selected == ["work", "primary"])
            }
            return fixture
        }
        current = model
        await model.load()
        #expect(model.attention.map { $0["id"] } == ["a", "b"])
        model.order = ["work", "primary"]
        await model.load()
        #expect(model.unavailable)
        #expect(model.connected)
        #expect(model.selected == ["work", "primary"])
        await model.load()
        #expect(!model.unavailable)
        #expect(model.error == nil)
    }

    @Test func calendarSelectionPreservesExactPreviewAndOnlyConfirmsOnce() async throws {
        let command: JSON = ["kind": "select", "selected": ["work", "primary"]]
        var actions = 0
        let model = CalendarCoordinator { method, path, body, _ in
            if method == .get { return fixture }
            actions += 1
            #expect(path == "google-calendar/action")
            #expect(body?["command"] == command)
            if actions == 1 {
                #expect(body?["fingerprint"] == .null)
                return ["fingerprint": "only-once", "applied": false,
                        "before": [["id": 1], ["id": 2]], "after": [["id": 1], ["id": 3]], "state": fixture]
            }
            #expect(body?["fingerprint"] == "only-once")
            return ["applied": true]
        }
        await model.load()
        await model.preview(command)
        let review = try #require(model.review)
        #expect(review.before == [["id": 2]])
        #expect(review.after == [["id": 3]])
        #expect(review.pending == 2)
        model.order = ["primary"]
        let confirmed = await model.confirm(review)
        let replayed = await model.confirm(review)
        #expect(confirmed)
        #expect(!replayed)
        #expect(actions == 2)
    }

    @Test func lostConflictConfirmationRefreshesInsteadOfReplaying() async throws {
        var reads = 0, confirmations = 0
        let conflict: JSON = ["kind": "resolve", "id": "a", "edits": [["id": 12, "action": "remove"]],
                              "exclude_ids": ["b"]]
        let model = CalendarCoordinator { method, _, body, _ in
            if method == .get { reads += 1; return fixture }
            #expect(body?["command"] == conflict)
            if body?["fingerprint"] == "mark" {
                confirmations += 1
                throw URLError(.networkConnectionLost)
            }
            return ["fingerprint": "mark", "applied": false, "state": fixture]
        }
        await model.load()
        await model.preview(conflict)
        let review = try #require(model.review)
        _ = await model.confirm(review)
        _ = await model.confirm(review)
        #expect(confirmations == 1)
        #expect(reads == 2)
        #expect(model.review == nil)
        #expect(model.error != nil)
    }

    @Test func retryRequiresTheCurrentConflictsAndFreshConfirmation() async throws {
        let original: JSON = ["kind": "resolve", "id": "a", "edits": [["id": 12, "action": "remove"]],
                              "exclude_ids": ["b"]]
        let replacement = original.merging(["edits": [["id": 18, "action": "remove"]], "exclude_ids": ["c"]])
        let changed = fixture.merging(["occurrences": [
            ["id": "a", "status": "pending", "overlaps": [["id": 18]], "competing_ids": ["c"]],
            ["id": "c", "status": "pending"]
        ]])
        let applied = fixture.merging(["occurrences": [["id": "c", "status": "excluded"]]])
        var actions = 0
        let model = CalendarCoordinator { method, path, body, _ in
            if method == .get { return actions < 2 ? fixture : actions < 4 ? changed : applied }
            #expect(path == "google-calendar/action")
            actions += 1
            #expect(body?["command"] == (actions <= 2 ? original : replacement))
            switch actions {
            case 1: return ["fingerprint": "first", "applied": false, "state": fixture]
            case 2:
                #expect(body?["fingerprint"] == "first")
                throw URLError(.networkConnectionLost)
            case 3: return ["fingerprint": "second", "applied": false, "state": applied]
            default:
                #expect(body?["fingerprint"] == "second")
                return ["applied": true, "state": applied]
            }
        }
        await model.load()
        let firstShown = try #require(model.event("a"))
        await model.preview(original, reviewing: firstShown)
        let first = try #require(model.review)
        #expect(await model.confirm(first) == false)
        let current = try #require(model.event("a"))
        #expect(firstShown != current)
        await model.preview(original, reviewing: firstShown)
        await model.preview(original.merging(["exclude_ids": []]), reviewing: current)
        await model.preview(original.merging(["edits": []]), reviewing: current)
        #expect(actions == 2 && model.review == nil && model.error != nil)
        await model.preview(replacement, reviewing: current)
        let second = try #require(model.review)
        #expect(await model.confirm(first) == false)
        #expect(await model.confirm(second))
        #expect(model.event("a") == nil && model.event("c")?["status"] == "excluded")
        await model.preview(replacement, reviewing: current)
        #expect(model.review == nil && actions == 4)
    }

    @Test func moveRequiresFutureEligibleEventAndBindsStartToPreview() throws {
        let now = try Date("2026-12-20T20:00:00Z", strategy: .iso8601)
        let start = now.addingTimeInterval(3600)
        var block: JSON = ["id": 3, "start_at": "2026-12-20T22:00:00+00:00", "google_calendar": ["move": "ready"]]
        let command = try CalendarMoveReview.proposal(block: block, start: start, now: now)
        let review = try CalendarMoveReview(proposal: command,
                                           response: ["preview": "sealed", "details": ["Guests will be notified"]])
        #expect(review.request == ["block_id": 3, "start_at": "2026-12-20T21:00:00Z", "preview": "sealed"])
        #expect(throws: URLError.self) { try CalendarMoveReview(proposal: command, response: [:]) }
        #expect(throws: URLError.self) { try CalendarMoveReview.proposal(block: block, start: now, now: now) }
        for meta: JSON in [["move": "ready", "frozen": true], ["move": "needs_consent"], ["move": "unavailable"]] {
            block["google_calendar"] = meta
            #expect(throws: URLError.self) { try CalendarMoveReview.proposal(block: block, start: start, now: now) }
        }
    }
}
