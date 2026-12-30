import CryptoKit
import Foundation
import UserNotifications

extension UNNotificationSettings {
    var snowPermission: NoticePermission {
        switch authorizationStatus {
        case .authorized, .provisional, .ephemeral: return .allowed
        case .denied: return .denied
        default: return .unknown
        }
    }
}

/// A local, silent prompt to look. No network operation, APNs registration,
/// account payload, generation instruction or recurring notification.
@MainActor
final class ReminderCoordinator {
    private let vault: DeviceVault
    private let center = UNUserNotificationCenter.current()
    private let choice = "local-invitation-consent"
    private let identifier = LocalNotice.Source.reminder.rawValue
    private var reminder = LocalReminder()
    private var queue: Task<Bool, Never>?
    private(set) var consentRevision = UUID()
    var enabled: Bool { reminder.enabled }
    private var now: Int64 { Int64(Date().timeIntervalSince1970 * 1000) }

    init(vault: DeviceVault) {
        self.vault = vault
        remove()
    }

    private func scope(_ account: AccountBinding) -> Data {
        Data(SHA256.hash(data: Data((account.owner + ":" + account.session).utf8)))
    }

    private func remove() {
        center.removePendingNotificationRequests(withIdentifiers: [identifier])
        center.removeDeliveredNotifications(withIdentifiers: [identifier])
    }

    /// Navigation invalidates a plan. A verified login must confirm a future
    /// deadline again before anything can be scheduled in the next document.
    func detach() {
        consentRevision = UUID()
        reminder.bind(nil, consent: false)
        remove()
    }

    func bind(_ account: AccountBinding?) {
        detach()
        guard let account else {
            try? vault.write(nil, key: choice)
            return
        }
        let saved = try? vault.read(choice)
        let allowed = saved == scope(account)
        if saved != nil && !allowed { try? vault.write(nil, key: choice) }
        reminder.bind(account, consent: allowed)
    }

    func foreground() {
        center.removeDeliveredNotifications(withIdentifiers: [identifier])
        if reminder.expire(now: now) { remove() }
    }

    @discardableResult
    func disable() -> Bool {
        try? vault.write(nil, key: LocalNotice.Source.reminder.key)
        consentRevision = UUID()
        let account = reminder.account
        reminder.bind(account, consent: false)
        remove()
        do { try vault.write(nil, key: choice); return true }
        catch { return false }
    }

    func enable() async -> Bool {
        guard let account = reminder.account else { return false }
        let revision = UUID()
        consentRevision = revision
        do {
            let allowed = try await center.requestAuthorization(options: [.alert])
            guard consentRevision == revision, reminder.account == account else { return false }
            guard allowed else { disable(); return false }
            try vault.write(scope(account), key: choice)
            reminder.bind(account, consent: true)
            remove()
            return true
        } catch { return false }
    }

    func schedule(_ at: Int64) async -> Bool {
        let valid = reminder.plan(at, now: now)
        try? vault.write(nil, key: LocalNotice.Source.reminder.key)
        remove()
        guard valid, at != 0 else { return valid }
        let ticket = reminder.revision
        // A delayed add may complete after a withdrawal. Let the older task
        // remove its stale request before a replacement uses the same ID.
        let previous = queue
        let work = Task { [weak self] in
            _ = await previous?.value
            guard let self, self.reminder.revision == ticket else { return false }
            return await self.publish(ticket)
        }
        queue = work
        let result = await work.value
        if reminder.revision == ticket { queue = nil }
        return result
    }

    private func publish(_ ticket: UUID) async -> Bool {
        let permission = await center.notificationSettings().snowPermission
        guard reminder.revision == ticket else { return false }
        guard permission == .allowed else { disable(); return false }
        guard let interval = reminder.delay(for: ticket, now: now), let due = reminder.due,
              let account = reminder.account else { return false }
        let tap = LocalNotice(.reminder, account: account, at: due)
        let text = UNMutableNotificationContent()
        text.userInfo = ["ticket": tap.ticket]
        text.title = "来信检查时间到了"
        text.body = "打开小吉终端看看，可能还没有新消息。"
        text.interruptionLevel = .passive
        let trigger = UNTimeIntervalNotificationTrigger(timeInterval: interval, repeats: false)
        do {
            try vault.write(JSONEncoder().encode(tap), key: tap.source.key)
            try await center.add(UNNotificationRequest(identifier: identifier, content: text, trigger: trigger))
            guard reminder.delay(for: ticket, now: now) != nil else { remove(); return false }
            return true
        } catch { return false }
    }
}
