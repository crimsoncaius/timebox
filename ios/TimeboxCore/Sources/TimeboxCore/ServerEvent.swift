import Foundation

public struct ServerEvent: Equatable, Sendable {
    public let name: String
    public let data: String
}

/// Decode only complete UTF-8 lines. Network chunks can split any character or CRLF pair.
public struct ServerEventDecoder: Sendable {
    private var line = [UInt8]()
    private var lastWasCR = false
    private var name = ""
    private var fields = [String]()
    var hasPartialEvent: Bool { !line.isEmpty || !name.isEmpty || !fields.isEmpty }

    public init() {}

    public mutating func push(_ byte: UInt8) throws -> ServerEvent? {
        let skipLF = lastWasCR && byte == 10
        lastWasCR = byte == 13
        if skipLF { return nil }
        guard lastWasCR || byte == 10 else {
            line.append(byte)
            return nil
        }
        if line.isEmpty {
            defer {
                name = ""
                fields.removeAll(keepingCapacity: true)
            }
            guard !fields.isEmpty else { return nil }
            return ServerEvent(name: name.isEmpty ? "message" : name, data: fields.joined(separator: "\n"))
        }
        guard let text = String(bytes: line, encoding: .utf8) else {
            throw URLError(.cannotDecodeContentData)
        }
        line.removeAll(keepingCapacity: true)
        let key = text.prefix { $0 != ":" }
        var value = text.dropFirst(key.count + 1)
        if value.first == " " { value = value.dropFirst() }
        switch key {
        case "event": name = String(value)
        case "data": fields.append(String(value))
        default: break // Ignore heartbeat comments and unrecognized fields.
        }
        return nil
    }
}
