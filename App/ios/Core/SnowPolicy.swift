import Foundation

enum SnowPolicy {
    static let origin = "https://snow.xiaob.dev"
    static let home = URL(string: origin + "/")!
    static let challenge = "challenges.cloudflare.com"
    static let sessionCookie = "__Host-snow_session"

    static func matches(_ value: String, _ expression: String) -> Bool {
        value.range(of: "\\A(?:" + expression + ")\\z", options: .regularExpression) != nil
    }

    static func uuid(_ value: String) -> Bool {
        matches(value, "[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}")
    }

    static func document(_ url: URL?) -> Bool {
        guard let url, let parts = URLComponents(url: url, resolvingAgainstBaseURL: false),
              parts.scheme == "https", parts.host == home.host, parts.port == nil,
              parts.user == nil, parts.password == nil, parts.query == nil else { return false }
        return ["/", "/index.html"].contains(parts.percentEncodedPath)
    }

    static func frame(_ url: URL?) -> Bool {
        guard let url else { return false }
        return url.scheme == "https" && url.host == challenge && url.port == nil &&
               url.user == nil && url.password == nil
    }

    static func external(_ url: URL?) -> Bool {
        guard let url else { return false }
        // Only fixed information pages. No login, provider checkout or arbitrary
        // relay URL can be opened by a document using the native bridge.
        if ["https://xiaob.dev/projects/project-snow/",
            "https://help.aliyun.com/zh/model-studio/model-pricing"].contains(url.absoluteString) { return true }
        return ["/privacy", "/privacy/", "/privacy/index.html", "/official/"].contains {
            url.absoluteString == origin + $0
        }
    }

    // The bridge only serves non-executable material. Do not normalize or
    // percent-decode a request into a hit that the Android policy would reject.
    static func mime(_ path: String) -> String? {
        guard path.utf8.count + origin.utf8.count <= 400, !path.contains(".."),
              matches(path, #"/(?:assets|media|spine-stage|wardrobe|shared/brand)/(?:[A-Za-z0-9_-][A-Za-z0-9_.-]*/)*[A-Za-z0-9_-][A-Za-z0-9_.-]*\.(?:webp|png|json|atlas)"#)
        else { return nil }
        switch path.split(separator: ".").last {
        case "webp": return "image/webp"
        case "png": return "image/png"
        case "json": return "application/json"
        case "atlas": return "text/plain"
        default: return nil
        }
    }

    static func newer(_ candidate: String, than current: String) -> Bool {
        let version = #"(?:0|[1-9][0-9]{0,5})(?:\.(?:0|[1-9][0-9]{0,5})){1,2}"#
        guard matches(candidate, version), matches(current, version) else { return false }
        func parts(_ value: String) -> [Int] {
            let result = value.split(separator: ".").compactMap { Int($0) }
            return result.count == 2 ? result + [0] : result
        }
        return parts(current).lexicographicallyPrecedes(parts(candidate))
    }
}

struct AccountBinding: Equatable {
    let owner: String
    let session: String

    init?(owner: String, session: String) {
        guard SnowPolicy.matches(owner, "[a-f0-9]{64}"), SnowPolicy.uuid(session) else { return nil }
        self.owner = owner
        self.session = session
    }
}

struct LocalLine: Codable, Equatable {
    let credential: String
    let provider: String
    let model: String
    let expiresAt: Int64
    let retention: String
    var relayBase: String?
    var relayHost: String?

    func valid(at milliseconds: Int64) -> Bool {
        let hours: [String: Int64] = ["2h": 2, "24h": 24, "3d": 72, "7d": 168, "30d": 720]
        guard let duration = hours[retention], expiresAt > milliseconds,
              expiresAt <= milliseconds + duration * 3_600_000 + 60_000,
              provider != "codex_subscription", SnowPolicy.matches(provider, "[A-Za-z0-9_-]{1,24}"),
              (96...8192).contains(credential.utf8.count), credential.utf8.count % 4 != 1,
              SnowPolicy.matches(credential, "[A-Za-z0-9_-]+"), model.count <= 200,
              model.rangeOfCharacter(from: .controlCharacters) == nil else { return false }
        if provider != "relay" { return (relayBase ?? "").isEmpty && (relayHost ?? "").isEmpty }
        guard let base = relayBase, base.count <= 255, let declared = relayHost,
              let url = URL(string: base), let host = url.host?.lowercased(), !host.isEmpty,
              url.scheme?.lowercased() == "https", url.user == nil, url.password == nil,
              url.port == nil || url.port == 443,
              url.query == nil, url.fragment == nil else { return false }
        return declared == (host.hasSuffix(".") ? String(host.dropLast()) : host)
    }
}

// Only APNs clicks enter this mailbox. Messages remain on the authenticated
// server. Wait for the web listener and a live account, even on a cold start.
struct ArrivalQueue {
    private(set) var pending: String?
    private var delivered = [String]()
    var ready = false
    var foreground = false
    var signedIn = false

    mutating func enqueue(_ id: String) {
        guard SnowPolicy.uuid(id), !delivered.contains(id) else { return }
        pending = id
    }

    mutating func next() -> String? {
        guard ready, foreground, signedIn, let event = pending else { return nil }
        pending = nil
        delivered.append(event)
        if delivered.count > 64 { delivered.removeFirst() }
        return event
    }

    mutating func leave() {
        pending = nil
        delivered.removeAll()
        signedIn = false
    }
}
