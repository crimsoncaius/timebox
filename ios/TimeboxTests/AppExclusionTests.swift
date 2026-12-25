import FamilyControls
import Foundation
import Testing
@testable import Timebox

@MainActor
struct AppExclusionTests {
    private func testFile() throws -> AppExclusionFile {
        let shared = try #require(AppExclusionFile.shared())
        // Exercise the real group entitlement without touching any existing picker selections.
        let root = shared.directory.deletingLastPathComponent()
        return AppExclusionFile(directory: root.appendingPathComponent(UUID().uuidString, isDirectory: true))
    }

    @Test func selectionSurvivesRelaunchAndClearingRestoresPastReports() throws {
        let file = try testFile()
        defer { try? FileManager.default.removeItem(at: file.directory) }
        let preferences = AppExclusionPreferences<String>(file: file)
        preferences.refresh(.approved)
        #expect(preferences.tokens == [])
        try preferences.save(["selected"])
        #expect(try file.read(String.self) == ["selected"])
        #expect(try file.directory.resourceValues(forKeys: [.isExcludedFromBackupKey]).isExcludedFromBackup == true)
        let reopened = AppExclusionPreferences<String>(file: file)
        reopened.refresh(.notDetermined)
        reopened.refresh(.approved)
        #expect(reopened.tokens == ["selected"])

        let start = Date(timeIntervalSince1970: 0)
        let window = DateInterval(start: start, duration: 3600)
        func report(_ excluded: Set<String>) -> UsageSummary<String> {
            var summary = UsageSummary<String>(window: window, excludedTokens: excluded)
            summary.record("selected", at: start, duration: 100, pickups: 2)
            summary.record("other", at: start, duration: 40, pickups: 1)
            summary.record("settings", bundleID: "com.apple.Preferences", at: start, duration: 15)
            return summary
        }
        let hidden = report(try #require(reopened.tokens))
        #expect(hidden.total == 40)
        #expect(hidden.apps == ["other": 40])
        #expect(hidden.history == [["other": 40]])
        #expect(hidden.pickups == ["other": 1])
        #expect(hidden.buckets == [start: ["other": 40]])
        try reopened.save([])
        #expect(!FileManager.default.fileExists(atPath: file.url.path))
        preferences.refresh(.approved)
        #expect(preferences.tokens == [])
        #expect(report(try #require(preferences.tokens)).total == 140)
    }

    @Test func revocationDiscardsOpaqueTokensAndBlocksSavesUntilAuthorizedAgain() throws {
        let file = try testFile()
        defer { try? FileManager.default.removeItem(at: file.directory) }
        let preferences = AppExclusionPreferences<String>(file: file)
        preferences.refresh(.approved)
        try preferences.save(["one"])
        preferences.refresh(.denied)
        #expect(preferences.tokens == [])
        #expect(!FileManager.default.fileExists(atPath: file.url.path))
        #expect(throws: CocoaError.self) { try preferences.save(["two"]) }
        preferences.refresh(.approved)
        #expect(preferences.tokens == [])
        try preferences.save(["three"])
        preferences.refresh(.notDetermined)
        #expect(preferences.tokens == [])
    }

    @Test func missingGroupAndInvalidStorageCannotPretendToSave() throws {
        let missing = AppExclusionPreferences<String>(file: nil)
        missing.refresh(.approved)
        #expect(missing.tokens == nil)
        #expect(throws: CocoaError.self) { try missing.save(["one"]) }
        let file = try testFile()
        defer { try? FileManager.default.removeItem(at: file.directory) }
        let preferences = AppExclusionPreferences<String>(file: file)
        preferences.refresh(.approved)
        try Data("blocked".utf8).write(to: file.directory)
        #expect(throws: CocoaError.self) { try preferences.save(["two"]) }
        #expect(preferences.tokens == [])
        try FileManager.default.removeItem(at: file.directory)
        try preferences.save(["three"])
        try Data("unreadable".utf8).write(to: file.url)
        preferences.refresh(.approved)
        #expect(preferences.tokens == nil)
    }

    @Test func everyReportHasASeparateFilteredContext() {
        let surfaces: [UsageSurface] = [.overview, .timeline, .apps, .lane, .total, .evidence]
        let contexts = surfaces.flatMap { [$0.reportContext(customized: true), $0.reportContext(customized: false)] }
        #expect(Set(contexts).count == 12)
    }
}
