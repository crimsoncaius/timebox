import SwiftUI
import TimeboxCore

/// Surface every reviewed field, including explicit clears, in a deterministic order.
struct ReviewFields: View {
    let value: JSON

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            ForEach(value.object.keys.sorted(), id: \.self) { field in
                VStack(alignment: .leading, spacing: 1) {
                    Text(Self.label(field)).font(.caption).foregroundStyle(.secondary)
                    Text(Self.describe(value[field])).font(.footnote).textSelection(.enabled)
                }
            }
        }.frame(maxWidth: .infinity, alignment: .leading)
    }
    private static func label(_ field: String) -> String {
        field.replacingOccurrences(of: "_", with: " ").capitalized
    }
    static func describe(_ value: JSON) -> String {
        switch value {
        case .null: "None"
        case let .int(number): String(number)
        case let .double(number): String(number)
        case let .string(text): text.isEmpty ? "Empty" : text
        case let .bool(flag): flag ? "Yes" : "No"
        case let .array(items): items.isEmpty ? "None" : items.map(describe).joined(separator: "\n")
        case let .object(fields):
            fields.keys.sorted().map { label($0) + " · " + describe(value[$0]) }.joined(separator: "\n")
        }
    }
}

struct ProposalReviewView: View {
    let decisions: ProposalDecisions
    let review: AssistantReview
    let historical: Bool
    let enabled: Bool

    private var current: AssistantReview { decisions.current(review) }
    private var source: JSON { decisions.details[current.id] ?? current.proposal }
    private var result: JSON { decisions.results[current.id] ?? current.result }
    private var status: String {
        if let saved = result["status"].string { return saved }
        if enabled && source["status"] == "draft" { return "pending" }
        return source["status"].string ?? "pending"
    }
    private var expired: Bool { (TrackingTime.parse(source["expires_at"]) ?? .distantPast) <= .now }
    private var device: Bool { source["applier"] == "device" }
    private var needsDetails: Bool {
        current.family == .task && source["description_review_available"] == true && decisions.details[current.id] == nil
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Label(source["title"].string ?? (source["kind"] == "workout" ? "Review workout changes" : "Review Task changes"),
                  systemImage: source["kind"] == "workout" ? "dumbbell" : "checklist")
                .font(.timeboxBody(17, weight: .semibold))
            if !result["receipt"].isNull {
                savedChanges
                DisclosureGroup("Original review") { details }
            } else { details }
            let state = status == "pending" && expired ? "expired" : status
            Text(state.replacingOccurrences(of: "_", with: " ").capitalized)
                .font(.footnote.weight(.semibold)).foregroundStyle(Color.actual)
            if let message = result["message"].string ?? result["receipt"]["message"].string { Text(message) }
            if let date = TrackingTime.parse(source["expires_at"]), state == "pending" {
                Text("Expires \(date, style: .relative)").font(.caption)
            }
            if device { Text("Device settings are read-only in Assistant for signed-in accounts.") }
            else if state == "pending" {
                if needsDetails { Button("Review full descriptions") { act("details") } }
                HStack {
                    Button(source["review_targets"].array.count > 5 ? "Apply all \(source["review_targets"].array.count) changes" : source["confirm_label"].string ?? "Confirm") { act("confirm") }
                        .buttonStyle(.borderedProminent).disabled(needsDetails)
                    Button("Dismiss") { act("dismiss") }.buttonStyle(.bordered)
                }
            } else if state == "suspended" {
                HStack { Button("Keep") { act("keep") }; Button("Dismiss") { act("dismiss") } }
            } else if current.family == .task && ["stale", "expired", "conflict"].contains(state) {
                Button("Refresh review") { act("refresh") }
            }
            if result["undo_result"]["status"] == "available" {
                if let limits = result["receipt"]["undo"]["limitations"].string { Text(limits).font(.footnote) }
                Button("Undo changes") { act("undo") }
            } else if result["undo_result"]["status"] == "applied" { Text("Undone") }
            else if result["undo_result"]["status"] == "conflict" {
                Text("Undo unavailable because the saved state changed.").font(.footnote)
            }
            if !device { Button("Check saved result") { act("check") }.font(.footnote) }
        }
        .disabled(!enabled || decisions.pending || decisions.busy)
        .padding(14).background(Color.actualSurface, in: RoundedRectangle(cornerRadius: 14))
    }

    @ViewBuilder private var savedChanges: some View {
        let receipt = result["receipt"]
        if let date = TrackingTime.parse(receipt["committed_at"]) {
            Text("Saved \(date, format: .dateTime)").font(.footnote)
        }
        if let summary = receipt["summary"].string { Text(summary) }
        if !receipt["changes"].isNull { Text(ReviewFields.describe(receipt["changes"])) }
        if !receipt["created"].object.isEmpty {
            DisclosureGroup("Created") { ReviewFields(value: receipt["created"]) }
        }
        if !receipt["effects"].object.isEmpty {
            DisclosureGroup("Other effects") { ReviewFields(value: receipt["effects"]) }
        }
    }

    @ViewBuilder private var details: some View {
        ForEach(source["details"].array.compactMap(\.string) + source["notes"].array.compactMap(\.string), id: \.self) { Text($0) }
        ForEach(source["changes"].array.indices, id: \.self) { index in
            Text(source["changes"].array[index]["summary"].string ?? "")
        }
        ForEach(source["review_targets"].array.indices, id: \.self) { index in
            let row = source["review_targets"].array[index]
            VStack(alignment: .leading, spacing: 5) {
                Text(row["title"].string ?? "Task").bold()
                if !row["before"].isNull {
                    DisclosureGroup("Before") { ReviewFields(value: row["before"]) }
                }
                ReviewFields(value: row["after"])
                if !row["transitions"].array.isEmpty { Text(ReviewFields.describe(row["transitions"])) }
            }
        }
        if !source["references"].object.isEmpty {
            DisclosureGroup("References") { ReviewFields(value: source["references"]) }
        }
        if !source["side_effects"].object.isEmpty {
            Text("Other effects").font(.subheadline.weight(.semibold))
            ReviewFields(value: source["side_effects"])
        }
    }

    private func act(_ action: String) { Task { await decisions.perform(action, current, historical: historical) } }
}
