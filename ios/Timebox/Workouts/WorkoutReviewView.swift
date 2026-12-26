import SwiftUI
import TimeboxCore

private struct WorkoutContentsSections: View {
    let contents: [WorkoutContents]
    var body: some View {
        ForEach(contents) { group in
            Section(group.title) {
                ForEach(Array(group.lines.enumerated()), id: \.offset) { _, line in Text(line) }
            }
            .textCase(nil)
        }
    }
}

/// Confirms a deletion against the version it lists, even if a sync finishes underneath.
struct WorkoutDeletionView: View {
    let snapshot: WorkoutSnapshot
    let session: WorkoutSession
    var exercise: WorkoutExercise?
    let confirm: (_ deleteTime: Bool) -> Void
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        List {
            Section {
                Text(exercise == nil
                     ? "Its exercises, sets and notes will be deleted. Choose what happens to its recorded time."
                     : "This removes its sets and notes from this workout.")
                    .foregroundStyle(.secondary)
            }
            WorkoutContentsSections(contents: exercise.map { [snapshot.contents(of: $0)] } ?? snapshot.contents(of: session))
        }
        .navigationTitle(exercise == nil ? "Discard this workout?" : "Remove this exercise?")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } } }
        .safeAreaInset(edge: .bottom, spacing: 0) {
            VStack(spacing: 8) {
                if exercise == nil {
                    action("Discard workout and keep time") { confirm(false) }
                    action("Discard workout and delete time") { confirm(true) }
                } else {
                    action("Remove exercise and sets") { confirm(false) }
                }
            }
            .padding(12).background(.regularMaterial)
        }
    }

    private func action(_ title: String, perform: @escaping () -> Void) -> some View {
        Button(role: .destructive, action: perform) { Text(title).frame(maxWidth: .infinity, minHeight: 32) }
            .buttonStyle(.bordered)
    }
}

struct WorkoutReviewView: View {
    let store: WorkoutStore
    @State var review: WorkoutReview
    @State private var discarding = false
    @Environment(\.dismiss) private var dismiss
    private var outdated: Bool { store.outdated(review) }

    var body: some View {
        List {
            Section {
                Text(review.effect)
                if let target = review.target { Text(target).font(.headline) }
                if let notice = review.notice { Text(notice).foregroundStyle(.secondary) }
            }
            ForEach(review.rows) { row in
                Section(row.label) {
                    LabeledContent("Latest saved", value: row.latest)
                    LabeledContent("Your change", value: row.pending)
                }
                .textCase(nil)
            }
            if let overwritten = review.overwritten { Section { Text(overwritten) } }
            WorkoutContentsSections(contents: review.contents)
        }
        .navigationTitle("Review pending change")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Close") { dismiss() } } }
        .safeAreaInset(edge: .bottom, spacing: 0) {
            VStack(spacing: 8) {
                if outdated {
                    Text("This entry changed while you were reviewing it. Check the latest version before retrying.")
                        .font(.subheadline)
                    Button { if let latest = store.review(review.change) { review = latest } } label: {
                        Text("Show latest version").frame(maxWidth: .infinity, minHeight: 32)
                    }
                    .buttonStyle(.borderedProminent)
                } else {
                    Button { store.retry(review); dismiss() } label: {
                        Text("Retry change").frame(maxWidth: .infinity, minHeight: 32)
                    }
                    .buttonStyle(.borderedProminent).disabled(!review.canRetry)
                }
                Button(role: .destructive) { discarding = true } label: {
                    Text("Discard pending change").frame(maxWidth: .infinity, minHeight: 32)
                }
                .buttonStyle(.bordered)
            }
            .padding(12).background(.regularMaterial)
        }
        .confirmationDialog("Discard this saved change?", isPresented: $discarding) {
            Button("Discard pending change", role: .destructive) { store.discard(review.change); dismiss() }
        }
        .tint(Color.planned)
    }
}
