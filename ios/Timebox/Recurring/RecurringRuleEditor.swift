import SwiftUI
import TimeboxCore

extension RecurringDraft {
    var unit: String { frequency == "daily" ? "day" : frequency == "weekly" ? "week" : "month" }

    var scheduleDescription: String {
        if quota { return "\(quotaCount) \(quotaCount == 1 ? "time" : "times") per \(unit)" }
        var text = interval == 1 ? "Every \(unit)" : "Every \(interval) \(unit)s"
        if weekly && !weekdays.isEmpty {
            let names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
            text += " · " + weekdays.sorted().filter { names.indices.contains($0) }.map { names[$0] }.joined(separator: ", ")
        }
        if monthly { text += " · day \(monthDay)" }
        return text
    }

    func dateRange(_ axis: DayAxis) -> String {
        func fullDate(_ date: Date) -> String {
            "\(axis.routineDate(date)) \(axis.calendar.component(.year, from: date))"
        }
        return switch ending {
        case .never: "From \(fullDate(start)) · No end date"
        case .date: "\(fullDate(start)) – \(fullDate(end))"
        case .count: "From \(fullDate(start)) · \(cycles) cycles"
        }
    }

    var planningDescription: String {
        switch destination {
        case "ready_to_plan": "Ready to Plan"
        case "planned_time": "Planned time · \(slots.count) \(slots.count == 1 ? "slot" : "slots")"
        default: "No pre-planning"
        }
    }

    var summary: String {
        if quota { return "\(quotaCount) per \(unit)" }
        if interval == 1 { return frequency.capitalized }
        return "Every \(interval) \(unit)s"
    }
}

struct RecurringRuleEditor: View {
    private enum DateTarget: String, Identifiable { case start, end; var id: String { rawValue } }
    @Binding private var saved: RecurringDraft
    @State private var draft: RecurringDraft
    @State private var discarding = false
    @State private var showingOverdueHelp = false
    @State private var dateTarget: DateTarget?
    let planningOnly: Bool
    let creating: Bool
    let axis: DayAxis
    @Environment(\.dismiss) private var dismiss
    private let weekdays = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    private var dirty: Bool { draft != saved }

    init(draft: Binding<RecurringDraft>, creating: Bool, axis: DayAxis, planningOnly: Bool = false) {
        self.planningOnly = planningOnly
        _saved = draft
        _draft = State(initialValue: draft.wrappedValue)
        self.creating = creating
        self.axis = axis
    }

    var body: some View {
        RoutineSheet(title: planningOnly ? "Pre-planning" : "Repeat",
                     action: planningOnly ? "Save" : "Set repeat",
                     enabled: problem == nil, saveIdentifier: "recurring.applyRule", cancel: {
            if dirty { discarding = true } else { dismiss() }
        }, save: {
            saved = draft
            dismiss()
        }) {
            if !planningOnly {
                modes
                Divider()
                frequencies
                Divider()
                dates
            }
            if !draft.quota && (planningOnly || saved.planned) { slots }
            Divider()
            VStack(alignment: .leading, spacing: 4) {
                Text(draft.scheduleDescription).font(.timeboxBody(13.5, weight: .medium))
                Text(draft.dateRange(axis)).font(.timeboxBody(12)).foregroundStyle(Color.muted)
            }
            if let error = problem { Text(error).foregroundStyle(Color.nowLine) }
        }
        .interactiveDismissDisabled(dirty)
        .environment(\.timeZone, axis.zone)
        .confirmationDialog("Discard repeat changes?", isPresented: $discarding, titleVisibility: .visible) {
            Button("Discard changes") { dismiss() }
            Button("Keep editing", role: .cancel) {}
        }
        .sheet(item: $dateTarget) { target in
            let startDay = CalendarDay(draft.start, clock: axis.clock)
            let todayDay = CalendarDay(axis.day(axis.clock.now), clock: axis.clock)
            TimeboxWheelDatePicker(
                kicker: target == .start ? "Start date" : "End date",
                initial: target == .start ? startDay : CalendarDay(draft.end, clock: axis.clock),
                today: todayDay,
                minimum: target == .end ? startDay : nil,
                onCancel: { dateTarget = nil },
                onConfirm: { day in
                    if target == .start { draft.start = day.start(in: axis.clock) }
                    else { draft.end = day.start(in: axis.clock) }
                    dateTarget = nil
                }
            )
        }
    }

    @ViewBuilder private var modes: some View {
        if creating {
            choice("On a schedule", subtitle: "Create tasks on particular dates", selected: !draft.quota) { draft.quota = false }
            choice("Flexible quota", subtitle: draft.quotaUnavailableReason ?? "Complete a number of sessions each period",
                   selected: draft.quota) { draft.quota = true }
                .disabled(draft.quotaUnavailableReason != nil)
        } else {
            Text(draft.quota ? "Flexible quota" : "On a schedule").font(.timeboxBody(13.5, weight: .medium))
            Text("Chosen when this routine was created.").font(.timeboxBody(12)).foregroundStyle(Color.muted)
        }
    }

    private func choice(_ label: String, subtitle: String = "", icon: String? = nil,
                        selected: Bool, choose: @escaping () -> Void) -> some View {
        let shape = RoundedRectangle(cornerRadius: 16)
        return Button(action: choose) {
            HStack(spacing: 14) {
                if let icon {
                    Image(systemName: icon).font(.system(size: 19)).foregroundStyle(Color.muted).frame(width: 23)
                }
                VStack(alignment: .leading, spacing: 4) {
                    Text(label).font(icon == nil ? .heading(15) : .timeboxBody(13.5, weight: .medium))
                    if !subtitle.isEmpty {
                        Text(subtitle).font(.timeboxBody(12)).foregroundStyle(Color.muted)
                    }
                }
                .multilineTextAlignment(.leading)
                Spacer()
                Image(systemName: selected ? "circle.inset.filled" : "circle")
                    .font(.system(size: 19)).foregroundStyle(Color.muted)
            }
            .padding(14).background(selected ? Color.selected : .card, in: shape)
            .overlay { shape.strokeBorder(selected ? Color.planned : .hairline, lineWidth: 1) }
        }
        .buttonStyle(.plain)
        .accessibilityLabel(label).accessibilityHint(subtitle)
        .accessibilityAddTraits(selected ? .isSelected : [])
    }

    @ViewBuilder private var frequencies: some View {
        Text(draft.quota ? "Count sessions per" : "Frequency").font(.timeboxBody(13.5, weight: .medium))
        ScrollView(.horizontal) {
            HStack(spacing: 8) {
                ForEach(["daily", "weekly", "monthly"], id: \.self) { name in
                    chip(name.capitalized, selected: draft.frequency == name) { draft.frequency = name }
                }
            }
        }
        .scrollIndicators(.hidden)
        if draft.quota {
            Stepper("Times per \(draft.unit) · \(draft.quotaCount)", value: $draft.quotaCount, in: 1...100)
            Text("Each period starts fresh. Extra sessions and shortfalls stay in their original period.")
                .font(.timeboxBody(12)).foregroundStyle(Color.muted)
        } else {
            Stepper("Repeat every (\(draft.unit)s) · \(draft.interval)", value: $draft.interval, in: 1...365)
            if draft.weekly {
                Text("Weekdays").font(.timeboxBody(12)).foregroundStyle(Color.muted)
                ScrollView(.horizontal) {
                    HStack(spacing: 6) {
                        ForEach(weekdays.indices, id: \.self) { day in
                            chip(String(weekdays[day].prefix(1)), selected: draft.weekdays.contains(day)) {
                                if draft.weekdays.contains(day) { draft.weekdays.remove(day) }
                                else { draft.weekdays.insert(day) }
                            }
                            .accessibilityLabel(weekdays[day])
                        }
                    }
                }
                .scrollIndicators(.hidden)
            } else if draft.monthly {
                Stepper("Day of month · \(draft.monthDay)", value: $draft.monthDay, in: 1...31)
            }
        }
    }

    private func chip(_ name: String, selected: Bool, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(name).font(.timeboxBody(12.5))
                .foregroundStyle(selected ? Color.onSelected : .ink)
                .padding(.horizontal, 14).padding(.vertical, 9)
                .frame(minHeight: 36)
                .background(selected ? Color.selected : .clear, in: Capsule())
                .overlay(Capsule().strokeBorder(selected ? Color.outlineVariant : .hairline))
                .frame(minWidth: 44, minHeight: 44).contentShape(Rectangle())
        }
        .buttonStyle(.plain).accessibilityAddTraits(selected ? .isSelected : [])
    }

    private func fullDate(_ date: Date) -> String {
        "\(axis.routineDate(date)) \(axis.calendar.component(.year, from: date))"
    }

    private func dateRow(_ label: String, value: String, identifier: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            HStack(spacing: 12) {
                VStack(alignment: .leading, spacing: 4) {
                    Text(label).font(.timeboxBody(13.5, weight: .medium)).foregroundStyle(Color.muted)
                    Text(value).font(.timeboxBody(13.5)).foregroundStyle(Color.ink)
                }
                Spacer(minLength: 8)
                Text("Change").font(.timeboxBody(13.5, weight: .medium)).foregroundStyle(Color.planned)
            }
            .padding(16)
            .frame(maxWidth: .infinity, minHeight: 64, alignment: .leading)
            .background(Color.card, in: RoundedRectangle(cornerRadius: 14))
        }
        .buttonStyle(.plain)
        .accessibilityLabel(label).accessibilityValue(value)
        .accessibilityIdentifier(identifier)
    }

    @ViewBuilder private var dates: some View {
        dateRow("Starts", value: fullDate(draft.start), identifier: "recurring.startDate") { dateTarget = .start }
        Text("Ends").font(.timeboxBody(13.5, weight: .medium))
        ScrollView(.horizontal) {
            HStack(spacing: 8) {
                ForEach(RecurringDraft.Ending.allCases, id: \.self) { end in
                    chip(end == .date ? "On date" : end.rawValue, selected: draft.ending == end) { draft.ending = end }
                }
            }
        }
        .scrollIndicators(.hidden)
        if draft.ending == .date {
            dateRow("End date", value: fullDate(draft.end), identifier: "recurring.endDate") { dateTarget = .end }
        } else if draft.ending == .count {
            Stepper("Cycles · \(draft.cycles)", value: $draft.cycles, in: 1...10_000)
        }
        if !draft.quota {
            HStack(spacing: 0) {
                Text("Keep unfinished occurrences overdue")
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .accessibilityHidden(true)
                Button { showingOverdueHelp = true } label: {
                    Image(systemName: "info.circle").font(.system(size: 18)).foregroundStyle(Color.muted)
                        .frame(width: 44, height: 44).contentShape(Circle())
                }
                .accessibilityLabel("About unfinished occurrences")
                .popover(isPresented: $showingOverdueHelp) {
                    Text("After each period, unfinished tasks leave current work unless you keep them overdue or link them to a future Planned Block.")
                        .font(.timeboxBody(13.5)).padding(16).frame(maxWidth: 300)
                        .presentationCompactAdaptation(.popover)
                }
                Toggle("Keep unfinished occurrences overdue", isOn: $draft.keepOverdue).labelsHidden()
            }
        }
    }

    private var problem: String? {
        do { try draft.validateSchedule(); return nil } catch { return DayIssue.explain(error) }
    }

    @ViewBuilder private var slots: some View {
        if !planningOnly {
            Divider()
            Text("Pre-planning").font(.timeboxBody(13.5, weight: .medium))
            if draft.planned {
                Text("Check the planned slots when changing the schedule.")
                    .font(.timeboxBody(12)).foregroundStyle(Color.muted)
            }
        }
        VStack(spacing: 10) {
            choice("No pre-planning", icon: "minus.circle", selected: draft.destination == "none") {
                draft.destination = "none"
            }
            choice("Ready to Plan", icon: "text.badge.plus", selected: draft.destination == "ready_to_plan") {
                draft.destination = "ready_to_plan"
            }
            choice("Planned time", icon: "clock", selected: draft.planned) {
                draft.destination = "planned_time"
            }
        }
        if draft.planned {
            ForEach($draft.slots) { $slot in
                VStack(spacing: 12) {
                    HStack {
                        Image(systemName: "clock").foregroundStyle(Color.muted)
                        if draft.weekly {
                            Picker("Weekday", selection: $slot.weekday) {
                                ForEach(weekdays.indices, id: \.self) { day in
                                    Text(weekdays[day]).tag(day).disabled(!draft.weekdays.contains(day))
                                }
                            }
                        } else {
                            Text("Each occurrence").font(.timeboxBody(12)).foregroundStyle(Color.muted)
                        }
                        Spacer()
                        if draft.slots.count > 1 {
                            Button("Remove slot", systemImage: "xmark", role: .destructive) {
                                let id = slot.id
                                draft.slots.removeAll { $0.id == id }
                            }.labelStyle(.iconOnly).frame(width: 44, height: 44)
                        }
                    }
                    minute("Start", value: $slot.start)
                    minute("End", value: $slot.end, allowMidnight: true)
                }
                .padding(18).background(Color.selected.opacity(0.45), in: RoundedRectangle(cornerRadius: 20))
            }
            Button("Add another time", systemImage: "plus") { draft.addSlot() }
                .frame(minHeight: 44)
            Text("Use 24:00 for the end of the day. Occupied slots can be reviewed after saving.")
                .font(.timeboxBody(12)).foregroundStyle(Color.muted)
        }
    }

    // The server defines slots as wall minutes. Keep the picker independent of DST transitions.
    private func minute(_ label: String, value: Binding<Int>, allowMidnight: Bool = false) -> some View {
        let day = Date(timeIntervalSince1970: 0)
        let at = Binding<Date>(
            get: { day.addingTimeInterval(Double(value.wrappedValue) * 60) },
            set: { date in
                let minute = (Int(date.timeIntervalSince1970 / 60) % 1440 + 1440) % 1440
                value.wrappedValue = allowMidnight && minute == 0 ? 1440 : minute
            }
        )
        return HStack {
            DatePicker(label, selection: at, displayedComponents: .hourAndMinute)
                .environment(\.timeZone, TimeZone(secondsFromGMT: 0)!)
            if allowMidnight && value.wrappedValue == 1440 { Text("24:00").font(.footnote).foregroundStyle(Color.muted) }
        }
    }
}
