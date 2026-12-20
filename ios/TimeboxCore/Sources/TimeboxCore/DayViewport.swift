import Foundation

/// Geometry uses instants instead of wall-clock minutes so both occurrences of a
/// repeated hour can be selected, zoomed into and restored independently.
public struct DayViewport: Sendable {
    public let axis: DayAxis
    public let selected: Date
    public let first: Date
    public let last: Date
    public static let defaultHour: Double = 96
    public let hour: Double
    public let height: Double

    public init(axis: DayAxis, selected: Date, scale: Double, height: Double) {
        self.axis = axis
        self.selected = axis.day(selected)
        first = axis.shift(selected, by: -1)
        last = axis.shift(selected, by: 2)
        hour = Self.defaultHour * Self.zoom(scale)
        self.height = max(0, height)
    }

    public static func zoom(_ value: Double) -> Double {
        value.isFinite ? max(0.5, min(12, value)) : 1
    }

    public var readingLine: Double { height / 3 }
    public func y(_ instant: Date) -> Double { instant.timeIntervalSince(first) * hour / 3600 }
    public func instant(_ y: Double) -> Date { first.addingTimeInterval(y / hour * 3600) }

    public func top(showing date: Date, at point: Double? = nil) -> Date {
        date.addingTimeInterval(-(point ?? readingLine) * 3600 / hour)
    }

    public func opening(now: Date, items: [DayItem]) -> Date {
        if axis.day(now) == selected { return top(showing: now) }
        let day = axis.clock.dayInterval(containing: selected)
        let starts = items.filter { $0.interval.start < day.end && $0.interval.end > day.start }
            .map(\.interval.start)
        let opening = max(selected, starts.min() ?? axis.gridTime(480, on: selected))
        let latest = top(showing: day.end.addingTimeInterval(-1))
        return min(latest, top(showing: opening, at: min(24, readingLine)))
    }

    public static func swipe(horizontal: Double, vertical: Double, editing: Bool) -> Int? {
        guard !editing, abs(horizontal) >= 55, abs(horizontal) > 1.6 * abs(vertical) else { return nil }
        return horizontal < 0 ? 1 : -1
    }

    public func adjacent(from current: Date, by days: Int) -> (instant: Date, hint: String?) {
        let target = axis.shift(current, by: days)
        let minute = axis.minute(current)
        let landing = axis.gridTime(minute, on: target)
        let choices = axis.clock.candidates(on: target, hour: minute / 60, minute: minute % 60)
        if choices.isEmpty { return (landing, "\(axis.label(current)) is skipped → \(axis.label(landing))") }
        if choices.count == 2 { return (landing, "\(axis.label(landing)) occurs twice · first occurrence") }
        return (landing, nil)
    }
}

/// One bounded history per signed-in account. A device preference never contains
/// a visited date, an unfinished Plan or an account's last selected block.
public struct DayScrollMemory: Sendable {
    private struct Page: Sendable {
        let key: Date
        var top: Date?
        var listID: String?
    }
    private var pages: [Page] = []
    private var zone: TimeZone?

    public init() {}

    private mutating func save(on date: Date, axis: DayAxis, _ update: (inout Page) -> Void) {
        if zone != axis.zone { pages.removeAll(); zone = axis.zone }
        let key = axis.day(date)
        var page = pages.firstIndex { $0.key == key }.map { pages.remove(at: $0) } ?? Page(key: key)
        update(&page)
        pages.append(page)
        if pages.count > 24 { pages.removeFirst() }
    }

    public mutating func remember(top: Date, on date: Date, axis: DayAxis) {
        save(on: date, axis: axis) { $0.top = top }
    }

    public mutating func remember(listID: String, on date: Date, axis: DayAxis) {
        save(on: date, axis: axis) { $0.listID = listID }
    }

    public func top(on date: Date, axis: DayAxis) -> Date? {
        guard axis.zone == zone else { return nil }
        let key = axis.day(date)
        return pages.first { $0.key == key }?.top
    }

    public func listID(on date: Date, axis: DayAxis) -> String? {
        guard axis.zone == zone else { return nil }
        let key = axis.day(date)
        return pages.first { $0.key == key }?.listID
    }

    public mutating func clear(on date: Date, axis: DayAxis) {
        let key = axis.day(date)
        pages.removeAll { $0.key == key }
    }
}
