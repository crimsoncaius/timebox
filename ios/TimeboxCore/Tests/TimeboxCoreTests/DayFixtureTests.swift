import Foundation
import Testing
@testable import TimeboxCore

/// Requires New User on a fresh disposable fixture. This test never uses a
/// deployment URL, a device session, Calendar or an Assistant provider.
@Suite(.serialized, .enabled(if: ProcessInfo.processInfo.environment["TIMEBOX_DAY_FIXTURE"] == "1"))
struct DayFixtureTests {
    private let api: TimeboxAPI
    let axis = DayAxis(clock: ReportingClock(timeZone: TimeZone(identifier: "Asia/Singapore")!))

    init() throws {
        let port = try #require(Int(ProcessInfo.processInfo.environment["TIMEBOX_DAY_FIXTURE_PORT"] ?? "18268"))
        try #require((1024...65534).contains(port))
        api = try TimeboxAPI(baseURL: #require(URL(string: "http://127.0.0.1:\(port)")))
    }

    func request(_ method: TimeboxRequest.Method, _ path: String, token: String,
                 body: JSON? = nil, query: [URLQueryItem] = []) async throws -> JSON {
        let request = TimeboxRequest(method, path, query: query, body: try body.map { try JSONEncoder().encode($0) })
        let bytes = try await api.data(for: request, bearer: token)
        return bytes.isEmpty ? .null : try JSONDecoder().decode(JSON.self, from: bytes)
    }

    func session() async throws -> String {
        let grant = TimeboxRequest(.post, "auth/v1/token", query: [.init(name: "grant_type", value: "dev")],
                                   body: try JSONEncoder().encode(["profile": "new"]))
        let auth = try await api.send(grant, as: JSON.self)
        let bearer = try #require(auth["access_token"].string)
        _ = try await request(.post, "auth/session", token: bearer, body: ["timezone": "Asia/Singapore"])
        return bearer
    }

    private func submit(_ action: JSON, token: String) async throws -> JSON {
        var journal = PlannerJournal()
        let op = try journal.append(action)
        return try await request(.post, "sync/battle-plan/commands", token: token, body: journal.command(op))
    }

    @Test func twoDatesOneMinuteStaleNoteAndOvernightMove() async throws {
        let token = try await session()
        let snapshot = try await request(.post, "sync/battle-plan/snapshot", token: token,
                                         body: ["revision": .null, "window": true, "operations": []])
        let today = try #require(snapshot["days"].array.dropFirst().first?["date"].string)
        let first = try Date(today + "T18:53:00+08:00", strategy: .iso8601)
        let next = axis.shift(first, by: 1)
        let tomorrow = axis.clock.dateKey(for: next)
        let task1 = try await submit(["kind": "create", "values": ["title": "Day Active", "status": "in_progress"]],
                                     token: token)
        let task2 = try await submit(["kind": "create", "values": ["title": "Day To Do", "status": "open"]], token: token)
        let a = DayItem(kind: .draft, record: ["id": task1["task_id"]], sourceDate: today,
                        interval: DateInterval(start: first, duration: 60))
        let b = DayItem(kind: .draft, record: ["id": task2["task_id"]], sourceDate: tomorrow,
                        interval: DateInterval(start: next.addingTimeInterval(3600), duration: 1800))
        let values = try DayPlanning.session([a, b], existing: [], axis: axis)
        _ = try await submit(DayPlanning.action("plan", values: values, axis: axis), token: token)

        let reader = try await session()
        let initial = try await request(.get, "days/\(today)", token: reader)
        let original = try #require(initial["time_blocks"].array.first { $0["task_id"] == task1["task_id"] })
        let block = try #require(DayItem.planned(original, on: first, axis: axis, grid: true))
        #expect(block.interval == a.interval)
        let following = try await request(.get, "days/\(tomorrow)", token: reader)
        #expect(following["time_blocks"].array.contains { $0["task_id"] == task2["task_id"] })

        let note: JSON = ["note": "Synthetic supporting note"]
        let edit = DayPlanning.action("block_edit", date: today, values: note, item: block, axis: axis)
        _ = try await submit(edit, token: reader)
        let after = try await request(.get, "days/\(today)", token: reader)
        let saved = try #require(after["time_blocks"].array.first { $0.id == original.id })
        #expect(saved["note"] == note["note"])
        let stale = DayPlanning.action("block_delete", date: today, values: [:], item: block, axis: axis)
        do {
            _ = try await submit(stale, token: reader)
            Issue.record("Stale delete accepted")
        } catch let error as HTTPFailure { #expect(error.status == 409) }

        let span = DateInterval(start: next.addingTimeInterval(-420), duration: 900)
        let update = try DayPlanning.timing(span, editing: block, exact: false, axis: axis)
        let path = "days/\(today)/blocks/\(original.id)"
        _ = try await request(.patch, path, token: reader, body: update)
        let other = try await session()
        for key in [today, tomorrow] {
            let day = try await request(.get, "days/\(key)", token: other)
            let both = try #require(day["time_blocks"].array.first { $0.id == original.id })
            #expect(DayAxis.parse(both["start_at"]) == span.start)
            #expect(DayAxis.parse(both["end_at"]) == span.end)
            #expect(both["note"] == note["note"])
        }

        // The second placement overlaps the saved Task on tomorrow's Day.
        let conflict: JSON = ["placements": [
            ["date": .string(today), "task_id": task1["task_id"], "start_minute": 100, "end_minute": 150],
            ["date": .string(tomorrow), "task_id": task2["task_id"], "start_minute": 55, "end_minute": 100]
        ]]
        do {
            _ = try await submit(DayPlanning.action("plan", values: conflict, axis: axis), token: other)
            Issue.record("Overlapping plan accepted")
        } catch let error as HTTPFailure { #expect([409, 422].contains(error.status)) }
        let final = try await request(.get, "days/\(today)", token: other)
        #expect(final["time_blocks"].array.allSatisfy { $0["start_minute"] != 100 })
        _ = try await request(.delete, path, token: other)
        let remaining = try await request(.get, "days/\(tomorrow)", token: other)
        #expect(remaining["time_blocks"].array.allSatisfy { $0.id != original.id })

        let type = try await request(.post, "task-types", token: other, body: ["name": "Synthetic routine"])
        let task = try await request(.post, "tasks", token: other,
                                     body: ["title": "Typed Task", "task_type_id": type["id"]])
        var create = DayPlanning.typeSelection(nil, explicit: true, editing: nil, linked: true, types: [])
        create["task_id"] = task["id"]
        create["start_minute"] = 480
        create["end_minute"] = 540
        create["lane"] = "planned"
        let command = DayPlanning.action("block_create", date: today, values: create, task: task, axis: axis)
        _ = try await submit(command, token: other)
        let refreshed = try await request(.get, "days/\(today)", token: token)
        let typed = try #require(refreshed["time_blocks"].array.first { $0["task_id"] == task["id"] })
        #expect(typed["task_type"]["name"] == "unspecified")
    }
}
