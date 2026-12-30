import BackgroundTasks
import CryptoKit
import UIKit
import UserNotifications

/// A separate opt-in paid task. Neither APNs nor the read-only records task
/// holds this grant. WebKit has no command that can start a generation.
@MainActor
final class DeviceLetters {
    private let identifier = "com.projectsnow.mobile.ios.device-letters"
    private let key = "device-letter-book-v1"
    private let vault: DeviceVault
    private let scheduler = BGTaskScheduler.shared
    private let center = UNUserNotificationCenter.current()
    private var registered = false
    private var account: AccountBinding?
    private var coldLaunch = true
    private var revision = UUID()
    private var barred = false
    private var working = false
    private var prompting: LetterClock?
    private var active: BGAppRefreshTask?
    private var work: Task<Void, Never>?
    private var timeout: Task<Void, Never>?
    private var now: Int64 { Int64(Date().timeIntervalSince1970 * 1000) }
    private var unlocked: Bool { UIApplication.shared.isProtectedDataAvailable && vault.installation != nil }
    private var available: Bool { registered && UIApplication.shared.backgroundRefreshStatus == .available }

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

    private func book() throws -> DeviceLetterBook {
        guard unlocked else { throw PrivateHTTP.Failure.noSession }
        return try DeviceLetterBook.read(vault.read(key))
    }

    private func save(_ book: DeviceLetterBook) throws {
        guard unlocked, book.valid else { throw PrivateHTTP.Failure.rejected }
        try vault.write(book.rows.isEmpty ? nil : JSONEncoder().encode(book), key: key)
    }

    private func save(_ state: DeviceLetterState) throws {
        guard let binding = state.binding else { throw PrivateHTTP.Failure.rejected }
        var ledger = try book()
        ledger[binding] = state
        try save(ledger)
    }

    private func stamp(_ line: LocalLine) throws -> Data {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys]
        return Data(SHA256.hash(data: try encoder.encode(line)))
    }

    private func clearNotice() {
        let source = LocalNotice.Source.letter
        center.removeDeliveredNotifications(withIdentifiers: [source.rawValue])
        center.removePendingNotificationRequests(withIdentifiers: [source.rawValue])
        try? vault.write(nil, key: source.key)
    }

    private func cancel() {
        revision = UUID()
        scheduler.cancel(taskRequestWithIdentifier: identifier)
        if let job = active { finish(job, false) }
    }

    func detach() {
        coldLaunch = false
        cancel()
        account = nil
    }

    /// A changed identity stops the previous grant before verifying the next
    /// identity. Never let a late A response pass after A -> B -> A.
    func beginBinding(_ next: AccountBinding?) {
        detach()
        do {
            let old = try book()
            var ledger = old
            if barred || old.active?.binding != next {
                clearNotice()
                ledger.select(nil, now: now)
            }
            ledger.select(next, now: now)
            if ledger != old { try save(ledger) }
            barred = false
        } catch { barred = true }
    }

    func verified(_ next: AccountBinding?) {
        account = next
        if UIApplication.shared.applicationState == .active { activated() }
    }

    /// Called synchronously before changing any byte of the retained line.
    /// A failed write suspends work and prevents replacing the line underneath
    /// an older, still live grant.
    func lineChanging() throws {
        guard let account else { return }
        try close(account, reason: .line)
    }

    private func close(_ binding: AccountBinding, reason: DeviceLetterState.Stop) throws {
        cancel()
        clearNotice()
        barred = true
        let old = try book()
        var ledger = old
        if let live = old.active?.binding, live != binding { ledger.select(nil, now: now) }
        if old.rows.contains(where: { $0.binding == binding }) {
            ledger[binding].close(reason)
        }
        if ledger != old { try save(ledger) }
        barred = false
    }

    private func refresh(_ binding: AccountBinding, preference: CloudFilters.Quiet? = nil) throws -> DeviceLetterState {
        var state = try book()[binding]
        let previous = state
        state.expired(at: now)
        if let grant = state.grant {
            if let line = try vault.retainedLine(for: binding), try stamp(line) == grant.stamp,
               line.expiresAt >= grant.expires {
                let quiet = preference ?? grant.change?.quiet ?? grant.clock.quiet
                if let clock = LetterClock(quiet) { state.prefer(clock) }
                else { state.close() }
            } else { state.close(.line) }
        }
        if previous != state {
            cancel()
            if state.grant == nil { clearNotice() }
            do { try save(state) }
            catch { barred = true; throw error }
        }
        return state
    }

    func acceptsTap() -> Bool {
        guard let account, !barred, let state = try? refresh(account) else { return false }
        return state.grant != nil
    }

    private func current(_ state: DeviceLetterState, _ ticket: UUID, line: LocalLine? = nil,
                         clock: LetterClock? = nil, background: Bool = false) -> Bool {
        guard !Task.isCancelled, !barred, revision == ticket, unlocked, let binding = state.binding,
              (try? book()[binding]) == state else { return false }
        if background {
            guard active != nil, available, UIApplication.shared.applicationState == .background else { return false }
        } else if account != binding || UIApplication.shared.applicationState != .active { return false }
        if let line {
            guard available, (try? vault.retainedLine(for: binding)) == line,
                  clock?.current() == true, (state.grant?.expires ?? line.expiresAt) > now else { return false }
            if background, clock?.quiet.silent(now) != false { return false }
        }
        return true
    }

    private func request(_ action: LetterOperation, state: DeviceLetterState, ticket: UUID,
                         line: LocalLine? = nil, clock: LetterClock? = nil, background: Bool = false) async throws -> Data {
        func valid() -> Bool { current(state, ticket, line: line, clock: clock, background: background) }
        guard let binding = state.binding, let installation = vault.installation, valid() else { throw CancellationError() }
        do {
            let data = try await PrivateHTTP.shared.deviceLetter(action, binding: binding,
                installation: installation, current: valid)
            guard valid() else { throw CancellationError() }
            return data
        } catch let error as PrivateHTTP.Failure {
            if valid(), error == .invalidDeviceGrant || error == .noSession {
                // A prior activation may exist even if its reply was lost.
                var stopped = state
                if case .challenge(let old, _) = action, error == .invalidDeviceGrant {
                    _ = stopped.approving(expires: old.expiresAt, now: now)
                }
                stopped.close(.revoked)
                cancel()
                clearNotice()
                do { try save(stopped) }
                catch { barred = true; throw error }
            }
            throw error
        }
    }

    func action(_ args: [String: Any], host: TerminalController) async -> Any {
        guard let account, host.scope == "account:" + account.owner else { return NSNull() }
        do {
            if args.count == 1, boolean(args["enabled"]) == false {
                try close(account, reason: .off)
                await recover(account)
                return true
            }
            if barred { try close(account, reason: .off) }
            if args.isEmpty {
                _ = try refresh(account)
                await recover(account)
                guard self.account == account else { return NSNull() }
                let state = try refresh(account)
                return state.snapshot(available: available, eligible: try vault.retainedLine(for: account) != nil)
            }
            let enabling = args.count == 2 && boolean(args["enabled"]) == true
            guard (args.count == 1 || enabling), let fields = args["quiet"] as? [String: Any],
                  fields.count == 4, let bytes = try? JSONSerialization.data(withJSONObject: fields),
                  let preference = try? JSONDecoder().decode(CloudFilters.Quiet.self, from: bytes),
                  let clock = LetterClock(preference) else { return false }
            if let prompting, prompting != clock { cancel() }
            let state = try refresh(account, preference: preference)
            guard enabling else { return true }
            guard !working, available, UIApplication.shared.applicationState == .active,
                  state.withdrawUntil == 0, state.attempt == nil, state.grant?.confirming != true,
                  let line = try vault.retainedLine(for: account) else { return false }
            working = true
            prompting = clock
            defer { working = false; prompting = nil }
            return try await authorize(host, state: state, line: line, clock: clock, ticket: revision)
        } catch { return args.isEmpty ? NSNull() as Any : false }
    }

    private func boolean(_ raw: Any?) -> Bool? {
        guard let number = raw as? NSNumber, CFGetTypeID(number) == CFBooleanGetTypeID() else { return nil }
        return number.boolValue
    }

    private func authorize(_ host: TerminalController, state: DeviceLetterState, line: LocalLine,
                           clock: LetterClock, ticket: UUID) async throws -> Bool {
        var next = state
        if let grant = state.grant {
            guard grant.change == clock else { return grant.clock == clock && grant.change == nil }
            guard await host.confirmDeviceLetters(line, clock: clock, expires: grant.expires, change: true),
                  current(state, ticket, line: line, clock: clock), next.confirm(clock) else { return false }
            try save(next)
            return try await rebind(next, line: line, ticket: ticket)
        }

        let data = try await request(.challenge(line, clock), state: state, ticket: ticket, line: line, clock: clock)
        guard current(state, ticket, line: line, clock: clock),
              let challenge = LetterProof.read(data, challenge: true, now: now, ceiling: line.expiresAt),
              let nonce = challenge.nonce,
              await host.confirmDeviceLetters(line, clock: clock, expires: challenge.expires_ms, change: false),
              current(state, ticket, line: line, clock: clock),
              next.approving(expires: challenge.expires_ms, now: now) else { return false }
        try save(next)
        let response = try await request(.consent(line, clock, nonce: nonce), state: next, ticket: ticket,
                                         line: line, clock: clock)
        guard current(next, ticket, line: line, clock: clock),
              let proof = LetterProof.read(response, challenge: false, now: now, ceiling: challenge.expires_ms),
              let permit = proof.permit, next.accepted(.init(stamp: try stamp(line), expires: proof.expires_ms,
                                                            permit: permit, clock: clock), now: now) else { return false }
        try save(next)
        // Consent to pay is independent of permission to display an alert.
        _ = try? await center.requestAuthorization(options: [.alert])
        return revision == ticket && (try? book().active) == next
    }

    private func rebind(_ state: DeviceLetterState, line: LocalLine, ticket: UUID) async throws -> Bool {
        guard let grant = state.grant, let target = grant.change, grant.confirming else { return false }
        let response = try await request(.clock(line, target, permit: grant.permit), state: state, ticket: ticket,
                                         line: line, clock: target)
        var next = state
        guard current(state, ticket, line: line, clock: target),
              let proof = LetterProof.read(response, challenge: false, now: now, ceiling: grant.expires),
              let permit = proof.permit,
              next.rebound(to: target, permit: permit, expires: proof.expires_ms, now: now) else { return false }
        try save(next)
        return true
    }

    /// Foreground recovery is limited to a withdrawal, the identical already
    /// confirmed clock target, or the previously persisted request ID.
    private func recover(_ binding: AccountBinding) async {
        guard !working, account == binding, UIApplication.shared.applicationState == .active,
              var state = try? refresh(binding) else { return }
        let ticket = revision
        working = true
        defer { working = false }
        do {
            if state.withdrawUntil > 0 {
                let result = try await request(.revoke, state: state, ticket: ticket)
                guard current(state, ticket), LetterProof.withdrew(result) else { return }
                state.withdrew()
                try save(state)
            }
            if let pending = state.attempt, pending.checkAfter <= now {
                _ = try await lookup(state, ticket: ticket, background: false)
            } else if state.grant?.confirming == true, let line = try vault.retainedLine(for: binding) {
                _ = try await rebind(state, line: line, ticket: ticket)
            }
        } catch { /* The durable pending state remains visible until reconciliation. */ }
    }

    private func lookup(_ state: DeviceLetterState, ticket: UUID, background: Bool) async throws -> Bool {
        guard let attempt = state.attempt, attempt.checkAfter <= now else { return false }
        let reply = try await request(.receipt(attempt.id), state: state, ticket: ticket, background: background)
        guard current(state, ticket, background: background) else { return false }
        return try resolve(reply, state: state, lookup: true)
    }

    private func resolve(_ data: Data, state: DeviceLetterState, lookup: Bool) throws -> Bool {
        var next = state
        guard let id = next.attempt?.id, let receipt = LetterReceipt.read(data, request: id) else {
            throw PrivateHTTP.Failure.rejected
        }
        let delivered = next.reconcile(receipt, lookup: lookup, now: now)
        try save(next)
        return delivered
    }

    func foreground() {
        coldLaunch = false
        cancel()
    }

    func activated() {
        if let account { Task { await recover(account) } }
    }

    func background() {
        guard !barred, let account, let state = try? refresh(account) else { return }
        schedule(state)
    }

    private func schedule(_ state: DeviceLetterState) {
        guard !barred, available, let grant = state.grant, grant.change == nil, grant.clock.current() else { return }
        var earliest = state.attempt?.checkAfter ?? state.nextAt
        if state.attempt == nil, state.recent.count == 3, let first = state.recent.first {
            earliest = max(earliest, first + 7_200_000)
        }
        earliest = max(now + 900_000, earliest)
        guard earliest < grant.expires else { return }
        let request = BGAppRefreshTaskRequest(identifier: identifier)
        request.earliestBeginDate = Date(timeIntervalSince1970: Double(earliest) / 1000)
        try? scheduler.submit(request)
    }

    private func run(_ job: BGAppRefreshTask) {
        guard active == nil, !working, !barred, unlocked, available, UIApplication.shared.applicationState == .background,
              let binding = try? book().active?.binding, let state = try? refresh(binding), let grant = state.grant,
              grant.change == nil, grant.clock.current(), coldLaunch || binding == account else {
            job.setTaskCompleted(success: false)
            return
        }
        active = job
        let ticket = revision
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
            let success = await check(state, ticket: ticket)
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

    private func check(_ state: DeviceLetterState, ticket: UUID) async -> Bool {
        guard let binding = state.binding, let grant = state.grant,
              current(state, ticket, background: true) else { return false }
        do {
            let delivered: Bool
            if state.attempt != nil {
                schedule(state)
                delivered = try await lookup(state, ticket: ticket, background: true)
            } else {
                guard let line = try vault.retainedLine(for: binding) else { return false }
                var next = state
                guard let id = next.reserve(now: now, stamp: try stamp(line)) else { schedule(state); return true }
                // Saving is a hard precondition. Cancellation after this line
                // can only leave a read-only lookup, never another send.
                try save(next)
                schedule(next)
                let result = try await request(.send(line, grant.clock, permit: grant.permit, request: id),
                                               state: next, ticket: ticket, line: line, clock: grant.clock,
                                               background: true)
                guard current(next, ticket, line: line, clock: grant.clock, background: true) else { return false }
                delivered = try resolve(result, state: next, lookup: false)
            }
            if delivered { await notify(binding, ticket: ticket) }
            return true
        } catch { return false }
    }

    private func notify(_ binding: AccountBinding, ticket: UUID) async {
        guard await center.notificationSettings().snowPermission == .allowed,
              let state = try? book()[binding], current(state, ticket, background: true),
              let grant = state.grant, grant.expires > now, grant.change == nil, grant.clock.current(),
              !grant.clock.quiet.silent(now) else { return }
        let tap = LocalNotice(.letter, account: binding, at: now)
        let content = UNMutableNotificationContent()
        content.title = "小吉终端"
        content.body = "有新来信，打开收件箱查看。"
        content.userInfo = ["ticket": tap.ticket]
        do {
            try vault.write(JSONEncoder().encode(tap), key: tap.source.key)
            try await center.add(UNNotificationRequest(identifier: tap.source.rawValue, content: content, trigger: nil))
            if !current(state, ticket, background: true) { clearNotice() }
        } catch { /* The authenticated inbox remains the delivery channel. */ }
    }
}

extension TerminalController {
    func confirmDeviceLetters(_ line: LocalLine, clock: LetterClock, expires: Int64, change: Bool) async -> Bool {
        guard presentedViewController == nil, view.window != nil, UIApplication.shared.applicationState == .active else {
            return false
        }
        let until = DateFormatter.localizedString(from: Date(timeIntervalSince1970: Double(expires) / 1000),
                                                  dateStyle: .medium, timeStyle: .medium)
        let provider = line.relayHost.map { "中转 " + $0 } ?? line.provider
        let quiet = clock.quiet.enabled ? "免打扰 " + clock.quiet.start + " 至 " + clock.quiet.end : "未开启免打扰"
        let message = """
        线路 \(provider)
        型号 \(line.model)
        \(clock.zone) · \(quiet)

        本站会核验本机限时线路。只有 iOS 允许后台唤醒且钥匙串可读时，才会用本机 Key 生成来信，不能保证送达时间。每次可能按供应商价格收费。每 2 小时最多尝试 3 次，至少相隔 30 分钟，失败或结果未知也占次数，没有每日次数上限。

        不附带聊天历史。生成的信在账号中加密保存 30 天，可跨设备查看。拒绝系统通知仍可生成。

        授权持续至关闭或 \(until) 到期。可在「我的 → 通讯线路 → 本机后台来信」关闭。已开始的请求仍可能计费。
        """
        return await withCheckedContinuation { continuation in
            let alert = UIAlertController(title: change ? "确认新时段并继续付费来信？" : "开启本机后台付费来信？",
                                          message: message, preferredStyle: .alert)
            alert.addAction(UIAlertAction(title: "取消", style: .cancel) { _ in continuation.resume(returning: false) })
            alert.addAction(UIAlertAction(title: change ? "确认并继续" : "同意并开启", style: .default) { _ in
                continuation.resume(returning: true)
            })
            present(alert, animated: true)
        }
    }
}
