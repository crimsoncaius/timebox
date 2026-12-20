import SwiftUI
import TimeboxCore

struct TaskMenuAnchor: PreferenceKey {
    static var defaultValue: Anchor<CGRect>? { nil }
    static func reduce(value: inout Anchor<CGRect>?, nextValue: () -> Anchor<CGRect>?) {
        value = value ?? nextValue()
    }
}

struct TaskMenu: View {
    let task: JSON
    let projects: [JSON]
    let anchor: Anchor<CGRect>
    @Binding var choosing: Bool
    let dismiss: () -> Void
    let toggleBlock: () -> Void
    let reopen: () -> Void
    let trash: () -> Void
    let move: (JSON, String) -> Void

    @State private var query = ""
    @State private var contentHeight: CGFloat?
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.dynamicTypeSize) private var typeSize

    static func canMove(_ task: JSON) -> Bool {
        BattleColumn.of(task) != .completed && task["parent_id"].isNull && task["recurring_template_id"].isNull
    }

    var body: some View {
        GeometryReader { proxy in
            let source = proxy[anchor]
            let below = proxy.size.height - source.maxY
            let above = below < 220 && source.minY > below
            let width = min(typeSize.isAccessibilitySize ? 360 : 272, proxy.size.width - 24)
            Color.clear.contentShape(Rectangle()).onTapGesture(perform: dismiss)
                .accessibilityHidden(true)
            ScrollView {
                VStack(spacing: 0) {
                    if choosing { projectPane } else { actions }
                }
                .padding(.vertical, 8)
                .onGeometryChange(for: CGFloat.self) { $0.size.height } action: { contentHeight = $0 }
            }
            .scrollBounceBehavior(.basedOnSize)
            .frame(width: width)
            .frame(maxHeight: contentHeight)
            .font(.timeboxBody(13.5, weight: .medium)).foregroundStyle(Color.ink)
            .buttonStyle(.plain)
            .background(Color.field)
            .clipShape(.rect(cornerRadius: 16))
            .overlay { RoundedRectangle(cornerRadius: 16).strokeBorder(Color.hairline) }
            .shadow(color: .black.opacity(0.18), radius: 8, y: 5)
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: above ? .bottomTrailing : .topTrailing)
            .padding(.horizontal, 16)
            .padding(.top, above ? 8 : max(8, source.maxY))
            .padding(.bottom, above ? max(8, proxy.size.height - source.minY) : 8)
            .accessibilityElement(children: .contain)
            .accessibilityAddTraits(.isModal)
            .accessibilityAction(.escape) { if choosing { switchPane() } else { dismiss() } }
        }
    }

    private func switchPane() {
        query = ""
        withAnimation(reduceMotion ? nil : .easeInOut(duration: 0.19)) { choosing.toggle() }
    }

    private var actions: some View {
        VStack(spacing: 0) {
            Text("TASK").font(.timeboxBody(11, weight: .medium)).foregroundStyle(Color.muted)
                .frame(maxWidth: .infinity, alignment: .leading).padding(.horizontal, 14).padding(.vertical, 6)
            if BattleColumn.of(task) == .completed {
                action("Reopen Task", icon: "tray", perform: reopen)
            } else {
                if Self.canMove(task) {
                    action("Move to project", icon: "folder", submenu: true, perform: switchPane)
                }
                if task["recurrence_kind"] != "quota_parent" {
                    action(task["is_blocked"] == true ? "Unblock task" : "Block task",
                           icon: "flag", perform: toggleBlock)
                }
            }
            Color.hairline.frame(height: 1).padding(.horizontal, 14).padding(.vertical, 5)
            action("Move to Trash", icon: "trash", destructive: true, perform: trash)
        }
        .transition(reduceMotion ? .identity : .move(edge: .leading))
    }

    private func action(_ title: String, icon: String, submenu: Bool = false,
                        destructive: Bool = false, perform: @escaping () -> Void) -> some View {
        Button {
            if !submenu { dismiss() }
            perform()
        } label: {
            HStack(spacing: 12) {
                Image(systemName: icon).font(.system(size: 16)).foregroundStyle(destructive ? Color.nowLine : Color.muted)
                    .frame(width: 32, height: 32).background(Color.card, in: Circle())
                Text(title).foregroundStyle(destructive ? Color.nowLine : Color.ink)
                Spacer(minLength: 0)
                if submenu { Image(systemName: "chevron.right").foregroundStyle(Color.muted) }
            }
            .padding(.horizontal, 14).frame(minHeight: 48).contentShape(Rectangle())
        }
    }

    private var projectPane: some View {
        let currentID = task["project_id"]
        let current = currentID.isNull ? "Admin" : projects.first { $0["id"] == currentID }?["name"].string
            ?? task["project"]["name"].string ?? "Unavailable"
        let admin: JSON = ["id": .null, "name": "Admin"]
        let others = ([admin] + projects).filter { $0["id"] != currentID }
        let searchable = others.count > 6
        let term = searchable ? query.trimmingCharacters(in: .whitespacesAndNewlines) : ""
        let matches = others.filter { term.isEmpty || ($0["name"].string ?? "").localizedCaseInsensitiveContains(term) }
        return VStack(spacing: 0) {
            Button(action: switchPane) {
                HStack(spacing: 16) {
                    Image(systemName: "arrow.backward").font(.system(size: 17)).foregroundStyle(Color.muted)
                    Text("Move to project")
                }
                .padding(.horizontal, 16).frame(maxWidth: .infinity, minHeight: 48, alignment: .leading)
                .contentShape(Rectangle())
            }
            .accessibilityLabel("Back to task actions")
            HStack(spacing: 12) {
                Image(systemName: "checkmark").frame(width: 18)
                Text(current).frame(maxWidth: .infinity, alignment: .leading)
                Text("Current").font(.timeboxBody(12))
            }
            .foregroundStyle(Color.projectInk).padding(.horizontal, 10).padding(.vertical, 8)
            .frame(minHeight: 44).background(Color.planTint, in: .rect(cornerRadius: 12))
            .padding(.horizontal, 12)
            .accessibilityElement(children: .combine).accessibilityAddTraits(.isHeader)
            if searchable {
                TextField("Find project", text: $query).textFieldStyle(.roundedBorder)
                    .padding(.horizontal, 12).padding(.vertical, 6)
            }
            if matches.isEmpty {
                Text(others.isEmpty ? "No other projects available" : "No projects found")
                    .font(.timeboxBody(12)).foregroundStyle(Color.muted).padding(16)
            }
            ForEach(matches, id: \.id) { project in
                let name = project["name"].string ?? ""
                Button {
                    dismiss()
                    move(project["id"], name)
                } label: {
                    HStack(spacing: 12) {
                        Image(systemName: project["id"].isNull ? "tray" : "folder")
                            .font(.system(size: 15)).frame(width: 18).foregroundStyle(Color.muted)
                        Text(name).font(.timeboxBody(13.5))
                    }
                    .padding(.horizontal, 22).frame(maxWidth: .infinity, minHeight: 48, alignment: .leading)
                    .contentShape(Rectangle())
                }
            }
        }
        .transition(reduceMotion ? .identity : .move(edge: .trailing))
    }
}
