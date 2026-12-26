import Foundation
import TimeboxCore

enum VoicePolicy {
    static let maximumBytes = 16_000 * 2 * 30

    // Internal dictation is editable. A dock command can change activity
    // immediately after Send, so resolve conflicting readings before review.
    static func checksCommand(automatic: Bool, screen: JSON) -> Bool {
        automatic || (screen["page"].string.map { $0 != "assistant" } ?? false)
    }

    static func transcription(pcm: Data, hints: [String], retained: Bool = false) throws -> TimeboxRequest {
        guard !pcm.isEmpty, pcm.count < maximumBytes, pcm.count.isMultiple(of: 2), hints.count <= 40 else {
            throw TrackingError("Record a shorter request or type it.")
        }
        var body: JSON = ["pcm": .string(pcm.base64EncodedString()), "hints": .array(hints.map(JSON.string))]
        if retained { body["retained"] = true }
        let encoder = JSONEncoder()
        // The server budgets for Base64 plus hints. Escaping each slash in
        // near-silent signed PCM can almost double the JSON request size.
        encoder.outputFormatting = .withoutEscapingSlashes
        return try TimeboxRequest(.post, "assistant/transcribe", body: encoder.encode(body))
    }

    private static func printable(_ character: Unicode.Scalar) -> Bool {
        if character == " " { return true }
        switch character.properties.generalCategory {
        case .control, .format, .privateUse, .surrogate, .unassigned,
             .lineSeparator, .paragraphSeparator, .spaceSeparator: return false
        default: return true
        }
    }

    static func hints(personal: Bool, records: [JSON], types: [JSON], tasks: [JSON]) -> [String] {
        var terms = ["Timebox", "Tasks", "Quick Tracking", "Task Type", "Actual Block", "Planned Block"]
        guard personal else { return terms }
        let recent = records.sorted { ($0["start_at"].string ?? "") > ($1["start_at"].string ?? "") }
        var seen = Set(terms.map { $0.lowercased() })
        let names = recent.prefix(30).flatMap { [$0["name"], $0["task"]["title"]] }
            + types.map { $0["name"] } + tasks.map { $0["title"] }
        for value in names {
            guard let name = value.string?.trimmingCharacters(in: .whitespacesAndNewlines),
                  (2...64).contains(name.unicodeScalars.count),
                  name.unicodeScalars.allSatisfy(printable),
                  seen.insert(name.lowercased()).inserted else { continue }
            terms.append(name)
            if terms.count == 40 { break }
        }
        return terms
    }

    struct Reading: Sendable {
        let text: String
        let confidence: Float?
    }

    static func preferred(_ readings: [Reading], hints: [String]) -> String? {
        guard let first = readings.first else { return nil }
        guard let score = first.confidence else { return first.text }
        let words = first.text.lowercased().split(separator: " ").map(String.init)
        for other in readings.prefix(5).dropFirst() {
            guard let confidence = other.confidence, confidence >= score - 0.05 else { continue }
            let alternative = other.text.lowercased().split(separator: " ").map(String.init)
            guard words.count == alternative.count + 1 else { continue }
            for i in alternative.indices {
                let joined = words[i] + words[i+1]
                guard joined == alternative[i], hints.contains(where: { $0.lowercased() == joined }),
                      joined == "timebox" || words.prefix(i).contains(where: { ["named", "called", "task"].contains($0) })
                else { continue }
                var copy = words
                copy.replaceSubrange(i...i+1, with: [joined])
                if copy == alternative { return other.text }
            }
        }
        return first.text
    }

    static func conflict(_ transcript: String, alternatives: [Reading], cloud: Bool) -> String? {
        let text = transcript.lowercased()
        let starts = /\b(start(ed|ing)?|begin|began|switch)\b|^(track|record)\b/
        let stops = /\b(stop(ped|ping)?|finish(ed)?|end(ed)?)\b/
        let negated = /\b(not|never|don['’]?t|no|cancel)\b/
        let action = "I couldn’t tell whether to start or stop. Repeat the request or type it."
        if text.contains(starts) && text.contains(stops) { return action }
        if !cloud && text.contains(/^stop\s+(?:tracking\s+(?!(?:now|at|since|from|please|this|it)\b)[a-z]+|.+\bon (?:the )?task\b)/) {
            return action
        }
        for reading in alternatives.prefix(5) {
            if !cloud, let score = reading.confidence, let top = alternatives.first?.confidence, score < top - 0.05 { continue }
            let other = reading.text.lowercased()
            if text.contains(negated) != other.contains(negated) {
                return "The readings disagree about a negative word. Repeat the request or type it."
            }
            if (text.contains(stops) && other.contains(starts)) || (text.contains(starts) && other.contains(stops)) ||
                (cloud && text.contains(stops) != other.contains(stops)) { return action }
            if times(text) != times(other) { return "I heard two different times. Repeat the request or type it." }
            if cloud { break }
        }
        return nil
    }

    private static func times(_ text: String) -> [String] {
        let small = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split(separator: " ")
        let tens = "twenty thirty forty fifty sixty".split(separator: " ")
        let meridiem = text.replacing(/(^|[^a-z])([ap])[.\s-]*m\b\.?/) { "\($0.1)\($0.2)m" }
        let digits = meridiem.replacing(/\b[a-z]+\b/) { match -> String in
            if let index = small.firstIndex(of: match.output) { return String(index) }
            if let index = tens.firstIndex(of: match.output) { return String((index + 2) * 10) }
            return String(match.output)
        }
        let value = digits.replacing(/\b([2-5])0[ -]([1-9])\b/) { "\($0.1)\($0.2)" }
        let times = /\b(?:(\d{1,2})\s*:\s*(\d{2})\s*(am|pm)?|(\d{1,2})\s*(\d{2})?\s*(am|pm)|(\d+)\s*(minutes?|mins?|hours?|hrs?|seconds?|secs?))\b/
        let values = value.matches(of: times).map { match -> String in
            if let count = match.7, let unit = match.8?.first { return "\(count)\(unit)" }
            let hour = Int(match.1 ?? match.4 ?? "0") ?? 0
            let minutes = match.2 ?? match.5 ?? "00"
            let period = match.3 ?? match.6 ?? ""
            return "\(hour):\(minutes)\(period)"
        }
        return values + value.matches(of: /\b(?:ago|later|earlier|before|after|tomorrow|yesterday)\b/)
            .map { String($0.output) }
    }
}

struct QuickDecision: Sendable {
    let kind: TrackingJournal.Action?
    let at: Date
    let end: Date?
    let requiresReview: Bool

    func fields(result: JSON, target: JSON?) -> JSON {
        var fields: JSON = ["quick_tracking_id": result["request_id"], "quick_received_at": result["received_at"],
                            "name": result["block_name"], "task_id": result["task_id"], "task_type_id": result["task_type_id"]]
        if kind == .edit {
            fields["note"] = target?["note"] ?? .null
            fields["planned_block_id"] = target?["planned_block_id"] ?? .null
        }
        return fields
    }

    static func withinWindow(_ date: Date, now: Date, timeZone: TimeZone, seconds: Int) -> Bool {
        let elapsed = now.timeIntervalSince(date)
        return elapsed >= -5 && elapsed <= Double(seconds) &&
            ReportingClock(timeZone: timeZone).calendar.isDate(date, inSameDayAs: now)
    }

    init(result: JSON, current: JSON?, records: [JSON], types: [JSON], now: Date, zone: TimeZone) throws {
        guard result["timezone"].string == zone.identifier,
              let received = TrackingTime.parse(result["received_at"]),
              let start = TrackingTime.parse(result["effective_at"]), start <= received,
              Self.withinWindow(received, now: now, timeZone: zone, seconds: result["retry_window_seconds"].int ?? 900)
        else { throw TrackingError("The request expired or the time zone changed. Check the activity in Day.") }
        at = start
        end = TrackingTime.parse(result["effective_end"])
        guard (end != nil || result["effective_end"].isNull) &&
            (end != nil || ReportingClock(timeZone: zone).calendar.isDate(at, inSameDayAs: received))
        else { throw TrackingError("Specify a start and end for an earlier day.") }
        requiresReview = end != nil || start != received || result["timing"] != "now" ||
            !result["task_id"].isNull || records.contains {
                (TrackingTime.parse($0["end_at"]) ?? TrackingTime.parse($0["start_at"]) ?? .distantPast) > start
            }
        if result["action"] == "stop" {
            guard end == nil else { throw TrackingError("Stop tracking requires one time.") }
            kind = records.contains { (TrackingTime.parse($0["end_at"]) ?? .distantFuture) > start } ? .stop : nil
            return
        }
        guard result["action"] == "track", types.contains(where: { $0["id"] == result["task_type_id"] }) else {
            throw TrackingError("Task Types changed. Refresh and review the request.")
        }
        if let end {
            guard start < end, end <= received, !records.contains(where: { TrackingTime.overlaps($0, start: start, end: end) })
            else { throw TrackingError("This interval must fit in a gap. Check Day before recording.") }
            kind = .add
        } else if let current, current["task_type_id"] == result["task_type_id"],
                  current["task_id"] == result["task_id"], current["name"] == result["block_name"],
                  let old = TrackingTime.parse(current["start_at"]) {
            if start < old && records.contains(where: { TrackingTime.overlaps($0, start: start, end: old) }) {
                kind = .switch
            } else {
                kind = result["timing"] == "extract" && start != old ? .edit : nil
            }
        } else {
            kind = current == nil ? .start : .switch
        }
    }
}
