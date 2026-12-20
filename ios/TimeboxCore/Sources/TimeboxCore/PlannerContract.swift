import Foundation

/// Encode the scalar itself on the wire. Negative Task IDs refer to provisional local rows.
public struct PlannerID<Kind, Value: Codable & Hashable & Sendable>: RawRepresentable, Codable, Hashable, Sendable {
    public let rawValue: Value

    public init(rawValue: Value) { self.rawValue = rawValue }
    public init(from decoder: any Decoder) throws { rawValue = try Value(from: decoder) }
    public func encode(to encoder: any Encoder) throws { try rawValue.encode(to: encoder) }
}

public enum AccountKind {}
public enum TaskKind {}
public enum OperationKind {}
public typealias AccountID = PlannerID<AccountKind, UUID>
public typealias TaskID = PlannerID<TaskKind, Int>
public typealias OperationID = PlannerID<OperationKind, UUID>

/// In a PATCH request, leaving a field out preserves the value. Explicit null clears it.
public enum PatchField<Value: Sendable>: Sendable {
    case omitted
    case null
    case value(Value)
}

extension KeyedEncodingContainer {
    public mutating func encode<Value: Encodable>(_ field: PatchField<Value>, forKey key: Key) throws {
        switch field {
        case .omitted: return
        case .null: try encodeNil(forKey: key)
        case .value(let value): try encode(value, forKey: key)
        }
    }
}
