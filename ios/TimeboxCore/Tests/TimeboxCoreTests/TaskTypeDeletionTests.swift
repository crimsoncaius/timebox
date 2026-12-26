import Foundation
import Testing
@testable import TimeboxCore

struct TaskTypeDeletionTests {
    private let type: JSON = ["id": 7, "created_at": "original", "name": "notes", "time_goal_usage_count": 1]
    private let destination: JSON = ["id": 8, "name": "writing"]

    @Test func staleApprovalStaysBoundToTheOriginalReview() throws {
        let original: JSON = ["task_type": type, "preview_token": "before", "goal_summaries": ["1 h per week"]]
        let review = try TaskTypeDeletionReview(original, expected: type)
        let decision = try #require(review.confirmation(clear: false, blocks: .keep, goals: .delete, destination: nil))
        #expect(decision.message.contains("1 Time Goal."))
        #expect(decision.message.contains("1 h per week"))
        #expect(decision.path == "task-types/7")
        let updated: JSON = [
            "task_type": type.merging(["name": "journal", "time_goal_usage_count": 2]),
            "preview_token": "after", "goal_summaries": ["1 h per week", "30 min per day"]
        ]
        let fresh = try TaskTypeDeletionReview(updated, expected: type, changed: true)
        #expect(fresh.changed)
        #expect(fresh.confirmation(clear: false, blocks: .keep, goals: .keep, destination: nil) == nil)
        let confirmed = try #require(fresh.confirmation(clear: false, blocks: .keep, goals: .delete, destination: nil))
        #expect(confirmed.title == "Delete journal?")
        #expect(confirmed.message.contains("2 Time Goals."))
        #expect(confirmed.message.contains("30 min per day"))
        #expect(confirmed.query == [.init(name: "preview_token", value: "after"), .init(name: "delete_goals", value: "true")])
        #expect(decision.query.first?.value == "before")
    }

    @Test func sameCountReplacementMustUseNewTokenAndResolveAllReferences() throws {
        let preview: JSON = ["task_type": type, "preview_token": "replacement", "goal_summaries": ["1 h per week"]]
        let fresh = try TaskTypeDeletionReview(preview, expected: type, changed: true)
        #expect(fresh.changed)
        #expect(fresh.confirmation(clear: true, blocks: .keep, goals: .move, destination: nil) == nil)
        let move = try #require(fresh.confirmation(clear: true, blocks: .move, goals: .move, destination: destination))
        #expect(move.query == [.init(name: "preview_token", value: "replacement"), .init(name: "migrate_goals_to", value: "8")])
        #expect(move.message.contains("Retarget goals to writing"))
        let used = type.merging(["task_usage_count": 1, "usage_count": 2, "archived_task_usage_count": 1])
        let mixed = try TaskTypeDeletionReview(preview.merging(["task_type": used]), expected: type)
        #expect(mixed.confirmation(clear: false, blocks: .delete, goals: .delete, destination: nil) == nil)
        #expect(mixed.confirmation(clear: true, blocks: .keep, goals: .delete, destination: nil) == nil)
        let all = try #require(mixed.confirmation(clear: true, blocks: .move, goals: .delete, destination: destination))
        #expect(all.query.map(\.name) == ["preview_token", "clear_task_references", "migrate_blocks_to", "delete_goals"])
        #expect(all.message.contains("1 archived"))
    }

    @Test func invalidOrReplacedTypeCannotOpenAConfirmation() throws {
        let preview: JSON = ["task_type": type, "preview_token": "reviewed", "goal_summaries": ["1 h per week"]]
        for invalid in [preview.merging(["preview_token": .null]), preview.merging(["goal_summaries": []]),
                        preview.merging(["task_type": type.merging(["created_at": "replacement"])]),
                        preview.merging(["task_type": type.merging(["id": 9])])] {
            #expect(throws: PlannerFailure.inconsistent) { try TaskTypeDeletionReview(invalid, expected: type) }
        }
    }
}
