import SwiftUI

/// Floating paper transient feedback shell (docs/design/transient-feedback.md).
/// Callers own lifecycle, expiry, dismissal, and recovery behavior.
struct TransientFeedback<Leading: View>: View {
    let message: String
    var detail: String? = nil
    var actionLabel: String? = nil
    var onAction: (() -> Void)? = nil
    var dismissLabel: String = "Dismiss"
    var onDismiss: (() -> Void)? = nil
    var actionsEnabled: Bool = true
    var isError: Bool = false
    private let leading: Leading
    @Environment(\.colorScheme) private var scheme

    init(
        _ message: String,
        detail: String? = nil,
        actionLabel: String? = nil,
        onAction: (() -> Void)? = nil,
        dismissLabel: String = "Dismiss",
        onDismiss: (() -> Void)? = nil,
        actionsEnabled: Bool = true,
        isError: Bool = false,
        @ViewBuilder leadingIcon: () -> Leading
    ) {
        self.message = message
        self.detail = detail
        self.actionLabel = actionLabel
        self.onAction = onAction
        self.dismissLabel = dismissLabel
        self.onDismiss = onDismiss
        self.actionsEnabled = actionsEnabled
        self.isError = isError
        self.leading = leadingIcon()
    }

    var body: some View {
        HStack(spacing: 4) {
            leading
            VStack(alignment: .leading, spacing: 4) {
                Text(message)
                    .font(.timeboxBody(14))
                    .foregroundStyle(isError ? Color.error : Color.ink)
                    .fixedSize(horizontal: false, vertical: true)
                if let detail {
                    Text(detail)
                        .font(.timeboxBody(14))
                        .foregroundStyle(Color.muted)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            if let actionLabel, let onAction {
                Button(action: onAction) {
                    Text(actionLabel)
                        .font(.timeboxBody(14))
                        .foregroundStyle(actionsEnabled ? Color.ink : Color.disabledContent)
                        .padding(.horizontal, 14)
                        .frame(minHeight: 40)
                        .background(scheme == .dark ? Color.highSurface : Color.card, in: Capsule())
                        .contentShape(Capsule())
                }
                .buttonStyle(.plain)
                .disabled(!actionsEnabled)
            }
            if let onDismiss {
                Button(action: onDismiss) {
                    Image(systemName: "xmark")
                        .font(.system(size: 14, weight: .medium))
                        .foregroundStyle(actionsEnabled ? Color.muted : Color.disabledContent)
                        .frame(width: 44, height: 44)
                        .contentShape(Circle())
                }
                .buttonStyle(.plain)
                .disabled(!actionsEnabled)
                .accessibilityLabel(dismissLabel)
            }
        }
        .padding(.leading, 16)
        .padding(.trailing, onDismiss == nil ? 16 : 6)
        .padding(.vertical, (onDismiss == nil && actionLabel == nil) ? 14 : 8)
        .frame(maxWidth: 600)
        .background(Color.raised, in: RoundedRectangle(cornerRadius: 24, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 24, style: .continuous)
                .strokeBorder(Color.hairline, lineWidth: 1)
        )
        .shadow(color: .black.opacity(scheme == .dark ? 0.24 : 0.08), radius: 4, y: 2)
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("transient.feedback")
        .onAppear {
            var announcement = AttributedString(message)
            announcement.accessibilitySpeechAnnouncementPriority = isError ? .high : .default
            AccessibilityNotification.Announcement(announcement).post()
        }
    }
}

extension TransientFeedback where Leading == EmptyView {
    init(
        _ message: String,
        detail: String? = nil,
        actionLabel: String? = nil,
        onAction: (() -> Void)? = nil,
        dismissLabel: String = "Dismiss",
        onDismiss: (() -> Void)? = nil,
        actionsEnabled: Bool = true,
        isError: Bool = false
    ) {
        self.init(
            message,
            detail: detail,
            actionLabel: actionLabel,
            onAction: onAction,
            dismissLabel: dismissLabel,
            onDismiss: onDismiss,
            actionsEnabled: actionsEnabled,
            isError: isError
        ) { EmptyView() }
    }
}

/// Counts eligible foreground exposure, pauses when backgrounded or under VoiceOver,
/// and resets whenever the notice identity changes.
struct TransientFeedbackAutoDismiss: ViewModifier {
    let id: UUID?
    let duration: Duration
    let paused: Bool
    let onExpire: () -> Void
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.accessibilityVoiceOverEnabled) private var voiceOver
    @State private var activeID: UUID?
    @State private var remaining: Duration = .zero

    private var running: Bool { id != nil && scenePhase == .active && !paused && !voiceOver }

    func body(content: Content) -> some View {
        content
            .onChange(of: id, initial: true) { _, next in
                activeID = next
                remaining = next == nil ? .zero : duration
            }
            .task(id: running ? id : nil) {
                guard running, let currentID = id else { return }
                if activeID != currentID {
                    activeID = currentID
                    remaining = duration
                }
                guard remaining > .zero else { onExpire(); return }
                let started = ContinuousClock.now
                do {
                    try await Task.sleep(for: remaining)
                    remaining = .zero
                    if id == currentID { onExpire() }
                } catch {
                    let elapsed = started.duration(to: .now)
                    remaining = max(.zero, remaining - elapsed)
                }
            }
    }
}

extension View {
    func transientFeedbackAutoDismiss(
        id: UUID?,
        duration: Duration,
        paused: Bool = false,
        onExpire: @escaping () -> Void
    ) -> some View {
        modifier(TransientFeedbackAutoDismiss(id: id, duration: duration, paused: paused, onExpire: onExpire))
    }
}
