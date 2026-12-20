import Foundation
import Testing
@testable import TimeboxCore

struct AssistantExchangeTests {
    let owner = UUID().uuidString.lowercased()
    let run = UUID().uuidString.lowercased()
    let proposal = UUID().uuidString.lowercased()
    let operation = UUID().uuidString.lowercased()

    private func event(_ index: Int, _ body: JSON = [:]) -> JSON {
        body.merging(["run_id": .string(run), "sequence": .int(index)])
    }

    private var task: JSON {
        ["proposal_id": .string(proposal), "operation_id": .string(operation),
         "schema_version": 1, "revision": 1, "review_targets": [["title": "Paint"]],
         "originating_run_id": .string(run), "conversation_id": .string(owner), "status": "draft"]
    }

    @Test func replacePartialAnswerAndCardsRetainSteps() throws {
        var exchange = AssistantExchange(id: run, conversation: owner, question: "When?", reviewLater: false)
        try exchange.receive(kind: "started", data: event(1))
        try exchange.receive(kind: "plan_card", data: event(2, ["schema_version": 2, "snapshot_id": "sample"]))
        try exchange.receive(kind: "text_delta", data: event(3, ["text": "Incomplete", "ask_user": ["kind": "date"]]))
        try exchange.receive(kind: "answer_reset", data: event(4))
        #expect(exchange.ask.isNull && exchange.cards.isEmpty && exchange.answer.isEmpty)
        try exchange.receive(kind: "tool_started", data: event(5, ["tool": "read_tasks", "step_id": "s"]))
        try exchange.receive(kind: "tool_completed", data: event(6, ["ok": true, "step_id": "s"]))
        try exchange.receive(kind: "text_delta", data: event(7, ["text": "Choose a day", "ask_user": ["kind": "date"]]))
        try exchange.receive(kind: "completed", data: event(8))
        #expect(exchange.status == "completed")
        #expect(exchange.answer == "Choose a day")
        #expect(exchange.steps.first?["ok"] == true)
        #expect(throws: AssistantFailure.interrupted) { try exchange.receive(kind: "answer_reset", data: event(9)) }
    }

    @Test func duplicateOrMissingEventsCannotEnableAProposal() throws {
        var exchange = AssistantExchange(id: run, conversation: owner, question: "Add", reviewLater: true)
        try exchange.receive(kind: "started", data: event(1))
        try exchange.receive(kind: "confirmation_required", data: event(2))
        #expect(!exchange.reviewLater)
        #expect(throws: AssistantFailure.interrupted) { try exchange.receive(kind: "task_proposal", data: event(4, task)) }
        #expect(exchange.reviews.isEmpty)
        try exchange.receive(kind: "task_proposal", data: event(3, task))
        try exchange.receive(kind: "answer_reset", data: event(4))
        #expect(exchange.reviews.first?.operation == operation)
        exchange.interrupt(nil, stopped: true)
        #expect(throws: AssistantFailure.interrupted) { try exchange.receive(kind: "completed", data: event(5)) }
    }

    @Test func savedProposalMustBelongToItsConversationAndAttempt() throws {
        let result: JSON = ["status": "pending", "proposal_id": .string(proposal), "operation_id": .string(operation)]
        let row: JSON = ["run_id": .string(run), "question": "Add", "answer": "Review", "status": "completed",
            "task_proposals": [["review": task, "result": result]], "cards": [["schema_version": 1]]]
        let restored = try AssistantExchange(saved: row, conversation: owner)
        #expect(restored.reviews.first?.id == proposal)
        #expect(restored.cards.isEmpty && restored.historical)
        #expect(throws: AssistantFailure.invalid) { try AssistantExchange(saved: row, conversation: "different") }
    }

    @Test func handoffChangesOwnerAndBlocksAnotherHandoff() throws {
        var exchange = AssistantExchange(id: run, conversation: UUID().uuidString, question: "Create", reviewLater: true)
        try exchange.receive(kind: "started", data: event(1))
        try exchange.receive(kind: "handoff", data: event(2, ["conversation_id": .string(owner)]))
        try exchange.receive(kind: "task_proposal", data: event(3, task))
        #expect(exchange.owner == owner && exchange.handoff == owner)
        #expect(throws: AssistantFailure.invalid) {
            try exchange.receive(kind: "handoff", data: event(4, ["conversation_id": .string(UUID().uuidString)]))
        }
    }
}
