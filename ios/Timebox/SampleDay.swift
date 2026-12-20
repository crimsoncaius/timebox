#if TIMEBOX_DEV
import Foundation
import TimeboxCore

enum DayScenario: String, CaseIterable {
    case populated = "Sample day"
    case empty = "Empty day"
    case failure = "Failed refresh"
}

struct SampleBlock: Identifiable {
    enum Lane: String { case planned = "Planned", actual = "Actual" }

    let lane: Lane
    let name: String
    let type: String
    let start: Int
    let end: Int

    var id: String { "\(lane.rawValue)-\(start)" }
    var duration: Int { end - start }
    var interval: String { "\(Self.time(start)) – \(Self.time(end))" }

    private static func time(_ value: Int) -> String {
        String(format: "%d:%02d", value / 60, value % 60)
    }

    static func length(_ value: Int) -> String {
        let (hours, minutes) = (value / 60, value % 60)
        if hours == 0 { return "\(minutes)m" }
        if minutes == 0 { return "\(hours)h" }
        return "\(hours)h \(minutes)m"
    }
}

/// The Dev preview is deliberately independent of backend accounts. No client-side timer or writes.
enum SampleDay {
    static let clock = ReportingClock(timeZone: TimeZone(identifier: "Asia/Singapore")!) {
        Date(timeIntervalSince1970: 1_797_392_700) // Wed 16 Dec 2026, 11:45 in Singapore
    }

    static let blocks: [SampleBlock] = [
        .init(lane: .planned, name: "Morning walk", type: "Health", start: 480, end: 525),
        .init(lane: .actual, name: "Morning walk", type: "Health", start: 485, end: 525),
        .init(lane: .planned, name: "Design review", type: "Work / Product", start: 540, end: 630),
        .init(lane: .actual, name: "Review notes", type: "Work / Planning", start: 540, end: 585),
        .init(lane: .actual, name: "Design review", type: "Work / Product", start: 585, end: 645),
        .init(lane: .planned, name: "Weekly planning", type: "Work / Planning", start: 645, end: 705),
        .init(lane: .actual, name: "Weekly planning", type: "Work / Planning", start: 660, end: 705),
        .init(lane: .planned, name: "Lunch", type: "Personal", start: 720, end: 780),
        .init(lane: .planned, name: "Project brief", type: "Work / Writing", start: 795, end: 885)
    ]

    static func week(containing date: Date) -> [Date] {
        let calendar = clock.calendar
        let start = calendar.dateInterval(of: .weekOfYear, for: date)!.start
        return (0..<7).compactMap { calendar.date(byAdding: .day, value: $0, to: start) }
    }
}
#endif
