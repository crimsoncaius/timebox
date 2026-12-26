import Foundation

/// Rules shared by the time picker sheet, matching Android's `TimeboxTimePicker`.
/// Times are minutes of the day, always shown as 24-hour `HH:mm`.
public enum TimePicking {
    /// Minute steps offered under the wheels.
    public static let steps = [1, 5, 15]

    /// The step the picker opens with: the caller's preference unless the value is off that grid.
    public static func initialStep(minute: Int, preferred: Int) -> Int {
        steps.contains(preferred) && minute % preferred == 0 ? preferred : 1
    }

    /// The minute wheel's values for `step`.
    public static func minuteOptions(step: Int) -> [Int] {
        Array(stride(from: 0, to: 60, by: step))
    }

    /// Moves a minute of the day onto the nearest minute of `step` within the same hour.
    public static func snap(_ minuteOfDay: Int, step: Int) -> Int {
        let hour = minuteOfDay / 60
        let minute = min(Int((Double(minuteOfDay % 60) / Double(step)).rounded()) * step, 60 - step)
        return hour * 60 + minute
    }

    /// Shown instead of Set for a time that clocks skip on the chosen date.
    public static let skippedTime = "That time doesn’t exist on this date"

    /// `HH:mm`; the end-of-day 1440 reads `00:00`.
    public static func label(_ minuteOfDay: Int) -> String {
        DayAxis.time(((minuteOfDay % 1440) + 1440) % 1440)
    }

    /// Compact chip duration: `30m`, `1h`, `1h 30m`.
    public static func shortDuration(_ minutes: Int) -> String {
        let hours = minutes / 60, rest = minutes % 60
        return [hours > 0 ? "\(hours)h" : nil, rest > 0 || hours == 0 ? "\(rest)m" : nil]
            .compactMap { $0 }.joined(separator: " ")
    }

    /// Common Planned Block lengths after `start`, kept within the day (1440 is midnight).
    public static func plannedLengths(after start: Int) -> [Int] {
        [30, 45, 60, 90, 120].filter { start + $0 <= 1440 }
    }
}
