import SwiftUI
import TimeboxCore
import UserNotifications

struct AssistantTap: Equatable, Sendable {
    let binding: String
    let id: String
    let version: Int
    let action: String

    func matches(_ row: PlannerNotice?, binding current: String) -> Bool {
        guard let row, row.id == id, binding == current, row.unread, row.value["version"].int == version else { return false }
        return ["undo", "retry", "reply"].contains(action) && row.actions.contains(action)
    }
}

func acceptAlert(_ data: JSON, binding: String, enabled: Bool, revision: Int, visible: Bool) -> Bool {
    enabled && !binding.isEmpty && binding == data["binding"].string &&
        (data["withdraw"] == true || (!visible && (data["revision"].int ?? -1) >= revision))
}

@MainActor @Observable
final class AssistantDelivery {
    static let shared = AssistantDelivery()
    private let store = UserDefaults.standard
    private var owner: String? { store.string(forKey: "delivery.owner") }
    var binding: String { store.string(forKey: "delivery.binding") ?? "" }
    var installation: String {
        if let key = store.string(forKey: "delivery.installation") { return key }
        let key = UUID().uuidString.lowercased()
        store.set(key, forKey: "delivery.installation")
        return key
    }
    private let centre = UNUserNotificationCenter.current()
    private weak var assistant: AssistantSession?
    var options: JSON = .null
    var mode = "summary"
    var subscribed = false
    var available = false
    var blocked = false
    var issue: String?
    var pending: AssistantTap?
    private var wantsAlerts: Bool {
        get { store.bool(forKey: "delivery.enabled") }
        set { store.set(newValue, forKey: "delivery.enabled") }
    }

    private func identity(_ origin: URL, _ id: UUID) -> String {
        origin.absoluteString + id.uuidString
    }
    private func payload(_ action: String, _ extra: JSON = [:]) -> JSON {
        let body: JSON = ["installation": .string(installation), "binding": .string(binding),
                          "platform": "ios", "action": .string(action)]
        return body.merging(extra)
    }

    func clear(origin: URL, id: UUID, api: TimeboxAPI?, bearer: String?) {
        guard owner == identity(origin, id) else { return }
        if let api, let bearer, let body = try? JSONEncoder().encode(payload("revoke")) {
            Task {
                _ = try? await api.data(for: TimeboxRequest(.post, "assistant/delivery", body: body), bearer: bearer)
            }
        }
        assistant = nil
        pending = nil
        wantsAlerts = false
        subscribed = false
        available = false
        mode = "summary"
        options = .null
        for key in ["owner", "binding", "revision", "display"] { store.removeObject(forKey: "delivery." + key) }
        clearCopies()
        UIApplication.shared.unregisterForRemoteNotifications()
    }

    private func clearCopies() {
        Task {
            let ids = await centre.deliveredNotifications().map(\.request.identifier).filter { $0.hasPrefix("assistant.") }
            centre.removeDeliveredNotifications(withIdentifiers: ids)
            try? await centre.setBadgeCount(0)
        }
    }

    func resume(_ session: AssistantSession) async {
        let account = session.planner.account
        guard account.canCapture else { return }
        let key = identity(account.origin, account.id)
        if key != owner {
            if owner != nil { clearCopies() }
            wantsAlerts = false
            store.removeObject(forKey: "delivery.revision")
            store.removeObject(forKey: "delivery.display")
            store.set(key, forKey: "delivery.owner")
            store.set(UUID().uuidString.lowercased(), forKey: "delivery.binding")
        }
        assistant = session
        await change("join")
        let status = await centre.notificationSettings().authorizationStatus
        guard account.canCapture, key == owner else { return }
        blocked = status == .denied
        if subscribed && (blocked || status == .notDetermined) { await disable() }
        else if available && wantsAlerts && !blocked { UIApplication.shared.registerForRemoteNotifications() }
        for (id, version) in store.dictionary(forKey: "delivery.display") as? [String: Int] ?? [:] {
            await change("display", ["id": .string(id), "version": .int(version)])
        }
        if issue == nil && key == owner { store.removeObject(forKey: "delivery.display") }
    }

    func change(_ action: String, _ extra: JSON = [:]) async {
        guard let assistant, assistant.planner.account.canCapture else { return }
        let original = binding
        do {
            let value = try await assistant.request("delivery", body: payload(action, extra))
            guard original == binding, self.assistant === assistant, action != "away", action != "display" else { return }
            if !value["options"].isNull { options = value["options"] }
            available = value["available"] == true && Bundle.main.object(forInfoDictionaryKey: "TimeboxPush") as? String == "Push"
            subscribed = value["subscribed"] == true
            mode = value["preview"].string ?? "summary"
            issue = nil
        } catch {
            if !Task.isCancelled && original == binding { issue = "Could not update notification settings. Try again." }
        }
    }

    func enable() async {
        let original = binding
        guard available, let granted = try? await centre.requestAuthorization(options: [.alert, .sound, .badge]),
              original == binding else { return }
        blocked = !granted
        if granted {
            wantsAlerts = true
            UIApplication.shared.registerForRemoteNotifications()
        }
    }

    func disable() async {
        wantsAlerts = false
        clearCopies()
        UIApplication.shared.unregisterForRemoteNotifications()
        await change("disable")
    }

    func registered(_ token: Data) async {
        guard wantsAlerts else { return }
        let hex = token.map { String(format: "%02x", $0) }.joined()
        await change("enable", ["address": ["token": .string(hex)]])
    }

    func reconcile(_ inbox: NotificationInbox) async {
        guard wantsAlerts, inbox.revision >= store.integer(forKey: "delivery.revision"), !inbox.offline else { return }
        let original = binding
        let current = await centre.deliveredNotifications()
        guard binding == original else { return }
        let stale = current.filter { item in
            let id = item.request.identifier
            return id.hasPrefix("assistant.") && !inbox.copies.contains {
                id == "assistant." + $0.key && $0.value == item.request.content.userInfo["version"] as? Int
            }
        }
        centre.removeDeliveredNotifications(withIdentifiers: stale.map(\.request.identifier))
        store.set(inbox.revision, forKey: "delivery.revision")
        try? await centre.setBadgeCount(inbox.items.filter { $0.value["section"] == "attention" }.count)
    }

    func receive(_ data: JSON) async -> UIBackgroundFetchResult {
        let latest = store.integer(forKey: "delivery.revision")
        guard acceptAlert(data, binding: binding, enabled: wantsAlerts, revision: latest,
                          visible: UIApplication.shared.applicationState == .active),
              let id = data["id"].string, UUID(uuidString: id) != nil, let version = data["version"].int,
              let revision = data["revision"].int else { return .noData }
        let identifier = "assistant." + id
        if data["withdraw"] == true {
            let old = await centre.deliveredNotifications().first { $0.request.identifier == identifier }
            guard binding == data["binding"].string, wantsAlerts,
                  (old?.request.content.userInfo["version"] as? Int ?? 0) <= version else { return .noData }
            centre.removeDeliveredNotifications(withIdentifiers: [identifier])
            if revision >= store.integer(forKey: "delivery.revision") {
                store.set(revision, forKey: "delivery.revision")
                try? await centre.setBadgeCount(data["badge"].int ?? 0)
            }
            return .newData
        }
        let content = UNMutableNotificationContent()
        content.title = data["title"].string ?? "Timebox"
        content.body = data["text"].string ?? "Open Timebox to see the update."
        content.sound = .default
        content.badge = NSNumber(value: data["badge"].int ?? 0)
        content.userInfo = ["binding": binding, "id": id, "version": version]
        content.categoryIdentifier = data["actions"].array.first?.string ?? "view"
        do {
            try await centre.add(UNNotificationRequest(identifier: identifier, content: content, trigger: nil))
            guard data["binding"].string == binding && wantsAlerts else {
                centre.removeDeliveredNotifications(withIdentifiers: [identifier])
                return .noData
            }
            store.set(revision, forKey: "delivery.revision")
            var reports = store.dictionary(forKey: "delivery.display") ?? [:]
            reports[id] = version
            store.set(reports, forKey: "delivery.display")
            return .newData
        } catch { return .failed }
    }
}

final class AssistantAppDelegate: NSObject, UIApplicationDelegate, UNUserNotificationCenterDelegate {
    func application(_ application: UIApplication, didFinishLaunchingWithOptions options: [UIApplication.LaunchOptionsKey: Any]? = nil) -> Bool {
        let centre = UNUserNotificationCenter.current()
        centre.delegate = self
        centre.setNotificationCategories(Set(["undo", "retry", "reply", "view"].map { name in
            let button = UNNotificationAction(identifier: name, title: name.capitalized, options: [.foreground, .authenticationRequired])
            return UNNotificationCategory(identifier: name, actions: name == "view" ? [] : [button],
                                          intentIdentifiers: [], hiddenPreviewsBodyPlaceholder: "Timebox", options: [])
        }))
        return true
    }

    func application(_ application: UIApplication, didRegisterForRemoteNotificationsWithDeviceToken token: Data) {
        Task { await AssistantDelivery.shared.registered(token) }
    }
    func application(_ application: UIApplication, didFailToRegisterForRemoteNotificationsWithError error: Error) {
        AssistantDelivery.shared.issue = "Could not register this phone. Try again."
    }
    func application(_ application: UIApplication, didReceiveRemoteNotification userInfo: [AnyHashable: Any]) async -> UIBackgroundFetchResult {
        guard let packet = userInfo["timebox"], let data = try? JSONSerialization.data(withJSONObject: packet),
              let value = try? JSONDecoder().decode(JSON.self, from: data) else { return .noData }
        return await AssistantDelivery.shared.receive(value)
    }
    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse,
                                            withCompletionHandler completionHandler: @escaping @Sendable () -> Void) {
        Self.receiveTap(response.notification.request.content.userInfo, action: response.actionIdentifier,
                        completion: completionHandler)
    }

    nonisolated static func receiveTap(_ info: [AnyHashable: Any], action: String,
                                        completion: @escaping @Sendable () -> Void) {
        let binding = info["binding"] as? String
        let id = info["id"] as? String
        let version = info["version"] as? Int
        // UIKit can restore the scene synchronously from the completion handler.
        Task { @MainActor in
            defer { completion() }
            guard let binding, let id, let version else { return }
            AssistantDelivery.shared.pending = AssistantTap(binding: binding, id: id, version: version, action: action)
        }
    }
}

extension AssistantSession {
    func handle(_ tap: AssistantTap) async {
        let delivery = AssistantDelivery.shared
        guard delivery.binding == tap.binding, planner.account.canCapture else { return }
        await refreshInbox()
        guard delivery.binding == tap.binding, planner.account.canCapture, !Task.isCancelled else { return }
        delivery.pending = nil
        inbox.presented = true
        if !inbox.offline, let fresh = inbox.links.first(where: { $0.id == tap.id && $0.value["version"].int == tap.version }) {
            inbox.pendingVisit = fresh
            return
        }
        inbox.highlight = tap.id
        guard !inbox.offline, let item = inbox.items.first(where: { $0.id == tap.id }),
              item.value["version"].int == tap.version else {
            inbox.issue = "This notification changed. Review the latest details."
            return
        }
        if tap.matches(item, binding: delivery.binding) {
            if tap.action == "reply" { inbox.replyTarget = item.id }
            else { inbox.requestedAction = tap }
        }
    }
}
