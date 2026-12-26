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
            .clipShape(RoundedRectangle(cornerRadius: 24))
            .background {
                RoundedRectangle(cornerRadius: 24).fill(Color.raised)
                    .shadow(color: .black.opacity(0.18), radius: 7, y: 3)
            }
            .padding(.horizontal, 12).padding(.vertical, 8)
            .task(id: model.runID) { edge = nil; await model.load() }
            .transaction { if reduceMotion { $0.disablesAnimations = true } }
        }
    }

    private var row: AnyLayout {
        typeSize.isAccessibilitySize ? AnyLayout(VStackLayout(alignment: .leading, spacing: 6))
            : AnyLayout(HStackLayout(spacing: 8))
    }

    private func content(_ range: DayAssistantRange) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 10) {
                Button { visit(range) } label: {
                    HStack(spacing: 10) {
                        Image(systemName: "sparkles").font(.system(size: 17)).foregroundStyle(Color.planned)
                        Text("\(range.name) · \(range.dayLabel(now: model.axis.clock.now, axis: model.axis)) · What time?")
                            .font(.timeboxBody(14, weight: .medium)).foregroundStyle(Color.ink)
                            .multilineTextAlignment(.leading).lineLimit(typeSize.isAccessibilitySize ? nil : 2)
                    }
                    .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading).contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityHint("Show this draft on Day.")
                .accessibilityIdentifier("assistant.dayDraft")
                Button("Dismiss draft", systemImage: "xmark") { model.dismissQuestion() }
                    .labelStyle(.iconOnly).font(.system(size: 17, weight: .medium)).foregroundStyle(Color.ink)
                    .frame(width: 44, height: 44).disabled(!model.canRespond)
                    .accessibilityIdentifier("assistant.dismissDraft")
            }
            row {
                field(.start, minute: range.start)
                if !typeSize.isAccessibilitySize {
                    Text("→").font(.timeboxBody(16)).foregroundStyle(Color.muted).accessibilityHidden(true)
                }
                field(.end, minute: range.end)
            }
            if let edge { wheels(edge, range: range) }
            if model.problem == nil, !model.loading {
                Group {
                    if !model.valid {
                        Text("Choose a time outside the skipped hour.")
                    } else if let conflict = model.conflict {
                        Text("Overlaps \(conflict.title) · \(model.axis.range(conflict.interval))")
                            .lineLimit(typeSize.isAccessibilitySize ? nil : 2)
                    }
                }.font(.timeboxBody(12)).foregroundStyle(Color.error)
            }
            row {
                duration(range)
                if !typeSize.isAccessibilitySize { Spacer(minLength: 0) }
                if let problem = model.problem {
                    Text(problem).font(.footnote)
                    Button("Retry") { Task { await model.load() } }
                } else if model.loading {
                    ProgressView("Checking Day…")
                } else if !model.valid || model.conflict != nil {
                    if let next = model.alternative {
                        Button("Find next slot") { model.change(next); visit(next) }
                            .buttonStyle(TimeboxPrimaryButton(height: 44))
                            .accessibilityIdentifier("assistant.nextSlot")
                    } else { Text("No later slot fits.").foregroundStyle(Color.muted) }
                } else {
                    Button("Schedule") { edge = nil; model.schedule() }
                        .buttonStyle(TimeboxPrimaryButton(height: 44)).disabled(!model.canReply)
                        .accessibilityIdentifier("assistant.schedule")
                }
            }.font(.timeboxBody(13, weight: .medium))
        }
        .padding(.horizontal, 14).padding(.top, 4).padding(.bottom, 10)
    }

    /// Read-only. The time fields and the draft's edges change the length.
    private func duration(_ range: DayAssistantRange) -> some View {
        let length = DayAxis.length(Double(range.minutes * 60))
        return Text(length)
            .font(.timeboxBody(14, weight: .medium)).foregroundStyle(Color.planned).lineLimit(1).fixedSize()
            .padding(.horizontal, 18).frame(minHeight: 44)
            .background(Color.planTint, in: Capsule())
            .accessibilityLabel("Duration").accessibilityValue(length)
            .accessibilityIdentifier("assistant.duration")
    }

    private func visit(_ range: DayAssistantRange) {
        let date = model.axis.gridTime(range.start, on: range.date)
        openPlannerDay(date)
        model.visit(date)
    }

    private func field(_ part: DayItem.Drag, minute: Int) -> some View {
        let selected = part == edge
        let shape = RoundedRectangle(cornerRadius: 14)
        return Button { edge = selected ? nil : part } label: {
            HStack(spacing: 4) {
                VStack(alignment: .leading, spacing: 0) {
                    Text(part == .start ? "Start" : "End").font(.timeboxBody(12))
                        .foregroundStyle(selected ? Color.planned : .muted)
                    Text(DayAxis.time(minute)).monospacedDigit().font(.timeboxBody(19, weight: .medium))
                        .foregroundStyle(selected ? Color.planned : .ink)
                }
                Spacer(minLength: 0)
                Image(systemName: "chevron.down").font(.system(size: 12, weight: .medium))
                    .foregroundStyle(selected ? Color.planned : .muted)
                    .rotationEffect(.degrees(selected ? 180 : 0))
            }
            .padding(.horizontal, 12).padding(.vertical, 7)
            .frame(maxWidth: .infinity, minHeight: 44).fixedSize(horizontal: false, vertical: true)
            .background(selected ? Color.planTint : .paper, in: shape)
            .overlay { if selected { shape.strokeBorder(Color.planned) } }
            .contentShape(shape)
        }
        .buttonStyle(.plain)
        .accessibilityLabel(part == .start ? "Start" : "End")
        .accessibilityValue("\(DayAxis.time(minute)), \(part == edge ? "expanded" : "collapsed")")
        .accessibilityAdjustableAction { direction in
            if let range = model.range {
                model.change(range.adjust(part, by: direction == .increment ? 1 : -1))
            }
        }
        .accessibilityIdentifier(part == .start ? "assistant.start" : "assistant.end")
    }

    private func wheels(_ part: DayItem.Drag, range: DayAssistantRange) -> some View {
        let minute = part == .start ? range.start : range.end
        let lower = part == .start ? 0 : range.start + 1
        let upper = part == .start ? 1440 - range.minutes : 1440
        let hours = (lower / 60)...(upper / 60)
        let minutes = max(lower - minute / 60 * 60, 0)...min(upper - minute / 60 * 60, 59)
        return HStack(spacing: 0) {
            Picker("Hour", selection: Binding(get: { minute / 60 }, set: {
                model.change(range.adjust(part, by: ($0 - minute / 60) * 60))
            })) {
                ForEach(hours, id: \.self) { digits($0, selected: $0 == minute / 60) }
            }
            Text(":").font(.timeboxBody(20, weight: .medium)).foregroundStyle(Color.planned)
                .accessibilityHidden(true)
            Picker("Minute", selection: Binding(get: { minute % 60 }, set: {
                model.change(range.adjust(part, by: $0 - minute % 60))
            })) {
                ForEach(minutes, id: \.self) { digits($0, selected: $0 == minute % 60) }
            }
        }
        .pickerStyle(.wheel).frame(height: 126).clipped()
        .id(part == .start)
    }

    private func digits(_ value: Int, selected: Bool) -> some View {
        Text(String(format: "%02d", value)).font(.timeboxBody(selected ? 22 : 18, weight: selected ? .semibold : .regular))
            .foregroundStyle(selected ? Color.planned : .muted).tag(value)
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
    @Environment(\.accessibilityVoiceOverEnabled) private var voiceOver
    @Environment(\.accessibilityReduceMotion) private var reducedMotion
    @State private var held = false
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
            .simultaneousGesture(DragGesture(minimumDistance: 0).onChanged { _ in held = true }.onEnded { _ in held = false })
            .task(id: held || model.undoing || voiceOver || model.problem != nil ? nil : model.runID) {
                guard !held, !model.undoing, !voiceOver, model.problem == nil else { return }
                do {
                    try await Task.sleep(for: .seconds(reducedMotion ? 10 : 5))
                    if model.result == result { model.cancel() }
                } catch {}
            }
        }
    }
}
