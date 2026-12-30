import UIKit
import UserNotifications

@MainActor
final class PushCoordinator {
    private let vault: DeviceVault
    private var binding: AccountBinding?
    private let preference = "push-consent"
    private var outstanding = [String: PushConsent]()
    private let submissions = PushSubmissions()
    private var verifying = false
    private var registering = false
    private var arrivals = ArrivalQueue()
    private var tap = NoticeTap()
    private var now: Int64 { Int64(Date().timeIntervalSince1970 * 1000) }
    private let center = UNUserNotificationCenter.current()
    let reminder: ReminderCoordinator
    private var consentRevision = UUID()
    private var registration = NoticeRegistration() {
        didSet { if oldValue.status != registration.status { onChange?() } }
    }
    var onChange: (() -> Void)?
    var onArrival: ((String) -> Void)?
    var onNotice: ((String) -> Void)?
    var onStatus: ((String) -> Void)?

    init(vault: DeviceVault) {
        self.vault = vault
        reminder = ReminderCoordinator(vault: vault)
    }

    /// Reading the state neither prompts the user nor contacts the server.
    func noticeState() async -> [String: Any]? {
        guard let account = binding else { return nil }
        let permission = await center.notificationSettings().snowPermission
        guard account == binding else { return nil }
        return registration.snapshot(permission: permission, reminder: reminder.enabled)
    }

    private func pending(_ account: AccountBinding) -> PushConsent? {
        let saved = outstanding[account.owner] ??
            PushConsent.stored(try? vault.read("push-revoke:" + account.owner))
        guard let saved, saved.canWithdraw(account) else { return nil }
        return saved
    }

    private var choice: PushConsent? {
        guard let binding, let saved = PushConsent.stored(try? vault.read(preference)),
              saved.permits(binding), pending(binding) == nil else { return nil }
        return saved
    }

    var enabled: Bool { choice != nil }

    func open(_ id: String) {
        guard SnowPolicy.uuid(id) else { return }
        tap.queue(nil)
        arrivals.enqueue(id)
        drain()
    }

    func openNotice(_ source: LocalNotice.Source, ticket: String) {
        do {
            guard SnowPolicy.uuid(ticket), let data = try vault.read(source.key),
                  let value = try? JSONDecoder().decode(LocalNotice.self, from: data),
                  value.source == source, value.ticket == ticket else { return }
            try vault.write(nil, key: source.key)
            tap.queue(value)
            drain()
        } catch { return }
    }

    func takeNotice(_ ticket: String) -> LocalNotice? {
        guard !verifying, arrivals.ready, arrivals.foreground, let binding else { return nil }
        return tap.take(ticket, account: binding, now: now)
    }

    func listenerReady() {
        arrivals.ready = true
        drain()
    }

    func beginBinding() {
        verifying = true
        consentRevision = UUID()
        reminder.detach()
        arrivals.ready = false
    }

    func documentChanged() {
        beginBinding()
        registration.start(.off)
        arrivals.signedIn = false
        binding = nil
        registering = false
    }

    func foreground(_ active: Bool) {
        arrivals.foreground = active
        if active {
            reminder.foreground()
            drain()
            refresh()
        }
    }

    private func drain() {
        if !verifying, arrivals.ready, arrivals.foreground, let binding, let onNotice,
           let ticket = tap.next(binding, now: now) {
            onNotice(ticket)
            return
        }
        guard let onArrival, let event = arrivals.next() else { return }
        onArrival(event)
    }

    func bind(_ next: AccountBinding?) {
        if let current = binding, current != next { leave() }
        verifying = false
        binding = next
        reminder.bind(next)
        // The web listener must acknowledge this binding after its session
        // promise resolves. Otherwise a click can race a same-page sign-in.
        arrivals.ready = false
        arrivals.signedIn = next != nil
        // A document reload may leave the previous binding only in Keychain.
        // Never interpret an unscoped choice from an older build as consent.
        let unscopedRevoke = (try? vault.read("push-revoke")) != nil
        var invalidChoice = false
        if let raw = try? vault.read(preference) {
            let saved = PushConsent.stored(raw)
            invalidChoice = saved == nil
            if saved?.permits(next) != true { forget(saved) }
        }
        if invalidChoice || unscopedRevoke {
            if unscopedRevoke { try? vault.write(nil, key: "push-revoke") }
            onStatus?("旧版推送设置缺少登录信息，未沿用。请在账号中结束不再使用的会话，需要推送时重新开启。")
        }
        if let next {
            if pending(next) != nil {
                registration.start(.revoking)
            } else if enabled && registration.status == .off {
                registration.start(.pending)
            }
        }
        drain()
        refresh()
    }

    private func forget(_ consent: PushConsent?) {
        consentRevision = UUID()
        registering = false
        if let consent {
            outstanding[consent.owner] = consent
            do {
                try vault.write(JSONEncoder().encode(consent), key: "push-revoke:" + consent.owner)
            } catch {
                onStatus?("未能保存撤销进度，请在连接恢复后核对来信推送状态。")
            }
        }
        try? vault.write(nil, key: preference)
        UIApplication.shared.unregisterForRemoteNotifications()
        // Do not clear independently scheduled local reminders when APNs is
        // turned off. A complete sign-out clears every account's visible items.
        if binding == nil {
            center.removeAllDeliveredNotifications()
        } else {
            let revision = consentRevision
            Task {
                let notices = await center.deliveredNotifications()
                guard revision == consentRevision else { return }
                let ids = notices.filter { $0.request.trigger is UNPushNotificationTrigger }
                    .map { $0.request.identifier }
                if !ids.isEmpty { center.removeDeliveredNotifications(withIdentifiers: ids) }
            }
        }
        registration.start(.off)
    }

    func leave() {
        let old = binding
        let saved = PushConsent.stored(try? vault.read(preference))
        binding = nil
        reminder.bind(nil)
        arrivals.leave()
        tap.queue(nil)
        forget(saved)
        if let old, let saved, saved.canWithdraw(old) { scheduleRevoke(old, saved) }
    }

    /// A failed revoke is retried only for the same authenticated owner. Server
    /// session expiry/sign-out must independently invalidate the APNs binding.
    private func scheduleRevoke(_ account: AccountBinding, _ consent: PushConsent) {
        guard let installation = vault.installation, consent.canWithdraw(account) else { return }
        let ticket = binding == account ? registration.start(.revoking) : nil
        submissions.submit { [self] in
            do {
                // Only a real response can acknowledge this withdrawal. A
                // temporary Keychain read failure must never count as success.
                try await PrivateHTTP.shared.push(binding: account, installation: installation, consent: consent)
                if PushConsent.stored(try vault.read(preference)) == consent {
                    try vault.write(nil, key: preference)
                }
                let key = "push-revoke:" + account.owner
                if PushConsent.stored(try vault.read(key)) == consent {
                    try vault.write(nil, key: key)
                }
                if outstanding[account.owner] == consent { outstanding[account.owner] = nil }
                if let ticket, binding == account { registration.finish(ticket, accepted: true) }
            } catch {
                if let ticket, binding == account {
                    registration.finish(ticket, accepted: false)
                    onStatus?("本机已停用来信推送，服务器尚未确认撤销。回到应用后会再试。")
                }
            }
        }
    }

    func setEnabled(_ value: Bool) async -> Bool {
        guard let account = binding, vault.installation != nil else {
            onStatus?("登录后即可设置来信提醒。")
            return false
        }
        if !value {
            let consent = choice ?? pending(account)
            forget(consent)
            if let consent { scheduleRevoke(account, consent) }
            return true
        }
        if let prior = pending(account) {
            scheduleRevoke(account, prior)
            onStatus?("请等待上次撤销确认后再开启来信推送。")
            return false
        }
        let revision = UUID()
        consentRevision = revision
        do {
            let allowed = try await center.requestAuthorization(options: [.alert, .sound])
            guard account == binding, consentRevision == revision else { return false }
            guard allowed else {
                onStatus?("系统通知未开启。你仍可以在收件箱查看来信。")
                return false
            }
            let consent = choice ?? PushConsent(account)
            try vault.write(JSONEncoder().encode(consent), key: preference)
            register()
            return true
        } catch {
            guard account == binding, consentRevision == revision else { return false }
            onStatus?("暂时无法开启来信提醒，收件箱仍可用。")
            return false
        }
    }

    private func refresh() {
        guard !verifying, let account = binding, arrivals.foreground else { return }
        if let prior = pending(account) {
            scheduleRevoke(account, prior)
        }
        guard enabled || reminder.enabled else { return }
        let revision = consentRevision
        let localConsent = reminder.consentRevision
        Task {
            let permission = await center.notificationSettings().snowPermission
            guard account == binding, consentRevision == revision else { return }
            if permission != .allowed, reminder.enabled, localConsent == reminder.consentRevision {
                reminder.disable()
                onChange?()
            }
            guard let consent = choice, registration.status != .revoking else { return }
            if permission == .allowed {
                register()
            } else {
                forget(consent)
                scheduleRevoke(account, consent)
            }
        }
    }

    private func register() {
        guard !registering else { return }
        registering = true
        registration.start(.pending)
        UIApplication.shared.registerForRemoteNotifications()
    }

    func registered(_ token: Data) {
        registering = false
        guard !verifying, let account = binding, let consent = choice, registration.status != .revoking,
              let installation = vault.installation else { return }
        let revision = consentRevision
        let ticket = registration.start(.pending)
        // APNs supplies fresh bytes. Never persist or forward them to JavaScript.
        submissions.submit { [self] in
            let result = await PushSubmissions.register(current: {
                registration.current(ticket) && consentRevision == revision && account == binding && choice == consent
            }, prepare: {
                try await PrivateHTTP.shared.pushPermit(binding: account, installation: installation,
                                                       consent: consent, token: token)
            }, confirm: { permit in
                try await PrivateHTTP.shared.push(binding: account, installation: installation, consent: consent,
                                                  registration: (token, permit))
            })
            guard let result, registration.current(ticket), consentRevision == revision, account == binding else { return }
            registration.finish(ticket, accepted: result)
            if !result { onStatus?("设备提醒暂未连接，回到应用后会再试。") }
        }
    }

    func failed() {
        guard registering else { return }
        registering = false
        if enabled {
            registration.start(.failed)
            onStatus?("系统暂时无法登记通知，仍可从收件箱查看。")
        }
    }
}
