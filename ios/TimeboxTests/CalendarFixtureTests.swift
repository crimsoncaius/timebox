import Foundation
import Testing
import TimeboxCore
@testable import Timebox

/// ios/Testing/calendar_fixture.py supplies a disposable account server. The
/// consent URLs are parsed locally. Nothing is opened in a browser or at Google.
@MainActor
struct CalendarFixtureTests {
    @Test(.enabled(if: ProcessInfo.processInfo.environment["TIMEBOX_CALENDAR_FIXTURE"] == "1"),
          .timeLimit(.minutes(1)))
    func importResolveMoveAndDisconnect() async throws {
        let api = try TimeboxAPI(baseURL: #require(URL(string: "http://127.0.0.1:18436")))
        func provider() async throws -> JSON {
            try await api.send(.init(.get, "ios-calendar-fixture"), as: JSON.self)
        }
        let marker = try await provider()
        try #require(marker["script"] == "calendar-move-v1" && marker["attempts"] == 0)
        let date = try #require(marker["day"].string)
        let grant = TimeboxRequest(.post, "auth/v1/token", query: [.init(name: "grant_type", value: "dev")],
                                   body: try JSONEncoder().encode(["profile": "alice"]))
        let token = try await api.send(grant, as: JSON.self)
        let bearer = try #require(token["access_token"].string)
        func request(_ method: TimeboxRequest.Method, _ path: String, _ body: JSON? = nil,
                     _ query: [URLQueryItem] = []) async throws -> JSON {
            let input = TimeboxRequest(method, path, query: query, body: try body.map { try JSONEncoder().encode($0) })
            return try await api.send(input, bearer: bearer, as: JSON.self)
        }
        _ = try await request(.post, "auth/session", ["timezone": "Asia/Singapore"])
        let origin = try #require(URL(string: "https://calendar.example.invalid"))
        let model = CalendarCoordinator(origin: origin, request: request)
        func connect(moves: Bool) async throws {
            let consent = await model.connect(moves: moves)
            let url = try #require(consent)
            let items = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems
            let state = try #require(items?.first { $0.name == "state" }?.value)
            _ = try await api.data(for: .init(.get, "google-calendar/callback", query: [
                .init(name: "state", value: state), .init(name: "code", value: moves ? "moves" : "read")
            ]))
            await model.load()
            try #require(model.connected && model.state["moves_enabled"].bool == moves)
        }
        func blocks() async throws -> [JSON] {
            try await request(.get, "days/\(date)")["time_blocks"].array
        }
        func apply(_ command: JSON, reviewing event: JSON? = nil) async throws {
            await model.preview(command, reviewing: event)
            let review = try #require(model.review, "Preview failed. \(model.error ?? "")")
            let confirmed = await model.confirm(review)
            try #require(confirmed, "Confirmation failed. \(model.error ?? "")")
            let duplicate = await model.confirm(review)
            #expect(!duplicate)
        }

        await model.load()
        try #require(model.configured && !model.connected)
        try await connect(moves: false)
        await model.preview(["kind": "select", "selected": ["primary"]])
        let selection = try #require(model.review)
        let before = try await blocks()
        #expect(before.isEmpty)
        let selected = await model.confirm(selection)
        try #require(selected && model.savedSelection == ["primary"])
        let imported = try await blocks()
        try #require(imported.count == 1 && imported.first?["name"] == "Standup")
        #expect(imported.first?["google_calendar"]["move"] == "needs_consent")
        let meeting = try #require(model.attention.first { $0["name"] == "Review" })
        let peer = try #require(model.attention.first { $0["name"] == "Overlap" })
        #expect(meeting["competing_ids"].array == [peer["id"]])
        let tasks = try await request(.get, "tasks")["items"].array
        let task = try #require(tasks.first { $0["title"] == "Draft weekly plan" })
        let type = try await request(.post, "task-types", ["name": "Fixture meetings"])
        let metadata = CalendarMetadata(event: meeting, taskID: task.id, typeID: type.id, note: "Timebox only")
        let command = try metadata.command(tasks: CalendarTask.flatten(tasks), types: [type]) { $0 }
        try await apply(command, reviewing: meeting)
        let updated = try #require(model.attention.first { $0["id"] == meeting["id"] })
        #expect(updated["note"] == "Timebox only" && updated["task_id"] == task["id"])
        try await apply(["kind": "resolve", "id": meeting["id"], "exclude_ids": [peer["id"]]], reviewing: updated)
        let excluded = try #require(model.attention.first)
        try #require(excluded["id"] == peer["id"] && excluded["status"] == "excluded")
        try await apply(["kind": "include", "id": peer["id"]], reviewing: excluded)
        let pending = try #require(model.attention.first)
        try #require(pending["id"] == peer["id"] && pending["status"] == "pending")
        try await apply(["kind": "exclude", "id": peer["id"]], reviewing: pending)
        #expect(model.attention.first?["status"] == "excluded")

        try await connect(moves: true)
        func reviewBlock() async throws -> JSON {
            let plans = try await blocks()
            try #require(plans.count == 2)
            let block = try #require(plans.first { $0["name"] == "Review" })
            #expect(block["task_id"] == task["id"] && block["task_type_id"] == type["id"])
            #expect(block["note"] == "Timebox only" && block["google_calendar"]["move"] == "ready")
            return block
        }
        let original = try await reviewBlock()
        let start = try #require(CalendarCoordinator.date(original["start_at"]))
        #expect(start == CalendarCoordinator.date(marker["start"]))
        let target = start.addingTimeInterval(7200)
        func previewMove(_ block: JSON) async throws -> CalendarMoveReview {
            let body = try CalendarMoveReview.proposal(block: block, start: target, now: .now)
            let result = try await request(.post, "google-calendar/move", body)
            return try CalendarMoveReview(proposal: body, response: result)
        }
        func expectConflict(_ review: CalendarMoveReview) async throws {
            do {
                _ = try await request(.post, "google-calendar/move", review.request)
                Issue.record("Unexpectedly accepted a rejected or stale move")
            } catch let error as HTTPFailure {
                #expect(error.status == 409)
            }
        }
        let first = try await previewMove(original)
        #expect(first.details.contains("Google Calendar will notify any guests."))
        let untouched = try await provider()
        #expect(untouched["attempts"] == 0)
        try await expectConflict(first)
        let rejected = try await provider()
        #expect(rejected["attempts"] == 1 && rejected["start"] == marker["start"])
        let unchanged = try await reviewBlock()
        #expect(unchanged.id == original.id && unchanged["start_at"] == original["start_at"])
        #expect(unchanged["end_at"] == original["end_at"])

        let fresh = try await previewMove(unchanged)
        _ = try await request(.post, "google-calendar/move", fresh.request)
        try await expectConflict(fresh)
        await model.sync()
        try #require(model.error == nil)
        let remote = try await provider()
        #expect(remote["attempts"] == 2 && CalendarCoordinator.date(remote["start"]) == target)
        let moved = try await reviewBlock()
        #expect(moved.id == original.id && CalendarCoordinator.date(moved["start_at"]) == target)
        #expect(CalendarCoordinator.date(moved["end_at"]) == target.addingTimeInterval(3600))

        try await apply(["kind": "disconnect"])
        #expect(!model.connected && model.savedSelection.isEmpty && model.state["account"] == "primary")
        let remaining = try await blocks()
        #expect(remaining.isEmpty)
        try await apply(["kind": "forget"])
        #expect(model.state["account"].isNull && model.events.isEmpty)
    }
}
