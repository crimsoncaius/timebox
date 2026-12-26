import SwiftUI
import TimeboxCore

extension CalendarDay {
    /// Format the civil day even in zones that skipped it altogether.
    func label(_ pattern: String) -> String {
        let utc = ReportingClock(timeZone: .gmt)
        return InsightDates(utc).label(start(in: utc), pattern)
    }
}

/// Timebox's calendar date picker, matching Android's `TimeboxDatePickerSheet`: the chosen date
/// as the title, quick picks, and a Monday-first month grid on the Reporting Time Zone. Today
/// carries an accent ring and the chosen day the accent fill; days outside `minDay...maxDay`
/// cannot be chosen. Tap the month name to jump by month and year; swipe the grid or use the
/// arrows to page. Nothing is saved until "Set".
struct TimeboxDatePickerSheet: View {
    let kicker: String
    let onConfirm: (CalendarDay) -> Void
    private let onClose: (() -> Void)?
    var minDay: CalendarDay?
    var maxDay: CalendarDay?
    var picks: [DatePick]?
    @Environment(\.dismiss) private var dismiss
    @State private var selected: CalendarDay
    @State private var month: CalendarMonth
    @State private var choosingMonth = false
    @State private var contentHeight: CGFloat = 560
    private let today: CalendarDay

    init(kicker: String, initial: Date, clock: ReportingClock, minDay: CalendarDay? = nil, maxDay: CalendarDay? = nil,
         picks: [DatePick]? = nil, onConfirm: @escaping (CalendarDay) -> Void) {
        self.init(kicker: kicker, initial: CalendarDay(initial, clock: clock), clock: clock,
                  minDay: minDay, maxDay: maxDay, picks: picks, onConfirm: onConfirm)
    }

    init(kicker: String, initial: CalendarDay, clock: ReportingClock, minDay: CalendarDay? = nil, maxDay: CalendarDay? = nil,
         picks: [DatePick]? = nil, onClose: (() -> Void)? = nil, onConfirm: @escaping (CalendarDay) -> Void) {
        self.onClose = onClose
        self.kicker = kicker
        self.minDay = minDay
        self.maxDay = maxDay
        self.picks = picks
        self.onConfirm = onConfirm
        let start = DatePickerCalendar.clamp(initial, min: minDay, max: maxDay)
        today = CalendarDay(clock.now, clock: clock)
        _selected = State(initialValue: start)
        _month = State(initialValue: CalendarMonth(start))
    }

    private func close() {
        if let onClose { onClose() } else { dismiss() }
    }

    private static let weekdays = ["MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"]

    var body: some View {
        VStack(spacing: 0) {
            ScrollView {
                VStack(alignment: .leading, spacing: 0) {
                    Text(kicker.uppercased()).font(.heading(11, weight: .medium)).tracking(2.2)
                        .foregroundStyle(Color.muted)
                    Text(selected.label("EEEE d MMMM")).font(.heading(27, weight: .ultraLight)).tracking(-1.2)
                        .foregroundStyle(Color.ink).padding(.top, 6).minimumScaleFactor(0.7).lineLimit(1)
                        .accessibilityAddTraits(.isHeader)
                        .accessibilityLabel(selected.label("EEEE d MMMM yyyy"))
                        .accessibilityIdentifier("datePicker.title")
                    Text("\(String(selected.year)) · \(DatePickerCalendar.relativeLabel(selected, today: today))")
                        .font(.timeboxBody(12)).foregroundStyle(Color.muted).padding(.top, 4)
                    quickPicks.padding(.top, 14)
                    monthBar.padding(.top, 14)
                    if choosingMonth { monthChooser } else { grid }
                }
                .padding(.horizontal, 22).padding(.top, 24).padding(.bottom, 8)
                .onGeometryChange(for: CGFloat.self) { $0.size.height } action: { contentHeight = $0 }
            }
            .scrollBounceBehavior(.basedOnSize)
            Color.hairline.frame(height: 1)
            HStack(spacing: 10) {
                Button("Cancel") { close() }
                    .font(.timeboxBody(14, weight: .medium)).foregroundStyle(Color.muted)
                    .padding(.horizontal, 12).frame(minWidth: 48, minHeight: 48)
                    .accessibilityIdentifier("datePicker.cancel")
                Button("Set \(selected.label("d MMM"))") {
                    onConfirm(selected)
                    close()
                }
                .buttonStyle(TimeboxPrimaryButton(fullWidth: true))
                .accessibilityIdentifier("datePicker.set")
            }
            .padding(.horizontal, 22).padding(.top, 12).padding(.bottom, 16)
        }
        .foregroundStyle(Color.ink)
        .presentationDetents([.height(contentHeight + 77), .large])
        .presentationDragIndicator(.visible)
        .presentationBackground(Color.field)
        .presentationCornerRadius(24)
    }

    @ViewBuilder private var quickPicks: some View {
        let usable = (picks ?? DatePickerCalendar.upcomingPicks(today: today))
            .filter { DatePickerCalendar.allowed($0.day, min: minDay, max: maxDay) }
        if !usable.isEmpty {
            HStack(spacing: 8) {
                ForEach(usable, id: \.self) { pick in
                    let on = pick.day == selected
                    Button { choose(pick.day) } label: {
                        Text(pick.label).font(.timeboxBody(12.5)).lineLimit(1)
                            .foregroundStyle(on ? Color.onSelected : .ink)
                            .padding(.horizontal, 14).frame(minHeight: 36)
                            .background(on ? Color.selected : .clear, in: Capsule())
                            .overlay(Capsule().strokeBorder(on ? Color.outlineVariant : .hairline))
                    }
                    .buttonStyle(.plain)
                    .accessibilityAddTraits(on ? .isSelected : [])
                }
            }
        }
    }

    private var monthBar: some View {
        HStack(spacing: 0) {
            Button { choosingMonth.toggle() } label: {
                HStack(spacing: 4) {
                    Text(month.first.label("MMMM")).foregroundStyle(Color.ink)
                    Text(String(month.year)).foregroundStyle(Color.muted)
                    Image(systemName: choosingMonth ? "chevron.up" : "chevron.down").font(.system(size: 12, weight: .medium))
                        .foregroundStyle(Color.muted)
                }
                .font(.heading(19, weight: .light)).frame(minHeight: 44).contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityHint(choosingMonth ? "Shows the days" : "Choose month and year")
            .accessibilityIdentifier("datePicker.month")
            Spacer()
            let step = choosingMonth ? 12 : 1
            let back = choosingMonth ? CalendarMonth(year: month.year - 1, month: 12) : month.adding(months: -1)
            let forward = choosingMonth ? CalendarMonth(year: month.year + 1, month: 1) : month.adding(months: 1)
            arrow("chevron.left", choosingMonth ? "Previous year" : "Previous month",
                  enabled: DatePickerCalendar.allowed(back, min: minDay, max: maxDay)) { month = month.adding(months: -step) }
            arrow("chevron.right", choosingMonth ? "Next year" : "Next month",
                  enabled: DatePickerCalendar.allowed(forward, min: minDay, max: maxDay)) { month = month.adding(months: step) }
        }
    }

    private func arrow(_ symbol: String, _ label: String, enabled: Bool, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Image(systemName: symbol).font(.system(size: 16, weight: .medium))
                .foregroundStyle(enabled ? Color.muted : .outlineVariant).frame(width: 44, height: 44)
        }
        .buttonStyle(.plain).disabled(!enabled).accessibilityLabel(label)
    }

    private var grid: some View {
        VStack(spacing: 2) {
            HStack(spacing: 2) {
                ForEach(Array(Self.weekdays.enumerated()), id: \.offset) { index, day in
                    Text(day).font(.timeboxBody(9.5, weight: .semibold)).tracking(1.3)
                        .foregroundStyle(index >= 5 ? Color.outline : .muted).frame(maxWidth: .infinity)
                }
            }
            .padding(.top, 6).padding(.bottom, 4).accessibilityHidden(true)
            ForEach(Array(DatePickerCalendar.weeks(month).enumerated()), id: \.offset) { _, week in
                HStack(spacing: 2) {
                    ForEach(0..<7, id: \.self) { column in
                        if let day = week[column] { dayCell(day, weekend: column >= 5) }
                        else { Color.clear.frame(maxWidth: .infinity, minHeight: 44, maxHeight: 44) }
                    }
                }
            }
        }
        .frame(minHeight: 276, alignment: .top)
        .contentShape(Rectangle())
        .gesture(DragGesture(minimumDistance: 24).onEnded { value in
            let forward = value.translation.width < -60
            guard abs(value.translation.width) > 60, abs(value.translation.width) > abs(value.translation.height) else { return }
            let next = month.adding(months: forward ? 1 : -1)
            if DatePickerCalendar.allowed(next, min: minDay, max: maxDay) { month = next }
        })
    }

    private func dayCell(_ day: CalendarDay, weekend: Bool) -> some View {
        let on = day == selected
        let isToday = day == today
        let enabled = DatePickerCalendar.allowed(day, min: minDay, max: maxDay)
        let ink: Color = on ? .onAccent : !enabled ? Color.muted.opacity(0.4) : isToday ? .planned : weekend ? .muted : .ink
        let shape = RoundedRectangle(cornerRadius: 10)
        return Button { choose(day) } label: {
            Text(String(day.day)).font(.timeboxBody(14, weight: on || isToday ? .semibold : .medium)).monospacedDigit()
                .strikethrough(!enabled).foregroundStyle(ink)
                .frame(maxWidth: .infinity, minHeight: 44, maxHeight: 44)
                .background(on ? Color.planned : .clear, in: shape)
                .overlay { if isToday { shape.strokeBorder(Color.planned, lineWidth: 1.5) } }
                .overlay { if isToday && on { shape.inset(by: 1.5).strokeBorder(Color.onAccent, lineWidth: 2) } }
                .contentShape(shape)
        }
        .buttonStyle(.plain)
        .disabled(!enabled)
        .accessibilityLabel(day.label("EEEE d MMMM yyyy") + (isToday ? ", today" : ""))
        .accessibilityAddTraits(on ? .isSelected : [])
        .accessibilityIdentifier("datePicker.day.\(day.year)-\(day.month)-\(day.day)")
    }

    private var monthChooser: some View {
        LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 8), count: 3), spacing: 8) {
            ForEach(1...12, id: \.self) { value in
                let candidate = CalendarMonth(year: month.year, month: value)
                let on = CalendarMonth(selected) == candidate
                let current = CalendarMonth(today) == candidate
                let enabled = DatePickerCalendar.allowed(candidate, min: minDay, max: maxDay)
                Button {
                    month = candidate
                    choosingMonth = false
                } label: {
                    Text(candidate.first.label("MMM")).font(.timeboxBody(13.5, weight: .medium))
                        .foregroundStyle(on ? Color.onAccent : !enabled ? Color.disabledContent.opacity(0.5) : current ? .planned : .ink)
                        .frame(maxWidth: .infinity, minHeight: 48)
                        .background(on ? Color.planned : .clear, in: Capsule())
                        .overlay(Capsule().strokeBorder(current && !on ? Color.planned : .hairline))
                }
                .buttonStyle(.plain).disabled(!enabled)
                .accessibilityLabel("\(candidate.first.label("MMMM")) \(String(candidate.year))")
                .accessibilityAddTraits(on ? .isSelected : [])
            }
        }
        .padding(.top, 8).frame(minHeight: 276, alignment: .top)
    }

    private func choose(_ day: CalendarDay) {
        selected = day
        month = CalendarMonth(day)
    }
}
