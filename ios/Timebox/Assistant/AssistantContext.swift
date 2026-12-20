import SwiftUI
import TimeboxCore

extension EnvironmentValues {
    @Entry var assistantAnchor: Date? = nil
}

struct AssistantScreenKey: PreferenceKey {
    static let defaultValue: JSON = [:]
    static func reduce(value: inout JSON, nextValue: () -> JSON) { value = value.merging(nextValue()) }
}

extension View {
    func assistantContext(rows: [JSON]? = nil, habits: [JSON]? = nil, tasks: [JSON]? = nil, selected: [String] = [],
                          date: String? = nil, end: String? = nil) -> some View {
        var screen: JSON = [:]
        for (key, items) in [("rows", rows), ("habits", habits), ("tasks", tasks)] {
            guard let source = items else { continue }
            screen[key] = .array(source.prefix(200).compactMap { row -> JSON? in
                guard let id = row["id"].string ?? row["id"].int.map(String.init),
                      (1...100).contains(id.unicodeScalars.count), let label = row["label"].string else { return nil }
                return ["id": .string(id), "label": .string(String(label.unicodeScalars.prefix(500)))]
            })
        }
        if let date { screen["date"] = .string(date) }
        if let end { screen["end_date"] = .string(end) }
        if !selected.isEmpty {
            screen["selected_ids"] = .array(selected.prefix(200).filter { (1...100).contains($0.unicodeScalars.count) }.map(JSON.string))
        }
        return preference(key: AssistantScreenKey.self, value: screen)
    }
}
