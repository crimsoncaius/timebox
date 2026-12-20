import Foundation
import Testing
import TimeboxCore
@testable import Timebox

@MainActor struct PlannerStorageTests {
    @Test func erasingADevTestRunDoesNotTouchTheSameOwnerInAnotherRunOrNormalDev() throws {
        let id = UUID(), origin = URL(string: "http://127.0.0.1:18056")!
        let normal = AccountNamespace(arguments: [], environment: [:])
        func testRun() -> AccountNamespace {
            AccountNamespace(arguments: ["-account-ui-tests"], environment: ["TIMEBOX_TEST_RUN": UUID().uuidString])
        }
        let first = testRun(), second = testRun()
        defer {
            for scope in [normal, first, second] {
                try? AccountStorage.erase(origin: origin, id: id, namespace: scope)
            }
        }
        let original = try AccountStorage(origin: origin, id: id, namespace: normal)
        try original.write(Data("developer".utf8), for: "outbox")
        original.close()
        let run = try AccountStorage(origin: origin, id: id, namespace: first)
        #expect(try run.read("outbox") == nil)
        try run.write(Data("test".utf8), for: "outbox")
        run.close()
        let another = try AccountStorage(origin: origin, id: id, namespace: second)
        #expect(try another.read("outbox") == nil)
        try another.write(Data("other".utf8), for: "outbox")
        another.close()
        try AccountStorage.erase(origin: origin, id: id, namespace: first)
        #expect(try AccountStorage(origin: origin, id: id, namespace: first).read("outbox") == nil)
        #expect(try AccountStorage(origin: origin, id: id, namespace: second).read("outbox") == Data("other".utf8))
        #expect(try AccountStorage(origin: origin, id: id, namespace: normal).read("outbox") == Data("developer".utf8))
    }

    @Test func secureRestartRollbackEraseAndIsolation() throws {
        let alice = UUID(), bob = UUID()
        let first = URL(string: "https://test.example")!
        let second = URL(string: "https://review.example")!
        defer {
            try? AccountStorage.erase(origin: first, id: alice)
            try? AccountStorage.erase(origin: second, id: alice)
            try? AccountStorage.erase(origin: first, id: bob)
        }
        let a = try AccountStorage(origin: first, id: alice)
        let queue = Data("saved edit".utf8)
        try a.write(queue, for: "outbox")
        do {
            try a.transaction {
                try a.remove("outbox")
                try a.write(Data(), for: "planner")
                throw PlannerFailure.invalid
            }
        } catch PlannerFailure.invalid {}
        a.close()
        #expect(throws: (any Error).self) { try a.write(queue, for: "outbox") }
        let reopened = try AccountStorage(origin: first, id: alice)
        #expect(try reopened.read("outbox") == queue)
        #expect(try reopened.read("planner") == nil)
        #expect(try AccountStorage(origin: first, id: bob).read("outbox") == nil)
        #expect(try AccountStorage(origin: second, id: alice).read("outbox") == nil)
        reopened.close()
        try AccountStorage.erase(origin: first, id: alice)
        #expect(try AccountStorage(origin: first, id: alice).read("outbox") == nil)
    }
}
