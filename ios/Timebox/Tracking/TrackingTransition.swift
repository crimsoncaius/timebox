import SwiftUI
import TimeboxCore

/// A fixed three-hour slice of elapsed time keeps the two lanes aligned across
/// daylight saving changes. Snapping preserves the original seconds at a join.
struct TrackingTransitionWindow: Equatable {
    var start: Date
    var end: Date { start.addingTimeInterval(10800) }

    init(around date: Date) {
        let halfHour = floor(date.timeIntervalSince1970 / 1800)
        start = Date(timeIntervalSince1970: halfHour * 1800 - 7200)
    }

    func fraction(_ date: Date) -> Double { date.timeIntervalSince(start) / 10800 }

    func selected(fraction: Double, earliest: Date, now: Date, boundaries: [Date]) -> Date {
        let minute = (start.timeIntervalSince1970 / 60 + min(1, max(0, fraction)) * 180).rounded()
        let raw = Date(timeIntervalSince1970: minute * 60)
        let bounded = min(now, max(earliest, raw))
        return boundaries.lazy.filter { $0 >= earliest && $0 <= now && abs($0.timeIntervalSince(bounded)) <= 120 }
            .min { abs($0.timeIntervalSince(bounded)) < abs($1.timeIntervalSince(bounded)) } ?? bounded
    }
}

struct TrackingTransitionTimeline: View {
    let store: TrackingStore
    let action: TrackingJournal.Action
    let now: Date
    let earliest: Date
    let next: String
    @Binding var time: Date?
    @Environment(\.dynamicTypeSize) private var typeSize
    @State private var window: TrackingTransitionWindow
    @State private var showingTime = false
    @State private var showingHelp = false
    @State private var blocks: [Block] = []
    @State private var dragY: CGFloat?
    @GestureState private var dragging = false

    init(store: TrackingStore, action: TrackingJournal.Action, now: Date, earliest: Date,
         next: String, time: Binding<Date?>) {
        self.store = store
        self.action = action
        self.now = now
        self.earliest = earliest
        self.next = next
        _time = time
        _window = State(initialValue: TrackingTransitionWindow(around: time.wrappedValue ?? now))
    }

    private var axis: DayAxis { DayAxis(clock: ReportingClock(timeZone: store.timeZone)) }
    private var stopping: Bool { action == .stop }
    private var selected: Date { time ?? now }
    private var question: String {
        stopping ? "When did you stop?" : action == .start ? "When did this start?" : "When did this change happen?"
    }
    private var height: CGFloat { 240 }
    private var selectedLabel: String { axis.label(selected) }
    private var leftLimit: Date { earliest.addingTimeInterval(-3600) }

    private struct Block: Identifiable {
        let id: String
        let title: String
        let interval: DateInterval
        let planned: Bool
    }

    // Parse the snapshot when it changes, not for every pixel of a drag.
    private func loadBlocks() {
        var rows: [Block] = []
        let types = Dictionary(store.snapshot["task_types"].array.map { ($0.id, $0["name"].string) },
                               uniquingKeysWith: { first, _ in first })
        for planned in [true, false] {
            for row in planned ? store.snapshot["plans"].array : store.records {
                guard let interval = TrackingTime.interval(row) else { continue }
                let title = TrackingLabel.title(row)
                let fallback = row["task_type_id"].int.flatMap { types[$0] ?? nil }
                rows.append(Block(id: (planned ? "p" : "a") + String(row.id),
                                  title: title == "Activity" ? fallback ?? title : title,
                                  interval: interval, planned: planned))
            }
        }
        blocks = rows
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            let layout = typeSize.isAccessibilitySize ? AnyLayout(VStackLayout(alignment: .leading))
                : AnyLayout(HStackLayout(spacing: 0))
            layout {
                HStack(spacing: 2) {
                    Text(question).fixedSize(horizontal: false, vertical: true)
                    Button { showingHelp = true } label: {
                        Image(systemName: "info.circle").font(.system(size: 19))
                            .frame(width: 44, height: 44).contentShape(Rectangle())
                    }
                    .foregroundStyle(Color.muted).accessibilityLabel("Choosing a time")
                    .popover(isPresented: $showingHelp) {
                        Text("Tap the timeline or drag the line to a nearby block boundary. Hold the line near an edge to scroll. Tap the time to set an exact date and time.")
                            .font(.timeboxBody(13.5)).padding().frame(maxWidth: 310)
                            .presentationCompactAdaptation(.popover)
                    }
                }
                if !typeSize.isAccessibilitySize { Spacer(minLength: 2) }
                Button {
                    showingTime = true
                } label: {
                    Text(time == nil ? "Now · " + selectedLabel : axis.label(selected, relativeTo: now))
                        .font(.timeboxBody(14, weight: .medium)).foregroundStyle(Color.actual)
                        .frame(minWidth: 44, minHeight: 44).contentShape(Rectangle())
                }
                .accessibilityHint("Choose an exact date and time")
                .accessibilityIdentifier("tracking.startTime")
                .layoutPriority(1)
            }
            Color.hairline.frame(height: 1)
            context
            HStack(spacing: 6) {
                Text("PLANNED").foregroundStyle(Color.planned).frame(maxWidth: .infinity, alignment: .leading)
                Text(stopping ? "RECORDED" : action == .start ? "AFTER START" : "AFTER SWITCH")
                    .foregroundStyle(Color.actual).frame(maxWidth: .infinity, alignment: .leading)
            }
            .font(.timeboxBody(10.5, weight: .medium)).tracking(0.6).padding(.leading, 52)
            timeline
        }
        .buttonStyle(.plain)
        .onChange(of: store.snapshot["server_at"], initial: true) { _, _ in loadBlocks() }
        .onChange(of: store.hasPendingChanges) { _, _ in loadBlocks() }
        .sheet(isPresented: $showingTime) {
            TimePickerDraft(TimeSelection(selected, clock: axis.clock)) { $draft in
                TimeboxTimePicker(
                    kicker: question,
                    minute: $draft.minute,
                    lane: .actual, subtitle: store.timeZone.identifier,
                    meta: { _ in
                        if draft.isSkipped { return nil }
                        let minutes = Int(now.timeIntervalSince(draft.instant) / 60)
                        return minutes > 0 ? "\(TrackingLabel.elapsed(minutes * 60)) ago" : nil
                    },
                    chips: axis.day(draft.instant) == axis.day(now)
                        ? TimeChip.recent(calendar: axis.calendar) { draft.instant = min($0, store.now) } : [],
                    preferredStep: 1,
                    problem: { _ in
                        draft.isSkipped ? TimePicking.skippedTime
                            : draft.instant > store.now ? "Choose a time up to now"
                            : draft.instant < earliest ? "Choose a time at or after the activity started" : nil
                    },
                    onCancel: { showingTime = false },
                    onConfirm: {
                        setTime(draft.instant, now: store.now)
                        window = TrackingTransitionWindow(around: draft.instant)
                        showingTime = false
                    }
                ) {
                    VStack(alignment: .leading, spacing: 8) {
                        DatePicker("Date", selection: $draft.day, in: ...now, displayedComponents: .date)
                            .font(.timeboxBody(13.5)).environment(\.timeZone, store.timeZone)
                        TimeOccurrencePicker(title: question, value: $draft.instant, clock: axis.clock)
                    }
                }
            }
        }
    }

    private var context: some View {
        let day = Date.FormatStyle(timeZone: store.timeZone).day().month(.abbreviated)
        let dates = axis.day(window.start) == axis.day(window.end)
            ? window.start.formatted(day.weekday(.abbreviated))
            : window.start.formatted(day) + " – " + window.end.formatted(day)
        return HStack(spacing: 0) {
            Button { window.start = max(leftLimit, window.start.addingTimeInterval(-7200)) } label: {
                Image(systemName: "chevron.left").frame(width: 44, height: 44).contentShape(Rectangle())
            }.disabled(window.start <= leftLimit).accessibilityLabel("Earlier context")
            VStack(alignment: .leading, spacing: 2) {
                Text(dates).foregroundStyle(Color.ink)
                Text("\(axis.label(window.start))–\(axis.label(window.end)) · \(store.timeZone.identifier)")
                    .fixedSize(horizontal: false, vertical: true)
            }.frame(maxWidth: .infinity, alignment: .leading)
            Button { window.start = min(TrackingTransitionWindow(around: now).start, window.start.addingTimeInterval(7200)) } label: {
                Image(systemName: "chevron.right").frame(width: 44, height: 44).contentShape(Rectangle())
            }.disabled(window.end >= now).accessibilityLabel("Later context")
            Button {
                time = nil
                window = TrackingTransitionWindow(around: now)
            } label: {
                Text("Now").frame(minWidth: 50, minHeight: 44).contentShape(Rectangle())
            }.accessibilityIdentifier("tracking.now")
        }
        .font(.timeboxBody(12)).foregroundStyle(Color.muted)
    }

    /// `now` advances every few seconds, so an exact choice passes the clock at the tap.
    private func setTime(_ date: Date, now latest: Date? = nil) {
        let now = latest ?? now
        let bounded = min(now, max(earliest, date))
        time = bounded == now ? nil : bounded
    }

    private func select(at y: CGFloat) {
        let edges = blocks.lazy.flatMap { [$0.interval.start, $0.interval.end] }
        let boundaries = edges.filter { $0 >= window.start.addingTimeInterval(-120) && $0 <= window.end.addingTimeInterval(120) }
        setTime(window.selected(fraction: y / height, earliest: earliest, now: now, boundaries: Array(boundaries)))
    }

    private func adjust(_ seconds: TimeInterval) {
        let date = min(now, max(earliest, selected.addingTimeInterval(seconds)))
        setTime(date)
        if date < window.start || date > window.end { window = TrackingTransitionWindow(around: date) }
    }

    private var timeline: some View {
        GeometryReader { geometry in
            let width = geometry.size.width
            let lane = (width - 58) / 2
            ZStack(alignment: .topLeading) {
                ForEach(0..<6) { index in
                    HStack(alignment: .top, spacing: 0) {
                        Text(axis.label(window.start.addingTimeInterval(Double(index) * 1800)))
                            .font(.timeboxBody(12)).foregroundStyle(Color.muted)
                            .lineLimit(1).minimumScaleFactor(0.7).frame(width: 50, alignment: .leading)
                        Color.grid.frame(height: 1)
                    }.offset(y: height * CGFloat(index) / 6)
                }
                ForEach(blocks.filter { $0.interval.start < window.end && $0.interval.end > window.start }) { block in
                    let end = block.planned ? block.interval.end : min(selected, block.interval.end)
                    bar(block.title, start: block.interval.start, end: end, planned: block.planned, lane: lane)
                }
                if selected < now {
                    bar(stopping ? "Unrecorded" : next, start: selected, end: now, planned: false, lane: lane, preview: true)
                }
                if stopping && window.end > now {
                    afterNow(lane: lane, top: max(0, window.fraction(now) * height))
                }
                if now >= window.start && now <= window.end {
                    Color.nowLine.frame(width: width - 50, height: 1).offset(x: 50, y: window.fraction(now) * height)
                }
                if selected >= window.start && selected <= window.end {
                    handle(width: width, y: window.fraction(selected) * height)
                }
            }
            .frame(width: width, height: height, alignment: .topLeading)
            .coordinateSpace(name: "tracking.timeGrid")
            .contentShape(Rectangle())
            .onTapGesture { select(at: $0.y) }
        }
        .frame(height: height).padding(.bottom, 24)
        .accessibilityElement(children: .ignore)
        .accessibilityIdentifier("tracking.transitionTimeline")
        .accessibilityLabel(question)
        .accessibilityValue(axis.label(selected, relativeTo: now))
        .accessibilityAdjustableAction { direction in
            switch direction {
            case .increment: adjust(60)
            case .decrement: adjust(-60)
            @unknown default: break
            }
        }
        .accessibilityAction(named: "One minute earlier") { adjust(-60) }
        .accessibilityAction(named: "One minute later") { adjust(60) }
        .onChange(of: dragging) { _, value in if !value { dragY = nil } }
        .task(id: dragY != nil) {
            while let y = dragY, !Task.isCancelled {
                let edge = y < 42 ? (y - 42) / 42 : max(0, (y - height + 42) / 42)
                if edge != 0 {
                    let delta = min(1, max(-1, edge)) * min(1, abs(edge)) * 240
                    let latest = TrackingTransitionWindow(around: now).start
                    let nextStart = max(min(leftLimit, latest), min(latest, window.start.addingTimeInterval(delta)))
                    if window.start != nextStart {
                        window.start = nextStart
                        select(at: min(height - 14, max(14, y)))
                    }
                }
                do { try await Task.sleep(for: .milliseconds(32)) } catch { return }
            }
        }
    }

    private func handle(width: CGFloat, y: CGFloat) -> some View {
        ZStack(alignment: .trailing) {
            Color.muted.frame(width: width - 50, height: 2)
            Label(selectedLabel, systemImage: "arrow.up.and.down")
                .font(.timeboxBody(12)).foregroundStyle(Color.paper)
                .padding(.horizontal, 8).padding(.vertical, 5).background(Color.muted, in: Capsule())
        }
        .frame(height: 44).contentShape(Rectangle())
        .highPriorityGesture(DragGesture(minimumDistance: 1, coordinateSpace: .named("tracking.timeGrid"))
            .updating($dragging) { _, active, _ in active = true }
            .onChanged { value in
                dragY = value.location.y
                select(at: value.location.y)
            }.onEnded { _ in dragY = nil })
        .offset(x: 50, y: y - 22)
    }

    @ViewBuilder private func bar(_ title: String, start: Date, end: Date, planned: Bool, lane: CGFloat, preview: Bool = false) -> some View {
        let top = max(0, window.fraction(start))
        let bottom = min(1, window.fraction(end))
        if bottom > top {
            let size = height * (bottom - top)
            let neutral = preview && stopping
            let accent = neutral ? Color.muted : planned ? Color.planned : Color.actual
            let stroke = neutral ? Color.outlineVariant : planned ? Color.planBorder : Color.actualBorder
            let shape = RoundedRectangle(cornerRadius: 6)
            VStack(alignment: .leading, spacing: 1) {
                if size >= 15 {
                    Text(title).font(.timeboxBody(12.5, weight: .medium)).lineLimit(1)
                }
                if size >= 40 {
                    Text("\(axis.label(start))–\(axis.label(end))")
                        .font(.system(size: 10, design: .monospaced)).foregroundStyle(Color.muted).lineLimit(1)
                }
            }
            .fixedSize(horizontal: false, vertical: true)
            .padding(.horizontal, 6).padding(.top, size >= 26 ? 6 : 1)
            .frame(width: lane, height: size, alignment: .topLeading)
            .background(accent.opacity(preview ? 0.23 : 0.13)).background(Color.paper)
            .clipShape(shape).overlay(shape.strokeBorder(stroke))
            .offset(x: planned ? 52 : 58 + lane, y: top * height)
        }
    }

    private func afterNow(lane: CGFloat, top: CGFloat) -> some View {
        Canvas { context, size in
            var lines = Path()
            for x in stride(from: -size.height, through: size.width, by: 7) {
                lines.move(to: CGPoint(x: x, y: size.height))
                lines.addLine(to: CGPoint(x: x + size.height, y: 0))
            }
            context.stroke(lines, with: .color(Color.grid), lineWidth: 1.5)
        }
        .frame(width: lane, height: height - top).clipShape(RoundedRectangle(cornerRadius: 6))
        .overlay {
            if height - top >= 24 { Text("After now").font(.timeboxBody(12)).foregroundStyle(Color.muted) }
        }
        .offset(x: 58 + lane, y: top)
    }
}

struct TrackingDurationOptions: View {
    let planOnly: Bool
    let available: Bool
    @Binding var planning: Bool
    @Binding var minutes: Int
    @Binding var custom: Bool
    @State private var input = "45"
    @Environment(\.dynamicTypeSize) private var typeSize

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text("How long from now?").font(.timeboxBody(13.5, weight: .medium))
            if !available {
                Text("Connect and sync to change your plan. Open-ended tracking is still available.")
                    .font(.timeboxBody(12)).foregroundStyle(Color.muted)
            }
            let choices = planOnly ? [15, 30, 60, 90, -1] : [0, 15, 30, 60, 90, -1]
            let columns = typeSize.isAccessibilitySize ? 2 : typeSize > .large ? 3 : choices.count
            LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 2), count: columns), spacing: 4) {
                ForEach(choices, id: \.self) { option in
                    let selected = option == (planning ? custom ? -1 : minutes : 0)
                    let label = option == 0 ? "Open" : option < 0 ? "Custom" : DayAxis.length(Double(option) * 60)
                    Button {
                        planning = option != 0
                        custom = option < 0
                        if planning { minutes = custom ? Int(input) ?? 0 : option }
                    } label: {
                        Text(label)
                            .font(.timeboxBody(12, weight: selected ? .semibold : .regular))
                            .minimumScaleFactor(0.85).multilineTextAlignment(.center)
                            .foregroundStyle(selected ? Color.ink : Color.muted)
                            .frame(maxWidth: .infinity, minHeight: 44)
                            .background {
                                if selected {
                                    RoundedRectangle(cornerRadius: 10).fill(Color.field)
                                        .strokeBorder(Color.hairline)
                                }
                            }
                            .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain).disabled(option != 0 && !available)
                    .accessibilityAddTraits(selected ? .isSelected : [])
                    .accessibilityIdentifier("tracking.duration." + (option == 0 ? "open" : option < 0 ? "custom" : String(option)))
                }
            }
            .padding(3).background(Color.card, in: RoundedRectangle(cornerRadius: 12))
            if custom {
                let layout = typeSize.isAccessibilitySize ? AnyLayout(VStackLayout(alignment: .leading))
                    : AnyLayout(HStackLayout(spacing: 16))
                layout {
                    HStack {
                        TextField("Duration", text: $input).font(.heading(22))
                            .keyboardType(.numberPad).accessibilityIdentifier("tracking.customMinutes")
                            .onChange(of: input) { _, value in minutes = Int(value) ?? 0 }
                        Text("min")
                    }
                    .padding(.horizontal, 12).frame(maxWidth: 156, minHeight: 56)
                    .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(Color.outlineVariant))
                    .overlay(alignment: .topLeading) {
                        Text("Duration").font(.timeboxBody(12)).foregroundStyle(Color.muted)
                            .padding(.horizontal, 4).background(Color.field)
                            .offset(x: 12, y: -8).accessibilityHidden(true)
                    }
                    .padding(.top, 6)
                    let valid = (1...90).contains(minutes)
                    Text(valid ? "Choose 1–90 minutes" : "Enter 1–90 minutes")
                        .font(.timeboxBody(12)).foregroundStyle(valid ? Color.muted : Color.nowLine)
                }
            }
        }
    }
}

struct TrackingTypeStyle: LabeledContentStyle {
    let unset: Bool
    func makeBody(configuration: Configuration) -> some View {
        HStack(spacing: 8) {
            Text("Task type").foregroundStyle(Color.muted)
            Spacer(minLength: 6)
            if unset { Text("Unset") } else { configuration.content.multilineTextAlignment(.trailing) }
            Image(systemName: "chevron.right").font(.system(size: 12, weight: .medium))
                .foregroundStyle(Color.muted).accessibilityHidden(true)
        }
        .frame(minHeight: 50).contentShape(Rectangle())
    }
}
