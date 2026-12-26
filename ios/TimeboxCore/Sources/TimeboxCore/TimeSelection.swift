import Foundation

/// A time picker's draft. The wheels show a wall-clock time, which a clock change can repeat or skip,
/// so the draft keeps the chosen occurrence and holds a skipped time without moving it.
public struct TimeSelection: Sendable {
    public let clock: ReportingClock
    /// The last time that exists. Unchanged while `isSkipped`.
    public var instant: Date { didSet { skipped = nil } }
    private var skipped: Int?

    public init(_ instant: Date, clock: ReportingClock) {
        self.instant = instant
        self.clock = clock
    }

    private var axis: DayAxis { DayAxis(clock: clock) }

    /// The wheels show a time that clocks skip on this date, so it cannot be set.
    public var isSkipped: Bool { skipped != nil }

    /// The wall-clock minute of the day on the wheels.
    public var minute: Int {
        get { skipped ?? axis.minute(instant) }
        set {
            guard newValue != minute else { return }
            let current = choices(axis.minute(instant))
            let second = current.count == 2 && instant >= current[1]
            let next = choices(newValue)
            if let date = second ? next.last : next.first { instant = date } else { skipped = newValue }
        }
    }

    /// Changing the date keeps the time on the wheels.
    public var day: Date {
        get { instant }
        set {
            guard axis.day(newValue) != axis.day(instant) else { return }
            let wall = minute
            instant = newValue
            minute = wall
        }
    }

    private func choices(_ minute: Int) -> [Date] {
        clock.candidates(on: instant, hour: minute / 60, minute: minute % 60)
    }
}

/// A preset above the wheels. `minute` is the minute of the day it lands on, for its selected state;
/// `choose` applies it, so a caller can keep a date (for example a length that ends after midnight).
public struct TimeChip: Identifiable {
    public let label: String
    public let minute: Int
    public let choose: () -> Void
    public var id: String { label }

    public init(label: String, minute: Int, choose: @escaping () -> Void) {
        self.label = label
        self.minute = minute
        self.choose = choose
    }

    /// Now and a few minutes back, for recorded time on today's date. A sheet can stay open for a while,
    /// so each choice reads the clock again when tapped.
    public static func recent(calendar: Calendar, now: @escaping () -> Date = { Date() },
                              choose: @escaping (Date) -> Void) -> [TimeChip] {
        func ago(_ minutes: Int) -> Date {
            Date(timeIntervalSince1970: ((now().timeIntervalSince1970 / 60).rounded(.down) - Double(minutes)) * 60)
        }
        let opened = ago(0)
        return [0, 5, 15, 30].compactMap { back in
            let at = opened.addingTimeInterval(TimeInterval(-back * 60))
            guard calendar.isDate(at, inSameDayAs: opened) else { return nil }
            let minute = calendar.component(.hour, from: at) * 60 + calendar.component(.minute, from: at)
            return TimeChip(label: back == 0 ? "Now" : "−\(TimePicking.shortDuration(back))", minute: minute) { choose(ago(back)) }
        }
    }
}
