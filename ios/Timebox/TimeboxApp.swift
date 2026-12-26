import FamilyControls
import SwiftUI

@main
struct TimeboxApp: App {
    @UIApplicationDelegateAdaptor(AssistantAppDelegate.self) private var delegate
    @ObservedObject private var authorization = AuthorizationCenter.shared
    @Environment(\.scenePhase) private var phase
    @State private var session = AccountSession()
    @State private var planner: PlannerStore?
    @State private var tracking: TrackingStore?
    @State private var storageError: String?
    @State private var confirmStorageDiscard = false
    @AppStorage("appearance") private var appearance = Appearance.system
    #if TIMEBOX_DEV
    @State private var preview = false
    #endif

    var body: some Scene {
        WindowGroup {
            #if TIMEBOX_DEV
            if ProcessInfo.processInfo.arguments.contains("-ui-tests") {
                PlannerShell().defaultAppStorage(Self.preferences)
            } else {
                root.defaultAppStorage(Self.preferences).fullScreenCover(isPresented: $preview) {
                    PlannerShell().overlay(alignment: .topTrailing) {
                        Button("Exit preview") { preview = false }.buttonStyle(.bordered).padding(.trailing)
                    }
                }
            }
            #else
            root
            #endif
        }
        .onChange(of: authorization.authorizationStatus, initial: true) {
            appExclusions.refresh(authorization.authorizationStatus)
        }
        .onChange(of: phase) {
            if phase == .active { appExclusions.refresh(authorization.authorizationStatus) }
        }
    }

    private var root: some View {
        Group {
            if let account = session.active {
                if let planner, let tracking, planner.account === account {
                    AccountPlanner(session: session, planner: planner, tracking: tracking)
                        .id(ObjectIdentifier(account))
                } else if let storageError {
                    ContentUnavailableView {
                        Label("Planner unavailable", systemImage: "lock")
                    } description: { Text(storageError) } actions: {
                        Button("Retry") { open(account) }
                        Button("Sign out", role: .destructive) { confirmStorageDiscard = true }
                    }
                    .confirmationDialog("Discard this iPhone’s unsynced changes and sign out?",
                                        isPresented: $confirmStorageDiscard, titleVisibility: .visible) {
                        Button("Discard and sign out", role: .destructive) { session.signOut() }
                    } message: {
                        Text("Signing out removes local data for this account. Changes already saved on the server will remain.")
                    }
                } else { ProgressView("Opening planner…") }
            } else {
                VStack {
                    AccountSignInView(session: session)
                    #if TIMEBOX_DEV
                    if session.canPreview { Button("Open sample day") { preview = true }.padding() }
                    #endif
                }
            }
        }
        .background {
            if session.active != nil { SessionPrivacyCover().frame(width: 0, height: 0) }
        }
        .preferredColorScheme(appearance.scheme)
        .tint(.planned)
        .task {
            configureErase()
            #if TIMEBOX_DEV && targetEnvironment(simulator)
            if session.phase == .initial, QuickTrackingLaunch.deniedMicrophoneTest {
                _ = try? await QuickTrackingIntent().perform()
            }
            #endif
            await session.restore()
        }
        .onChange(of: session.active.map(ObjectIdentifier.init), initial: true) { open(session.active) }
        .onOpenURL { receive($0) }
        .onContinueUserActivity(NSUserActivityTypeBrowsingWeb) { activity in
            if let url = activity.webpageURL { receive(url) }
        }
    }

    private func receive(_ url: URL) {
        configureErase()
        Task { await session.receive(url) }
    }

    private func configureErase() {
        let current = $planner
        session.onErase = { origin, id in
            current.wrappedValue?.close()
            try AccountStorage.erase(origin: origin, id: id)
        }
    }

    private func open(_ account: ActiveAccount?) {
        planner?.close()
        planner = nil
        tracking = nil
        storageError = nil
        confirmStorageDiscard = false
        guard let account else { return }
        do {
            let storage = try AccountStorage(origin: account.origin, id: account.id)
            let planner = try PlannerStore(account: account, storage: storage)
            let tracking = TrackingStore(account: account, storage: storage)
            planner.tracking = tracking
            tracking.planner = planner
            self.tracking = tracking
            self.planner = planner
        } catch { storageError = error.localizedDescription }
    }

    #if TIMEBOX_DEV
    // UI tests must never clear a developer's own shortcuts or appearance.
    private static let preferences: UserDefaults = {
        let arguments = ProcessInfo.processInfo.arguments
        if arguments.contains("-account-ui-tests"),
           let run = ProcessInfo.processInfo.environment["TIMEBOX_TEST_RUN"], UUID(uuidString: run) != nil {
            return UserDefaults(suiteName: "com.timebox.ios.dev.fixture." + run)!
        }
        guard arguments.contains("-ui-tests") else { return .standard }
        let suite = "com.timebox.ios.dev.uitests"
        let defaults = UserDefaults(suiteName: suite)!
        if arguments.contains("-reset-test-state") { defaults.removePersistentDomain(forName: suite) }
        return defaults
    }()
    #endif
}

#if TIMEBOX_DEV && targetEnvironment(simulator)
extension QuickTrackingLaunch {
    // Exercise the app side of a cold control launch in an isolated UI test.
    // Never ask the Mac for microphone access in this mode.
    static var deniedMicrophoneTest: Bool {
        let process = ProcessInfo.processInfo
        return process.arguments.contains("-account-ui-tests") &&
            process.arguments.contains("-quick-tracking-denied") &&
            UUID(uuidString: process.environment["TIMEBOX_TEST_RUN"] ?? "") != nil
    }
}
#endif
