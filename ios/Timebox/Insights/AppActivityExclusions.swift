import FamilyControls
import ManagedSettings
import SwiftUI

/// The host writes only explicit picker tokens. A dedicated directory keeps them out of backups.
extension AppExclusionFile {
    func save<Token: Codable & Hashable>(_ tokens: Set<Token>) throws {
        if tokens.isEmpty {
            do { try FileManager.default.removeItem(at: url) }
            catch CocoaError.fileNoSuchFile { }
            return
        }
        var folder = directory
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        var attributes = URLResourceValues()
        attributes.isExcludedFromBackup = true
        try folder.setResourceValues(attributes)
        try PropertyListEncoder().encode(tokens).write(to: url, options: [.atomic, .completeFileProtection])
        guard try read(Token.self) == tokens else { throw CocoaError(.fileWriteUnknown) }
    }
}

@MainActor @Observable
final class AppExclusionPreferences<Token: Codable & Hashable> {
    private let file: AppExclusionFile?
    private var authorized = false
    private var needsClear = false
    private(set) var tokens: Set<Token>?

    init(file: AppExclusionFile?) { self.file = file }

    func refresh(_ status: AuthorizationStatus) {
        // AuthorizationCenter may initially be undetermined while it checks the current grant.
        if status == .notDetermined && !authorized { return }
        authorized = status.allowsAppActivity
        guard let file else { tokens = nil; return }
        do {
            if !authorized || needsClear {
                needsClear = true
                try file.save(Set<Token>())
                needsClear = false
            }
            tokens = authorized ? try file.read(Token.self) : []
        } catch CocoaError.fileReadNoSuchFile {
            tokens = []
        } catch {
            tokens = nil
        }
    }

    func save(_ selection: Set<Token>) throws {
        guard authorized, let file, !needsClear else { throw CocoaError(.fileWriteNoPermission) }
        try file.save(selection)
        tokens = selection
    }
}

// A single per-install preference also invalidates reports in Day and Log time.
@MainActor let appExclusions = AppExclusionPreferences<ApplicationToken>(file: .shared())

struct ExcludedAppsSetting: View {
    @ObservedObject private var authorization = AuthorizationCenter.shared
    @Binding var editing: Bool

    private var count: String {
        guard authorization.authorizationStatus.allowsAppActivity else { return "None" }
        guard let tokens = appExclusions.tokens else { return "Try again" }
        return tokens.isEmpty ? "None" : String(tokens.count)
    }

    var body: some View {
        Section {
            Button {
                appExclusions.refresh(authorization.authorizationStatus)
                editing = true
            } label: {
                HStack {
                    Text("Excluded apps").foregroundStyle(.primary)
                    Spacer()
                    Text(count).foregroundStyle(.secondary)
                    Image(systemName: "chevron.right").font(.caption).foregroundStyle(.tertiary)
                }
                .frame(maxWidth: .infinity, minHeight: 44)
                .contentShape(Rectangle())
            }
            .accessibilityIdentifier("appActivity.exclusions")
        } footer: {
            Text("Hide selected apps from past and future reports on this device. You can include them again at any time.")
        }
    }
}

struct ExcludedAppsEditor: View {
    @Environment(\.dismiss) private var dismiss
    @ObservedObject private var authorization = AuthorizationCenter.shared
    @State private var draft: FamilyActivitySelection
    @State private var failed = false
    @State private var reset = 0

    init() {
        var selection = FamilyActivitySelection(includeEntireCategory: false)
        selection.applicationTokens = appExclusions.tokens ?? []
        _draft = State(initialValue: selection)
    }

    private var approved: Bool { authorization.authorizationStatus.allowsAppActivity }
    private var hasUnsupportedItems: Bool { !draft.categoryTokens.isEmpty || !draft.webDomainTokens.isEmpty }

    var body: some View {
        NavigationStack {
            VStack(spacing: 8) {
                if !approved {
                    ContentUnavailableView("Screen Time access required", systemImage: "hourglass",
                        description: Text("Choose View app usage in App Activity to allow access, then select apps here."))
                } else if appExclusions.tokens == nil {
                    ContentUnavailableView("Couldn’t load excluded apps", systemImage: "exclamationmark.triangle",
                        description: Text("Reopen App Activity and try again."))
                } else {
                    FamilyActivityPicker(headerText: "Choose individual apps. Timebox, Settings and system navigation are already excluded when identifiable.",
                                         selection: $draft)
                        .id(reset)
                    if hasUnsupportedItems {
                        Text("Deselect categories and websites to save individual apps.")
                            .font(.footnote).foregroundStyle(Color.error).padding(.horizontal)
                    }
                    Button("Clear all") {
                        draft = FamilyActivitySelection(includeEntireCategory: false)
                        reset += 1
                    }
                    .disabled(draft.applicationTokens.isEmpty && !hasUnsupportedItems)
                    .frame(minHeight: 44)
                }
            }
            .navigationTitle("Excluded apps").navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Save") {
                        do {
                            try appExclusions.save(draft.applicationTokens.subtracting(UsageExclusions.builtInTokens))
                            dismiss()
                        } catch { failed = true }
                    }
                    .disabled(!approved || appExclusions.tokens == nil || hasUnsupportedItems)
                }
            }
            .alert("Couldn’t save excluded apps. Try again.", isPresented: $failed) {
                Button("OK", role: .cancel) { }
            }
            .onChange(of: approved) { if !approved { dismiss() } }
        }
    }
}
