import Observation

/// An admission owns these choices for its lifetime. A refreshed token keeps
/// the same preferences. A new sign-in starts with Android's account defaults.
@MainActor @Observable
final class AssistantReviewPreferences {
    var ambientReviewLater = true
    var internalReviewLater = false
    var alwaysConfirmChanges = false

    var allowAmbientTracking: Bool { ambientReviewLater && !alwaysConfirmChanges }
    var allowInternalTracking: Bool { internalReviewLater && !alwaysConfirmChanges }
}
