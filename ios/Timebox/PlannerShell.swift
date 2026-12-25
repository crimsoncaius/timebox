import SwiftUI
#if TIMEBOX_DEV

struct PlannerShell: View {
    @AppStorage("lastDestination") private var selection = Destination.day
    @AppStorage("shortcuts") private var savedLayout = Data()
    @AppStorage("appearance") private var appearance = Appearance.system
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var appActivity = AppActivitySelection()
    @State private var showingMore = false
    @State private var editingShortcuts = false
    @State private var shortcutChanges = ShortcutChanges()
    @State private var date = SampleDay.clock.now
    @State private var scenario = DayScenario.populated
    @State private var dayPositions: [Date: CGFloat] = [:]

    private var layout: Binding<ShortcutLayout> {
        Binding {
            (try? JSONDecoder().decode(ShortcutLayout.self, from: savedLayout)) ?? ShortcutLayout()
        } set: { updated in
            shortcutChanges.update(updated) { savedLayout = $0 }
        }
    }

    var body: some View {
        NavigationStack {
            destination
                .safeAreaInset(edge: .bottom) {
                    ShortcutBar(selection: $selection, pinned: layout.wrappedValue.pinned) {
                        showingMore = true
                    }
                }
        }
        .tint(.planned)
        .allowsHitTesting(!showingMore)
        .accessibilityHidden(showingMore)
        .overlay {
            if showingMore {
                ShortcutMenu(selection: $selection, layout: layout, presented: $showingMore,
                             shortcutChanges: shortcutChanges,
                             persistShortcuts: { savedLayout = $0 })
            }
        }
        .overlay(alignment: .bottom) {
            if !showingMore {
                ShortcutFailureFeedback(changes: shortcutChanges) { savedLayout = $0 }
                    .padding(.bottom, 84)
            }
        }
        .transientFeedbackAutoDismiss(
            id: shortcutChanges.failureID,
            duration: .seconds(10),
            onExpire: { shortcutChanges.dismissFailure() }
        )
        .animation(reduceMotion ? nil : .easeInOut(duration: 0.22), value: showingMore)
        .sheet(isPresented: $editingShortcuts) { ShortcutEditor(layout: layout) }
        .preferredColorScheme(appearance.scheme)
        .environment(\.calendar, SampleDay.clock.calendar)
        .environment(\.timeZone, SampleDay.clock.calendar.timeZone)
    }

    @ViewBuilder private var destination: some View {
        switch selection {
        case .day:
            SampleDayView(date: $date, scenario: $scenario, dayPositions: $dayPositions)
        case .appActivity:
            AppActivityView(clock: SampleDay.clock, tracking: nil, selection: $appActivity) {
                editingShortcuts = true
            }
            .environment(\.openPlannerDay, DayNavigation { target in date = target; selection = .day })
        case .settings:
            Form {
                Section("Appearance") {
                    Picker("Theme", selection: $appearance) {
                        ForEach(Appearance.allCases, id: \.self) { Text($0.rawValue) }
                    }
                    .accessibilityIdentifier("settings.theme")
                    Button("Customize shortcuts") { editingShortcuts = true }
                }
                Section {
                    Picker("Day preview", selection: $scenario) {
                        ForEach(DayScenario.allCases, id: \.self) { Text($0.rawValue) }
                    }
                    .onChange(of: scenario) { date = SampleDay.clock.now }
                    LabeledContent("Reporting Time Zone", value: "Singapore")
                } header: {
                    Text("Timebox Dev")
                } footer: {
                    Text("This preview uses sample data. Your Timebox account is not connected.")
                }
            }
            .navigationTitle("Settings")
        case .calendar:
            VStack {
                DatePicker("Date", selection: $date, displayedComponents: .date)
                    .datePickerStyle(.graphical)
                Button("Open in Day") { selection = .day }
                    .buttonStyle(.borderedProminent)
                Spacer()
            }
            .padding(.horizontal)
            .navigationTitle("Calendar")
        default:
            ContentUnavailableView {
                Label(selection.title, systemImage: selection.icon)
            } description: {
                Text("This screen is not available in the iPhone preview yet.")
            } actions: {
                Button("Open Day") { selection = .day }
            }
        }
    }
}

#endif

struct ShortcutBar: View {
    @Binding var selection: Destination
    let pinned: [Destination]
    let showMore: () -> Void
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        HStack(spacing: 0) {
            ForEach(pinned) { item in
                shortcut(item, more: false) {
                    guard selection != item else { return }
                    withAnimation(reduceMotion ? nil : .timingCurve(0.4, 0, 0.2, 1, duration: 0.25)) {
                        selection = item
                    }
                }
            }
            shortcut(pinned.contains(selection) ? nil : selection, more: true, action: showMore)
        }
        .buttonStyle(.plain)
        .padding(6)
        .dockMaterial(in: Capsule())
        .padding(.bottom, 8)
    }

    private func shortcut(_ item: Destination?, more: Bool, action: @escaping () -> Void) -> some View {
        let selected = item == selection
        return Button(action: action) {
            HStack(spacing: 3) {
                if let item { TimeboxIcon(item).accessibilityHidden(true) }
                if more {
                    Image(systemName: "chevron.up.chevron.down").accessibilityHidden(true)
                        .font(.system(size: item == nil ? 17 : 10, weight: .semibold)).opacity(item == nil ? 1 : 0.65)
                }
            }
            .foregroundStyle(selected ? Color.onSelected : Color.ink)
            .frame(minWidth: 44, maxWidth: 60, minHeight: 48, maxHeight: 48)
            .background(selected ? Color.selected : Color.clear, in: Capsule())
            .contentShape(Capsule())
        }
        .accessibilityLabel(more ? "More" : item?.title ?? "")
        .accessibilityIdentifier("shortcut." + (more ? "more" : item?.rawValue ?? ""))
        .accessibilityValue(more ? item?.title ?? "" : "")
        .accessibilityAddTraits(selected ? .isSelected : [])
    }
}

extension View {
    func dockMaterial<S: InsettableShape>(in shape: S) -> some View {
        background {
            shape.fill(.regularMaterial)
                .overlay(shape.fill(Color.card.opacity(0.78)))
                .shadow(color: .black.opacity(0.14), radius: 6, y: 5)
        }
        .overlay(shape.strokeBorder(Color.hairline, lineWidth: 1))
    }
}
