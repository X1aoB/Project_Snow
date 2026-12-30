import Foundation

enum NoticePermission: String { case allowed, denied, unknown }

/// Only the random ticket enters Notification Center. The matching route is
/// kept in this installation's locked Keychain until the first genuine tap.
struct LocalNotice: Codable, Equatable {
    enum Source: String, Codable {
        case records = "com.projectsnow.mobile.ios.record-notice"
        case reminder = "com.projectsnow.mobile.local-invitation"
        case letter = "com.projectsnow.mobile.ios.device-letter-notice"

        var key: String { "notice-tap-v1:" + rawValue }
    }

    let source: Source
    let ticket: String
    private let owner: String
    private let session: String
    private let at: Int64
    private let cursor: String?
    private let item: CloudSubscription.Item?

    init(_ source: Source, account: AccountBinding, at: Int64,
         cursor: String? = nil, item: CloudSubscription.Item? = nil) {
        self.source = source
        ticket = UUID().uuidString.lowercased()
        owner = account.owner
        session = account.session
        self.at = at
        self.cursor = cursor
        self.item = item
    }

    func matches(_ account: AccountBinding?, now: Int64) -> Bool {
        SnowPolicy.uuid(ticket) && account?.owner == owner && account?.session == session &&
            at > 0 && at <= now && now - at <= 6 * 3_600_000
    }

    func destination(now: Int64) -> [String: Any] {
        guard source == .records, let cursor, CloudSubscription.position(cursor) != nil,
              let item, item.fresh(at: now), ["thread", "group"].contains(item.kind),
              CloudFilters.room(item.room) else { return ["kind": "list"] }
        return ["kind": item.kind, "room": item.room, "created_ms": item.created_ms, "cursor": cursor]
    }
}

/// Cold starts may receive the same system response via both delegates.
/// The Keychain ticket is deleted before queueing. A page has one short
/// foreground window to redeem it after the authenticated listener is ready.
struct NoticeTap {
    private var pending: LocalNotice?
    private var issued: Int64?

    mutating func queue(_ notice: LocalNotice?) {
        pending = notice
        issued = nil
    }

    mutating func next(_ account: AccountBinding, now: Int64) -> String? {
        guard let pending, issued == nil else { return nil }
        guard pending.matches(account, now: now) else { queue(nil); return nil }
        issued = now
        return pending.ticket
    }

    mutating func take(_ ticket: String, account: AccountBinding, now: Int64) -> LocalNotice? {
        guard let pending, pending.ticket == ticket, let issued else { return nil }
        queue(nil)
        guard pending.matches(account, now: now), now >= issued, now - issued <= 45_000 else { return nil }
        return pending
    }
}

/// Keychain-only choice. An account may have several concurrent sessions.
/// A new one can withdraw this exact choice but cannot inherit permission.
struct PushConsent: Codable, Equatable {
    let owner: String
    let session: String
    let id: String

    init(_ binding: AccountBinding) {
        owner = binding.owner
        session = binding.session
        id = UUID().uuidString.lowercased()
    }

    static func stored(_ data: Data?) -> Self? {
        guard let data, let value = try? JSONDecoder().decode(Self.self, from: data),
              AccountBinding(owner: value.owner, session: value.session) != nil,
              SnowPolicy.uuid(value.id) else { return nil }
        return value
    }

    func permits(_ binding: AccountBinding?) -> Bool {
        binding?.owner == owner && binding?.session == session
    }

    func canWithdraw(_ binding: AccountBinding?) -> Bool { binding?.owner == owner }
}

/// Canceling a task cannot undo a request that has reached the service.
/// Order local attempts and recheck the choice before spending a permit.
@MainActor
final class PushSubmissions {
    private var tail: Task<Void, Never>?
    private var revision = UUID()

    @discardableResult
    func submit(_ action: @escaping @MainActor () async -> Void) -> Task<Void, Never> {
        let previous = tail
        let current = UUID()
        revision = current
        let next = Task {
            _ = await previous?.value
            await action()
            if revision == current { tail = nil }
        }
        tail = next
        return next
    }

    /// A nil result belongs to a superseded choice. Neither success nor
    /// failure from that attempt may publish a new UI state.
    static func register(current: @MainActor () -> Bool, prepare: @MainActor () async throws -> String,
                         confirm: @MainActor (String) async throws -> Void) async -> Bool? {
        guard current() else { return nil }
        do {
            let permit = try await prepare()
            guard current() else { return nil }
            try await confirm(permit)
            return current() ? true : nil
        } catch { return current() ? false : nil }
    }
}

/// The APNs token callback is not a registration receipt. Only an acknowledged
/// request for the active attempt can advance the state shown to the user.
struct NoticeRegistration {
    enum Status: String { case off, pending, ready, failed, revoking }
    private(set) var status: Status = .off
    private var revision = UUID()

    func snapshot(permission: NoticePermission, reminder: Bool) -> [String: Any] {
        ["permission": permission.rawValue, "registration": status.rawValue,
         "reminder": reminder && permission == .allowed]
    }

    @discardableResult
    mutating func start(_ next: Status) -> UUID {
        revision = UUID()
        status = next
        return revision
    }

    mutating func finish(_ attempt: UUID, accepted: Bool) {
        guard revision == attempt else { return }
        switch status {
        case .pending: start(accepted ? .ready : .failed)
        case .revoking: start(accepted ? .off : .revoking)
        default: break
        }
    }

    func current(_ attempt: UUID) -> Bool { revision == attempt }
}

/// Only the next eligible time comes from the page. Zero withdraws a plan
/// without renewing permission. One revision per change invalidates late work.
struct LocalReminder {
    private(set) var account: AccountBinding?
    private(set) var enabled = false
    private(set) var revision = UUID()
    private(set) var due: Int64?
    private var handled: Int64?
    static let horizon: Int64 = 130 * 60_000

    mutating func bind(_ next: AccountBinding?, consent: Bool) {
        if next != account || !consent { handled = nil }
        account = next
        enabled = next != nil && consent
        withdraw()
    }

    mutating func withdraw() {
        revision = UUID()
        due = nil
    }

    mutating func plan(_ at: Int64, now: Int64) -> Bool {
        expire(now: now)
        withdraw()
        guard enabled else { return false }
        if at == 0 { return true }
        guard now >= 0, at != handled, at > now, at - now <= Self.horizon else { return false }
        due = at
        return true
    }

    /// Retire a consumed time even if the device clock subsequently moves back.
    @discardableResult
    mutating func expire(now: Int64) -> Bool {
        guard let due, delay(for: revision, now: now) == nil else { return false }
        if due <= now { handled = due }
        withdraw()
        return true
    }

    func delay(for ticket: UUID, now: Int64) -> TimeInterval? {
        guard ticket == revision, enabled, let due, now >= 0,
              due > now, due - now <= Self.horizon else { return nil }
        return TimeInterval(due - now) / 1000
    }
}
