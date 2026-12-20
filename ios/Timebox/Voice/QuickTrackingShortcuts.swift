import AppIntents

struct QuickTrackingShortcuts: AppShortcutsProvider {
    static var appShortcuts: [AppShortcut] {
        AppShortcut(intent: QuickTrackingIntent(),
                    phrases: ["Track time with \(.applicationName)", "Open Quick Tracking in \(.applicationName)"],
                    shortTitle: "Quick Tracking", systemImageName: "waveform")
    }
}
