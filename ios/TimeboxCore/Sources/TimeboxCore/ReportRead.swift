import Foundation

/// Keep the previous result while refreshing. A successful background refresh
/// stays quiet, but retrying a failed read replaces its warning with progress.
public struct ReportRead: Sendable {
    public private(set) var value: JSON = .null
    private var selection: String?
    private var request: UUID?
    private var failure: String?

    public init() {}
    public var loading: Bool { request != nil }
    public var showsProgress: Bool { loading && (value.isNull || failure != nil) }
    public var issue: String? { loading ? nil : failure }

    public mutating func begin(selection: String? = nil) -> UUID {
        if self.selection != selection {
            self.selection = selection
            value = .null
            failure = nil
        }
        let id = UUID()
        request = id
        return id
    }

    /// Passing neither a result nor an issue cancels the read, preserving a prior warning.
    public mutating func finish(_ id: UUID, result: JSON? = nil, issue: String? = nil) {
        guard id == request else { return }
        request = nil
        if let result { replace(result) }
        else if let issue { failure = issue }
    }

    public mutating func replace(_ result: JSON) {
        request = nil
        failure = nil
        value = result
    }
}
