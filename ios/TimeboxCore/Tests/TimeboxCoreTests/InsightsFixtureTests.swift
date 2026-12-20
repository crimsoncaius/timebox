import Foundation
import Testing
@testable import TimeboxCore

/// Shares only the disposable server with TrackingFixtureTests. Bob has a separate timeline.
@Test(.enabled(if: ProcessInfo.processInfo.environment["TIMEBOX_TRACKING_FIXTURE"] == "1"))
func insightsAgainstDisposableAccount() async throws {
    let origin = URL(string: "http://127.0.0.1:18266")!
    let api = try TimeboxAPI(baseURL: origin)
    let grant = TimeboxRequest(.post, "auth/v1/token", query: [.init(name: "grant_type", value: "dev")],
                               body: try JSONEncoder().encode(["profile": "bob"]))
    let auth = try await api.send(grant, as: JSON.self)
    let token = try #require(auth["access_token"].string)
    func request(_ method: TimeboxRequest.Method, _ path: String, _ body: JSON? = nil,
                 _ query: [String: String] = [:]) async throws -> JSON {
        let args = query.map { URLQueryItem(name: $0.key, value: $0.value) }
        let request = TimeboxRequest(method, path, query: args, body: try body.map { try JSONEncoder().encode($0) })
        let data = try await api.data(for: request, bearer: token)
        return data.isEmpty ? .null : try JSONDecoder().decode(JSON.self, from: data)
    }
    _ = try await request(.post, "auth/session", ["timezone": "Asia/Singapore"])
    let initial = try await request(.get, "activity")
    // Keep the synthetic interval on the same Reporting Day, even when the test
    // starts just after midnight UTC.
    let testZone = Calendar(identifier: .gregorian).dateComponents(in: .gmt, from: Date()).hour == 0
        ? "Asia/Tokyo" : "UTC"
    let zone = try await request(.put, "activity/reporting-timezone", ["timezone": .string(testZone)])
    #expect(zone["reporting_timezone"].string == testZone)
    let dates = InsightDates(ReportingClock(timeZone: try #require(TimeZone(identifier: testZone))))
    let instant = try #require(TrackingTime.parse(zone["server_at"]))
    let today = dates.key(instant)
    let first = dates.key(dates.start(instant, unit: "week"))
    let type = try #require(zone["task_types"].array.first)
    let goalFields: JSON = ["task_type_id": type["id"], "unit": "week", "interval": 1, "target_minutes": 60]
    let goal = try await request(.post, "time-goals", goalFields.merging(["start_date": .string(first)]))
    try #require(goal.id > 0)
    var journal = TrackingJournal(account: UUID(), origin: origin)
    try journal.accept(zone)
    let operation = try journal.append(.add, now: instant,
                                        start: instant.addingTimeInterval(-1080), end: instant.addingTimeInterval(-180),
                                        fields: ["task_type_id": type["id"], "name": "iPhone goal"])
    try journal.accept(await request(.post, "activity/commands", journal.first), acknowledging: operation)
    let recorded = try #require(journal.timeline.records.first { $0["name"] == "iPhone goal" })
    let periodQuery = ["anchor": today, "week": first]
    let credited = try await request(.get, "time-goals/\(goal.id)/period", nil, periodQuery)
    #expect(credited["period"]["blocks"].array.contains { $0.id == recorded.id })
    _ = try await request(.patch, "time-goals/\(goal.id)/target", ["target_minutes": 120])
    let updated = try await request(.get, "time-goals/\(goal.id)/period", nil, periodQuery)
    #expect(updated["period"]["target_minutes"] == 60)
    #expect(updated["next_target_minutes"] == 120)
    let trends = try await request(.get, "trends", nil, ["period": "custom", "start": first, "end": today])
    #expect((trends["duration_seconds"].double ?? 0) > 0)
    #expect(trends["timezone"].string == testZone)
    let month = try await request(.get, "days/chronicle", nil, ["month": String(today.prefix(7))])
    #expect(month["days"].array.contains { ($0["actual_count"].int ?? 0) > 0 })
    let history = try await request(.get, "change-history", nil, ["source": "manual", "order": "oldest"])
    let details = history["items"].array.flatMap { $0["details"].array }
    #expect(details.contains { $0.string?.contains("iPhone goal") == true })
    let newGoal = try await request(.post, "time-goals/\(goal.id)/replace", goalFields.merging(["unit": "day"]))
    #expect(newGoal.id != goal.id)
    _ = try await request(.delete, "time-goals/\(newGoal.id)")
    _ = try await request(.delete, "time-goals/\(goal.id)")
    let removed = try journal.append(.delete, now: .now, target: recorded, start: TrackingTime.parse(recorded["start_at"]),
                                     end: TrackingTime.parse(recorded["end_at"]))
    try journal.accept(await request(.post, "activity/commands", journal.first), acknowledging: removed)
    let restored = try await request(.put, "activity/reporting-timezone", ["timezone": initial["reporting_timezone"]])
    #expect(restored["records"] == initial["records"])
}
