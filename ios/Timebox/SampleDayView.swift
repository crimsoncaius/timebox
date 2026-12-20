#if TIMEBOX_DEV
import SwiftUI
import TimeboxCore

struct SampleDayView: View {
    @Binding var date: Date
    @Binding var scenario: DayScenario
    @Binding var dayPositions: [Date: CGFloat]
    @State private var pickingDate = false
    @State private var displayOptions = false
    @AppStorage("dayScale") private var scale = 1.0
    @Environment(\.dynamicTypeSize) private var typeSize
    private let axis = DayAxis(clock: SampleDay.clock)
    private var isToday: Bool { axis.day(date) == axis.day(SampleDay.clock.now) }

    var body: some View {
        let day = axis.day(date)
        let blocks = isToday && scenario != .empty ? SampleDay.blocks : []
        VStack(spacing: 0) {
            header
            if typeSize.isAccessibilitySize { dateNavigation } else { week }
            Color.hairline.frame(height: 1)
            if scenario == .failure {
                HStack {
                    Label("Couldn’t refresh Day", systemImage: "wifi.exclamationmark")
                    Spacer()
                    Button("Retry") { scenario = .populated }.frame(minWidth: 44, minHeight: 44)
                }
                .font(.timeboxBody(14, weight: .medium))
                .padding(.horizontal)
                .padding(.vertical, 6)
            }
            DayTimeline(blocks: blocks, day: day, scale: $scale, topHour: Binding(
                get: { dayPositions[day] ?? 8 },
                set: { dayPositions[day] = $0 }
            ))
                .id(day)
        }
        .foregroundStyle(Color.ink)
        .background(Color.paper.ignoresSafeArea())
        .sheet(isPresented: $pickingDate) {
            NavigationStack {
                DatePicker("Date", selection: $date, displayedComponents: .date)
                    .datePickerStyle(.graphical)
                    .padding(.horizontal)
                    .navigationTitle("Choose date")
                    .navigationBarTitleDisplayMode(.inline)
                    .toolbar { Button("Done") { pickingDate = false } }
            }
            .presentationDetents(typeSize.isAccessibilitySize ? [.large] : [.medium, .large])
            .presentationDragIndicator(.visible)
        }
        .sheet(isPresented: $displayOptions) {
            NavigationStack {
                Form {
                    Section("Timeline") {
                        Slider(value: $scale, in: 0.5...12, step: 0.25) {
                            Text("Zoom")
                        } minimumValueLabel: {
                            Image(systemName: "minus.magnifyingglass")
                        } maximumValueLabel: {
                            Image(systemName: "plus.magnifyingglass")
                        }
                        .accessibilityValue("\(scale.formatted(.number.precision(.fractionLength(0...2)))) times")
                        HStack {
                            Button("Reset zoom") { scale = 1 }
                            Spacer()
                            Text("\(scale.formatted(.number.precision(.fractionLength(0...2))))×")
                        }
                    }
                    Section {
                        Picker("Preview", selection: $scenario) {
                            ForEach(DayScenario.allCases, id: \.self) { Text($0.rawValue) }
                        }
                        .accessibilityIdentifier("day.preview")
                        .onChange(of: scenario) { date = SampleDay.clock.now }
                    } footer: {
                        Text("Sample times are fixed in Singapore. Changes here affect only this preview.")
                    }
                }
                .navigationTitle("Day view")
                .navigationBarTitleDisplayMode(.inline)
                .toolbar { Button("Done") { displayOptions = false } }
            }
            .presentationDetents(typeSize.isAccessibilitySize ? [.large] : [.medium, .large])
            .presentationDragIndicator(.visible)
        }
    }

    private var dayKicker: String {
        let weekday = date.formatted(Date.FormatStyle(timeZone: axis.zone).weekday(.wide))
        let today = axis.day(axis.clock.now)
        switch axis.day(date) {
        case today: return weekday + " · Today"
        case axis.shift(today, by: -1): return weekday + " · Yesterday"
        case axis.shift(today, by: 1): return weekday + " · Tomorrow"
        default: return weekday
        }
    }

    private var dayTitle: String {
        let month = date.formatted(Date.FormatStyle(timeZone: axis.zone).month(.wide))
        let year = axis.calendar.component(.year, from: date)
        let thisYear = axis.calendar.component(.year, from: axis.clock.now)
        return "\(axis.calendar.component(.day, from: date)) \(month)" + (year == thisYear ? "" : " \(year)")
    }

    private var header: some View {
        VStack(spacing: 0) {
            HStack(spacing: 6) {
                Text("Day").font(.heading(27, weight: .ultraLight)).tracking(-1.2)
                    .accessibilityAddTraits(.isHeader).accessibilityIdentifier("timebox.title")
                Spacer(minLength: 4)
                Text("Sample").font(.timeboxBody(13.5)).foregroundStyle(Color.muted)
                    .accessibilityLabel("Read-only sample day in Singapore")
                Button { displayOptions = true } label: {
                    Image(systemName: "slider.horizontal.3").font(.system(size: 19, weight: .semibold))
                        .frame(width: 48, height: 48).contentShape(Circle()).foregroundStyle(Color.muted)
                }
                .accessibilityLabel("Day view")
            }
            .padding(.leading, 20).padding(.trailing, 12).padding(.top, typeSize.isAccessibilitySize ? 0 : 10)

            HStack(spacing: 8) {
                Button { pickingDate = true } label: {
                    VStack(alignment: .leading, spacing: 1) {
                        Text(dayKicker).font(.timeboxBody(12))
                            .foregroundStyle(isToday ? Color.planned : Color.muted)
                        Text(dayTitle).font(.heading(23, weight: .ultraLight)).tracking(-1.04)
                    }
                    .lineLimit(1).minimumScaleFactor(0.72).dynamicTypeSize(...DynamicTypeSize.xxLarge)
                    .frame(minWidth: 44, minHeight: 48, alignment: .leading).contentShape(Rectangle())
                }
                .accessibilityIdentifier("day.pickDate")
                .accessibilityLabel("Choose date")
                .accessibilityValue(Text(date, format: .dateTime.weekday(.wide).month(.wide).day().year()))
                .accessibilityAdjustableAction { direction in
                    date = axis.shift(date, by: direction == .increment ? 1 : -1)
                }
                .accessibilityAction(named: "Previous week") { date = axis.shift(date, by: -7) }
                .accessibilityAction(named: "Next week") { date = axis.shift(date, by: 7) }
                Spacer(minLength: 0)
                Button { date = axis.clock.now } label: {
                    HStack(spacing: 8) {
                        Image(systemName: isToday ? "checkmark" : "arrow.uturn.backward")
                            .font(.system(size: 14, weight: .medium)).foregroundStyle(Color.planned)
                        if !typeSize.isAccessibilitySize {
                            Text(isToday ? "Today" : "Go to today").font(.timeboxBody(13.5, weight: .medium)).lineLimit(1)
                        }
                    }
                    .padding(.horizontal, 14).frame(minWidth: 44, minHeight: 42)
                    .background(isToday ? Color.planSurface : Color.clear, in: Capsule())
                    .overlay(Capsule().strokeBorder(Color.planBorder))
                    .frame(minHeight: 48).contentShape(Capsule())
                }
                .accessibilityLabel("Today")
            }
            .padding(.horizontal, 20).padding(.vertical, typeSize.isAccessibilitySize ? 1 : 12)
        }
        .buttonStyle(.plain)
    }

    private var dateNavigation: some View {
        HStack {
            Button { date = axis.shift(date, by: -1) } label: {
                Image(systemName: "chevron.left").frame(width: 44, height: 44).contentShape(Rectangle())
            }.accessibilityLabel("Previous day")
            Spacer()
            Text(date, format: .dateTime.weekday(.abbreviated).month(.abbreviated).day())
                .font(.headline).accessibilityAddTraits(.isHeader)
            Spacer()
            Button { date = axis.shift(date, by: 1) } label: {
                Image(systemName: "chevron.right").frame(width: 44, height: 44).contentShape(Rectangle())
            }.accessibilityLabel("Next day")
        }.padding(.horizontal, 12)
    }

    private var week: some View {
        HStack(spacing: 0) {
            ForEach(axis.week(date), id: \.self) { day in
                let selected = axis.day(date) == day
                let today = axis.day(axis.clock.now) == day
                Button { date = day } label: {
                    VStack(spacing: 0) {
                        Text(day, format: .dateTime.weekday(.narrow))
                            .font(.timeboxBody(10.5, weight: .medium))
                        Text(day, format: .dateTime.day())
                            .font(.timeboxBody(12, weight: selected ? .medium : .regular))
                    }
                    .foregroundStyle(selected ? Color.onAccent : today ? Color.planned : Color.muted)
                    .dynamicTypeSize(...DynamicTypeSize.xLarge)
                    .frame(maxWidth: .infinity, minHeight: 44)
                    .background(selected ? Color.planned : Color.clear, in: RoundedRectangle(cornerRadius: 12))
                    .overlay {
                        if today && !selected { RoundedRectangle(cornerRadius: 12).strokeBorder(Color.planBorder) }
                    }
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityLabel(Text(day, format: .dateTime.weekday(.wide).month(.wide).day()))
                .accessibilityIdentifier("date.\(axis.clock.dateKey(for: day))")
                .accessibilityAddTraits(selected ? .isSelected : [])
            }
        }
        .padding(.horizontal, 10).padding(.top, 4).padding(.bottom, 8)
        .gesture(DragGesture(minimumDistance: 30).onEnded { value in
            if let days = DayViewport.swipe(horizontal: value.translation.width,
                                             vertical: value.translation.height, editing: false) {
                date = axis.shift(date, by: days * 7)
            }
        })
    }
}

#Preview("Sample day") {
    PlannerShell()
}

#Preview("Empty day") {
    SampleDayView(date: .constant(SampleDay.clock.now), scenario: .constant(.empty), dayPositions: .constant([:]))
        .environment(\.calendar, SampleDay.clock.calendar)
        .environment(\.timeZone, SampleDay.clock.calendar.timeZone)
}
#endif
