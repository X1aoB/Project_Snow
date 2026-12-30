import BackgroundTasks
import UIKit
import UserNotifications

/// Explicit, device-local consent for cross-device messages. This path can
/// neither register a push token nor invoke a model, a sync or a paid action.
@MainActor
final class CloudAlerts {
    private let vault: DeviceVault
    private let scheduler = BGTaskScheduler.shared
    private let center = UNUserNotificationCenter.current()
    private let identifier = "com.projectsnow.mobile.ios.record-refresh"
    private let notice = LocalNotice.Source.records.rawValue
    private let key = "record-alerts-v1"
    private var wake = CloudWake()
    private var registered = false
    private var account: AccountBinding?
    private var consent = UUID()
    private var active: BGAppRefreshTask?
    private var work: Task<Void, Never>?
    private var timeout: Task<Void, Never>?
    private var now: Int64 { Int64(Date().timeIntervalSince1970 * 1000) }
    private var available: Bool {
        registered && UIApplication.shared.backgroundRefreshStatus == .available
    }

    init(vault: DeviceVault) { self.vault = vault }

    func register() {
        registered = scheduler.register(forTaskWithIdentifier: identifier, using: .main) { [weak self] task in
            Task { @MainActor in
                guard let self, let job = task as? BGAppRefreshTask else {
                    task.setTaskCompleted(success: false)
                    return
                }
                self.run(job)
            }
        }
    }

    private func read() -> CloudSubscription? {
        guard let bytes = try? vault.read(key),
              let entry = try? JSONDecoder().decode(CloudSubscription.self, from: bytes),
              entry.valid else { return nil }
        return entry
    }

    private func save(_ entry: CloudSubscription?) -> Bool {
        do {
            if let entry {
                guard entry.valid else { return false }
                try vault.write(JSONEncoder().encode(entry), key: key)
            } else {
                try vault.write(nil, key: key)
            }
            return true
        } catch { return false }
    }

    private func clearNotice() {
        center.removePendingNotificationRequests(withIdentifiers: [notice])
        center.removeDeliveredNotifications(withIdentifiers: [notice])
    }

    private func cancel() {
        wake.invalidate()
        consent = UUID()
        scheduler.cancel(taskRequestWithIdentifier: identifier)
        if let job = active { finish(job, false) }
        clearNotice()
    }

    @discardableResult
    private func disable() -> Bool {
        cancel()
        try? vault.write(nil, key: LocalNotice.Source.records.key)
        return save(nil)
    }

    func acceptsTap() -> Bool {
        guard let account, let entry = read() else { return false }
        return entry.binding == account && !entry.cursor.isEmpty
    }

    func detach() {
        account = nil
        cancel()
    }

    func bind(_ binding: AccountBinding?) {
        detach()
        account = binding
        if binding == nil || read()?.binding != binding { _ = save(nil) }
    }

    func resign() -> String { wake.resign() }

    func foreground() {
        wake.foreground()
        if let job = active { finish(job, false) }
        scheduler.cancel(taskRequestWithIdentifier: identifier)
        clearNotice()
        Task {
            let state = await center.notificationSettings()
            if state.snowPermission == .denied && read() != nil { disable() }
        }
    }

    func background() {
        guard wake.confirmed, let account, let entry = read(), entry.binding == account,
              !entry.cursor.isEmpty else { return }
        schedule()
    }

    private func schedule() {
        guard available else { return }
        let request = BGAppRefreshTaskRequest(identifier: identifier)
        request.earliestBeginDate = Date(timeIntervalSinceNow: 15 * 60)
        try? scheduler.submit(request)
    }

    func action(_ args: [String: Any], host: TerminalController) async -> Any {
        guard let account, host.scope == "account:" + account.owner else { return NSNull() }
        let revision = host.revision
        if args.isEmpty {
            let permission = await center.notificationSettings().snowPermission
            guard host.revision == revision, self.account == account else { return NSNull() }
            if permission == .denied && read() != nil { disable() }
            let entry = read()
            let enabled = entry?.binding == account
            return ["enabled": enabled, "ready": enabled && wake.ready && entry?.cursor.isEmpty == false,
                    "available": available && permission != .denied]
        }
        if args.count == 1, flag(args["enabled"]) == false { return disable() }
        if args.count == 1, flag(args["paused"]) == true {
            cancel()
            do {
                guard let bytes = try vault.read(key) else { return true }
                var entry = try JSONDecoder().decode(CloudSubscription.self, from: bytes)
                guard entry.binding == account else { return false }
                entry.cursor = ""
                return save(entry)
            } catch { return false }
        }
        guard let filters = parse(args["filters"]) else { return false }
        if args.count == 3, flag(args["enabled"]) == true,
           let cursor = args["cursor"] as? String, CloudSubscription.position(cursor) != nil {
            let id = UUID()
            consent = id
            guard available, UIApplication.shared.applicationState == .active,
                  await host.confirmRecordAlerts(), consent == id, host.revision == revision,
                  self.account == account, UIApplication.shared.applicationState == .active else { return false }
            let granted = (try? await center.requestAuthorization(options: [.alert])) == true
            guard granted, available, consent == id, host.revision == revision, self.account == account else { return false }
            let entry = CloudSubscription(owner: account.owner, session: account.session,
                                          cursor: cursor, since: now, filters: filters)
            guard save(entry) else { cancel(); return false }
            wake.synced()
            return true
        }
        if args.count == 3, let id = args["handoff"] as? String, let cursor = args["cursor"] as? String {
            guard var entry = read(), entry.binding == account,
                  wake.confirm(id, cursor: cursor, stored: entry.cursor) else { return false }
            entry.filters = filters
            guard save(entry) else { cancel(); return false }
            // WebKit may reply after sceneDidEnterBackground.
            if UIApplication.shared.applicationState == .background { background() }
            return true
        }
        guard args.count == 1 || (args.count == 2 && args["cursor"] is String) else { return false }
        guard var entry = read(), entry.binding == account else { return false }
        entry.filters = filters
        if let cursor = args["cursor"] as? String, !entry.acknowledge(cursor, now: now) { return false }
        if let job = active { finish(job, false) }
        guard save(entry) else { cancel(); return false }
        if args["cursor"] != nil { wake.synced() }
        return true
    }

    private func flag(_ raw: Any?) -> Bool? {
        guard let value = raw as? NSNumber, CFGetTypeID(value) == CFBooleanGetTypeID() else { return nil }
        return value.boolValue
    }

    private func parse(_ raw: Any?) -> CloudFilters? {
        guard let object = raw as? [String: Any], object.count == 2,
              let quiet = object["quiet"] as? [String: Any], quiet.count == 4,
              let data = try? JSONSerialization.data(withJSONObject: object),
              let filters = try? JSONDecoder().decode(CloudFilters.self, from: data),
              filters.valid else { return nil }
        return filters
    }

    private func run(_ job: BGAppRefreshTask) {
        guard active == nil, UIApplication.shared.applicationState == .background, available else {
            job.setTaskCompleted(success: false)
            return
        }
        // Re-submit only after launch of this opt-in task. Locked Keychain
        // access can fail. In that case read no records and do not weaken it.
        schedule()
        guard let entry = read(), !entry.cursor.isEmpty, entry.binding != nil else {
            if UIApplication.shared.isProtectedDataAvailable {
                scheduler.cancel(taskRequestWithIdentifier: identifier)
            }
            job.setTaskCompleted(success: false)
            return
        }
        active = job
        job.expirationHandler = { [weak self, weak job] in
            Task { @MainActor in
                if let job { self?.finish(job, false) }
            }
        }
        timeout = Task {
            do { try await Task.sleep(nanoseconds: 24_000_000_000) } catch { return }
            finish(job, false)
        }
        work = Task {
            let success = await check(job, entry)
            finish(job, success)
        }
    }

    private func finish(_ job: BGAppRefreshTask, _ success: Bool) {
        guard active === job else { return }
        active = nil
        job.expirationHandler = nil
        timeout?.cancel()
        work?.cancel()
        timeout = nil
        work = nil
        job.setTaskCompleted(success: success)
    }

    private func running(_ job: BGAppRefreshTask, _ entry: CloudSubscription) -> Bool {
        active === job && !Task.isCancelled && UIApplication.shared.applicationState == .background &&
            UIApplication.shared.isProtectedDataAvailable && read() == entry
    }

    private func check(_ job: BGAppRefreshTask, _ entry: CloudSubscription) async -> Bool {
        guard let binding = entry.binding, running(job, entry) else { return false }
        let permission = await center.notificationSettings().snowPermission
        guard running(job, entry) else { return false }
        guard permission == .allowed else {
            scheduler.cancel(taskRequestWithIdentifier: identifier)
            clearNotice()
            return save(nil)
        }
        do {
            let page = try await PrivateHTTP.shared.recordAlerts(binding: binding, cursor: entry.cursor)
            guard running(job, entry) else { return false }
            var next = entry
            guard let delivery = next.consume(page, now: now) else { return false }
            if next.cursor.isEmpty {
                wake.invalidate()
                scheduler.cancel(taskRequestWithIdentifier: identifier)
            }
            let item: CloudSubscription.Item?
            switch delivery {
            case .silent: return save(next)
            case .list: item = nil
            case .single(let message): item = message
            }
            let tap = LocalNotice(.records, account: binding, at: now, cursor: next.cursor, item: item)
            try vault.write(JSONEncoder().encode(tap), key: tap.source.key)
            let content = UNMutableNotificationContent()
            content.userInfo = ["ticket": tap.ticket]
            content.title = "小吉终端"
            content.body = "其他设备有新的聊天消息，打开终端查看。"
            try await center.add(UNNotificationRequest(identifier: notice, content: content, trigger: nil))
            guard running(job, entry), save(next) else { clearNotice(); return false }
            return true
        } catch PrivateHTTP.Failure.invalidRecordsSession {
            guard running(job, entry) else { return false }
            scheduler.cancel(taskRequestWithIdentifier: identifier)
            clearNotice()
            return save(nil)
        } catch { return false }
    }
}

extension TerminalController {
    func confirmRecordAlerts() async -> Bool {
        guard presentedViewController == nil, view.window != nil else { return false }
        return await withCheckedContinuation { continuation in
            let alert = UIAlertController(
                title: "开启跨设备消息提醒？",
                message: "系统允许后台刷新时，本机会检查当前账号在其他设备上同步的消息摘要。提醒不含正文，不调用模型。刷新时间由 iOS 决定。",
                preferredStyle: .alert)
            alert.addAction(UIAlertAction(title: "取消", style: .cancel) { _ in continuation.resume(returning: false) })
            alert.addAction(UIAlertAction(title: "开启", style: .default) { _ in continuation.resume(returning: true) })
            present(alert, animated: true)
        }
    }
}
