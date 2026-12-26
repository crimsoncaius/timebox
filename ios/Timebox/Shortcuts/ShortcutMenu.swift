import SwiftUI

struct ShortcutMenu: View {
    @Binding var selection: Destination
    @Binding var layout: ShortcutLayout
    @Binding var presented: Bool
    var accountLabel: String?
    var assistant: (() -> Void)?
    var shortcutChanges: ShortcutChanges? = nil
    var persistShortcuts: ((Data) throws -> Void)? = nil
    @Environment(AssistantSession.self) private var session: AssistantSession?
    @Environment(VoiceCapture.self) private var voice: VoiceCapture?
    @Environment(\.dynamicTypeSize) private var textSize
    @State private var customizing = false
    @State private var directoryHeight: CGFloat?

    private var name: String { accountLabel ?? "Timebox" }
    private var rows: [Destination] { layout.pinned + layout.more + [.settings] }

    var body: some View {
        GeometryReader { proxy in
            ZStack(alignment: .bottom) {
                Color.clear.ignoresSafeArea()
                    .contentShape(Rectangle())
                    .onTapGesture { presented = false }
                    .accessibilityHidden(true)
                VStack(spacing: 10) {
                    if let shortcutChanges, let persistShortcuts {
                        ShortcutFailureFeedback(changes: shortcutChanges, persist: persistShortcuts)
                    }
                    HStack(alignment: .bottom, spacing: 12) {
                    VStack(spacing: 0) {
                        HStack(spacing: 10) {
                            Text(String(name.prefix(1)).uppercased())
                                .font(.timeboxBody(13.5, weight: .medium)).foregroundStyle(Color.onAccent)
                                .dynamicTypeSize(...DynamicTypeSize.large)
                                .frame(width: 26, height: 26).background(Color.planned, in: Circle())
                                .accessibilityHidden(true)
                            Text(name)
                                .font(.timeboxBody(13.5)).lineLimit(1).truncationMode(.middle)
                                .privacySensitive().accessibilityIdentifier("more.account")
                            Spacer(minLength: 0)
                            Button { customizing = true } label: {
                                Image(systemName: "arrow.up.arrow.down")
                                    .font(.system(size: 18, weight: .semibold))
                                    .frame(width: 48, height: 48).background(Color.highSurface, in: Circle())
                            }
                            .accessibilityLabel("Customize")
                        }
                        .padding(.leading, 12).padding(.bottom, 8)
                        Color.hairline.frame(height: 1).padding(.bottom, 6)
                        ScrollView {
                            directory.onGeometryChange(for: CGFloat.self) { $0.size.height } action: {
                                directoryHeight = $0
                            }
                        }
                        .frame(maxHeight: directoryHeight)
                        .scrollBounceBehavior(.basedOnSize)
                        .accessibilityIdentifier("more.destinations")
                    }
                    .padding(10)
                    .frame(maxWidth: textSize.isAccessibilitySize ? .infinity : 280)
                    .dockMaterial(in: RoundedRectangle(cornerRadius: 30, style: .continuous))
                    .transition(.scale(scale: 0.45, anchor: .bottom).combined(with: .opacity))
                    if let assistant, !textSize.isAccessibilitySize {
                        AssistantDockButton(sending: false) { presented = false; assistant() }
                    } else if selection == .conversation, !textSize.isAccessibilitySize, let session, let voice {
                        ConversationMic(session: session, voice: voice) { presented = false }
                    }
                }
                .buttonStyle(.plain).foregroundStyle(Color.ink)
                .padding(.horizontal, 12).padding(.bottom, 8)
                }
                .frame(width: proxy.size.width, height: proxy.size.height, alignment: .bottom)
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityAddTraits(.isModal)
        .accessibilityAction(named: "Close") { presented = false }
        .accessibilityAction(.escape) { presented = false }
        .sheet(isPresented: $customizing) { ShortcutEditor(layout: $layout) }
    }

    private var directory: some View {
        VStack(spacing: 0) {
            ForEach(rows) { destination in
                let current = selection == destination
                Button {
                    presented = false
                    selection = destination
                } label: {
                    HStack(spacing: 14) {
                        TimeboxIcon(destination, size: 22)
                        Text(destination.title).font(.timeboxBody(13.5))
                            .multilineTextAlignment(.leading)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    .padding(.horizontal, 13).padding(.vertical, 6)
                    .frame(maxWidth: .infinity, minHeight: 48, alignment: .leading)
                    .background(current ? Color.ink.opacity(0.1) : Color.clear, in: Capsule())
                    .contentShape(Rectangle())
                }
                .accessibilityAddTraits(current ? .isSelected : [])
                .accessibilityIdentifier("more.\(destination.rawValue)")
            }
        }
    }
}

struct AssistantDockButton: View {
    let sending: Bool
    let open: () -> Void

    var body: some View {
        Button(action: open) {
            Image(systemName: "mic.fill")
                .font(.system(size: 20, weight: .semibold))
                .foregroundStyle(Color.ink).frame(width: 60, height: 60)
                .dockMaterial(in: Circle()).contentShape(Circle())
                .overlay { if sending { Circle().trim(from: 0.08, to: 0.92).stroke(Color.planned, lineWidth: 2) } }
        }
        .buttonStyle(.plain)
        .accessibilityLabel("Open Assistant").accessibilityIdentifier("assistant.open")
    }
}

struct ShortcutEditor: View {
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Binding private var layout: ShortcutLayout
    @State private var draft: ShortcutLayout
    @Environment(\.dismiss) private var dismiss

    init(layout: Binding<ShortcutLayout>) {
        _layout = layout
        _draft = State(initialValue: layout.wrappedValue)
    }

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 8) {
                Button { dismiss() } label: {
                    Text("Cancel").padding(.horizontal, 12).frame(minHeight: 48).contentShape(Rectangle())
                }
                .keyboardShortcut(.cancelAction)
                .frame(maxWidth: .infinity, alignment: .leading)
                Text("Customize").font(.heading(15)).tracking(-0.15)
                    .multilineTextAlignment(.center).accessibilityAddTraits(.isHeader)
                Button {
                    layout = draft
                    dismiss()
                } label: {
                    Image(systemName: "checkmark").font(.system(size: 19, weight: .medium))
                        .foregroundStyle(Color.paper).frame(width: 48, height: 48)
                        .background(Color.ink, in: Circle())
                }
                .accessibilityLabel("Save").keyboardShortcut(.defaultAction)
                .frame(maxWidth: .infinity, alignment: .trailing)
            }
            .font(.timeboxBody(14, weight: .medium))
            .buttonStyle(.plain).padding(.vertical, 6)

            List {
                ForEach(draft.rows, id: \.self) { row in
                    switch row {
                    case .header(let group):
                        Text(group.rawValue.capitalized)
                            .font(.timeboxBody(12)).foregroundStyle(Color.muted)
                            .padding(.leading, 6).padding(.top, 16).padding(.bottom, 8)
                            .accessibilityAddTraits(.isHeader).moveDisabled(true)
                            .listRowInsets(EdgeInsets()).listRowSeparator(.hidden).listRowBackground(Color.clear)
                    case .empty:
                        Text("Drop here")
                            .font(.timeboxBody(12)).foregroundStyle(Color.muted)
                            .frame(maxWidth: .infinity, minHeight: 56).moveDisabled(true)
                            .listRowInsets(EdgeInsets()).listRowSeparator(.hidden)
                            .listRowBackground(RoundedRectangle(cornerRadius: 22).fill(Color.card))
                    case .destination(let destination):
                        let group: ShortcutLayout.Group = draft.pinned.contains(destination) ? .pinned :
                            draft.more.contains(destination) ? .more : .hidden
                        shortcut(destination, group: group)
                    }
                }
                .onMove { offsets, target in draft.drop(from: offsets, to: target) }
                Button { draft = ShortcutLayout().workoutsEnabled((draft.pinned + draft.more + draft.hidden).contains(.workouts)) } label: {
                    Text("Restore defaults").font(.timeboxBody(14, weight: .medium))
                        .padding(.horizontal, 12).frame(minHeight: 48).contentShape(Rectangle())
                }
                .buttonStyle(.plain).padding(.vertical, 4)
                .listRowInsets(EdgeInsets()).listRowSeparator(.hidden).listRowBackground(Color.clear)
            }
            .listStyle(.plain).listRowSpacing(0).listSectionSpacing(0)
            .contentMargins(.vertical, 0, for: .scrollContent)
            .scrollContentBackground(.hidden)
            .environment(\.defaultMinListRowHeight, 0)
            .environment(\.editMode, .constant(.active))
        }
        .padding(.horizontal, 16).foregroundStyle(Color.ink)
        .presentationBackground(Color.paper)
        .accessibilityAction(.escape) { dismiss() }
    }

    private func shortcut(_ destination: Destination, group: ShortcutLayout.Group) -> some View {
        let items = draft.items(group)
        let top: CGFloat = destination == items.first ? 22 : 0
        let bottom: CGFloat = destination == items.last ? 22 : 0
        return Menu {
            switch group {
            case .pinned:
                action("Unpin", destination, to: .more)
            case .more:
                action("Pin", destination, to: .pinned)
                action("Hide", destination, to: .hidden)
            case .hidden:
                action("Show", destination, to: .more)
            }
        } label: {
            HStack(spacing: 12) {
                TimeboxIcon(destination, size: 21).foregroundStyle(Color.muted)
                Text(destination.title).font(.timeboxBody(13.5)).lineSpacing(3)
                    .fixedSize(horizontal: false, vertical: true)
                    .multilineTextAlignment(.leading)
            }
            .padding(.leading, 16).padding(.vertical, 6)
            .frame(maxWidth: .infinity, minHeight: 52, alignment: .leading)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .disabled(group == .pinned && draft.more.isEmpty)
        .accessibilityIdentifier("shortcut.options.\(destination.rawValue)")
        .listRowInsets(EdgeInsets()).listRowSeparator(.hidden)
        .listRowBackground(
            UnevenRoundedRectangle(topLeadingRadius: top, bottomLeadingRadius: bottom,
                                   bottomTrailingRadius: bottom, topTrailingRadius: top)
                .fill(Color.card)
                .padding(.bottom, destination == items.last ? 0 : 1)
        )
    }

    private func action(
        _ label: String, _ destination: Destination, to group: ShortcutLayout.Group
    ) -> some View {
        Button(label) {
            withAnimation(reduceMotion ? nil : .default) { draft.move(destination, to: group) }
        }
        .accessibilityIdentifier("shortcut.\(label.lowercased()).\(destination.rawValue)")
    }
}
