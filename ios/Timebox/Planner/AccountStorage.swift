import CryptoKit
import Foundation
import Security
import SQLite3

/// One writer per signed-in account. Values, including the outbox, are sealed before SQLite
/// sees them. Bind the schema, account and slot to each ciphertext to prevent row swaps.
@MainActor
final class AccountStorage {
    enum Failure: LocalizedError {
        case storage, locked, newerVersion
        var errorDescription: String? {
            switch self {
            case .storage: "Couldn’t save or read account data. Check available storage and retry."
            case .locked: "Can’t open this account’s saved data. Unlock the phone and retry."
            case .newerVersion: "Update Timebox to open this account’s saved data."
            }
        }
    }
    private static func scope(origin: URL, id: UUID, namespace: AccountNamespace) -> String {
        let identity = origin.absoluteString + "|" + id.uuidString + namespace.suffix
        return SHA256.hash(data: Data(identity.utf8)).map { String(format: "%02x", $0) }.joined()
    }
    private static func directory(_ scope: String) -> URL {
        URL.applicationSupportDirectory.appending(path: "Planner/\(scope)", directoryHint: .isDirectory)
    }
    private static func query(_ scope: String) -> [String: Any] {
        [kSecClass as String: kSecClassGenericPassword,
         kSecAttrService as String: "Timebox.local.v1",
         kSecAttrAccount as String: scope]
    }
    private static func key(for scope: String, existing: Bool) throws -> SymmetricKey {
        var query = query(scope)
        var result: CFTypeRef?
        query[kSecReturnData as String] = true
        let code = SecItemCopyMatching(query as CFDictionary, &result)
        if code == errSecSuccess, let data = result as? Data, data.count == 32 {
            return SymmetricKey(data: data)
        }
        guard code == errSecItemNotFound, !existing else { throw Failure.locked }
        let key = SymmetricKey(size: .bits256)
        query[kSecReturnData as String] = nil
        query[kSecValueData as String] = key.withUnsafeBytes { Data($0) }
        query[kSecAttrAccessible as String] = kSecAttrAccessibleWhenUnlockedThisDeviceOnly
        guard SecItemAdd(query as CFDictionary, nil) == errSecSuccess else { throw Failure.locked }
        return key
    }
    static func erase(origin: URL, id: UUID, namespace: AccountNamespace = .current) throws {
        let scope = scope(origin: origin, id: id, namespace: namespace)
        let directory = directory(scope)
        if FileManager.default.fileExists(atPath: directory.path) {
            try FileManager.default.removeItem(at: directory)
        }
        let code = SecItemDelete(query(scope) as CFDictionary)
        guard code == errSecSuccess || code == errSecItemNotFound else { throw Failure.locked }
    }

    private let scope: String
    private var key: SymmetricKey?
    private var db: OpaquePointer?

    init(origin: URL, id: UUID, namespace: AccountNamespace = .current) throws {
        scope = Self.scope(origin: origin, id: id, namespace: namespace)
        var directory = Self.directory(scope)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true,
                                                attributes: [.protectionKey: FileProtectionType.complete])
        var flags = URLResourceValues()
        flags.isExcludedFromBackup = true
        try directory.setResourceValues(flags)
        let path = directory.appending(path: "store.sqlite").path
        key = try Self.key(for: scope, existing: FileManager.default.fileExists(atPath: path))
        do {
            guard sqlite3_open_v2(path, &db, SQLITE_OPEN_CREATE | SQLITE_OPEN_READWRITE, nil) == SQLITE_OK
            else { throw Failure.storage }
            let version = try statement("PRAGMA user_version") { stmt in
                guard sqlite3_step(stmt) == SQLITE_ROW else { throw Failure.storage }
                return sqlite3_column_int(stmt, 0)
            }
            guard version <= 1 else { throw Failure.newerVersion }
            try execute("PRAGMA journal_mode=WAL; PRAGMA synchronous=FULL;")
            if version == 0 {
                try execute("BEGIN; CREATE TABLE slots (name TEXT PRIMARY KEY, bytes BLOB NOT NULL); PRAGMA user_version=1; COMMIT;")
            }
        } catch { close(); throw error }
    }

    isolated deinit { close() }

    func close() {
        if let db { sqlite3_close_v2(db) }
        db = nil
        key = nil
    }

    private func execute(_ sql: String) throws {
        guard let db, sqlite3_exec(db, sql, nil, nil, nil) == SQLITE_OK else { throw Failure.storage }
    }

    private func statement<T>(_ sql: String, slot: String? = nil, run: (OpaquePointer) throws -> T) throws -> T {
        var stmt: OpaquePointer?
        guard let db, sqlite3_prepare_v2(db, sql, -1, &stmt, nil) == SQLITE_OK, let stmt else { throw Failure.storage }
        defer { sqlite3_finalize(stmt) }
        if let slot, sqlite3_bind_text(stmt, 1, slot, -1, unsafeBitCast(-1, to: sqlite3_destructor_type.self)) != SQLITE_OK {
            throw Failure.storage
        }
        return try run(stmt)
    }

    func transaction(_ changes: () throws -> Void) throws {
        try execute("BEGIN IMMEDIATE")
        do {
            try changes()
            try execute("COMMIT")
        } catch {
            try? execute("ROLLBACK")
            throw error
        }
    }

    func read(_ slot: String) throws -> Data? {
        guard let key else { throw Failure.locked }
        return try statement("SELECT bytes FROM slots WHERE name=?", slot: slot) { stmt in
            let result = sqlite3_step(stmt)
            if result == SQLITE_DONE { return nil }
            guard result == SQLITE_ROW, let raw = sqlite3_column_blob(stmt, 0) else { throw Failure.storage }
            let sealed = try AES.GCM.SealedBox(combined: Data(bytes: raw, count: Int(sqlite3_column_bytes(stmt, 0))))
            return try AES.GCM.open(sealed, using: key, authenticating: Data("1|\(scope)|\(slot)".utf8))
        }
    }

    func write(_ data: Data, for slot: String) throws {
        guard let key, let bytes = try AES.GCM.seal(data, using: key, authenticating: Data("1|\(scope)|\(slot)".utf8)).combined
        else { throw Failure.locked }
        try statement("INSERT OR REPLACE INTO slots(name, bytes) VALUES (?, ?)", slot: slot) { stmt in
            let status = bytes.withUnsafeBytes {
                sqlite3_bind_blob(stmt, 2, $0.baseAddress, Int32($0.count), unsafeBitCast(-1, to: sqlite3_destructor_type.self))
            }
            guard status == SQLITE_OK, sqlite3_step(stmt) == SQLITE_DONE else { throw Failure.storage }
        }
    }

    func remove(_ slot: String) throws {
        try statement("DELETE FROM slots WHERE name=?", slot: slot) { stmt in
            guard sqlite3_step(stmt) == SQLITE_DONE else { throw Failure.storage }
        }
    }

    func pendingCorrectionIDs() throws -> Set<Int> {
        try statement("SELECT name FROM slots WHERE name GLOB 'review-correction-*'") { stmt in
            var ids = Set<Int>()
            while true {
                switch sqlite3_step(stmt) {
                case SQLITE_ROW:
                    guard let raw = sqlite3_column_text(stmt, 0),
                          let id = Int(String(cString: raw).dropFirst("review-correction-".count)),
                          id > 0, id < Int.max else { throw Failure.storage }
                    ids.insert(id)
                case SQLITE_DONE: return ids
                default: throw Failure.storage
                }
            }
        }
    }
}
