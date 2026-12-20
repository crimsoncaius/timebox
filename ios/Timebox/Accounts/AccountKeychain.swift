import CryptoKit
import Foundation
import Security

/// Use one namespace for an entire UI test run, including its planner key.
/// The ordinary empty suffix preserves existing installations.
struct AccountNamespace: Sendable {
    let suffix: String

    #if TIMEBOX_DEV
    static let current = Self(arguments: ProcessInfo.processInfo.arguments,
                              environment: ProcessInfo.processInfo.environment)

    init(arguments: [String], environment: [String: String]) {
        if arguments.contains("-account-ui-tests") {
            let run = environment["TIMEBOX_TEST_RUN"] ?? ""
            suffix = ".fixture." + (UUID(uuidString: run) == nil ? "unassigned" : run)
        } else {
            suffix = arguments.contains("-ui-tests") ? ".uitests" : ""
        }
    }
    #else
    static let current = Self(suffix: "")
    #endif
}

/// If the phone locks during sign-out the credential may be temporarily
/// unwritable. Only an opaque deployment-scoped flag goes outside Keychain.
struct AccountErasureMarker {
    let url: URL

    func pending() throws -> Bool {
        do { _ = try Data(contentsOf: url); return true }
        catch CocoaError.fileReadNoSuchFile { return false }
    }

    func mark() throws {
        var directory = url.deletingLastPathComponent()
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        var values = URLResourceValues()
        values.isExcludedFromBackup = true
        try directory.setResourceValues(values)
        try Data([1]).write(to: url, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
    }

    func clear() throws {
        do { try FileManager.default.removeItem(at: url) }
        catch CocoaError.fileNoSuchFile {}
    }
}

enum StoredAccount: Codable {
    case browser(BrowserAttempt)
    case credential(refresh: String, id: UUID?)
    // A restart during erasure must retry cleanup before a new session can begin.
    case erasing(UUID)
}

@MainActor
protocol AccountCredentialStore {
    var erasureMarker: AccountErasureMarker? { get }
    func read() throws -> StoredAccount?
    func write(_ value: StoredAccount?) throws
}

extension AccountCredentialStore {
    var erasureMarker: AccountErasureMarker? { nil }
}

struct AccountKeychain: AccountCredentialStore {
    private let query: [String: Any]
    let erasureMarker: AccountErasureMarker?

    init(deployment: AccountDeployment) {
        let service = (Bundle.main.bundleIdentifier ?? "com.timebox.ios") + ".account" + AccountNamespace.current.suffix
        let account = "\(deployment.origin.absoluteString) \(deployment.auth.absoluteString)"
        let identifier = SHA256.hash(data: Data("\(service)|\(account)".utf8)).map { String(format: "%02x", $0) }.joined()
        erasureMarker = AccountErasureMarker(url: URL.applicationSupportDirectory.appending(path: "SignOut/\(identifier)"))
        query = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account
        ]
    }

    func read() throws -> StoredAccount? {
        var lookup = query
        lookup[kSecReturnData as String] = true
        var result: CFTypeRef?
        let status = SecItemCopyMatching(lookup as CFDictionary, &result)
        if status == errSecItemNotFound { return nil }
        guard status == errSecSuccess, let data = result as? Data,
              let value = try? JSONDecoder().decode(StoredAccount.self, from: data) else {
            throw AccountError.storage
        }
        return value
    }

    func write(_ value: StoredAccount?) throws {
        guard let value else {
            let status = SecItemDelete(query as CFDictionary)
            guard status == errSecSuccess || status == errSecItemNotFound else { throw AccountError.storage }
            return
        }
        let attributes: [String: Any] = [
            kSecAttrAccessible as String: kSecAttrAccessibleWhenUnlockedThisDeviceOnly,
            kSecValueData as String: try JSONEncoder().encode(value)
        ]
        var status = SecItemUpdate(query as CFDictionary, attributes as CFDictionary)
        if status == errSecItemNotFound {
            let item = query.merging(attributes) { _, value in value }
            status = SecItemAdd(item as CFDictionary, nil)
        }
        guard status == errSecSuccess else { throw AccountError.storage }
    }
}
