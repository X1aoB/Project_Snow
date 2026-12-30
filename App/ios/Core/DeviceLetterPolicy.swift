import Foundation

/// A preference can follow the device. A permit is bound to a concrete zone.
struct LetterClock: Codable, Equatable {
    let quiet: CloudFilters.Quiet
    let zone: String

    init?(_ preferences: CloudFilters.Quiet, local: String = TimeZone.autoupdatingCurrent.identifier) {
        quiet = preferences
        zone = preferences.timeZone == "local" ? local : preferences.timeZone
        guard valid else { return nil }
    }

    var valid: Bool {
        quiet.valid && zone != "local" && (quiet.timeZone == "local" || quiet.timeZone == zone) &&
            SnowPolicy.matches(zone, "[A-Za-z0-9_+/-]{1,80}") && TimeZone(identifier: zone) != nil
    }

    var header: String { quiet.enabled ? quiet.start + "-" + quiet.end : "off" }

    func current(local: String = TimeZone.autoupdatingCurrent.identifier) -> Bool {
        valid && (quiet.timeZone != "local" || zone == local)
    }
}

/// No arbitrary action, URL, headers, history or generation parameters from WebKit.
enum LetterOperation {
    case challenge(LocalLine, LetterClock)
    case consent(LocalLine, LetterClock, nonce: String)
    case clock(LocalLine, LetterClock, permit: String)
    case send(LocalLine, LetterClock, permit: String, request: String)
    case receipt(String)
    case revoke

    struct Payload {
        let action: String
        let body: [String: Any]
        let clock: LetterClock?
    }

    static func eligible(_ line: LocalLine, now: Int64) -> Bool {
        (1..<9_007_199_254_740_991).contains(now) && line.valid(at: now) &&
            SnowPolicy.matches(line.provider, "[a-z0-9_-]{1,24}") &&
            (1...200).contains(line.model.unicodeScalars.count) &&
            line.model == line.model.trimmingCharacters(in: .whitespacesAndNewlines) &&
            line.model.rangeOfCharacter(from: .newlines) == nil &&
            !line.model.unicodeScalars.contains { $0.properties.generalCategory == .format }
    }

    static func signed(_ value: String) -> Bool {
        value.utf8.count <= 1024 && SnowPolicy.matches(value, #"[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+"#)
    }

    func payload(installation: String, now: Int64) -> Payload? {
        guard SnowPolicy.uuid(installation) else { return nil }
        var fields: [String: Any] = ["installation_id": installation]
        func bound(_ action: String, _ line: LocalLine, _ clock: LetterClock) -> Payload? {
            guard Self.eligible(line, now: now), clock.current() else { return nil }
            fields["credential"] = line.credential
            fields["provider"] = line.provider
            fields["model"] = line.model
            return Payload(action: action, body: fields, clock: clock)
        }
        switch self {
        case .challenge(let line, let clock):
            return bound("challenge", line, clock)
        case .consent(let line, let clock, let nonce):
            guard Self.signed(nonce) else { return nil }
            fields["nonce"] = nonce
            fields["notice_version"] = "device-letter-cost-1"
            fields["accepted_cost_notice"] = true
            fields["accepted_inbox_30d"] = true
            return bound("consent", line, clock)
        case .clock(let line, let clock, let permit):
            guard Self.signed(permit) else { return nil }
            fields["permit"] = permit
            return bound("clock", line, clock)
        case .send(let line, let clock, let permit, let id):
            guard Self.signed(permit), SnowPolicy.uuid(id), !clock.quiet.silent(now) else { return nil }
            fields["permit"] = permit
            fields["request_id"] = id
            return bound("send", line, clock)
        case .receipt(let id):
            guard SnowPolicy.uuid(id) else { return nil }
            fields["request_id"] = id
            return Payload(action: "receipt", body: fields, clock: nil)
        case .revoke:
            return Payload(action: "revoke", body: fields, clock: nil)
        }
    }
}

struct LetterProof: Decodable {
    let permit: String?
    let nonce: String?
    let expires_ms: Int64

    static func read(_ data: Data, challenge: Bool, now: Int64, ceiling: Int64) -> LetterProof? {
        let field = challenge ? "nonce" : "permit"
        guard let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              Set(json.keys) == [field, "expires_ms"],
              let value = try? JSONDecoder().decode(Self.self, from: data),
              let token = challenge ? value.nonce : value.permit, LetterOperation.signed(token),
              value.expires_ms > now && value.expires_ms <= ceiling,
              challenge || value.expires_ms == ceiling else { return nil }
        return value
    }

    static func withdrew(_ data: Data) -> Bool {
        struct Reply: Decodable { let enabled: Bool }
        guard let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              Set(json.keys) == ["enabled"] else { return false }
        return (try? JSONDecoder().decode(Reply.self, from: data).enabled) == false
    }
}

struct LetterReceipt: Decodable {
    enum Status: String, Decodable { case completed, failed, processing, missing, skipped, unknown }
    struct Usage: Decodable { let provider_calls: Int? }

    let request_id: String
    let status: Status
    let delivered: Bool
    let model_called: Bool?
    let usage: Usage
    let wait_seconds: Int64

    static func read(_ data: Data, request: String) -> LetterReceipt? {
        guard SnowPolicy.uuid(request),
              let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              Set(json.keys) == ["request_id", "status", "delivered", "model_called", "usage", "wait_seconds"],
              let counters = json["usage"] as? [String: Any], Set(counters.keys) == ["provider_calls"],
              let value = try? JSONDecoder().decode(Self.self, from: data), value.request_id == request,
              (0...7200).contains(value.wait_seconds), !value.delivered || value.status == .completed else { return nil }
        let absent = value.model_called == nil && value.usage.provider_calls == nil
        let used = value.model_called == true && value.usage.provider_calls == 1
        let unused = value.model_called == false && value.usage.provider_calls == 0
        switch value.status {
        case .completed: return used ? value : nil
        case .failed: return used || unused ? value : nil
        case .unknown: return used || absent ? value : nil
        case .processing, .missing: return absent ? value : nil
        case .skipped: return unused ? value : nil
        }
    }
}

/// All monetary transitions are durable before I/O. There is no operation
/// that produces a second send for an existing request, even after a crash.
struct DeviceLetterState: Codable, Equatable {
    enum Stop: String, Codable { case off, line, revoked, expired }

    struct Grant: Codable, Equatable {
        let stamp: Data
        let expires: Int64
        let permit: String
        let clock: LetterClock
        var change: LetterClock?
        var confirming = false
    }

    struct Attempt: Codable, Equatable {
        let id: String
        let started: Int64
        var checkAfter: Int64
    }

    let owner: String
    let session: String
    private(set) var grant: Grant?
    private(set) var withdrawUntil: Int64 = 0
    private(set) var attempt: Attempt?
    private(set) var unknown = [Attempt]()
    private(set) var nextAt: Int64 = 0
    private(set) var recent: [Int64] = []
    private(set) var stop = Stop.off

    init(_ binding: AccountBinding) {
        owner = binding.owner
        session = binding.session
    }

    var binding: AccountBinding? { AccountBinding(owner: owner, session: session) }
    var pending: Bool { withdrawUntil > 0 || attempt != nil || grant?.change != nil }

    var valid: Bool {
        guard binding != nil, recent.count <= 3, recent.allSatisfy({ $0 > 0 }),
              recent == recent.sorted(), nextAt >= 0, withdrawUntil >= 0 else { return false }
        for item in unknown + [attempt].compactMap({ $0 }) {
            guard SnowPolicy.uuid(item.id), item.started > 0, item.checkAfter >= item.started else { return false }
        }
        guard let grant else { return true }
        return withdrawUntil == 0 && grant.expires > 0 && grant.stamp.count == 32 &&
            LetterOperation.signed(grant.permit) && grant.clock.valid &&
            grant.change?.valid != false && (!grant.confirming || grant.change != nil)
    }

    mutating func close(_ reason: Stop = .off) {
        withdrawUntil = grant?.expires ?? withdrawUntil
        grant = nil
        stop = reason
    }

    mutating func expired(at now: Int64) {
        if let grant, grant.expires <= now { close(.expired) }
        if withdrawUntil <= now { withdrawUntil = 0 }
        recent.removeAll { $0 <= now - 7_200_000 }
        unknown.removeAll { $0.started <= now - 30 * 86_400_000 }
    }

    /// A lost consent acknowledgement leaves only a withdrawal, never a
    /// locally usable permit. A new grant needs a fresh challenge and alert.
    mutating func approving(expires: Int64, now: Int64) -> Bool {
        guard !pending, grant == nil, expires > now else { return false }
        withdrawUntil = expires
        return true
    }

    mutating func accepted(_ value: Grant, now: Int64) -> Bool {
        guard grant == nil, withdrawUntil == value.expires, value.expires > now,
              value.stamp.count == 32, value.clock.current(), value.change == nil,
              !value.confirming, LetterOperation.signed(value.permit) else { return false }
        withdrawUntil = 0
        grant = value
        stop = .off
        return true
    }

    mutating func withdrew() { withdrawUntil = 0 }

    /// Before confirmation the desired target may change. Once sent only a
    /// retry of that exact target is safe. A later change closes the old grant.
    mutating func prefer(_ clock: LetterClock) {
        guard let saved = grant, saved.change != clock, saved.clock != clock || saved.change != nil else { return }
        if saved.confirming || saved.clock == clock {
            close()
        } else {
            grant?.change = clock
        }
    }

    mutating func confirm(_ clock: LetterClock) -> Bool {
        guard grant?.change == clock, clock.current(), grant?.confirming == false else { return false }
        grant?.confirming = true
        return true
    }

    mutating func rebound(to clock: LetterClock, permit: String, expires: Int64, now: Int64) -> Bool {
        guard let saved = grant, saved.change == clock, saved.confirming, clock.current(),
              expires == saved.expires, expires > now, LetterOperation.signed(permit) else { return false }
        grant = Grant(stamp: saved.stamp, expires: expires, permit: permit, clock: clock)
        return true
    }

    mutating func reserve(now: Int64, stamp: Data) -> String? {
        expired(at: now)
        guard now > 0, now < 9_007_199_254_740_991, let grant, !pending, grant.stamp == stamp,
              grant.clock.current(), !grant.clock.quiet.silent(now), now >= nextAt,
              recent.count < 3 else { return nil }
        let id = UUID().uuidString.lowercased()
        recent.append(now)
        nextAt = now + 1_800_000
        attempt = Attempt(id: id, started: now, checkAfter: now + 60_000)
        return id
    }

    @discardableResult
    mutating func reconcile(_ receipt: LetterReceipt, lookup: Bool, now: Int64) -> Bool {
        guard let request = attempt, receipt.request_id == request.id, now >= request.started,
              now < 9_007_199_254_740_991 else { return false }
        nextAt = max(nextAt, now + receipt.wait_seconds * 1000)
        switch receipt.status {
        case .processing:
            attempt?.checkAfter = now + 60_000
        case .missing:
            // A send can be in transit before the server has reserved its ID.
            // A sustained absence is closed only by a later, read-only lookup.
            if lookup && now - request.started >= 1_800_000 {
                unknown.append(request)
                attempt = nil
                nextAt = max(nextAt, now + 60_000)
            } else {
                attempt?.checkAfter = now + 120_000
            }
        case .unknown:
            if lookup {
                unknown.append(request)
                attempt = nil
            } else {
                attempt?.checkAfter = now + 60_000
            }
        case .failed, .completed, .skipped:
            attempt = nil
        }
        return receipt.delivered
    }

    func snapshot(available: Bool, eligible: Bool) -> [String: Any] {
        let reason: String
        if grant?.change != nil && grant?.confirming == false && attempt == nil { reason = "clock" }
        else if pending { reason = "pending" }
        else if !available { reason = "system" }
        else if stop == .revoked || stop == .expired { reason = stop.rawValue }
        else if !eligible { reason = "line" }
        else { reason = grant == nil ? "off" : "ready" }
        return ["available": available && eligible, "enabled": grant != nil,
                "expiresAt": grant?.expires ?? 0, "pending": pending, "reason": reason]
    }
}

/// Commit the old session's stop and the next session's selection as one
/// Keychain update. Other rows keep only outstanding work and rate limits.
struct DeviceLetterBook: Codable, Equatable {
    private(set) var rows = [DeviceLetterState]()
    var active: DeviceLetterState? { rows.first { $0.grant != nil } }

    static func read(_ data: Data?) throws -> Self {
        guard let data else { return Self() }
        let book = try JSONDecoder().decode(Self.self, from: data)
        guard book.valid else { throw CocoaError(.fileReadCorruptFile) }
        return book
    }

    var valid: Bool {
        rows.allSatisfy(\.valid) && Set(rows.map(\.session)).count == rows.count &&
            rows.filter { $0.grant != nil }.count <= 1
    }

    subscript(_ account: AccountBinding) -> DeviceLetterState {
        get { rows.first { $0.binding == account } ?? DeviceLetterState(account) }
        set {
            rows.removeAll { $0.binding == account }
            rows.append(newValue)
        }
    }

    mutating func select(_ next: AccountBinding?, now: Int64) {
        for index in rows.indices {
            rows[index].expired(at: now)
            if rows[index].binding != next, rows[index].grant != nil { rows[index].close() }
        }
        let month = now - 30 * 86_400_000
        rows.removeAll {
            $0.binding != next && $0.withdrawUntil == 0 && $0.nextAt <= now && $0.recent.isEmpty &&
                ($0.attempt?.started ?? 0) < month && $0.unknown.isEmpty
        }
    }
}
