import SwiftUI
import UserNotifications

/// Android's account mode preserves Task reminders on the server but disables
/// all device delivery. Reading permission must never request it or claim work.
struct ReminderSettingsView: View {
    let planner: PlannerStore
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.openURL) private var openURL
    @State private var permission: UNAuthorizationStatus?

    var body: some View {
        Form {
            Section {
                LabeledContent("Notifications", value: status)
                if permission != nil && permission != .notDetermined {
                    Button("Open notification settings") {
                        if let url = URL(string: UIApplication.openNotificationSettingsURLString) { openURL(url) }
                    }
                }
            } footer: {
                Text("Signed-in Timebox accounts don’t deliver reminders on this iPhone. System permission alone doesn’t turn them on.")
            }
            Section("Reminders") {
                LabeledContent("Daily planning and review", value: "Off")
                LabeledContent("Planned Blocks", value: "Off")
                LabeledContent("Task delivery", value: "Off")
                Text("Existing Task reminders stay saved with your account in \(planner.clock.calendar.timeZone.identifier).")
                    .font(.footnote).foregroundStyle(.secondary)
            }
            Section {
                LabeledContent("Inactivity check-ins", value: "Off")
            } footer: {
                Text("Leaving the app keeps tracking running. Stop or switch activities in Timebox.")
            }
        }
        .navigationTitle("Reminders")
        .task(id: scenePhase) {
            if scenePhase == .active {
                permission = await UNUserNotificationCenter.current().notificationSettings().authorizationStatus
            }
        }
    }

    private var status: String {
        switch permission {
        case .authorized: "Allowed"
        case .denied: "Denied"
        case .ephemeral, .provisional: "Limited"
        case .notDetermined: "Not requested"
        default: "Checking"
        }
    }
}
