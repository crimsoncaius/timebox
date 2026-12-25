import Foundation
import TimeboxCore

struct AccountInfo: Decodable {
    let email: String
    let admin: Bool
    let status: String
    let timezone: String
}

struct AssistantGrant: Decodable, Identifiable {
    let id: UUID
    let client: String
    let permissions: [String]
    let created_at: String
    let assistant_id: String?
    let write_paused: Bool?

    var writes: Bool { permissions.contains("write") }
    var groupID: String { assistant_id ?? id.uuidString }
    var access: String {
        if write_paused == true { return "Changes paused" }
        return writes ? "Read and write" : "Read only"
    }
}

struct AssistantGroup: Identifiable {
    let id: String
    let client: String
    let grants: [AssistantGrant]
    var writes: Bool { grants.contains(where: \.writes) }
    var canAdjust: Bool {
        grants.first?.assistant_id != nil && (writes || grants.contains { $0.write_paused == true })
    }

    static func grouped(_ grants: [AssistantGrant]) -> [Self] {
        let byID = Dictionary(grouping: grants, by: \.groupID)
        var seen = Set<String>()
        return grants.compactMap { grant in
            guard seen.insert(grant.groupID).inserted, let group = byID[grant.groupID] else { return nil }
            return Self(id: grant.groupID, client: grant.client, grants: group)
        }
    }
}

enum AccountChange {
    case signOutEverywhere, delete, disconnect(AssistantGroup), revoke(AssistantGrant), access(AssistantGroup, Bool)

    var endsSession: Bool {
        switch self {
        case .signOutEverywhere, .delete: true
        default: false
        }
    }

    func request(hasPendingChanges: Bool) throws -> TimeboxRequest {
        guard !endsSession || !hasPendingChanges else { throw PendingChanges() }
        switch self {
        case .signOutEverywhere: return TimeboxRequest(.post, "account/sign-out-all")
        case .delete: return TimeboxRequest(.post, "account/delete")
        case .disconnect(let group):
            if let first = group.grants.first, first.assistant_id == nil { return Self.revocation(first) }
            return TimeboxRequest(.delete, try Self.assistantPath(group.id))
        case .revoke(let grant): return Self.revocation(grant)
        case .access(let group, let allow):
            guard group.canAdjust else { throw URLError(.badURL) }
            let body = try JSONEncoder().encode(["allow_changes": allow])
            return TimeboxRequest(.patch, try Self.assistantPath(group.id), body: body)
        }
    }

    struct PendingChanges: Error {}

    private static func assistantPath(_ id: String) throws -> String {
        guard id.wholeMatch(of: /[a-zA-Z0-9_-]+/) != nil else { throw URLError(.badURL) }
        return "account/assistants/\(id)"
    }

    private static func revocation(_ grant: AssistantGrant) -> TimeboxRequest {
        TimeboxRequest(.delete, "account/grants/\(grant.id.uuidString.lowercased())")
    }
}

extension ActiveAccount {
    func info() async throws -> AccountInfo {
        try JSONDecoder().decode(AccountInfo.self, from: await data(TimeboxRequest(.get, "account")))
    }

    func assistants() async throws -> [AssistantGroup] {
        let body = try await data(TimeboxRequest(.get, "account/grants"))
        return AssistantGroup.grouped(try JSONDecoder().decode([AssistantGrant].self, from: body))
    }

    func export() async throws -> Data {
        let body = try await data(TimeboxRequest(.get, "account/export"))
        guard try JSONSerialization.jsonObject(with: body) is [String: Any] else { throw URLError(.cannotParseResponse) }
        return body
    }
}

/// Read the current queues again when the user confirms a destructive action.
@MainActor
struct AccountWork {
    let assistant: AssistantSession
    let voice: VoiceCapture
    var workouts: WorkoutStore? = nil
    var account: ActiveAccount { assistant.planner.account }
    var pending: Bool { instruction != nil }
    var instruction: String? {
        if assistant.decisions.pending || assistant.decisions.busy || assistant.sending {
            return "Finish or check the pending Assistant change."
        }
        if assistant.tracking.needsReview || assistant.tracking.hasPendingChanges {
            return "Sync or review the pending activity changes."
        }
        if assistant.planner.hasPendingChanges || assistant.planner.blocksTracking {
            return "Sync or review your planner changes in Sync status."
        }
        if assistant.planner.hasTaskDraft {
            return "Open Tasks and save or discard your unfinished Task."
        }
        if !assistant.planner.pendingCorrectionIDs.isEmpty {
            return "Open Change History and choose Needs review to check your recording corrections."
        }
        if workouts?.pending.isEmpty == false {
            return "Sync or review the pending changes in Workouts settings."
        }
        if voice.hasPendingChanges {
            return "Open Change History and choose Needs review to sync your Quick Tracking requests."
        }
        return nil
    }
}
