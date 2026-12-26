import Foundation
import Testing
import TimeboxCore
@testable import Timebox

@MainActor
final class DisposableCredential: AccountCredentialStore {
    var saved: StoredAccount?
    func read() -> StoredAccount? { saved }
    func write(_ value: StoredAccount?) { saved = value }
}

/// Requires ios/Testing/fixture.py on ports 18290–18291. Never accepts hosted endpoints.
@MainActor
struct PlannerFlowTests {
    @Test(.enabled(if: ProcessInfo.processInfo.environment["TIMEBOX_ACCOUNT_FIXTURE"] == "1"))
    func sharedPlannerConflictCompletionAndRecovery() async throws {
        let session = AccountSession(deployment: AccountDeployment(port: 18290), storage: DisposableCredential())
        await session.restore()
        await session.signIn(.alice)
        let account = try #require(session.active)
        let partition = UUID()
        let storage = try AccountStorage(origin: account.origin, id: partition)
        let planner = try PlannerStore(account: account, storage: storage)
        let tracking = TrackingStore(account: account, storage: storage)
        planner.tracking = tracking
        tracking.planner = planner
        defer {
            planner.close()
            try? AccountStorage.erase(origin: account.origin, id: partition)
            session.signOut()
        }
        await planner.refresh()
        await tracking.refresh()
        try #require(planner.writesEnabled)
        try #require(tracking.ready && tracking.current == nil)
        tracking.configureFocus(active: true)
        #expect(!tracking.focused && !tracking.hasPendingChanges && tracking.current == nil)
        let label = "Fixture " + UUID().uuidString.prefix(8)
        let project = try planner.submit(["kind": "project_create", "values": ["name": .string(label)]])
        let type = try planner.saveType("work/" + label)
        let draft: JSON = [
            "title": .string(label), "urgency": "high", "importance": "medium", "project_id": .int(project),
            "task_type_id": .int(type), "deadline_date": "2027-12-28", "description": "First"]
        let prior = planner.operations.count
        #expect(throws: PlannerFailure.invalid) { try planner.createTask(draft, subtasks: ["Draft", ""]) }
        #expect(planner.operations.count == prior)
        let task = try planner.createTask(draft, subtasks: ["Draft", "Publish"])
        func current() throws -> JSON {
            let id = planner.resolved(task)
            return try #require(planner.tasks.first(where: { $0.id == id }))
        }
        let subtask = try #require(try current()["subtasks"].array.first)
        let child = subtask.id
        try planner.check(subtask)
        try planner.edit(current(), changes: ["title": "Second", "deadline_date": .null])
        try #require(planner.pending(task))
        try await planner.flush()
        let id = planner.resolved(task)
        #expect(id > 0 && planner.resolved(child) > 0)
        let persisted = try await planner.request(.get, "tasks/\(id)")
        #expect(persisted["title"] == "Second")
        #expect(persisted["deadline_date"].isNull)
        var filter = TaskFilter()
        filter.urgency = ["high"]
        filter.importance = ["medium"]
        #expect(filter.includes(persisted))
        #expect(persisted["project_id"].int == planner.resolved(project))
        #expect(persisted["task_type_id"].int == planner.resolved(type))
        #expect(persisted["subtasks"].array.first?["checked"] == true)
        #expect(persisted["subtasks"].array.count == 2)
        #expect(persisted["status"] == "open")
        let move = try planner.moveProject(current(), to: .null)
        try await planner.flush()
        #expect(try current()["project_id"].isNull)
        try planner.undo(move)
        try await planner.flush()
        #expect(try current()["project_id"].int == planner.resolved(project))
        let original = try #require(planner.types.first { $0.id == planner.resolved(type) })
        let neutral: JSON = ["id": 999, "name": "unspecified"]
        #expect(throws: PlannerFailure.invalid) { try planner.saveType(" Unspecified ", replacing: original) }
        #expect(throws: PlannerFailure.invalid) { try planner.saveType("custom", replacing: neutral) }
        #expect(!planner.hasPendingChanges)
        let newPath = label.lowercased() + "/renamed"
        try planner.saveType(newPath, replacing: original)
        try await planner.flush()
        let types = try await planner.request(.get, "task-types")
        #expect(types.array.first { $0.id == original.id }?["name"].string == newPath)
        #expect(types.array.contains { $0["name"].string == label.lowercased() })
        let completion = try planner.complete(current())
        try await planner.flush()
        #expect(try current()["status"] == "completed")
        try planner.undo(completion)
        try await planner.flush()
        #expect(try current()["status"] == "open")
        let removal = try planner.trash(current())
        try await planner.flush()
        #expect(!planner.tasks.contains { $0.id == id })
        try planner.undo(removal)
        try await planner.flush()
        let stale = try current()
        let patch: JSON = ["title": "Other device"]
        _ = try await account.data(TimeboxRequest(.patch, "tasks/\(id)", body: JSONEncoder().encode(patch)))
        try planner.edit(stale, changes: ["title": "Local edit"])
        let customPath = try PlannerStore.normalizedTypePath("  Review / " + label)
        #expect(!planner.types.contains { $0["name"].string == customPath })
        let independent = try planner.createTask([
            "title": "Independent Task", "project_id": .int(planner.resolved(project)),
            "task_type_path": .string(customPath)], subtasks: [])
        await planner.refresh()
        let conflict = try #require(planner.operations.first)
        #expect(conflict.rejection != nil)
        #expect(conflict.action["values"]["title"] == "Local edit")
        // A second edit based on the old Task only touches its description.
        // It can sync while the rejected title stays available for review.
        try planner.edit(stale, changes: ["description": "Independent details"])
        await planner.refresh()
        #expect(planner.operations.map(\.id) == [conflict.id])
        #expect(try current()["title"] == "Other device")
        #expect(try current()["description"] == "Independent details")
        try planner.discard(conflict)
        try await planner.flush()
        let updated = try await planner.request(.get, "tasks/\(id)")
        #expect(updated["title"] == "Other device")
        #expect(updated["description"] == "Independent details")
        let extra = try #require(planner.tasks.first { $0.id == planner.resolved(independent) })
        #expect(extra["title"] == "Independent Task")
        #expect(extra["task_type"]["name"].string == customPath)
        try planner.moveToBoundary(extra, top: true)
        try await planner.flush()
        let ordered = try await planner.request(.get, "tasks")["items"].array
            .filter { $0["status"] == "open" }.sorted(by: BattleColumn.ordered)
        #expect(ordered.first?.id == extra.id)
        try planner.moveToBoundary(extra, top: false)
        try await planner.flush()
        let reordered = try await planner.request(.get, "tasks")["items"].array
            .filter { $0["status"] == "open" }.sorted(by: BattleColumn.ordered)
        #expect(reordered.last?.id == extra.id)
        try await checkColumnMoveReplay(planner, first: id, second: extra.id)
        let saved = try #require(try storage.read("planner"))
        let disk = try JSONDecoder().decode(JSON.self, from: saved)
        #expect(disk["tasks"]["items"].array.first { $0.id == id }?["title"] == "Other device")
        let target = try planner.saveType("merged " + label)
        try await planner.flush()
        let destination = planner.resolved(target)
        let source = "task-types/\(original.id)"
        let preview = try await planner.request(.post, source + "/merge-preview", body: ["target_id": .int(destination)])
        #expect(preview["task_count"] == 1)
        #expect(try current()["task_type_id"].int == original.id)
        try await planner.request(.post, source + "/merge", body: [
            "target_id": .int(destination), "preview_token": preview["preview_token"]])
        #expect(try current()["task_type_id"].int == destination)
        try planner.edit(current(), changes: ["task_type_id": .null])
        try await planner.flush()
        #expect(try current()["task_type_id"].isNull)
        try await checkTypeDeletion(planner, id: destination)
        try planner.complete(current())
        try await planner.flush()
        try planner.submit(["kind": "archive", "values": [
            "placements": [["task_id": .int(id), "title": .string("Other device")]]]])
        try await planner.flush()
        let archived = try await planner.request(.get, "tasks", query: [.init(name: "state", value: "archived")])
        #expect(archived["items"].array.filter { $0.id == id && filter.includes($0) }.count == 1)
        #expect(try await planner.projectTaskCount(project) == 2)
        try await planner.request(.post, "tasks/\(id)/unarchive")
        #expect(try current()["status"] == "completed")
        let firstDeletion = try planner.trash(current())
        try await planner.flush()
        let trash = try await planner.request(.get, "tasks", query: [.init(name: "state", value: "trash")])
        #expect(trash["items"].array.filter { $0.id == id && filter.includes($0) }.count == 1)
        let deleted = try #require(trash["items"].array.first { $0.id == id })
        let serverNow = try #require(TrackingTime.parse(trash["server_now_iso"]))
        #expect(TaskCollection.details(deleted, serverNow: serverNow) == "\(label) · 30 days remaining")
        #expect(try await planner.projectTaskCount(project) == 2)
        try await planner.request(.post, "tasks/\(id)/restore")
        #expect(try current()["status"] == "completed")
        // Restore and delete again. Undo from the previous deletion must
        // never resurrect the new Trash entry.
        _ = try planner.trash(current())
        try await planner.flush()
        try planner.undo(firstDeletion)
        await planner.refresh()
        let staleUndo = try #require(planner.operations.first)
        #expect(staleUndo.action["kind"] == "undo_trash")
        #expect(staleUndo.rejection != nil)
        #expect(!planner.tasks.contains { $0.id == id })
        try planner.discard(staleUndo)
        try await planner.request(.delete, "tasks/\(id)/permanent")
        let remaining = try await planner.request(.get, "tasks", query: [.init(name: "state", value: "trash")])
        #expect(!remaining["items"].array.contains { $0.id == id })
        #expect(try await planner.projectTaskCount(project) == 1)
        try await planner.request(.delete, "projects/\(planner.resolved(project))")
        #expect(!planner.tasks.contains { $0.id == extra.id })
    }

    private func checkTypeDeletion(_ planner: PlannerStore, id: Int) async throws {
        let type = try #require(planner.types.first { $0.id == id })
        let goal = try await planner.request(.post, "time-goals", body: [
            "task_type_id": .int(id), "start_date": "2026-09-21", "target_minutes": 60
        ])
        let path = "task-types/\(id)/delete-preview"
        let before = try TaskTypeDeletionReview(await planner.request(.get, path), expected: type)
        let first = try #require(before.confirmation(clear: false, blocks: .keep, goals: .delete, destination: nil))
        let change: JSON = ["target_minutes": 45]
        _ = try await planner.account.data(.init(.patch, "time-goals/\(goal.id)/target", body: JSONEncoder().encode(change)))
        do {
            try await planner.request(.delete, first.path, query: first.query)
            Issue.record("The previous approval deleted a changed goal")
        } catch let failure as HTTPFailure {
            #expect(failure.status == 412)
        }
        let fresh = try TaskTypeDeletionReview(await planner.request(.get, path), expected: type, changed: true)
        let approved = try #require(fresh.confirmation(clear: false, blocks: .keep, goals: .delete, destination: nil))
        #expect(approved.message.contains("45 min per week"))
        #expect(approved.query != first.query)
        try await planner.request(.delete, approved.path, query: approved.query)
        #expect(!planner.types.contains { $0.id == id })
    }

    private func checkColumnMoveReplay(_ planner: PlannerStore, first: Int, second: Int) async throws {
        let original = try #require(planner.tasks.first { $0.id == first })
        try planner.moveToColumn(original, to: .active, visible: planner.tasks)
        try await planner.flush()

        // An independent edit to a different field must survive the queued move.
        let moving = try #require(planner.tasks.first { $0.id == second })
        let path = "tasks/\(second)"
        let details: JSON = ["description": "Another device changed the description"]
        _ = try await planner.account.data(.init(.patch, path, body: JSONEncoder().encode(details)))
        try planner.moveToColumn(moving, to: .active, visible: planner.tasks)
        let data = try #require(try planner.storage.read("outbox"))
        let journal = try JSONDecoder().decode(PlannerJournal.self, from: data)
        let queued = try #require(journal.upload)
        let saved = try #require(try planner.storage.read("planner"))
        let snapshot = try JSONDecoder().decode(JSON.self, from: saved)
        let projected = PlannerProjection(snapshot: snapshot, journal: journal)
        let active = projected.tasks.filter { $0["status"] == "in_progress" }.sorted(by: BattleColumn.ordered)
        #expect(Array(active.suffix(2).map(\.id)) == [first, second])
        try await planner.flush()
        let remote = try await planner.request(.get, "tasks")["items"].array
            .filter { $0["status"] == "in_progress" }.sorted(by: BattleColumn.ordered)
        #expect(remote.map(\.id) == active.map(\.id))
        #expect(remote.last?["description"] == details["description"])
        let latest = try #require(remote.last)
        try planner.moveToColumn(latest, to: .todo, visible: planner.tasks)
        try await planner.flush()
        // Receiving the original request again must leave the later move intact.
        let receipt = try await planner.request(.post, "sync/battle-plan/commands", body: journal.command(queued))
        #expect(receipt["operation_id"].string == queued.id)
        let returned = try #require(planner.tasks.first { $0.id == second })
        #expect(returned["status"] == "open")

        // A competing change to an ordering guard must stop the stale move.
        let block: JSON = ["is_blocked": true, "blocking_reason": "Waiting for feedback"]
        _ = try await planner.account.data(.init(.patch, path, body: JSONEncoder().encode(block)))
        try planner.moveToColumn(returned, to: .active, visible: planner.tasks)
        await planner.refresh()
        let rejected = try #require(planner.operations.first)
        #expect(rejected.action["kind"] == "order" && rejected.rejection != nil)
        try planner.discard(rejected)
        let current = try await planner.request(.get, path)
        #expect(current["status"] == "open" && current["blocking_reason"] == block["blocking_reason"])
    }
}

/// Use only the synthetic, non-admin Bob on the disposable account runner.
/// The subsequent UI suite also verifies that his task survives recovery.
@MainActor
struct AccountControlsFixtureTests {
    @Test(.enabled(if: ProcessInfo.processInfo.environment["TIMEBOX_ACCOUNT_FIXTURE"] == "1"))
    func exportRevokeDeleteAndRecover() async throws {
        let deployment = AccountDeployment(port: 18290)
        func login(_ store: DisposableCredential) async throws -> AccountSession {
            let session = AccountSession(deployment: deployment, storage: store)
            await session.restore()
            await session.signIn(.bob)
            let active = try #require(session.active)
            let info = try await active.info()
            try #require(info.email == "bob@example.invalid" && !info.admin && info.status == "active")
            return session
        }

        let store = DisposableCredential()
        let session = try await login(store)
        let account = try #require(session.active)
        let exported = try JSONDecoder().decode(JSON.self, from: await account.export())
        try #require(exported["version"] == 1)
        let tasks = exported["records"]["tasks"].array
        try #require(tasks.map { $0["title"] } == ["Update reading list"])
        #expect(exported["records"]["security_events"].isNull)
        #expect(exported["records"]["google_calendar_connections"].isNull)

        let remoteStore = DisposableCredential()
        let remote = try await login(remoteStore)
        let second = try #require(remote.active)
        try #require(second.id == account.id)
        var erased = [UUID]()
        remote.onErase = { _, id in erased.append(id) }
        for change in [AccountChange.delete, .signOutEverywhere] {
            do {
                try await session.apply(change, to: account, hasPendingChanges: true)
                Issue.record("Pending work must block account changes")
                return
            } catch is AccountChange.PendingChanges {}
        }
        try await session.apply(.signOutEverywhere, to: account, hasPendingChanges: false)
        #expect(session.phase == .signedOut && store.saved == nil)
        do {
            _ = try await second.info()
            Issue.record("A second session survived global sign-out")
        } catch let failure as HTTPFailure {
            #expect(failure.status == 403)
        }
        #expect(remote.phase == .signedOut && remoteStore.saved == nil)
        #expect(erased == [account.id])

        let fresh = try await login(store)
        let deleting = try #require(fresh.active)
        try #require(deleting.id == account.id)
        try await fresh.apply(.delete, to: deleting, hasPendingChanges: false)
        #expect(fresh.phase == .signedOut && store.saved == nil)
        await fresh.signIn(.bob)
        try #require(fresh.phase == .recovering && fresh.active == nil)

        // Quitting on the recovery prompt must not open the planner on launch.
        let relaunched = AccountSession(deployment: deployment, storage: store)
        await relaunched.restore()
        try #require(relaunched.phase == .recovering && relaunched.active == nil)
        await relaunched.recover()
        defer { relaunched.signOut() }
        let recovered = try #require(relaunched.active)
        #expect(recovered.id == account.id)
        let result = try JSONDecoder().decode(JSON.self, from: await recovered.export())
        #expect(result["records"]["tasks"].array == tasks)
    }
}
