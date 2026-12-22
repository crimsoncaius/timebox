import SwiftUI
import TimeboxCore

@MainActor @Observable
final class DayAnswerVisit {
    struct Flight: Identifiable {
        let id = UUID()
        let row: DayAnswer.Row
        let from: CGRect
        let direction: CGFloat
    }

    let answer: DayAnswer
    var selected: DayAnswer.Row?
    var origin = Date()
    var blockFrame = CGRect.zero
    var flight: Flight?
    var destination = CGRect.zero
    var originTop: Date?
    var originListID: String?

    init(_ answer: DayAnswer) { self.answer = answer }

    func fly(_ row: DayAnswer.Row, from frame: CGRect, forward: Bool) {
        guard !frame.isEmpty else { return }
        destination = .zero
        flight = Flight(row: row, from: frame, direction: forward ? 1 : -1)
    }
}

struct DayAnswerDock: View {
    let visit: DayAnswerVisit
    let exchange: AssistantExchange
    @Environment(AssistantSession.self) private var session
    @Environment(PlannerPages.self) private var pages
    @Environment(\.accessibilityReduceMotion) private var reduced
    @Environment(\.accessibilityVoiceOverEnabled) private var voiceOver
    @Environment(\.dynamicTypeSize) private var size
    @State private var scrollID: String?
    @State private var contentHeight: CGFloat = 48
    @State private var canScrollDown = false

    private struct ScrollMetrics: Equatable {
        let contentHeight: CGFloat
        let canScrollDown: Bool
    }

    private var axis: DayAxis { session.day.axis }
    private var animate: Bool { !reduced && !voiceOver && !size.isAccessibilitySize }

    var body: some View {
        if let row = visit.selected {
            HStack(spacing: 0) {
                Button {
                    if animate && axis.day(visit.origin) != visit.answer.date {
                        visit.fly(row, from: visit.blockFrame, forward: visit.origin > visit.answer.date)
                    }
                    visit.selected = nil
                    session.day.visit(visit.origin)
                } label: {
                    Label(returnTitle, systemImage: "arrow.left")
                        .padding(.horizontal, 16).frame(minHeight: 46).contentShape(Rectangle())
                }
                Divider().frame(height: 18)
                dismiss
            }
            .font(.timeboxBody(15, weight: .semibold))
            .background(.regularMaterial, in: Capsule())
            .overlay(Capsule().stroke(Color.grid))
            .padding(.bottom, 6)
        } else {
            VStack(alignment: .leading, spacing: 0) {
                HStack {
                    Text(exchange.question).font(.timeboxBody(14)).foregroundStyle(Color.muted).lineLimit(2)
                    Spacer()
                    dismiss
                }
                let notes = visit.answer.notes
                HStack(alignment: .firstTextBaseline) {
                    Text(visit.answer.heading(selected: pages.day, axis: axis))
                        .font(.heading(16)).foregroundStyle(Color.ink)
                        .accessibilityAddTraits(.isHeader)
                    Spacer()
                    if let count = visit.answer.countLabel {
                        Text(count).font(.timeboxBody(13)).foregroundStyle(Color.muted)
                    }
                }
                .padding(.bottom, notes.isEmpty ? 8 : 4)
                if !notes.isEmpty {
                    VStack(alignment: .leading, spacing: 2) {
                        ForEach(notes, id: \.self) { note in
                            Text(note).font(.timeboxBody(12)).foregroundStyle(Color.muted)
                        }
                    }
                    .padding(.bottom, 8)
                }
                ScrollView {
                    VStack(spacing: 6) {
                        ForEach(visit.answer.rows) { row in
                            AnswerButton(row: row, visit: visit) { frame in
                                visit.origin = pages.day
                                visit.blockFrame = .zero
                                if animate && axis.day(pages.day) != visit.answer.date {
                                    visit.fly(row, from: frame, forward: visit.answer.date > pages.day)
                                }
                                visit.selected = row
                                session.day.visit(row.destination)
                            }
                        }
                        if !exchange.answer.isEmpty {
                            Text((try? AttributedString(markdown: exchange.answer)) ?? AttributedString(exchange.answer))
                                .font(.subheadline)
                                .frame(maxWidth: .infinity, alignment: .leading)
                        }
                    }.scrollTargetLayout()
                }
                .scrollPosition(id: $scrollID)
                .scrollBounceBehavior(.basedOnSize)
                .onScrollGeometryChange(for: ScrollMetrics.self) { geo in
                    let bottom = geo.contentOffset.y + geo.contentInsets.top + geo.containerSize.height
                    return ScrollMetrics(
                        contentHeight: geo.contentSize.height,
                        canScrollDown: geo.contentSize.height - bottom > 2
                    )
                } action: { _, metrics in
                    contentHeight = metrics.contentHeight
                    canScrollDown = metrics.canScrollDown
                }
                .frame(height: min(size.isAccessibilitySize ? 245 : 198, max(48, contentHeight)))
                .mask {
                    VStack(spacing: 0) {
                        Color.black
                        LinearGradient(colors: [.black, .clear], startPoint: .top, endPoint: .bottom)
                            .frame(height: canScrollDown ? 28 : 0)
                    }
                }
            }
            .padding(.horizontal, 16)
            .padding(.bottom, 14)
            .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 24))
            .overlay(RoundedRectangle(cornerRadius: 24).stroke(Color.grid))
            .padding(.horizontal, 10)
        }
    }

    private var returnTitle: String {
        if axis.day(visit.origin) == axis.day(pages.day) { return "View answer" }
        let format = DateFormatter()
        format.timeZone = axis.zone
        format.dateFormat = "EEEE"
        return "Back to " + format.string(from: visit.origin)
    }

    private var dismiss: some View {
        Button {
            session.day.answerVisit = nil
            session.expanded = false
        } label: {
            Image(systemName: "xmark").font(.body).foregroundStyle(Color.muted)
                .frame(width: 44, height: 44).contentShape(Rectangle())
        }.accessibilityLabel("Dismiss answer")
    }
}

private struct AnswerButton: View {
    let row: DayAnswer.Row
    let visit: DayAnswerVisit
    let select: (CGRect) -> Void
    @State private var frame = CGRect.zero
    @Environment(\.dynamicTypeSize) private var size

    var body: some View {
        Button { select(frame) } label: {
            let layout = size.isAccessibilitySize ? AnyLayout(VStackLayout(alignment: .leading)) : AnyLayout(HStackLayout())
            layout {
                Text(row.range).font(.timeboxBody(13)).monospacedDigit().fixedSize()
                Text(row.title).font(.timeboxBody(15, weight: .medium))
                    .frame(maxWidth: .infinity, alignment: .leading).multilineTextAlignment(.leading)
                Text(row.duration).font(.timeboxBody(13)).fixedSize()
                Image(systemName: "chevron.right").font(.caption.weight(.semibold))
            }
            .padding(.horizontal, 10).padding(.vertical, 8).frame(minHeight: 48)
            .answerStyle(row)
        }
        .buttonStyle(.plain)
        .accessibilityHint(row.actual ? "Show Actual Block on Day" : "Show Planned Block on Day")
        .accessibilityIdentifier("day.answer.\(row.id)")
        .onGeometryChange(for: CGRect.self) { $0.frame(in: .global) } action: { bounds in
            frame = bounds
            if visit.flight?.row == row && visit.selected == nil { visit.destination = bounds }
        }
        .opacity(visit.flight?.row == row ? 0 : 1)
    }
}

extension View {
    fileprivate func answerStyle(_ row: DayAnswer.Row) -> some View {
        let tint = row.actual ? Color.actual : Color.planned
        let shape = RoundedRectangle(cornerRadius: 12)
        return foregroundStyle(tint).background(row.actual ? Color.actualTint : Color.planTint, in: shape)
            .overlay(shape.stroke(tint.opacity(0.35)))
    }

    @ViewBuilder func answerTarget(_ item: DayItem, visit: DayAnswerVisit?) -> some View {
        if let visit, visit.selected?.matches(item) == true {
            overlay(RoundedRectangle(cornerRadius: 8).stroke(item.actual ? Color.actual : Color.planned, lineWidth: 2))
                .onGeometryChange(for: CGRect.self) { $0.frame(in: .global) } action: { bounds in
                    visit.blockFrame = bounds
                    if visit.flight != nil { visit.destination = bounds }
                }.opacity(visit.flight == nil ? 1 : 0)
        } else { self }
    }
}

struct DayAnswerFlight: View {
    let visit: DayAnswerVisit
    let flight: DayAnswerVisit.Flight
    @State private var target: CGRect?

    var body: some View {
        GeometryReader { proxy in
            let rect = target ?? flight.from
            let origin = proxy.frame(in: .global)
            Text(flight.row.title).font(.timeboxBody(15, weight: .semibold)).lineLimit(1)
                .frame(width: rect.width, height: rect.height).answerStyle(flight.row)
                .position(x: rect.midX - origin.minX, y: rect.midY - origin.minY)
        }
        .accessibilityHidden(true).allowsHitTesting(false)
        .task(id: flight.id) {
            // Allow the schedule to load and recenter before measuring the destination.
            for _ in 0..<6 {
                try? await Task.sleep(for: .milliseconds(65))
                guard !Task.isCancelled, visit.flight?.id == flight.id else { return }
                if !visit.destination.isEmpty { break }
            }
            guard !visit.destination.isEmpty else { visit.flight = nil; return }
            withAnimation(.timingCurve(0.22, 0.8, 0.22, 1, duration: 0.41)) {
                target = visit.destination
            } completion: {
                if visit.flight?.id == flight.id { visit.flight = nil }
            }
        }
    }
}
