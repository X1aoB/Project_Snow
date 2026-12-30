import Foundation

/// Payload accepted only from the app's fixed-origin, read-only records route.
/// No message text, push credentials or provider data are needed to make this choice.
struct CloudFilters: Codable, Equatable {
    struct Quiet: Codable, Equatable {
        let enabled: Bool
        let start: String
        let end: String
        let timeZone: String

        private var zone: TimeZone? {
            timeZone == "local" ? .autoupdatingCurrent : TimeZone(identifier: timeZone)
        }

        var valid: Bool {
            let time = "(?:[01][0-9]|2[0-3]):[0-5][0-9]"
            return SnowPolicy.matches(start, time) && SnowPolicy.matches(end, time) && start != end &&
                SnowPolicy.matches(timeZone, "[A-Za-z0-9_+/-]{1,80}") && zone != nil
        }

        func silent(_ ms: Int64) -> Bool {
            guard enabled else { return false }
            guard let zone else { return true }
            var calendar = Calendar(identifier: .gregorian)
            calendar.timeZone = zone
            let parts = calendar.dateComponents([.hour, .minute], from: Date(timeIntervalSince1970: Double(ms) / 1000))
            guard let hour = parts.hour, let minute = parts.minute else { return true }
            let time = String(format: "%02d:%02d", hour, minute)
            return start < end ? time >= start && time < end : time >= start || time < end
        }
    }

    let quiet: Quiet
    let muted: [String]

    static func room(_ id: String) -> Bool {
        SnowPolicy.matches(id, "[A-Za-z0-9_-]{1,56}")
    }

    var valid: Bool {
        quiet.valid && muted.count <= 512 && Set(muted).count == muted.count && muted.allSatisfy(Self.room)
    }
}

/// A stored cursor alone cannot arm a background task. For each transition
/// out of the foreground, the current page must acknowledge its latest
/// successful checkpoint under the current account, once.
struct CloudWake {
    private var ticket: String?
    private(set) var ready = false
    private(set) var confirmed = false

    mutating func foreground() {
        ticket = nil
        confirmed = false
    }

    mutating func invalidate() {
        foreground()
        ready = false
    }

    mutating func synced() { ready = true }

    mutating func resign() -> String {
        let value = UUID().uuidString.lowercased()
        ticket = value
        confirmed = false
        return value
    }

    mutating func confirm(_ id: String, cursor: String, stored: String) -> Bool {
        guard ready, ticket == id, !confirmed, !cursor.isEmpty, cursor == stored else { return false }
        ticket = nil
        confirmed = true
        return true
    }
}

struct CloudSubscription: Codable, Equatable {
    let owner: String
    let session: String
    var cursor: String
    var since: Int64
    var filters: CloudFilters

    var binding: AccountBinding? { AccountBinding(owner: owner, session: session) }

    var valid: Bool {
        binding != nil && filters.valid && since > 0 && (cursor.isEmpty || Self.position(cursor) != nil)
    }

    static func position(_ cursor: String) -> Int64? {
        guard cursor.utf8.count <= 32,
              SnowPolicy.matches(cursor, "[0-9a-f]{12}\\.(?:0|[1-9][0-9]{0,18})") else { return nil }
        return Int64(cursor.dropFirst(13))
    }

    /// The first cursor must come from a completed foreground synchronization.
    /// Ignore a delayed acknowledgement for a lower position on the same timeline.
    mutating func acknowledge(_ value: String, now: Int64) -> Bool {
        guard let position = Self.position(value), now > 0 else { return false }
        if value.prefix(12) == cursor.prefix(12), let old = Self.position(cursor), old > position {
            return false
        }
        cursor = value
        since = max(since, now)
        return true
    }

    struct Item: Codable, Equatable {
        let kind: String
        let room: String
        let created_ms: Int64

        func fresh(at now: Int64) -> Bool {
            now > 0 && now <= Int64.max - 120_000 && created_ms > 0 &&
                created_ms >= now - 6 * 3_600_000 && created_ms <= now + 120_000
        }
    }

    enum Delivery: Equatable { case silent, list, single(Item) }

    private struct Page: Decodable {
        let reset: Bool
        let more: Bool
        let cursor: String
        let items: [Item]
    }

    /// nil means invalid or ambiguous, so never advance. A reset or an incomplete
    /// batch parks the job until the UI supplies another real sync checkpoint.
    mutating func consume(_ bytes: Data, now: Int64) -> Delivery? {
        guard valid, let previous = Self.position(cursor), now > 0, now <= Int64.max - 120_000,
              bytes.count <= 32 * 1024,
              let json = try? JSONSerialization.jsonObject(with: bytes) as? [String: Any],
              Set(json.keys) == ["cursor", "reset", "more", "items"],
              let rows = json["items"] as? [[String: Any]], rows.count <= 96,
              rows.allSatisfy({ Set($0.keys) == ["kind", "room", "created_ms"] }),
              let page = try? JSONDecoder().decode(Page.self, from: bytes),
              let next = Self.position(page.cursor) else { return nil }
        if page.reset || page.more {
            guard page.items.isEmpty else { return nil }
            cursor = ""
            return .silent
        }
        guard page.cursor.prefix(12) == cursor.prefix(12), next >= previous,
              next > previous || page.items.isEmpty else { return nil }
        var rooms = Set<String>(), deliver = false
        let muted = Set(filters.muted)
        for item in page.items {
            guard ["thread", "group"].contains(item.kind), CloudFilters.room(item.room),
                  rooms.insert(item.kind + ":" + item.room).inserted,
                  item.created_ms > 0 && item.created_ms <= now + 120_000 else { return nil }
            if item.created_ms > since && item.fresh(at: now) &&
                !(item.kind == "group" && muted.contains(item.room)) && !filters.quiet.silent(item.created_ms) {
                deliver = true
            }
        }
        cursor = page.cursor
        // The cursor de-duplicates pulls. Keep the time floor at foreground sync,
        // so late uploads after the last background check are still eligible.
        guard deliver, !filters.quiet.silent(now) else { return .silent }
        // Records already coalesces messages by (kind, room). Never pick a
        // winner from a multi-room page, even if some rooms were muted.
        return page.items.count == 1 ? .single(page.items[0]) : .list
    }
}
