#if TIMEBOX_PLANNER_PERFORMANCE
import Foundation
import UIKit
import XCTest
import TimeboxCore
@testable import Timebox

/// Q21 local work only. Run separately from correctness tests. See Testing/Performance.md.
final class PlannerPerformanceTests: XCTestCase {
    @MainActor
    func testOfflinePlanner() async throws {
        // This fixture intercepts every request in process. No API or provider is needed.
        let session = await syntheticAccountSession()
        let account = try XCTUnwrap(session.active)
        let partition = UUID()
        defer {
            try? AccountStorage.erase(origin: account.origin, id: partition)
            withExtendedLifetime(session) {}
        }
        let snapshot = Self.fixture()
        let tasks = snapshot["tasks"]["items"].array
        XCTAssertEqual(tasks.count, 500)
        XCTAssertEqual(tasks.reduce(0) { $0 + $1["subtasks"].array.count }, 1_000)
        let device = ProcessInfo.processInfo.environment["SIMULATOR_MODEL_IDENTIFIER"] ?? UIDevice.current.model
        let build = Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String ?? "unknown"
        let metadata: JSON = [
            "fixture": "offline-planner-v1", "tasks": 500, "subtasks": 1000,
            "device": .string(device), "os": .string(UIDevice.current.systemVersion),
            "build": .string(build), "configuration": "TimeboxDev",
            "snapshot_bytes": .int(try JSONEncoder().encode(snapshot).count)
        ]
        try Self.report(metadata)
        var samples = Samples()
        for iteration in 0..<50 {
            try autoreleasepool {
                try Self.sample(iteration, snapshot: snapshot, account: account, partition: partition, samples: &samples)
            }
            await Task.yield()
        }
        for key in samples.values.keys.sorted() {
            let raw = try XCTUnwrap(samples.values[key])
            XCTAssertEqual(raw.count, 50)
            let sorted = raw.sorted()
            func milliseconds(_ rank: Int) -> JSON {
                .double(Double(sorted[(rank * sorted.count + 99) / 100 - 1]) / 1_000)
            }
            try Self.report(["case": .string(key), "count": .int(raw.count), "p50_ms": milliseconds(50),
                             "p95_ms": milliseconds(95), "samples_us": .array(raw.map(JSON.int))])
        }
    }

    private struct Samples {
        var values: [String: [Int]] = [:]

        mutating func measure<Value>(_ name: String, _ action: () throws -> Value) rethrows -> Value {
            let start = ContinuousClock.now
            let value = try action()
            let elapsed = start.duration(to: .now).components
            let micros = elapsed.seconds * 1_000_000 + elapsed.attoseconds / 1_000_000_000_000
            values[name, default: []].append(Int(micros))
            return value
        }
    }

    private static func report(_ value: JSON) throws {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys]
        let line = String(decoding: try encoder.encode(value), as: UTF8.self)
        print("TIMEBOX_PERF " + line)
    }

    @MainActor
    private static func sample(_ iteration: Int, snapshot: JSON, account: ActiveAccount, partition: UUID,
                               samples: inout Samples) throws {
        let storage = try AccountStorage(origin: account.origin, id: partition)
        defer { storage.close() }
        try samples.measure("snapshotPersistence") {
            try storage.transaction {
                try storage.write(JSONEncoder().encode(snapshot), for: "planner")
                try storage.write(JSONEncoder().encode(PlannerJournal()), for: "outbox")
            }
        }
        let planner = try PlannerStore(account: account, storage: storage)
        // Stay on the main actor until close() cancels the scheduled sync worker.
        defer { planner.close() }
        let index = (iteration * 173) % 500
        let task = planner.tasks[index]
        let title = JSON.string("Revised checklist \(iteration + 1)")
        try samples.measure("durableSave") {
            try planner.edit(task, changes: ["title": title])
        }
        XCTAssertEqual(planner.tasks[index]["title"], title)
        let operation = try XCTUnwrap(planner.operations.first?.id)
        let bytes = try XCTUnwrap(try storage.read("outbox"))
        let journal = try JSONDecoder().decode(PlannerJournal.self, from: bytes)
        XCTAssertEqual(journal.operations.count, 1)
        XCTAssertEqual(journal.upload?.id, operation)
        let projection = samples.measure("projection") {
            PlannerProjection(snapshot: snapshot, journal: journal)
        }
        XCTAssertEqual(projection.tasks[index]["title"], title)
        XCTAssertTrue(projection.pending.contains(task.id))

        let filter = TaskFilter(urgency: ["high"], importance: ["high"], paths: ["work"])
        let filtered = samples.measure("filterSort") {
            projection.tasks.filter { row in
                filter.includes(row) && BattleColumn.of(row) == .todo &&
                row["subtasks"].array.contains { $0["title"].string?.localizedCaseInsensitiveContains("verify") == true }
            }.sorted { ($0["position"].int ?? 0) < ($1["position"].int ?? 0) }
        }
        let expected = (1...500).filter { $0 % 3 == 0 && $0 % 4 == 2 && [0, 1, 3].contains($0 % 5) }
        XCTAssertEqual(filtered.map(\.id), Array(expected.reversed()))
        planner.close()
        let restored = try samples.measure("restoreAfterAdmission") {
            let reopened = try AccountStorage(origin: account.origin, id: partition)
            return try PlannerStore(account: account, storage: reopened)
        }
        defer { restored.close() }
        XCTAssertEqual(restored.tasks.count, 500)
        XCTAssertEqual(restored.tasks[index]["title"], title)
        XCTAssertEqual(restored.operations.first?.id, operation)
        XCTAssertEqual(restored.tasks[index]["subtasks"].array.count, 2)
    }

    private static func fixture() -> JSON {
        let stamp: JSON = "2026-12-14T08:00:00Z"
        let projects: [JSON] = (1...10).map { id in
            ["id": .int(id), "name": .string("Project \(id)"), "position": .int(id),
             "created_at": stamp, "updated_at": stamp]
        }
        let types: [JSON] = ["work/design", "work/review", "home", "work", "unspecified"].enumerated().map {
            ["id": .int($0.offset + 1), "name": .string($0.element)]
        }
        let rows: [JSON] = (1...500).map { id in
            let project = projects[id % projects.count]
            let type = types[id % types.count]
            let status: JSON = id % 4 == 0 ? "completed" : id % 4 == 1 ? "in_progress" : "open"
            let children: [JSON] = ["Verify", "Document"].enumerated().map { index, verb in
                let checked = index == 0
                return ["id": .int(501 + (id - 1) * 2 + index), "parent_task_id": .int(id),
                        "title": .string("\(verb) item \(id)"), "position": .int(index), "checked": .bool(checked),
                        "effectively_resolved": .bool(checked || status == "completed"), "created_at": stamp, "updated_at": stamp]
            }
            return ["id": .int(id), "title": .string("Checklist \(id)"), "description": .string("Follow up on item \(id)."),
                    "status": status, "position": .int(501 - id), "ready_to_plan": false, "is_blocked": false,
                    "urgency": id % 3 == 0 ? "high" : "medium", "importance": id % 2 == 0 ? "high" : "low",
                    "project_id": project["id"], "project": project, "task_type_id": type["id"], "task_type": type,
                    "subtasks": .array(children), "planned_dates": [], "created_at": stamp, "updated_at": stamp,
                    "completed_at": status == "completed" ? stamp : .null, "deadline_at": .null, "deadline_date": .null]
        }
        return ["revision": 1, "writes_enabled": true, "tasks": ["items": .array(rows), "timezone": "Asia/Singapore",
                "server_now_iso": stamp], "projects": .array(projects), "task_types": .array(types),
                "days": [], "recurring": [:], "online_blocks": []]
    }
}
#endif
