import SwiftUI

struct AccountSignInView: View {
    let session: AccountSession
    @Environment(\.openURL) private var openURL
    @Environment(\.scenePhase) private var phase
    @Environment(\.colorScheme) private var scheme
    @Environment(\.dynamicTypeSize) private var typeSize
    @State private var confirmDiscard = false
    @State private var quickTrackingNoticeID: UUID?

    private var background: Color { scheme == .dark ? Color(white: 18 / 255) : .paper }
    private var field: Color {
        scheme == .dark ? Color(red: 33 / 255, green: 30 / 255, blue: 26 / 255)
                        : Color(red: 236 / 255, green: 229 / 255, blue: 216 / 255)
    }

    var body: some View {
        Group {
            switch session.phase {
            case .initial, .checking, .active:
                ProgressView("Checking your session…")
                    .font(.timeboxBody(13.5)).foregroundStyle(Color.muted)
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            default:
                GeometryReader { proxy in
                    let layout = SignInLayout(viewport: proxy.size, accessible: typeSize.isAccessibilitySize)
                    ScrollView {
                        layout {
                            plannerArt(wide: layout.wide)
                            form(layout)
                        }
                    }
                    .scrollBounceBehavior(.basedOnSize)
                    .background(background, ignoresSafeAreaEdges: .bottom)
                    .background(layout.wide ? background : field, ignoresSafeAreaEdges: .top)
                }
            }
        }
        .background(background)
        .tint(Color.planned)
        .overlay(alignment: .bottom) {
            if quickTrackingNoticeID != nil {
                TransientFeedback(
                    "Sign in to track activity.",
                    onDismiss: { quickTrackingNoticeID = nil }
                )
                .padding(.horizontal, 16)
                .padding(.bottom, 16)
            }
        }
        .transientFeedbackAutoDismiss(
            id: quickTrackingNoticeID,
            duration: .seconds(6),
            onExpire: { quickTrackingNoticeID = nil }
        )
        .onChange(of: session.phase, initial: true) { _, next in
            if next == .checking || next == .browser || next == .active {
                quickTrackingNoticeID = nil
            }
            clearUnownedLaunch()
        }
        .onChange(of: QuickTrackingLaunch.shared.pending) { _, _ in clearUnownedLaunch() }
        .alert("Discard saved changes and sign out?", isPresented: $confirmDiscard) {
            Button("Stay signed in", role: .cancel) {}
            Button("Discard and sign out", role: .destructive) { session.signOut() }
        } message: {
            Text("Retry to sync your planner. Signing out removes any unsynced changes from this iPhone.")
        }
    }

    private func plannerArt(wide: Bool) -> some View {
        field.overlay {
            GeometryReader { proxy in
                let size = proxy.size
                Image("SignInPlanner").resizable().scaledToFit()
                    .frame(width: wide ? size.width : min(size.width + 52, 550), height: size.height)
                    .position(x: size.width / 2, y: size.height / 2)
            }
        }
        .clipped()
        .overlay(alignment: wide ? .trailing : .bottom) {
            (scheme == .dark ? Color.grid : Color.highest)
                .frame(width: wide ? 1 : nil, height: wide ? nil : 1)
        }
        .accessibilityHidden(true)
    }

    private func form(_ layout: SignInLayout) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 8) {
                Image("SignInMark").resizable().frame(width: 38, height: 38)
                    .frame(width: 29, height: 29)
                    .background(Color(red: 45 / 255, green: 52 / 255, blue: 53 / 255), in: .rect(cornerRadius: 8))
                    .accessibilityHidden(true)
                Text(brand).font(.heading(21, weight: .semibold)).tracking(-0.74)
            }
            Text("Open your day")
                .font(.heading(layout.titleSize, weight: .regular)).tracking(-0.04 * layout.titleSize)
                .padding(.top, 18).accessibilityAddTraits(.isHeader)
            message
                .font(.timeboxBody(15)).lineSpacing(4).foregroundStyle(Color.muted)
                .frame(minHeight: 22, alignment: .leading).padding(.top, 12)
            VStack(alignment: .leading, spacing: 8) { actions }
                .padding(.top, layout.compact ? 18 : 22)
        }
        .foregroundStyle(Color.ink)
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.horizontal, 26)
        .padding(.top, layout.compact ? 21 : 26)
        .padding(.bottom, layout.compact ? 22 : 30)
        .frame(maxWidth: 472)
        .fixedSize(horizontal: false, vertical: true)
    }

    /// A restored session may finish opening Quick Tracking. A fresh sign-in
    /// must never trigger a microphone request left by someone else.
    private func clearUnownedLaunch() {
        guard !session.canResumeQuickLaunch else { return }
        if QuickTrackingLaunch.shared.pending {
            QuickTrackingLaunch.shared.pending = false
            quickTrackingNoticeID = UUID()
        }
    }

    #if TIMEBOX_DEV
    private var brand: String { "Timebox Dev" }
    private var prompt: String { "Choose a local test account." }
    #else
    private var brand: String { "Timebox" }
    private var prompt: String { "Use the Google account invited to Timebox." }
    #endif

    @ViewBuilder private var message: some View {
        if let error = session.message {
            Text(error).foregroundStyle(Color.nowLine)
        } else {
            switch session.phase {
            case .unconfigured:
                Text("Account sign-in hasn’t been configured for this build.")
                    .accessibilityIdentifier("signin.unconfigured")
            case .signedOut:
                Text(prompt)
            case .browser:
                Text("Finish Google sign-in in your browser, then return to Timebox.")
            case .recovering:
                Text("This account is scheduled for deletion. You can recover your planner within 30 days of the request.")
            default:
                EmptyView()
            }
        }
    }

    @ViewBuilder private var actions: some View {
        switch session.phase {
        case .signedOut:
            #if TIMEBOX_DEV
            testAccounts
            #else
            primary("Continue with Google", google: true) {
                guard let url = session.beginSignIn() else { return }
                openURL(url) { opened in
                    if !opened { session.browserUnavailable(for: url) }
                }
            }
            .accessibilityIdentifier("signin.google")
            #endif
        case .browser:
            secondary("Cancel sign-in") { session.cancelBrowser() }
                .task(id: phase) {
                    if phase == .active { await session.waitForBrowserExpiry() }
                }
        case .recovering:
            primary("Recover account") { Task { await session.recover() } }
            secondary("Leave deletion scheduled") { session.signOut() }
        case .retry, .eraseFailed:
            primary("Retry") { Task { await session.retry() } }
            if session.canDiscardSavedSession {
                secondary("Sign out", role: .destructive) { confirmDiscard = true }
            }
        case .initial, .checking, .active, .unconfigured:
            EmptyView()
        }
    }

    private func primary(_ title: String, google: Bool = false, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            HStack(spacing: 12) {
                if google {
                    Image("SignInGoogle").renderingMode(.original).resizable().frame(width: 18, height: 18)
                        .padding(5).background(.white, in: Circle()).accessibilityHidden(true)
                }
                Text(title).font(.timeboxBody(15, weight: .semibold))
                    .foregroundStyle(scheme == .dark ? Color.onAccent : .white)
                    .multilineTextAlignment(.center)
            }
            .padding(.horizontal, 12).padding(.vertical, 10)
            .frame(maxWidth: .infinity, minHeight: 54)
            .background(Color.planned, in: .rect(cornerRadius: 12))
        }
        .buttonStyle(.plain).accessibilityLabel(title)
    }

    private func secondary(_ title: String, role: ButtonRole? = nil, action: @escaping () -> Void) -> some View {
        Button(role: role, action: action) {
            Text(title).underline().font(.timeboxBody(13.5))
                .foregroundStyle(role == .destructive ? Color.nowLine : .ink).frame(minHeight: 44)
        }.buttonStyle(.plain)
    }

    #if TIMEBOX_DEV
    private var testAccounts: some View {
        VStack(alignment: .leading, spacing: 16) {
            VStack(spacing: 0) {
                ForEach(AccountSession.Profile.allCases, id: \.self) { profile in
                    if profile != .alice { Color.hairline.frame(height: 1).padding(.horizontal, 16) }
                    Button {
                        Task { await session.signIn(profile) }
                    } label: {
                        HStack(spacing: 8) {
                            VStack(alignment: .leading, spacing: 4) {
                                Text("Continue as \(profile.name)").font(.heading(15))
                                Text(profile.detail).font(.timeboxBody(12)).foregroundStyle(Color.muted)
                                    .lineSpacing(3).frame(minHeight: 18)
                            }
                            .multilineTextAlignment(.leading).frame(maxWidth: .infinity, alignment: .leading)
                            Image(systemName: "chevron.right").font(.system(size: 14, weight: .semibold))
                                .foregroundStyle(Color.planned).frame(width: 24).accessibilityHidden(true)
                        }
                        .padding(16).contentShape(Rectangle())
                    }
                    .buttonStyle(.plain).accessibilityIdentifier("signin.\(profile.rawValue)")
                }
            }
            .background(Color.card, in: .rect(cornerRadius: 16))
            Text("Restarting the local server resets all test data.")
                .font(.timeboxBody(12)).foregroundStyle(Color.muted).lineSpacing(3).frame(minHeight: 18)
        }
    }
    #endif
}

#if TIMEBOX_DEV
private extension AccountSession.Profile {
    var detail: String {
        switch self {
        case .alice: "Sample tasks and a planned block"
        case .bob: "A separate planner with one sample task"
        case .new: "Starts with an empty planner"
        }
    }
}
#endif

/// Measure the form first. The illustration fills the remaining space and the
/// entire page scrolls when the form grows with Dynamic Type or an error message.
private struct SignInLayout: Layout {
    let viewport: CGSize
    let accessible: Bool

    private var landscape: Bool { viewport.width >= 500 && viewport.height <= 500 }
    var wide: Bool { landscape || viewport.width >= 640 }
    var compact: Bool { viewport.height <= 650 }
    var titleSize: CGFloat {
        landscape ? min(42, max(32, viewport.width / 20)) : min(46, max(34, viewport.width / 10))
    }
    private var formWidth: CGFloat {
        if landscape { return max(320, viewport.width / 2) }
        return wide ? viewport.width * 0.45 : viewport.width
    }
    private var formProposal: ProposedViewSize { ProposedViewSize(width: formWidth, height: nil) }

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let formHeight = subviews[1].sizeThatFits(formProposal).height
        let artMinimum: CGFloat = wide ? 0 : (compact || accessible ? 118 : 204)
        return CGSize(width: viewport.width, height: max(viewport.height, formHeight + artMinimum))
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        let artWidth = wide ? bounds.width - formWidth : bounds.width
        let artHeight = wide ? bounds.height : bounds.height - subviews[1].sizeThatFits(formProposal).height
        subviews[0].place(at: bounds.origin, proposal: ProposedViewSize(width: artWidth, height: artHeight))
        let x = bounds.maxX - formWidth / 2
        let y = wide ? bounds.midY : bounds.minY + artHeight
        subviews[1].place(at: CGPoint(x: x, y: y), anchor: wide ? .center : .top, proposal: formProposal)
    }
}
