import Foundation
import Security
import TimeboxCore

enum PhonePlanError: LocalizedError {
    case unavailable, invalid, denied, expired, reconnect, limit, failed, storage

    var errorDescription: String? {
        switch self {
        case .unavailable: "ChatGPT sign-in isn’t enabled for this build."
        case .invalid: "Couldn’t verify the ChatGPT connection. Try signing in again."
        case .denied: "ChatGPT plan access wasn’t granted."
        case .expired: "ChatGPT sign-in timed out. Try again."
        case .reconnect: "Reconnect ChatGPT in Settings."
        case .limit: "ChatGPT usage limit reached. Check usage in Settings."
        case .failed: "The ChatGPT request didn’t finish. Check your connection and try again."
        case .storage: "Couldn’t access your saved ChatGPT connection."
        }
    }
}

/// This is separate from Timebox account admission. A provider grant must never
/// go to the planner origin or the planner bearer to an OpenAI endpoint.
struct PhoneAuthorization {
    static let issuer = "https://auth.openai.com"
    static let resource = "https://api.openai.com/v1"
    static let scope = "chatgpt.tokens.use.direct"

    let proof: BrowserAttempt
    let state: String
    let redirect: String
    struct Registration {
        let client: String
        let subject: String
    }
    private let returning: Registration?

    init(port: UInt16, now: Date, returning: Registration? = nil) throws {
        self.returning = returning
        proof = try BrowserAttempt(now: now)
        state = UUID().uuidString
        redirect = "http://127.0.0.1:\(port)/auth/callback"
    }

    func url(host: String) -> URL {
        var query: [URLQueryItem] = [
            .init(name: "client_id", value: returning?.client ?? "dynamic_agent_client"),
            .init(name: "ext_agent_host_id", value: host),
            .init(name: "response_type", value: "code"),
            .init(name: "redirect_uri", value: redirect),
            .init(name: "scope", value: "openid profile email offline_access resource.invoke \(Self.scope)"),
            .init(name: "resource", value: Self.resource),
            .init(name: "nonce", value: proof.nonce),
            .init(name: "state", value: state),
            .init(name: "code_challenge_method", value: "S256"),
            .init(name: "code_challenge", value: proof.challenge)
        ]
        if returning == nil { query.append(.init(name: "agent_name_hint", value: "Timebox")) }
        return URL(string: Self.issuer + "/api/accounts/authorize")!.appending(queryItems: query)
    }

    struct Grant: Equatable {
        let client: String
        let code: String
    }

    func receiveHTTP(_ header: Data, now: Date) throws -> Grant? {
        guard header.count <= 16_384, let text = String(data: header, encoding: .utf8) else { return nil }
        let lines = text.components(separatedBy: "\r\n")
        let fields = lines[0].split(separator: " ")
        guard fields.count == 3, fields[0] == "GET", fields[2] == "HTTP/1.1" else { return nil }
        let hosts = lines.dropFirst().compactMap { line -> String? in
            guard line.lowercased().hasPrefix("host:") else { return nil }
            return line.dropFirst(5).trimmingCharacters(in: .whitespaces)
        }
        guard hosts.count == 1, "http://" + hosts[0] + "/auth/callback" == redirect else { return nil }
        return try receive(String(fields[1]), now: now)
    }

    func receive(_ target: String, now: Date) throws -> Grant? {
        guard target.utf8.count <= 16_384, target.hasPrefix("/auth/callback?"),
              let parts = URLComponents(string: target), parts.fragment == nil,
              let items = parts.queryItems, Set(items.map(\.name)).count == items.count,
              items.first(where: { $0.name == "state" })?.value == state else { return nil }
        guard (0..<300).contains(now.timeIntervalSince(proof.started)) else { throw PhonePlanError.expired }
        // A returning browser may omit the already-issued client ID. A
        // supplied value must still identify the same registration.
        let issued = items.first(where: { $0.name == "client_id" })
        if let returning, let issued, issued.value != returning.client { throw PhonePlanError.invalid }
        guard !items.contains(where: { $0.name == "error" }),
              let code = items.first(where: { $0.name == "code" })?.value, !code.isEmpty,
              let client = issued?.value ?? returning?.client,
              client != "dynamic_agent_client", client.wholeMatch(of: /[a-zA-Z0-9_-]{1,200}/) != nil
        else { throw PhonePlanError.denied }
        return Grant(client: client, code: code)
    }

    func validate(_ jwt: String, client: String, keys: JSON, now: Date) throws -> String {
        let pieces = jwt.components(separatedBy: ".")
        guard pieces.count == 3,
              let header = try? JSONDecoder().decode(JSON.self, from: Self.bytes(pieces[0])),
              header["alg"] == "RS256", let kid = header["kid"].string,
              let jwk = keys["keys"].array.first(where: { $0["kid"].string == kid && $0["kty"] == "RSA" }),
              let n = jwk["n"].string, let e = jwk["e"].string else { throw PhonePlanError.invalid }

        // SecKey imports an RSA public key as a PKCS#1 DER sequence of unsigned
        // integers. Signature verification itself is performed by Security.
        let modulus = try Self.bytes(n)
        let exponent = try Self.bytes(e)
        guard (256...1024).contains(modulus.count), (1...8).contains(exponent.count) else {
            throw PhonePlanError.invalid
        }
        let keyData = Self.der(0x30, Self.integer(modulus) + Self.integer(exponent))
        let attributes: [String: Any] = [kSecAttrKeyClass as String: kSecAttrKeyClassPublic,
                                         kSecAttrKeyType as String: kSecAttrKeyTypeRSA]
        let signed = Data("\(pieces[0]).\(pieces[1])".utf8)
        guard let key = SecKeyCreateWithData(keyData as CFData, attributes as CFDictionary, nil),
              SecKeyVerifySignature(key, .rsaSignatureMessagePKCS1v15SHA256, signed as CFData,
                                    try Self.bytes(pieces[2]) as CFData, nil) else { throw PhonePlanError.invalid }
        let claims = try JSONDecoder().decode(JSON.self, from: Self.bytes(pieces[1]))
        guard claims["iss"].string == Self.issuer,
              claims["aud"].string == client || claims["aud"].array.contains(.string(client)),
              claims["nonce"].string == proof.nonce, let expiry = claims["exp"].double,
              expiry > now.timeIntervalSince1970, let subject = claims["sub"].string,
              !subject.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        else { throw PhonePlanError.invalid }
        if let returning, returning.client != client || returning.subject != subject { throw PhonePlanError.invalid }
        return subject
    }

    private static func bytes(_ encoded: String) throws -> Data {
        var base64 = encoded.replacingOccurrences(of: "-", with: "+").replacingOccurrences(of: "_", with: "/")
        base64 += String(repeating: "=", count: (4 - base64.count % 4) % 4)
        guard let bytes = Data(base64Encoded: base64), !bytes.isEmpty else { throw PhonePlanError.invalid }
        return bytes
    }

    private static func integer(_ data: Data) -> Data {
        der(0x02, (data.first ?? 0) >= 128 ? Data([0]) + data : data)
    }

    private static func der(_ tag: UInt8, _ data: Data) -> Data {
        let n = data.count
        let prefix: [UInt8] = n < 128 ? [tag, UInt8(n)] : n <= 255 ? [tag, 0x81, UInt8(n)]
            : [tag, 0x82, UInt8(n / 256), UInt8(n % 256)]
        return Data(prefix) + data
    }
}

struct PhoneModel: Codable, Identifiable, Equatable {
    let id: String
    let name: String

    static func visible(_ result: JSON) throws -> [Self] {
        let list = result["models"].array.compactMap { row -> Self? in
            guard row["visibility"] == "list", let id = row["slug"].string,
                  id.wholeMatch(of: /[A-Za-z0-9._-]{1,100}/) != nil, let name = row["display_name"].string else { return nil }
            return Self(id: id, name: name)
        }
        guard !list.isEmpty else { throw PhonePlanError.denied }
        return list
    }
}

struct PhoneCredential: Codable {
    let client: String
    let subject: String
    let models: [PhoneModel]
    var selected: String
    var tokens: Tokens

    struct Tokens: Codable {
        let refresh: String
        let access: String
        let expires: Date

        init(_ reply: JSON, refreshing: Bool, now: Date) throws {
            let granted = reply["scope"].string?.split(separator: " ").map(String.init)
            guard granted?.contains(PhoneAuthorization.scope) ?? (refreshing && reply.object["scope"] == nil),
                  let refresh = reply["refresh_token"].string,
                  !refresh.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
                  let access = reply["access_token"].string, access.wholeMatch(of: /[A-Za-z0-9._~-]+/) != nil,
                  let lifetime = reply["expires_in"].int, lifetime > 0 else { throw PhonePlanError.reconnect }
            self.refresh = refresh
            self.access = access
            expires = now.addingTimeInterval(TimeInterval(lifetime))
        }
    }
}
