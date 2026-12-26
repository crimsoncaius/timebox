import CryptoKit
import Foundation
import Security

/// Hosted builds accept only build-time configuration. The simulator's synthetic
/// profiles never share a token origin, keychain namespace or grant with Google.
struct AccountDeployment: Sendable {
    let origin: URL
    let auth: URL
    let key: String?
    let callbackHost: String?

    static var configured: Self? {
        #if TIMEBOX_DEV
        let port = ProcessInfo.processInfo.environment["TIMEBOX_DEV_PORT"] ?? UserDefaults.standard.string(forKey: "TIMEBOX_DEV_PORT") ?? "18056"
        guard let number = UInt16(port), number != 0 else { return nil }
        return Self(port: number)
        #else
        return Self(hosted: Bundle.main.infoDictionary ?? [:])
        #endif
    }

    #if TIMEBOX_DEV
    init(port: UInt16) {
        origin = URL(string: "http://127.0.0.1:\(port)")!
        auth = origin.appending(path: "auth/v1")
        key = nil
        callbackHost = nil
    }
    #endif

    private static func hostedDomain(_ host: String) -> Bool {
        host.utf8.count <= 253 && !host.hasSuffix(".localhost") &&
            host.wholeMatch(of: /(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}/) != nil
    }

    init?(hosted info: [String: Any]) {
        guard let raw = info["TimeboxAPIOrigin"] as? String,
              let url = URL(string: raw, encodingInvalidCharacters: false),
              let apiHost = url.host(), Self.hostedDomain(apiHost),
              (1...65535).contains(url.port ?? 443),
              raw == "https://" + apiHost + (url.port.map { ":\($0)" } ?? "") + (raw.hasSuffix("/") ? "/" : ""),
              let project = info["TimeboxSupabaseProject"] as? String,
              project.wholeMatch(of: /[a-z0-9]{20}/) != nil,
              let publishable = info["TimeboxPublishableKey"] as? String,
              publishable.wholeMatch(of: /sb_publishable_[A-Za-z0-9_-]+/) != nil,
              let host = info["TimeboxCallbackHost"] as? String,
              Self.hostedDomain(host)
        else { return nil }
        origin = url
        auth = URL(string: "https://\(project).supabase.co/auth/v1")!
        key = publishable
        callbackHost = host
    }

    func authorize(_ attempt: BrowserAttempt) -> URL? {
        guard let callbackHost else { return nil }
        return auth.appending(path: "authorize").appending(queryItems: [
            .init(name: "provider", value: "google"),
            .init(name: "scopes", value: "openid"),
            .init(name: "prompt", value: "select_account"),
            .init(name: "redirect_to", value: attempt.redirect(host: callbackHost)),
            .init(name: "code_challenge", value: attempt.challenge),
            .init(name: "code_challenge_method", value: "s256")
        ])
    }
}

struct BrowserAttempt: Codable {
    let nonce: String
    let verifier: String
    let started: Date

    init(now: Date) throws {
        nonce = try Self.random(16)
        verifier = try Self.random(32)
        started = now
    }

    private static func random(_ count: Int) throws -> String {
        var bytes = [UInt8](repeating: 0, count: count)
        guard SecRandomCopyBytes(kSecRandomDefault, count, &bytes) == errSecSuccess else {
            throw AccountError.unavailable
        }
        return Data(bytes).base64URL
    }

    var challenge: String { Data(SHA256.hash(data: Data(verifier.utf8))).base64URL }

    func redirect(host: String) -> String { "https://\(host)/callback/\(nonce)" }

    var expiry: Date { started.addingTimeInterval(600) }
    func expired(now: Date) -> Bool { now < started || now >= expiry }

    enum Reply: Equatable { case ignore, expired, cancelled, code(String) }

    func reply(_ url: URL, host: String, now: Date) -> Reply {
        guard url.absoluteString.utf8.count <= 4096,
              url.absoluteString.hasPrefix(redirect(host: host) + "?"),
              let parts = URLComponents(url: url, resolvingAgainstBaseURL: false),
              let items = parts.queryItems,
              Set(items.map(\.name)).count == items.count else { return .ignore }
        if expired(now: now) { return .expired }
        // A browser redirect can end in a bare #. Only an empty fragment is safe to ignore.
        if (parts.percentEncodedFragment ?? "").isEmpty,
           items.count == 1, items.first?.name == "code", let code = items.first?.value,
           code.wholeMatch(of: /[A-Za-z0-9_-]{1,512}/) != nil { return .code(code) }
        // The provider can also repeat an error in a fragment. Never read a
        // credential there, and never accept a successful code alongside one.
        if items.contains(where: { $0.name == "error" && $0.value?.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty == false }),
           items.allSatisfy({ ["error", "error_code", "error_description"].contains($0.name) }) {
            return .cancelled
        }
        return .ignore
    }
}

private extension Data {
    var base64URL: String {
        base64EncodedString().replacingOccurrences(of: "+", with: "-")
            .replacingOccurrences(of: "/", with: "_").replacingOccurrences(of: "=", with: "")
    }
}

enum AccountError: Error {
    case unavailable, expired, mismatched, storage, providerRejected, serverProblem
}

struct AccountToken: Sendable {
    let bearer: String
    let refresh: String
    let expiry: Date
}

struct AccountProvider: Sendable {
    let deployment: AccountDeployment
    let session: URLSession

    func token(_ grant: String, _ fields: [String: String]) async throws -> AccountToken {
        let url = deployment.auth.appending(path: "token")
            .appending(queryItems: [.init(name: "grant_type", value: grant)])
        var request = post(url)
        request.httpBody = try JSONEncoder().encode(fields)
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        let (body, response) = try await session.data(for: request, delegate: NoAuthRedirect())
        try Task.checkCancellation()
        guard let status = (response as? HTTPURLResponse)?.statusCode else { throw AccountError.unavailable }
        if !(200..<300).contains(status) {
            if (500..<600).contains(status) { throw AccountError.serverProblem }
            if grant == "pkce" && (400..<500).contains(status) { throw AccountError.providerRejected }
            if grant == "refresh_token", (400..<500).contains(status),
               let json = try? JSONSerialization.jsonObject(with: body) as? [String: Any] {
                let invalid = ["invalid_grant", "refresh_token_not_found", "refresh_token_already_used",
                               "session_not_found", "session_expired"]
                if invalid.contains(json["error_code"] as? String ?? "") || json["error"] as? String == "invalid_grant" {
                    throw AccountError.expired
                }
            }
            throw AccountError.unavailable
        }
        struct Token: Decodable {
            let access_token, refresh_token, token_type: String
            let expires_in: Int
        }
        let result = try JSONDecoder().decode(Token.self, from: body)
        guard result.token_type.lowercased() == "bearer", result.expires_in > 0,
              result.access_token.wholeMatch(of: /[A-Za-z0-9._~-]+/) != nil,
              result.refresh_token.wholeMatch(of: /[A-Za-z0-9._~-]+/) != nil else {
            throw AccountError.unavailable
        }
        return AccountToken(bearer: result.access_token, refresh: result.refresh_token,
                            expiry: Date().addingTimeInterval(TimeInterval(result.expires_in)))
    }

    func logout(_ bearer: String) async {
        let url = deployment.auth.appending(path: "logout").appending(queryItems: [.init(name: "scope", value: "local")])
        var request = post(url)
        request.setValue("Bearer \(bearer)", forHTTPHeaderField: "Authorization")
        _ = try? await session.data(for: request, delegate: NoAuthRedirect())
    }

    private func post(_ url: URL) -> URLRequest {
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 20)
        request.httpMethod = "POST"
        request.httpShouldHandleCookies = false
        request.setValue(deployment.key, forHTTPHeaderField: "apikey")
        return request
    }
}

final class NoAuthRedirect: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest) async -> URLRequest? { nil }
}
