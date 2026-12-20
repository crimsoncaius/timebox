import SwiftUI
import TimeboxCore

struct DayRangeControls: View {
    let model: DayAssistant
    @Environment(\.openPlannerDay) private var openPlannerDay
    @Environment(\.dynamicTypeSize) private var typeSize
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var edge: DayItem.Drag?

    var body: some View {
        if let range = model.range {
            Group {
                if typeSize.isAccessibilitySize {
                    ScrollView { content(range) }.frame(maxHeight: 270)
                } else {
                    content(range)
                }
            }
            .background(Color.paper)
            .task(id: model.runID) { edge = nil; await model.load() }
            .transaction { if reduceMotion { $0.disablesAnimations = true } }
        }
    }

    private var row: AnyLayout {
        typeSize.isAccessibilitySize ? AnyLayout(VStackLayout(alignment: .leading, spacing: 6))
            : AnyLayout(HStackLayout(spacing: 8))
    }

    private func content(_ range: DayAssistantRange) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Button { visit(range) } label: {
                    Label("\(range.name) · \(range.key)", systemImage: "sparkles")
                        .font(.timeboxBody(15, weight: .semibold)).lineLimit(typeSize.isAccessibilitySize ? nil : 2)
                }
                .accessibilityHint("Show this draft on Day.")
                .accessibilityIdentifier("assistant.dayDraft")
                Spacer(minLength: 0)
                Button("Dismiss draft", systemImage: "xmark") { model.dismissQuestion() }
                    .labelStyle(.iconOnly).frame(width: 44, height: 44).disabled(!model.canRespond)
                    .accessibilityIdentifier("assistant.dismissDraft")
            }
            row {
                field(.start, minute: range.start)
                field(.end, minute: range.end)
                Menu {
                    Section("Duration") {
                        ForEach([15, 30, 45, 60, 90, 120, 180], id: \.self) { duration in
                            Button(DayAxis.length(Double(duration * 60))) {
                                model.change(range.shift(.end, by: duration - range.minutes))
                            }.disabled(range.start + duration > 1440)
                        }
                    }
                    Section("Move draft") {
                        Button("5 minutes earlier") { model.change(range.shift(.move, by: -5)) }
                            .disabled(range.start < 5)
                        Button("5 minutes later") { model.change(range.shift(.move, by: 5)) }
                            .disabled(range.end > 1435)
                    }
                } label: {
                    Label(DayAxis.length(Double(range.minutes * 60)), systemImage: "clock")
                        .font(.timeboxBody(13, weight: .medium)).frame(minHeight: 44)
                }
                .accessibilityLabel("Choose duration or move draft")
                .accessibilityValue(DayAxis.length(Double(range.minutes * 60)))
            }
            if let edge { wheels(edge, range: range) }
            row {
                if let problem = model.problem {
                    Text(problem).font(.footnote)
                    Button("Retry") { Task { await model.load() } }
                } else if model.loading {
                    ProgressView("Checking Day…")
                } else if !model.valid || model.conflict != nil {
                    if !model.valid {
                        Text("Choose a time outside the skipped hour.").foregroundStyle(Color.nowLine)
                    } else if let conflict = model.conflict {
                        Text("Overlaps \(conflict.title) · \(model.axis.range(conflict.interval))")
                            .foregroundStyle(Color.nowLine).lineLimit(typeSize.isAccessibilitySize ? nil : 2)
                    }
                    if !typeSize.isAccessibilitySize { Spacer(minLength: 0) }
                    if let next = model.alternative {
                        Button("Find next slot") { model.change(next); visit(next) }
                            .buttonStyle(.borderedProminent)
                            .accessibilityIdentifier("assistant.nextSlot")
                    } else { Text("No later slot fits.").foregroundStyle(Color.muted) }
                } else {
                    if !typeSize.isAccessibilitySize { Text("Draft").foregroundStyle(Color.muted); Spacer() }
                    Button("Schedule") { edge = nil; model.schedule() }
                        .buttonStyle(.borderedProminent).disabled(!model.canReply)
                        .accessibilityIdentifier("assistant.schedule")
                }
            }.font(.timeboxBody(13, weight: .medium))
        }
        .padding(.horizontal, 14).padding(.vertical, 6)
    }

    private func visit(_ range: DayAssistantRange) {
        let date = model.axis.gridTime(range.start, on: range.date)
        openPlannerDay(date)
        model.visit(date)
    }

    private func field(_ part: DayItem.Drag, minute: Int) -> some View {
        Button { edge = part == edge ? nil : part } label: {
            HStack(spacing: 4) {
                VStack(alignment: .leading, spacing: 0) {
                    Text(part == .start ? "Start" : "End").font(.caption)
                    Text(DayAxis.time(minute)).monospacedDigit().font(.timeboxBody(16, weight: .semibold))
                }
                Image(systemName: part == edge ? "chevron.up" : "chevron.down").font(.caption)
            }
            .frame(maxWidth: .infinity, minHeight: 44).background(Color.planTint, in: RoundedRectangle(cornerRadius: 9))
        }
        .accessibilityLabel(part == .start ? "Start" : "End")
        .accessibilityValue("\(DayAxis.time(minute)), \(part == edge ? "expanded" : "collapsed")")
        .accessibilityAdjustableAction { direction in
            if let range = model.range {
                model.change(range.shift(part, by: direction == .increment ? 1 : -1))
            }
        }
        .accessibilityIdentifier(part == .start ? "assistant.start" : "assistant.end")
    }

    private func wheels(_ part: DayItem.Drag, range: DayAssistantRange) -> some View {
        let minute = part == .start ? range.start : range.end
        let lower = part == .start ? 0 : range.start + 1
        let upper = part == .start ? range.end - 1 : 1440
        let hours = (lower / 60)...(upper / 60)
        let minutes = max(lower - minute / 60 * 60, 0)...min(upper - minute / 60 * 60, 59)
        return HStack {
            Picker("Hour", selection: Binding(get: { minute / 60 }, set: {
                model.change(range.shift(part, by: ($0 - minute / 60) * 60))
            })) {
                ForEach(hours, id: \.self) { Text(String(format: "%02d", $0)).tag($0) }
            }
            Picker("Minute", selection: Binding(get: { minute % 60 }, set: {
                model.change(range.shift(part, by: $0 - minute % 60))
            })) {
                ForEach(minutes, id: \.self) { Text(String(format: "%02d", $0)).tag($0) }
            }
        }
        .pickerStyle(.wheel).frame(height: 116).clipped().id(part == .start)
    }
}

struct DayArrivalButtonStyle: ButtonStyle {
    let model: DayAssistant

    func makeBody(configuration: Configuration) -> some View {
        configuration.label.opacity(configuration.isPressed ? 0.7 : 1)
            .onChange(of: configuration.isPressed) { _, pressed in model.holdArrival(pressed) }
            .onDisappear { if configuration.isPressed { model.holdArrival(false) } }
    }
}

struct DayResultControls: View {
    let model: DayAssistant
    @Environment(\.openPlannerDay) private var openPlannerDay

    var body: some View {
        if let result = model.result {
            VStack(alignment: .leading, spacing: 4) {
                HStack {
                    if let change = DayReschedule(result) {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(change.title).font(.timeboxBody(14, weight: .semibold))
                            Text(change.previous).strikethrough().foregroundStyle(Color.muted)
                            Text(change.current)
                        }
                        .font(.footnote).monospacedDigit()
                        .accessibilityElement(children: .ignore)
                        .accessibilityLabel("\(change.title) moved from \(change.previous) to \(change.current)")
                        .accessibilityIdentifier("assistant.dayReschedule")
                    } else {
                        Text(result["message"].string ?? (result["status"] == "undone" ? "Change undone." : "Review the result."))
                            .font(.timeboxBody(14, weight: .medium)).lineLimit(3)
                    }
                    Spacer(minLength: 0)
                    if model.undoing { ProgressView() }
                    else if result["status"] == "recorded" && result["undo_available"] == true {
                        Button("Undo") { Task { await model.undo() } }
                            .buttonStyle(.bordered).accessibilityIdentifier("assistant.dayUndo")
                    }
                    Button("Dismiss result", systemImage: "xmark") { model.cancel() }
                        .labelStyle(.iconOnly).frame(width: 44, height: 44).disabled(model.undoing)
                }
                if let error = model.problem { Text(error).font(.footnote).foregroundStyle(Color.nowLine) }
                if !model.arrivals.isEmpty {
                    ScrollView(.horizontal, showsIndicators: false) {
                        HStack {
                            ForEach(model.arrivals) { target in
                                Button {
                                    openPlannerDay(target.instant)
                                    model.visit(target.instant, target: target.id)
                                } label: {
                                    Label("\(target.name) · \(model.axis.label(target.instant, relativeTo: model.axis.clock.now))",
                                          systemImage: "arrow.up.right.circle")
                                }
                                .buttonStyle(DayArrivalButtonStyle(model: model))
                                .font(.timeboxBody(14, weight: .medium))
                                .padding(.vertical, 6)
                            }
                        }
                    }
                }
            }
            .padding(.horizontal, 14).padding(.vertical, 6).background(Color.paper)
        }
    }
}
