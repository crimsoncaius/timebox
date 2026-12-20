import SafariServices
import SwiftUI

extension AccountStorage: PhonePlanStorage {}

struct PhonePlanSettingsView: View {
    let planner: PlannerStore
    private var plan: PhonePlan { planner.account.phonePlan }

    var body: some View {
        Form {
            Section {
                if plan.disconnecting {
                    ProgressView("Disconnecting from ChatGPT…")
                } else if plan.locked {
                    Button("Retry") { plan.reload() }
                } else if plan.connecting {
                    ProgressView("Connecting to ChatGPT…")
                    Button("Cancel sign-in") { plan.cancel() }
                } else if let current = plan.selected {
                    Picker("Model", selection: Binding(get: { current }, set: plan.select)) {
                        ForEach(plan.models) { model in Text(model.name).tag(model.id) }
                    }
                    .disabled(plan.busy)
                    Link("Manage usage", destination: URL(string: "https://chatgpt.com/settings/usage")!)
                    if plan.enabled {
                        Button("Reconnect ChatGPT") { plan.connect() }.disabled(plan.busy)
                    }
                    Button("Disconnect and use Timebox AI", role: .destructive) {
                        Task { await plan.disconnect() }
                    }
                } else if plan.enabled {
                    Button("Continue with ChatGPT") { plan.connect() }
                } else {
                    Text("This build uses Timebox AI. Personal ChatGPT plans aren’t enabled.")
                }
                if let error = plan.error { Text(error).foregroundStyle(.red) }
            } header: {
                Text(plan.selected == nil ? "This iPhone" : "Using ChatGPT plan")
            } footer: {
                Text("A connected plan uses your ChatGPT allowance for Assistant and Quick Tracking. This phone sends messages and planner context to OpenAI. Timebox receives answers and tool calls.")
            }
        }
        .navigationTitle("ChatGPT plan")
        .sheet(item: Binding(get: { plan.browser }, set: { value in
            if value == nil && plan.browser != nil { plan.cancel() }
        })) { browser in
            ConsentBrowser(url: browser.url)
        }
    }
}

private struct ConsentBrowser: UIViewControllerRepresentable {
    let url: URL
    func makeUIViewController(context: Context) -> SFSafariViewController { SFSafariViewController(url: url) }
    func updateUIViewController(_ controller: SFSafariViewController, context: Context) {}
}
