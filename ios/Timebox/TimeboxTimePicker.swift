import SwiftUI
import TimeboxCore

enum TimePickerLane {
    case planned, actual
    var color: Color { self == .planned ? .planned : .actual }
}

/// A preset above the wheels. `minute` is the minute of the day it lands on, for its selected state;
/// `choose` applies it, so a caller can keep a date (for example a length that ends after midnight).
struct TimeChip: Identifiable {
    let label: String
    let minute: Int
    let choose: () -> Void
    var id: String { label }
}

/// Timebox's one time picker, matching Android's `TimeboxTimePicker`: a kicker, the chosen time as
/// the title, optional presets, hour and minute wheels and a minute step. The wheels edit the
/// caller's draft through `minute`; Set commits it and Cancel or a swipe leave the value unchanged.
/// Always 24-hour. `lane` colors the kicker only; selection and Set use the accent.
struct TimeboxTimePicker<Accessory: View>: View {
    let kicker: String
    let lane: TimePickerLane?
    let subtitle: String?
    @Binding var minute: Int
    let meta: (Int) -> String?
    let chips: [TimeChip]
    let preferredStep: Int
    let confirmVerb: String
    let problem: (Int) -> String?
    let onCancel: () -> Void
    let onConfirm: () -> Void
    let accessory: Accessory
    @State private var chosenStep: Int?
    @State private var contentHeight: CGFloat?

    init(kicker: String, minute: Binding<Int>, lane: TimePickerLane? = nil, subtitle: String? = nil,
         meta: @escaping (Int) -> String? = { _ in nil }, chips: [TimeChip] = [], preferredStep: Int = 5,
         confirmVerb: String = "Set", problem: @escaping (Int) -> String? = { _ in nil },
         onCancel: @escaping () -> Void, onConfirm: @escaping () -> Void,
         @ViewBuilder accessory: () -> Accessory) {
        self.kicker = kicker
        _minute = minute
        self.lane = lane
        self.subtitle = subtitle
        self.meta = meta
        self.chips = chips
        self.preferredStep = preferredStep
        self.confirmVerb = confirmVerb
        self.problem = problem
        self.onCancel = onCancel
        self.onConfirm = onConfirm
        self.accessory = accessory()
    }

    private var step: Int { chosenStep ?? TimePicking.initialStep(minute: minute, preferred: preferredStep) }

    var body: some View {
        VStack(spacing: 0) {
            ScrollView {
                VStack(alignment: .leading, spacing: 0) {
                    header
                    if !chips.isEmpty { chipRow.padding(.top, 14) }
                    wheels.padding(.top, 10)
                    stepRow.padding(.top, 10)
                    accessory.padding(.top, 8)
                }
                .padding(.horizontal, 22).padding(.top, 22).padding(.bottom, 12)
                .onGeometryChange(for: CGFloat.self) { $0.size.height } action: { contentHeight = $0 }
            }
            .scrollBounceBehavior(.basedOnSize)
            .accessibilityIdentifier("timePicker")
            footer
        }
        .background(Color.raised)
        .presentationDetents([.height(sheetHeight), .large])
        .presentationDragIndicator(.visible)
        .presentationBackground(Color.raised)
    }

    /// Fits the sheet to its measured content plus the pinned footer; larger text can expand to full height.
    private var sheetHeight: CGFloat {
        let footer: CGFloat = 77
        if let contentHeight { return contentHeight + footer + 8 }
        return 480 + (chips.isEmpty ? 0 : 54) + (Accessory.self == EmptyView.self ? 0 : 110)
    }

    private var header: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 7) {
                Circle().fill(lane?.color ?? Color.outline).frame(width: 7, height: 7)
                Text(kicker.uppercased())
                    .font(.timeboxBody(11.5, weight: .semibold)).tracking(1.6)
                    .foregroundStyle(lane?.color ?? Color.muted).lineLimit(1)
            }
            HStack(alignment: .lastTextBaseline) {
                Text(TimePicking.label(minute))
                    .font(.heading(36, weight: .ultraLight)).monospacedDigit().foregroundStyle(Color.ink)
                    .accessibilityAddTraits(.isHeader)
                    .accessibilityIdentifier("timePicker.value")
                Spacer(minLength: 8)
                if let meta = meta(minute) {
                    Text(meta).font(.timeboxBody(12)).monospacedDigit().foregroundStyle(Color.muted).lineLimit(1)
                }
            }
            if let subtitle {
                Text(subtitle).font(.timeboxBody(12)).foregroundStyle(Color.muted)
            }
        }
    }

    private var chipRow: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 6) {
                ForEach(chips) { chip in
                    let on = chip.minute == minute % 1440
                    Button {
                        chip.choose()
                        if chip.minute % step != 0 { chosenStep = 1 }
                    } label: {
                        Text(chip.label).font(.timeboxBody(12, weight: .medium)).monospacedDigit()
                            .foregroundStyle(on ? Color.planned : Color.ink)
                            .padding(.horizontal, 12).frame(minHeight: 40)
                            .background(Capsule().fill(on ? Color.planTint : Color.clear))
                            .overlay(Capsule().strokeBorder(on ? Color.planBorder : Color.outlineVariant))
                    }
                    .buttonStyle(.plain)
                    .accessibilityAddTraits(on ? .isSelected : [])
                }
            }
        }
    }

    private var wheels: some View {
        let minutes = TimePicking.minuteOptions(step: step)
        return HStack(spacing: 0) {
            Picker("Hour", selection: Binding(get: { minute % 1440 / 60 }, set: { minute = $0 * 60 + minute % 60 })) {
                ForEach(0..<24, id: \.self) { Text(String(format: "%02d", $0)).font(.heading(24)).monospacedDigit().tag($0) }
            }
            .pickerStyle(.wheel).frame(width: 96).clipped()
            .accessibilityIdentifier("timePicker.hour")
            Text(":").font(.heading(24)).foregroundStyle(Color.muted)
            Picker("Minute", selection: Binding(get: { minute % 60 }, set: { minute = minute % 1440 / 60 * 60 + $0 })) {
                ForEach(minutes, id: \.self) { Text(String(format: "%02d", $0)).font(.heading(24)).monospacedDigit().tag($0) }
            }
            .pickerStyle(.wheel).frame(width: 96).clipped()
            .accessibilityIdentifier("timePicker.minute")
            .id(step)
        }
        .frame(maxWidth: .infinity).frame(height: 200)
    }

    private var stepRow: some View {
        HStack {
            Text("Minute step").font(.timeboxBody(12)).foregroundStyle(Color.muted)
            Spacer()
            HStack(spacing: 2) {
                ForEach(TimePicking.steps, id: \.self) { option in
                    let on = option == step
                    Button {
                        chosenStep = option
                        minute = TimePicking.snap(minute % 1440, step: option)
                    } label: {
                        Text("\(option) min").font(.timeboxBody(12, weight: .medium)).monospacedDigit()
                            .foregroundStyle(on ? Color.planned : Color.muted)
                            .padding(.horizontal, 12).frame(minHeight: 36)
                            .background(Capsule().fill(on ? Color.planTint : Color.clear))
                            .overlay(Capsule().strokeBorder(on ? Color.planBorder : Color.clear))
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("\(option) minute step")
                    .accessibilityAddTraits(on ? .isSelected : [])
                }
            }
            .padding(2).background(Capsule().fill(Color.card))
        }
    }

    private var footer: some View {
        VStack(spacing: 0) {
            Rectangle().fill(Color.hairline).frame(height: 1)
            HStack(spacing: 10) {
                Button("Cancel", action: onCancel)
                    .font(.timeboxBody(14.5, weight: .medium)).foregroundStyle(Color.muted)
                    .frame(minWidth: 48, minHeight: 48).padding(.horizontal, 12)
                    .accessibilityIdentifier("timePicker.cancel")
                let reason = problem(minute)
                Button(action: onConfirm) {
                    // Names the result, or why it cannot be set, as Android's sheet footer does.
                    Text(reason ?? "\(confirmVerb) \(TimePicking.label(minute))")
                        .font(.timeboxBody(14.5, weight: .semibold)).monospacedDigit()
                        .multilineTextAlignment(.center)
                        .foregroundStyle(reason == nil ? Color.onAccent : Color.disabledContent)
                        .frame(maxWidth: .infinity, minHeight: 48).padding(.horizontal, 12)
                        .background(Capsule().fill(reason == nil ? Color.planned : Color.disabledContainer))
                }
                .buttonStyle(.plain)
                .disabled(reason != nil)
                .accessibilityIdentifier("timePicker.confirm")
            }
            .padding(.horizontal, 22).padding(.top, 12).padding(.bottom, 16)
        }
    }
}

extension TimeboxTimePicker where Accessory == EmptyView {
    init(kicker: String, minute: Binding<Int>, lane: TimePickerLane? = nil, subtitle: String? = nil,
         meta: @escaping (Int) -> String? = { _ in nil }, chips: [TimeChip] = [], preferredStep: Int = 5,
         confirmVerb: String = "Set", problem: @escaping (Int) -> String? = { _ in nil },
         onCancel: @escaping () -> Void, onConfirm: @escaping () -> Void) {
        self.init(kicker: kicker, minute: minute, lane: lane, subtitle: subtitle, meta: meta, chips: chips,
                  preferredStep: preferredStep, confirmVerb: confirmVerb, problem: problem,
                  onCancel: onCancel, onConfirm: onConfirm) { EmptyView() }
    }
}

/// Owns a picker's draft inside the sheet, starting from the value it opens with. A draft kept in the
/// presenting view and set just before presenting can show its old value on the first presentation.
struct TimePickerDraft<Value, Content: View>: View {
    @State private var draft: Value
    private let content: (Binding<Value>) -> Content

    init(_ value: Value, @ViewBuilder content: @escaping (Binding<Value>) -> Content) {
        _draft = State(initialValue: value)
        self.content = content
    }

    var body: some View { content($draft) }
}

extension TimeChip {
    /// Now and a few minutes back, for recorded time on today's date.
    static func recent(calendar: Calendar, choose: @escaping (Date) -> Void) -> [TimeChip] {
        let now = Date(timeIntervalSince1970: (Date.now.timeIntervalSince1970 / 60).rounded(.down) * 60)
        return [0, 5, 15, 30].compactMap { back in
            let at = now.addingTimeInterval(TimeInterval(-back * 60))
            guard calendar.isDate(at, inSameDayAs: now) else { return nil }
            let minute = calendar.component(.hour, from: at) * 60 + calendar.component(.minute, from: at)
            return TimeChip(label: back == 0 ? "Now" : "−\(TimePicking.shortDuration(back))", minute: minute) { choose(at) }
        }
    }
}

/// Chooses between the two instants of a local time repeated when clocks go back.
struct TimeOccurrencePicker: View {
    let title: String
    @Binding var value: Date
    let clock: ReportingClock

    var body: some View {
        let calendar = clock.calendar
        let choices = clock.candidates(on: value, hour: calendar.component(.hour, from: value),
                                       minute: calendar.component(.minute, from: value))
        if choices.count == 2 {
            Picker("\(title) occurrence", selection: Binding(get: { value >= choices[1] ? 1 : 0 },
                                                             set: { value = choices[$0] })) {
                Text("First").tag(0)
                Text("Second ²").tag(1)
            }
            .pickerStyle(.segmented)
        }
    }
}

/// A labelled time that opens the picker and keeps the date of `value`, such as a deadline time.
struct TimeboxTimeRow: View {
    let title: String
    let kicker: String
    @Binding var value: Date
    let zone: TimeZone
    var subtitle: String? = nil
    var presets: [Int] = []
    @State private var picking = false

    private var calendar: Calendar { var c = Calendar(identifier: .gregorian); c.timeZone = zone; return c }
    private func minute(_ date: Date) -> Int { calendar.component(.hour, from: date) * 60 + calendar.component(.minute, from: date) }
    private func at(_ minuteOfDay: Int, on date: Date) -> Date {
        calendar.date(bySettingHour: minuteOfDay / 60, minute: minuteOfDay % 60, second: 0, of: date) ?? date
    }

    var body: some View {
        LabeledContent(title) {
            Button(TimePicking.label(minute(value))) { picking = true }
                .font(.timeboxBody(16).monospacedDigit()).buttonStyle(.bordered)
                .accessibilityLabel(title).accessibilityValue(TimePicking.label(minute(value)))
        }
        .sheet(isPresented: $picking) {
            TimePickerDraft(value) { $draft in
                TimeboxTimePicker(
                    kicker: kicker, minute: Binding(get: { minute(draft) }, set: { draft = at($0, on: draft) }),
                    subtitle: subtitle,
                    chips: presets.map { preset in TimeChip(label: TimePicking.label(preset), minute: preset) { draft = at(preset, on: draft) } },
                    onCancel: { picking = false }, onConfirm: { value = draft; picking = false })
            }
        }
    }
}

/// A date row plus a time that opens the picker; replaces the system date-and-time picker where
/// Android shows its date and time fields. Recorded time (`actual`) opens at a 1-minute step with
/// Now presets when the date is today.
struct TimeboxDateTimeField: View {
    let title: String
    @Binding var value: Date
    let zone: TimeZone
    var actual = false
    var range: PartialRangeFrom<Date>? = nil
    @State private var picking = false

    private var calendar: Calendar { var c = Calendar(identifier: .gregorian); c.timeZone = zone; return c }
    private func minute(_ date: Date) -> Int { calendar.component(.hour, from: date) * 60 + calendar.component(.minute, from: date) }

    var body: some View {
        LabeledContent(title) {
            HStack(spacing: 8) {
                if let range {
                    DatePicker(title, selection: $value, in: range, displayedComponents: .date).labelsHidden()
                } else {
                    DatePicker(title, selection: $value, displayedComponents: .date).labelsHidden()
                }
                Button(TimePicking.label(minute(value))) { picking = true }
                    .font(.timeboxBody(16).monospacedDigit())
                    .buttonStyle(.bordered)
                    .accessibilityLabel("\(title) time")
                    .accessibilityValue(TimePicking.label(minute(value)))
            }
        }
        .environment(\.timeZone, zone)
        .sheet(isPresented: $picking) {
            TimePickerDraft(value) { $draft in
                TimeboxTimePicker(
                    kicker: title, minute: Binding(get: { minute(draft) }, set: { draft = at($0, on: draft) }),
                    lane: actual ? .actual : nil,
                    subtitle: draft.formatted(Date.FormatStyle(date: .abbreviated, time: .omitted, timeZone: zone)),
                    meta: { _ in ago(draft) }, chips: nowChips($draft), preferredStep: actual ? 1 : 5,
                    onCancel: { picking = false }, onConfirm: { value = draft; picking = false })
            }
        }
    }

    private func at(_ minuteOfDay: Int, on date: Date) -> Date {
        var parts = calendar.dateComponents([.year, .month, .day], from: date)
        parts.hour = minuteOfDay / 60
        parts.minute = minuteOfDay % 60
        return calendar.date(from: parts) ?? date
    }

    private func isToday(_ date: Date) -> Bool { actual && calendar.isDate(date, inSameDayAs: .now) }

    private func ago(_ date: Date) -> String? {
        guard isToday(date) else { return nil }
        let minutes = Int(Date.now.timeIntervalSince(date) / 60)
        return minutes > 0 ? "\(TrackingLabel.elapsed(minutes * 60)) ago" : nil
    }

    private func nowChips(_ draft: Binding<Date>) -> [TimeChip] {
        isToday(draft.wrappedValue) ? TimeChip.recent(calendar: calendar) { draft.wrappedValue = $0 } : []
    }
}
