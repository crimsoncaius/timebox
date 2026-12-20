import Foundation
import Observation
import TimeboxCore

/// A previously linked Task can still be displayed after completion. Only
/// eligible Tasks and Sessions are offered when choosing a different link.
struct CalendarTask: Identifiable, Equatable {
    let id: Int
    let title: String
    let context: String
    let eligible: Bool
    var label: String { title + " · " + context }

    static func flatten(_ tasks: [JSON], projects: [JSON] = []) -> [Self] {
        let names = Dictionary(projects.compactMap { project in
            project["name"].string.map { (project.id, $0) }
        }, uniquingKeysWith: { first, _ in first })
        var result = [Self]()
        var seen = Set<Int>()
        func visit(_ row: JSON) {
            if row.id != 0, seen.insert(row.id).inserted {
                let kind = row["recurrence_kind"]
                let context = row["project"]["name"].string ?? row["project_id"].int.flatMap { names[$0] }
                    ?? row["recurring_template_title"].string ?? "No Project"
                let eligible = row["status"] != "completed" && kind != "quota_parent" &&
                    (row["parent_id"].isNull || kind == "quota_session") &&
                    row["deleted_at"].isNull && row["archived_at"].isNull
                result.append(Self(id: row.id, title: row["title"].string ?? "Task \(row.id)",
                                   context: context, eligible: eligible))
            }
            row["session_tasks"].array.forEach(visit)
        }
        tasks.forEach(visit)
        return result
    }

    static func matches(_ tasks: [Self], query: String) -> [Self] {
        let words = query.split(whereSeparator: \.isWhitespace).map(String.init)
        return tasks.filter { task in
            task.eligible && words.allSatisfy {
                task.title.localizedCaseInsensitiveContains($0) || task.context.localizedCaseInsensitiveContains($0)
            }
        }
    }
}

struct CalendarMetadata {
    let event: JSON
    let taskID: Int?
    let typeID: Int?
    let note: String

    /// The Calendar route only accepts server IDs. Never substitute a clear
    /// when a queued Task or Task Type failed to sync or disappeared.
    func command(tasks: [CalendarTask], types: [JSON], resolve: (Int) -> Int) throws -> JSON {
        var command: JSON = ["kind": "metadata", "id": event["id"], "task_id": .null,
                             "task_type_id": .null, "note": .string(note)]
        if let taskID {
            let id = resolve(taskID)
            guard id > 0, id == event["task_id"].int || tasks.contains(where: { $0.id == id && $0.eligible }) else {
                throw PlannerFailure.waiting
            }
            command["task_id"] = .int(id)
        }
        if let typeID {
            let id = resolve(typeID)
            guard id > 0, id == event["task_type_id"].int || types.contains(where: { $0.id == id }) else {
                throw PlannerFailure.waiting
            }
            command["task_type_id"] = .int(id)
        }
        return command
    }
}

/// Only the server may authorize a change. Confirm exactly the command and
/// fingerprint reviewed together, including the order of selected calendars.
struct CalendarReview: Identifiable {
    let id = UUID()
    let command: JSON
    let fingerprint: String
    let before: [JSON]
    let after: [JSON]
    let pending: Int

    init(command: JSON, response: JSON) throws {
        guard let mark = response["fingerprint"].string, !mark.isEmpty,
              response["applied"].bool == false else { throw URLError(.cannotParseResponse) }
        self.command = command
        fingerprint = mark
        let previous = response["before"].array
        let proposed = response["after"].array
        let old = Dictionary(grouping: previous, by: \.id)
        let new = Dictionary(grouping: proposed, by: \.id)
        before = previous.filter { new[$0.id]?.first != $0 }
        after = proposed.filter { old[$0.id]?.first != $0 }
        pending = response["state"]["occurrences"].array.filter { $0["status"] == "pending" }.count
    }

    var confirmation: JSON { ["command": command, "fingerprint": .string(fingerprint)] }

    var explanation: String {
        switch command["kind"].string {
        case "select": "Update imported plans using the selected calendars in this order."
        case "disconnect": "Remove future imported plans and disconnect Google. Keep started plans and remembered choices."
        case "forget": "Disconnect Google, remove future imports and forget calendar choices and cached details. Started plans stay in Timebox."
        case "exclude": "Leave this meeting out until its scheduled time changes in Google."
        case "include": "Include this meeting again. Overlapping plans may need attention."
        case "resolve": "Make room for this meeting in Timebox. Google events keep their original times."
        default: "Update the Task, Task Type and Supporting Note in Timebox only."
        }
    }
}

struct CalendarMoveReview {
    let request: JSON
    let details: [String]

    static func proposal(block: JSON, start: Date, now: Date) throws -> JSON {
        let metadata = block["google_calendar"]
        guard block.id > 0, metadata["move"] == "ready", metadata["frozen"].bool != true,
              let original = CalendarCoordinator.date(block["start_at"]), original > now,
              start > now, start != original else { throw URLError(.badURL) }
        return ["block_id": block["id"], "start_at": .string(start.ISO8601Format())]
    }

    init(proposal: JSON, response: JSON) throws {
        var body = proposal
        guard let ticket = response["preview"].string, !ticket.isEmpty,
              !response["details"].array.isEmpty else { throw URLError(.cannotParseResponse) }
        body["preview"] = .string(ticket)
        request = body
        details = response["details"].array.compactMap(\.string)
    }
}

@MainActor @Observable
final class CalendarCoordinator {
    typealias Request = @MainActor (TimeboxRequest.Method, String, JSON?, [URLQueryItem]) async throws -> JSON
    let day: String?
    private let origin: URL?
    private let request: Request
    private(set) var state: JSON = .null
    private(set) var busy = false
    private var readFailed = false
    var unavailable: Bool { readFailed && !busy }
    var waitingForGoogle = false
    var error: String?
    var message: String?
    var order: [String]?
    var review: CalendarReview?

    init(day: String? = nil, origin: URL? = nil, request: @escaping Request) {
        self.day = day
        self.origin = origin
        self.request = request
    }

    var connected: Bool { state["connected"].bool == true }
    var configured: Bool { state["configured"].bool == true }
    var events: [JSON] { state["occurrences"].array }
    var savedSelection: [String] { state["selected"].array.compactMap(\.string) }
    var selected: [String] { order ?? savedSelection }
    var calendars: [JSON] { state["calendars"].array }
    var attention: [JSON] { events.filter { ["excluded", "pending"].contains($0["status"].string) } }

    nonisolated static func date(_ value: JSON) -> Date? {
        guard let raw = value.string else { return nil }
        return (try? Date(raw, strategy: .iso8601)) ??
            (try? Date(raw, strategy: Date.ISO8601FormatStyle(includingFractionalSeconds: true)))
    }

    nonisolated static func identifier(_ value: JSON) -> String { value["id"].string ?? "" }

    nonisolated static func googleURL(_ value: JSON, origin: URL, moves: Bool = false) -> URL? {
        guard origin.scheme == "https", let raw = value.string,
              raw.hasPrefix("https://accounts.google.com/o/oauth2/v2/auth?"),
              let url = URL(string: raw, encodingInvalidCharacters: false), url.fragment == nil,
              let items = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems,
              Set(items.map(\.name)).count == items.count else { return nil }
        let parameters = Dictionary(uniqueKeysWithValues: items.map { ($0.name, $0.value ?? "") })
        // FastAPI uses form encoding for the scope separator. URLComponents
        // decodes %20 but preserves a literal plus.
        let scopes = (parameters["scope"] ?? "").replacingOccurrences(of: "+", with: " ")
            .split(separator: " ").map(String.init)
        var expected: Set<String> = ["https://www.googleapis.com/auth/calendar.calendarlist.readonly",
                                     "https://www.googleapis.com/auth/calendar.events.readonly"]
        if moves { expected.insert("https://www.googleapis.com/auth/calendar.events.owned") }
        guard parameters["response_type"] == "code", parameters["state"]?.isEmpty == false,
              scopes.count == expected.count, Set(scopes) == expected,
              parameters["code_challenge_method"] == "S256", parameters["code_challenge"]?.isEmpty == false,
              parameters["redirect_uri"] == origin.appending(path: "google-calendar/callback").absoluteString
        else { return nil }
        return url
    }

    nonisolated static func failure(_ error: Error) -> String {
        if let http = error as? HTTPFailure {
            switch http.status {
            case 409: return http.detail ?? "The calendar changed. Review a new preview before confirming."
            case 422: return "Check the selected meetings and times, then try again."
            case 428: return "Sign out and sign in again to change your Calendar connection."
            default: return "Timebox couldn’t complete this request. Please try again."
            }
        }
        return "Couldn’t check Calendar. Sync pending changes and check your connection, then try again."
    }

    func load() async {
        guard !busy else { return }
        busy = true
        defer { busy = false }
        error = nil
        await read()
    }

    private func read() async {
        do {
            let query = day.map { [URLQueryItem(name: "date", value: $0)] } ?? []
            let next = try await request(.get, "google-calendar", nil, query)
            guard next["configured"].bool != nil, next["connected"].bool != nil else {
                throw URLError(.cannotParseResponse)
            }
            if next["account"] != state["account"] || next["connected"] != true { order = nil }
            state = next
            if order == savedSelection { order = nil }
            readFailed = false
            if connected && state["error"].isNull { waitingForGoogle = false }
        } catch is CancellationError {
        } catch {
            readFailed = true
            self.error = Self.failure(error)
        }
    }

    func connect(moves: Bool) async -> URL? {
        guard !busy, configured, !unavailable, !moves || connected else { return nil }
        guard let origin, origin.scheme == "https" else {
            error = "Google Calendar consent needs a hosted Timebox account."
            return nil
        }
        busy = true
        defer { busy = false }
        error = nil
        message = nil
        do {
            let result = try await request(.post, "google-calendar/connect", nil,
                                           [.init(name: "moves", value: String(moves))])
            guard let url = Self.googleURL(result["url"], origin: origin, moves: moves) else {
                error = "Couldn’t verify the requested Google Calendar permissions. Try connecting again."
                return nil
            }
            waitingForGoogle = true
            return url
        } catch {
            self.error = Self.failure(error)
            return nil
        }
    }

    func sync() async {
        guard !busy, connected, !unavailable else { return }
        busy = true
        defer { busy = false }
        error = nil
        message = nil
        do {
            _ = try await request(.post, "google-calendar/refresh", nil, [])
            await read()
        } catch { self.error = Self.failure(error) }
    }

    func event(_ id: String) -> JSON? { attention.first { $0["id"].string == id } }

    func preview(_ command: JSON, reviewing shown: JSON? = nil) async {
        guard !busy, !unavailable, review == nil else { return }
        if let id = command["id"].string {
            // The backend applies edits by block ID. Never carry edits from an
            // old conflict into a preview for a different set of overlaps.
            guard let current = event(id), shown == nil || shown == current,
                  Set(command["edits"].array.map(\.id)).isSubset(of: current["overlaps"].array.map(\.id)),
                  Set(command["exclude_ids"].array.compactMap(\.string))
                    .isSubset(of: current["competing_ids"].array.compactMap(\.string)) else {
                error = "The meeting or its conflicts changed. Review the current plans and try again."
                return
            }
        }
        busy = true
        defer { busy = false }
        error = nil
        message = nil
        do {
            let result = try await request(.post, "google-calendar/action", ["command": command], [])
            review = try CalendarReview(command: command, response: result)
        } catch {
            if (error as? HTTPFailure)?.status == 409 { await read() }
            self.error = Self.failure(error)
        }
    }

    @discardableResult func confirm(_ current: CalendarReview) async -> Bool {
        guard !busy, current.id == review?.id else { return false }
        busy = true
        defer { busy = false }
        error = nil
        review = nil
        do {
            let response = try await request(.post, "google-calendar/action", current.confirmation, [])
            guard response["applied"].bool == true else { throw URLError(.cannotParseResponse) }
            order = nil
            message = "Calendar plan updated."
            await read()
            return true
        } catch {
            // A lost confirmation may already have applied. Refresh, never replay.
            await read()
            self.error = Self.failure(error)
            return false
        }
    }
}
