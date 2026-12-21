import SwiftUI
import TimeboxCore

/// Editorial wheel date picker sheet, matching Android's `WheelDatePicker` and `TimeboxTimePicker`:
/// neutral kicker, weekday title with year and relative distance, quick-jump presets, Day / Month / Year
/// wheels, inline validation when before `minimum`, and a pinned footer that names the result or why it
/// cannot be set. Scrolling never commits; Set does, and Cancel or swipe leaves the caller unchanged.
struct TimeboxWheelDatePicker: View {
    let kicker: String
    let today: CalendarDay
    let minimum: CalendarDay?
    let onCancel: () -> Void
    let onConfirm: (CalendarDay) -> Void

    @State private var selected: CalendarDay
    @State private var contentHeight: CGFloat?

    private let years: [Int]
    private let presets: [DatePick]
    private let shortMonths: [String]

    init(
        kicker: String,
        initial: CalendarDay,
        today: CalendarDay,
        minimum: CalendarDay? = nil,
        onCancel: @escaping () -> Void,
        onConfirm: @escaping (CalendarDay) -> Void
    ) {
        self.kicker = kicker
        self.today = today
        self.minimum = minimum
        self.onCancel = onCancel
        self.onConfirm = onConfirm
        _selected = State(initialValue: initial)
        self.years = Array(WheelDatePicking.yearRange(initial: initial, today: today, minimum: minimum))
        self.presets = WheelDatePicking.presets(today: today, minimum: minimum)
        self.shortMonths = WheelDatePicking.shortMonths()
    }

    private var valid: Bool { WheelDatePicking.isValid(selected, minimum: minimum) }

    var body: some View {
        VStack(spacing: 0) {
            ScrollView {
                VStack(alignment: .leading, spacing: 0) {
                    header
                    chipRow.padding(.top, 14)
                    wheels.padding(.top, 14)
                    axisLabels.padding(.top, 6)
                    if !valid, let minimum {
                        errorRow(minimum: minimum).padding(.top, 10)
                    }
                }
                .padding(.horizontal, 22).padding(.top, 22).padding(.bottom, 12)
                .onGeometryChange(for: CGFloat.self) { $0.size.height } action: { contentHeight = $0 }
            }
            .scrollBounceBehavior(.basedOnSize)
            .accessibilityIdentifier("wheelDatePicker")
            footer
        }
        .background(Color.field)
        .presentationDetents([.height(sheetHeight), .large])
        .presentationDragIndicator(.visible)
        .presentationBackground(Color.field)
        .presentationCornerRadius(24)
    }

    private var sheetHeight: CGFloat {
        let footerHeight: CGFloat = 77
        if let contentHeight { return contentHeight + footerHeight + 8 }
        return 468
    }

    private var header: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 7) {
                Circle().fill(Color.outline).frame(width: 7, height: 7)
                Text(kicker.uppercased())
                    .font(.timeboxBody(11.5, weight: .semibold)).tracking(1.6)
                    .foregroundStyle(Color.muted).lineLimit(1)
            }
            HStack(alignment: .lastTextBaseline) {
                Text(WheelDatePicking.titleLabel(selected))
                    .font(.heading(36, weight: .ultraLight)).monospacedDigit().foregroundStyle(Color.ink)
                    .lineLimit(1).minimumScaleFactor(0.75)
                    .accessibilityAddTraits(.isHeader)
                    .accessibilityLabel(WheelDatePicking.spokenLabel(selected))
                    .accessibilityIdentifier("wheelDatePicker.value")
                Spacer(minLength: 8)
                Text("\(String(selected.year)) · \(WheelDatePicking.relativeLabel(selected, today: today))")
                    .font(.timeboxBody(12)).monospacedDigit().foregroundStyle(Color.muted).lineLimit(1)
                    .accessibilityIdentifier("wheelDatePicker.meta")
            }
        }
    }

    private var chipRow: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 6) {
                ForEach(presets, id: \.self) { preset in
                    let on = preset.day == selected
                    Button {
                        selected = preset.day
                    } label: {
                        Text(preset.label).font(.timeboxBody(12, weight: .medium)).monospacedDigit()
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
        let monthLength = CalendarMonth(selected).length
        let ink = valid ? Color.ink : Color.nowLine
        return GeometryReader { geo in
            let total = geo.size.width
            let dayWidth = total * (1.0 / 3.45)
            let monthWidth = total * (1.25 / 3.45)
            let yearWidth = max(0, total - dayWidth - monthWidth)
            HStack(spacing: 0) {
                Picker("Day", selection: Binding(
                    get: { selected.day },
                    set: { selected = WheelDatePicking.withDay(selected, day: $0) }
                )) {
                    ForEach(1...monthLength, id: \.self) { day in
                        Text(String(format: "%02d", day))
                            .font(.heading(24)).monospacedDigit()
                            .foregroundStyle(ink)
                            .tag(day)
                    }
                }
                .pickerStyle(.wheel)
                .frame(width: dayWidth, height: 200).clipped()
                .id(monthLength)
                .accessibilityIdentifier("wheelDatePicker.day")

                Picker("Month", selection: Binding(
                    get: { selected.month },
                    set: { selected = WheelDatePicking.withMonth(selected, month: $0) }
                )) {
                    ForEach(1...12, id: \.self) { month in
                        Text(shortMonths[month - 1])
                            .font(.heading(24))
                            .foregroundStyle(ink)
                            .tag(month)
                    }
                }
                .pickerStyle(.wheel)
                .frame(width: monthWidth, height: 200).clipped()
                .accessibilityIdentifier("wheelDatePicker.month")

                Picker("Year", selection: Binding(
                    get: { selected.year },
                    set: { selected = WheelDatePicking.withYear(selected, year: $0) }
                )) {
                    ForEach(years, id: \.self) { year in
                        Text(String(year))
                            .font(.heading(24)).monospacedDigit()
                            .foregroundStyle(ink)
                            .tag(year)
                    }
                }
                .pickerStyle(.wheel)
                .frame(width: yearWidth, height: 200).clipped()
                .accessibilityIdentifier("wheelDatePicker.year")
            }
        }
        .frame(height: 200)
    }

    private var axisLabels: some View {
        GeometryReader { geo in
            let total = geo.size.width
            let dayWidth = total * (1.0 / 3.45)
            let monthWidth = total * (1.25 / 3.45)
            let yearWidth = max(0, total - dayWidth - monthWidth)
            HStack(spacing: 0) {
                Text("DAY").frame(width: dayWidth)
                Text("MONTH").frame(width: monthWidth)
                Text("YEAR").frame(width: yearWidth)
            }
            .font(.timeboxBody(10.5, weight: .semibold)).tracking(0.95)
            .foregroundStyle(Color.muted)
        }
        .frame(height: 16)
        .accessibilityHidden(true)
    }

    private func errorRow(minimum: CalendarDay) -> some View {
        HStack(alignment: .top, spacing: 7) {
            Text("!")
                .font(.timeboxBody(10, weight: .semibold))
                .foregroundStyle(Color.nowLine)
                .frame(width: 15, height: 15)
                .overlay(Circle().strokeBorder(Color.nowLine, lineWidth: 1.3))
                .padding(.top, 1)
                .accessibilityHidden(true)
            Text(WheelDatePicking.invalidErrorLabel(minimum: minimum))
                .font(.timeboxBody(12))
                .foregroundStyle(Color.nowLine)
        }
        .accessibilityIdentifier("wheelDatePicker.error")
    }

    private var footer: some View {
        VStack(spacing: 0) {
            Rectangle().fill(Color.hairline).frame(height: 1)
            HStack(spacing: 10) {
                Button("Cancel", action: onCancel)
                    .font(.timeboxBody(14.5, weight: .medium)).foregroundStyle(Color.muted)
                    .frame(minWidth: 48, minHeight: 48).padding(.horizontal, 12)
                    .accessibilityIdentifier("wheelDatePicker.cancel")
                let disabledReason = (!valid && minimum != nil)
                    ? WheelDatePicking.invalidButtonLabel(selected: selected, minimum: minimum!)
                    : nil
                Button { onConfirm(selected) } label: {
                    Text(disabledReason ?? "Set \(WheelDatePicking.actionDateLabel(selected))")
                        .font(.timeboxBody(14.5, weight: .semibold)).monospacedDigit()
                        .multilineTextAlignment(.center)
                        .foregroundStyle(disabledReason == nil ? Color.onAccent : Color.disabledContent)
                        .frame(maxWidth: .infinity, minHeight: 48).padding(.horizontal, 12)
                        .background(Capsule().fill(disabledReason == nil ? Color.planned : Color.disabledContainer))
                }
                .buttonStyle(.plain)
                .disabled(disabledReason != nil)
                .accessibilityIdentifier("wheelDatePicker.confirm")
            }
            .padding(.horizontal, 22).padding(.top, 12).padding(.bottom, 16)
        }
    }
}
