import Foundation

public enum TrackingTime {
    public static func parse(_ value: JSON) -> Date? {
        guard let text = value.string else { return nil }
        let style = Date.ISO8601FormatStyle(includingFractionalSeconds: text.contains("."))
        return try? style.parse(text)
    }

    public static func stamp(_ date: Date) -> JSON {
        // Activity commands round-trip the server’s microseconds, including a delete’s
        // exact original interval. Foundation’s ISO formatter emits only milliseconds.
        let micros = Int64((date.timeIntervalSince1970 * 1_000_000).rounded())
        let seconds = floor(Double(micros) / 1_000_000)
        let fraction = micros - Int64(seconds) * 1_000_000
        let whole = Date(timeIntervalSince1970: seconds).ISO8601Format()
        return .string(whole.dropLast() + String(format: ".%06lldZ", fraction))
    }

    public static func interval(_ row: JSON) -> DateInterval? {
        guard let start = parse(row["start_at"]) else { return nil }
        let end = parse(row["end_at"]) ?? .distantFuture
        return end > start ? DateInterval(start: start, end: end) : nil
    }

    public static func overlaps(_ row: JSON, start: Date, end: Date) -> Bool {
        guard let range = interval(row) else { return false }
        return range.start < end && start < range.end
    }

    /// Only suggest time between records, plus time since the last record today.
    public static func gaps(records: [JSON], day: DateInterval, now: Date) -> [DateInterval] {
        guard day.start <= now else { return [] }
        let blocks = records.compactMap(interval).filter { $0.start < day.end && $0.end > day.start }.sorted()
        guard var cursor = blocks.first?.end else { return [] }
        var gaps: [DateInterval] = []
        for block in blocks.dropFirst() {
            if block.start.timeIntervalSince(cursor) >= 900 {
                gaps.append(DateInterval(start: cursor, end: block.start))
            }
            cursor = max(cursor, block.end)
        }
        if now < day.end, now.timeIntervalSince(cursor) >= 900 {
            gaps.append(DateInterval(start: cursor, end: now))
        }
        return gaps
    }

    public static func draft(in gap: DateInterval, at instant: Date) -> DateInterval {
        if gap.duration <= 1800 { return gap }
        let offset = (instant.timeIntervalSince(gap.start) / 300).rounded() * 300
        let start = gap.start.addingTimeInterval(min(max(offset, 0), gap.duration - 300))
        return DateInterval(start: start, end: min(start.addingTimeInterval(1800), gap.end))
    }
}

public struct TrackingError: LocalizedError, Sendable {
    public let errorDescription: String?
    public init(_ message: String) { errorDescription = message }
}

/// Preserve linked item identity when an offline write gains a positive server ID.
public struct TrackingTimeline: Sendable {
    public private(set) var records: [JSON]
    var sources: [String: JSON]
    public var current: JSON? { records.first { $0["end_at"].isNull } }

    func source(_ row: JSON) -> JSON {
        sources[String(row.id)] ?? .string("baseline:\(row.id)")
    }

    func fingerprint(from: Date, until: Date, matching saved: [JSON] = []) -> [JSON] {
        records.filter { TrackingTime.overlaps($0, start: from, end: until) }.enumerated().map { index, row in
            // A path-only selection gains an ID on acknowledgement. Keep comparing
            // its path while existing and previously persisted selections use IDs.
            let previous = saved.indices.contains(index) ? saved[index].array : []
            let byPath = (previous.indices.contains(3) && previous[3].string != nil) || !row["task_type_path"].isNull
            let type = byPath ? row["task_type"]["name"] : row["task_type_id"]
            let fields = ["task_id", "planned_block_id", "name", "note"]
            let instants = ["start_at", "end_at"].map {
                TrackingTime.parse(row[$0]).map(TrackingTime.stamp) ?? .null
            }
            return .array([source(row)] + instants + [type] + fields.map { row[$0] })
        }
    }

    // Activity coverage includes empty ranges left by a newer Delete or Stop. A delayed
    // command must not bring those records back while the rest of its batch is in flight.
    private struct Piece {
        var start: Date
        var end: Date
        let row: JSON?
        let order: (Date, String, Int, String)
    }

    init(snapshot: JSON, pending: [TrackingJournal.Entry]) {
        records = snapshot["records"].array
        sources = snapshot["provenance"].object
        guard !pending.isEmpty else { return }
        let byID = Dictionary(records.map { ($0.id, $0) }, uniquingKeysWith: { first, _ in first })
        let types = snapshot["task_types"].array
        let baseline = (Date.distantPast, "", 0, "baseline")
        var pieces = snapshot["coverage"].array.compactMap { part -> Piece? in
            guard let start = TrackingTime.parse(part["start"]) else { return nil }
            let order = part["order"].array
            return Piece(start: start, end: TrackingTime.parse(part["end"]) ?? .distantFuture,
                         row: part["record_id"].int.flatMap { byID[$0] },
                         order: order.count == 4 ? (TrackingTime.parse(order[0]) ?? .distantPast,
                                                    order[1].string ?? "", order[2].int ?? 0,
                                                    order[3].string ?? "") : baseline)
        }
        if pieces.isEmpty {
            pieces = records.compactMap { row in
                TrackingTime.interval(row).map { Piece(start: $0.start, end: $0.end, row: row, order: baseline) }
            }
        }

        for entry in pending {
            let cmd = entry.body
            guard let action = TrackingTime.parse(cmd["action_at"]),
                  let start = TrackingTime.parse(cmd["effective"]["at"]),
                  let kind = cmd["kind"].string, kind != "move_boundary" else { continue }
            let order = (action, cmd["device_id"].string ?? "", cmd["sequence"].int ?? 0,
                         cmd["operation_id"].string ?? "")
            let end = TrackingTime.parse(cmd["effective"]["end"]) ?? Date.distantFuture
            let targetStart = TrackingTime.parse(cmd["target_start_at"])
            let target = pieces.first { piece in
                guard let row = piece.row else { return false }
                if let targetStart, !cmd["target_source"].isNull {
                    return source(row) == cmd["target_source"] && piece.start == targetStart
                }
                return row.id == cmd["target_id"].int
            }

            // Replace only intervals whose owner predates this operation. Apply multiple
            // ranges in a single command in their declared order (erase, then restore).
            func replace(_ a: Date, _ b: Date, with row: JSON?) {
                var result: [Piece] = []
                var cursor = a
                for piece in pieces {
                    if piece.end <= a || piece.start >= b { result.append(piece); continue }
                    if piece.order > order {
                        // A newer interval wins in full. Splitting it at the old
                        // operation's boundaries would invent extra Actual Blocks.
                        if cursor < piece.start {
                            result.append(Piece(start: cursor, end: piece.start, row: row, order: order))
                        }
                        result.append(piece)
                        cursor = min(b, piece.end)
                        continue
                    }
                    if piece.start < a {
                        var left = piece
                        left.end = a
                        result.append(left)
                    }
                    if b < piece.end {
                        var right = piece
                        right.start = b
                        result.append(right)
                    }
                }
                if cursor < b { result.append(Piece(start: cursor, end: b, row: row, order: order)) }
                pieces = result.sorted { $0.start < $1.start }
            }

            if let restore = entry.restore {
                replace(restore.start, restore.end, with: nil)
                for row in restore.records {
                    if let range = TrackingTime.interval(row) {
                        replace(max(range.start, restore.start), min(range.end, restore.end), with: row)
                    }
                }
                sources.merge(restore.sources) { _, restored in restored }
            } else if kind == "stop" || kind == "delete" {
                replace(start, end, with: nil)
            } else {
                let old = kind == "edit" ? target?.row : nil
                if kind == "edit", let target { replace(target.start, target.end, with: nil) }
                let type: JSON?
                if let path = cmd["task_type_path"].string {
                    type = types.first { $0["name"].string == path } ?? ["name": .string(path)]
                } else {
                    type = types.first { $0["id"] == cmd["task_type_id"] }
                        ?? types.first { $0["name"].string == "unspecified" }
                }
                let id = old?.id ?? -order.2
                var row: JSON = [
                    "id": .int(id), "task_type_id": cmd["task_type_id"].isNull ? type?["id"] ?? .null : cmd["task_type_id"],
                    "task_type": type ?? .null, "name": cmd["name"], "note": cmd["note"],
                    "task_id": cmd["task_id"], "task": entry.task ?? (old?["task_id"] == cmd["task_id"] ? old?["task"] : nil) ?? .null,
                    "planned_block_id": cmd["planned_block_id"], "updated_at": cmd["action_at"],
                    "created_at": old?["created_at"] ?? cmd["effective"]["at"]
                ]
                if !cmd["task_type_path"].isNull { row["task_type_path"] = cmd["task_type_path"] }
                if let old, old["task_id"] == row["task_id"], old["task_type_id"] == row["task_type_id"],
                   row["planned_block_id"].isNull { row["planned_block_id"] = old["planned_block_id"] }
                sources[String(id)] = kind == "edit" ? cmd["target_source"] : cmd["operation_id"]
                replace(start, end, with: row)
            }
        }
        // A new remote correction can bisect unsynced time. Keep both pieces
        // selectable until the server supplies their distinct permanent IDs.
        // Negative command sequences already occupy -1 ... -Int32.max.
        var used = Set<Int>()
        let reserved = Set(pieces.compactMap { $0.row?.id })
        var fragmentID = Int(Int32.min)
        records = pieces.compactMap { piece in
            guard var row = piece.row else { return nil }
            if !used.insert(row.id).inserted {
                while reserved.contains(fragmentID) { fragmentID -= 1 }
                sources[String(fragmentID)] = source(row)
                row["id"] = .int(fragmentID)
                fragmentID -= 1
            }
            if TrackingTime.parse(row["start_at"]) != piece.start { row["start_at"] = TrackingTime.stamp(piece.start) }
            if TrackingTime.parse(row["end_at"]) != piece.end {
                row["end_at"] = piece.end == .distantFuture ? .null : TrackingTime.stamp(piece.end)
            }
            return row
        }
    }
}
