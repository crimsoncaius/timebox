import Foundation
import Observation
import SwiftUI

enum ShortcutSaveError: Error {
    case writeFailed
}

@Observable @MainActor
final class ShortcutChanges {
    private(set) var failedOrder: ShortcutLayout?
    private(set) var failureID: UUID?
    private var failNextWrite: Bool

    init(failNextWrite: Bool = ShortcutChanges.shouldFailFirstSaveInUITest) {
        self.failNextWrite = failNextWrite
    }

    @discardableResult
    func update(_ updated: ShortcutLayout, persist: (Data) throws -> Void) -> Bool {
        failedOrder = nil
        failureID = nil
        do {
            if failNextWrite {
                failNextWrite = false
                throw ShortcutSaveError.writeFailed
            }
            let data = try JSONEncoder().encode(updated)
            try persist(data)
            return true
        } catch {
            failedOrder = updated
            failureID = UUID()
            return false
        }
    }

    @discardableResult
    func retry(persist: (Data) throws -> Void) -> Bool {
        guard let order = failedOrder else { return false }
        return update(order, persist: persist)
    }

    func dismissFailure() {
        failedOrder = nil
        failureID = nil
    }

    private static var shouldFailFirstSaveInUITest: Bool {
        #if TIMEBOX_DEV && targetEnvironment(simulator)
        let args = ProcessInfo.processInfo.arguments
        return (args.contains("-ui-tests") || args.contains("-account-ui-tests")) &&
            args.contains("-fail-shortcut-save-once")
        #else
        return false
        #endif
    }
}

struct ShortcutFailureFeedback: View {
    let changes: ShortcutChanges
    let persist: (Data) throws -> Void

    var body: some View {
        if changes.failureID != nil {
            TransientFeedback(
                "Couldn’t update shortcuts.",
                actionLabel: "Retry",
                onAction: { changes.retry(persist: persist) },
                onDismiss: { changes.dismissFailure() },
                isError: true
            )
            .padding(.horizontal, 16)
        }
    }
}
