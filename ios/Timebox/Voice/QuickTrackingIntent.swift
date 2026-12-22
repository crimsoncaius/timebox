import AppIntents
import Observation

@Observable @MainActor
final class QuickTrackingLaunch {
    static let shared = QuickTrackingLaunch()
    private let now: () -> ContinuousClock.Instant
    private var requested: ContinuousClock.Instant?

    init(now: @escaping () -> ContinuousClock.Instant = { .now }) { self.now = now }

    // Expire across sleep and ignore changes to the phone's wall clock.
    var pending: Bool {
        get {
            guard let requested else { return false }
            let elapsed = requested.duration(to: now())
            return elapsed >= .zero && elapsed < .seconds(60)
        }
        set { requested = newValue ? now() : nil }
    }
}

/// The control launches Timebox. Only the foreground app may request microphone access,
/// access a signed-in account or start the microphone.
struct QuickTrackingIntent: AppIntent {
    static let title: LocalizedStringResource = "Quick Tracking"
    static let description = IntentDescription("Open Timebox to speak or type an activity.")
    static let openAppWhenRun = true
    static let authenticationPolicy: IntentAuthenticationPolicy = .requiresLocalDeviceAuthentication

    @MainActor func perform() async throws -> some IntentResult {
        QuickTrackingLaunch.shared.pending = true
        return .result()
    }
}
