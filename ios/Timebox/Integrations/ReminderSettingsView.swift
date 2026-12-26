import SwiftUI

struct ReminderSettingsView: View {
    let planner: PlannerStore
    var body: some View {
        ScrollView { NotificationOptions(reminders: true).padding(12) }
            .background(Color.paper.ignoresSafeArea())
            .navigationTitle("Reminders")
            .navigationBarTitleDisplayMode(.inline)
    }
}
