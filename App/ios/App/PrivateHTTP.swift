import Foundation
import CryptoKit
import WebKit

/// These are the only authenticated requests the native side can issue.
/// A web content process cannot choose a URL, cookie, method or extra headers.
final class PrivateHTTP: NSObject, URLSessionTaskDelegate {
    enum Failure: Error { case noSession, rejected, invalidRecordsSession, invalidDeviceGrant }
    static let shared = PrivateHTTP()

    private lazy var client: URLSession = {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.urlCache = nil
        configuration.httpCookieStorage = nil
        configuration.urlCredentialStorage = nil
        configuration.httpShouldSetCookies = false
        configuration.timeoutIntervalForRequest = 10
        configuration.timeoutIntervalForResource = 15
        return URLSession(configuration: configuration, delegate: self, delegateQueue: nil)
    }()

    func urlSession(_ session: URLSession, task: URLSessionTask,
                    willPerformHTTPRedirection response: HTTPURLResponse, newRequest request: URLRequest,
                    completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }

    @MainActor private func cookie() async -> HTTPCookie? {
        let store = WKWebsiteDataStore.default().httpCookieStore
        let cookies: [HTTPCookie] = await withCheckedContinuation { continuation in
            store.getAllCookies { continuation.resume(returning: $0) }
        }
        return cookies.first {
            $0.name == SnowPolicy.sessionCookie && $0.domain == SnowPolicy.home.host &&
            $0.path == "/" && $0.isSecure && $0.isHTTPOnly &&
            ($0.expiresDate ?? Date.distantFuture) > Date() &&
            SnowPolicy.matches($0.value, "sns1_[A-Za-z0-9_-]{43}")
        }
    }

    @MainActor private func request(_ path: String) async throws -> URLRequest {
        guard let cookie = await cookie() else { throw Failure.noSession }
        var request = URLRequest(url: URL(string: SnowPolicy.origin + path)!)
        request.httpShouldHandleCookies = false
        request.cachePolicy = .reloadIgnoringLocalCacheData
        request.setValue(cookie.name + "=" + cookie.value, forHTTPHeaderField: "Cookie")
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        return request
    }

    @MainActor func verify(_ binding: AccountBinding?) async -> Bool {
        guard let binding else { return await cookie() == nil }
        struct Account: Decodable {
            struct Profile: Decodable { let purge_after_ms: Int64? }
            let signed_in: Bool
            let history_scope: String
            let session_id: String
            let account: Profile
        }
        do {
            let request = try await request("/public/v2/account")
            let data = try await read(request, maxBytes: 128 * 1024)
            let account = try JSONDecoder().decode(Account.self, from: data)
            return account.signed_in && account.history_scope == binding.owner &&
                   account.session_id == binding.session && (account.account.purge_after_ms ?? 0) == 0
        } catch { return false }
    }

    @MainActor private func pushRequest(_ action: String, _ binding: AccountBinding,
                                        _ body: [String: String]) async throws -> URLRequest {
        var request = try await request("/public/v2/notifications/apns/" + action)
        request.httpMethod = "POST"
        request.setValue(SnowPolicy.origin, forHTTPHeaderField: "Origin")
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.setValue(binding.session, forHTTPHeaderField: "X-Snow-Record-Session")
        request.httpBody = try JSONSerialization.data(withJSONObject: body)
        try Task.checkCancellation()
        return request
    }

    @MainActor func pushPermit(binding: AccountBinding, installation: String, consent: PushConsent,
                               token: Data) async throws -> String {
        struct Permit: Decodable { let permit_id: String }
        guard consent.permits(binding), SnowPolicy.uuid(installation),
              (1...256).contains(token.count) else { throw Failure.rejected }
        let request = try await pushRequest("permit", binding, [
            "installation_id": installation, "consent_id": consent.id,
            "token_digest": SHA256.hash(data: token).map { String(format: "%02x", $0) }.joined()
        ])
        let data = try await read(request, maxBytes: 256)
        let permit = try JSONDecoder().decode(Permit.self, from: data)
        guard SnowPolicy.uuid(permit.permit_id) else { throw Failure.rejected }
        return permit.permit_id
    }

    @MainActor func push(binding: AccountBinding, installation: String, consent: PushConsent,
                         registration: (token: Data, permit: String)? = nil) async throws {
        guard consent.canWithdraw(binding), SnowPolicy.uuid(installation) else { throw Failure.rejected }
        var body = ["installation_id": installation, "consent_id": consent.id]
        let action: String
        if let registration {
            guard consent.permits(binding), SnowPolicy.uuid(registration.permit), (1...256).contains(registration.token.count),
                  let environment = Bundle.main.object(forInfoDictionaryKey: "SnowAPNSEnvironment") as? String,
                  ["sandbox", "production"].contains(environment) else { throw Failure.rejected }
            action = "register"
            body["environment"] = environment
            body["device_token"] = registration.token.map { String(format: "%02x", $0) }.joined()
            body["permit_id"] = registration.permit
        } else {
            action = "revoke"
            body["target_session_id"] = consent.session
        }
        let request = try await pushRequest(action, binding, body)
        let (_, response) = try await client.bytes(for: request)
        guard (response as? HTTPURLResponse)?.statusCode == 204 else { throw Failure.rejected }
    }

    @MainActor func recordAlerts(binding: AccountBinding, cursor: String) async throws -> Data {
        guard CloudSubscription.position(cursor) != nil else { throw Failure.rejected }
        var query = try await request("/public/v2/records/notifications?cursor=" + cursor)
        query.setValue(binding.session, forHTTPHeaderField: "X-Snow-Record-Session")
        try Task.checkCancellation()
        return try await read(query, maxBytes: 32 * 1024, records: true)
    }

    /// Only the signed-in device letter coordinator can construct these
    /// operations. Recheck its lease after WebKit's asynchronous cookie read.
    @MainActor func deviceLetter(_ operation: LetterOperation, binding: AccountBinding,
                                 installation: String, current: () -> Bool) async throws -> Data {
        let now = Int64(Date().timeIntervalSince1970 * 1000)
        guard let payload = operation.payload(installation: installation, now: now) else { throw Failure.rejected }
        var query = try await request("/public/v2/letters/device/" + payload.action)
        try Task.checkCancellation()
        guard current() else { throw CancellationError() }
        query.httpMethod = "POST"
        query.setValue(SnowPolicy.origin, forHTTPHeaderField: "Origin")
        query.setValue("application/json", forHTTPHeaderField: "Content-Type")
        query.setValue(binding.session, forHTTPHeaderField: "X-Snow-Record-Session")
        query.setValue("1", forHTTPHeaderField: "X-Snow-Phone-Letters")
        if let clock = payload.clock {
            query.setValue(clock.zone, forHTTPHeaderField: "X-Snow-Time-Zone")
            query.setValue(clock.header, forHTTPHeaderField: "X-Snow-Quiet")
        }
        query.httpBody = try JSONSerialization.data(withJSONObject: payload.body)
        return try await read(query, maxBytes: 4096, device: true)
    }

    @MainActor private func read(_ request: URLRequest, maxBytes: Int, records: Bool = false,
                                 device: Bool = false) async throws -> Data {
        let (stream, response) = try await client.bytes(for: request)
        if records, let http = response as? HTTPURLResponse, [401, 403, 409].contains(http.statusCode) {
            throw Failure.invalidRecordsSession
        }
        if device, let http = response as? HTTPURLResponse, [400, 401, 403, 409, 410, 422].contains(http.statusCode) {
            throw Failure.invalidDeviceGrant
        }
        guard let http = response as? HTTPURLResponse, http.statusCode == 200,
              response.expectedContentLength <= maxBytes else { throw Failure.rejected }
        var data = Data()
        for try await byte in stream {
            guard data.count < maxBytes else { throw Failure.rejected }
            data.append(byte)
        }
        return data
    }

    /// User-initiated, no app cookies. Never navigate to a URL in the response.
    @MainActor func storeVersion(id: String) async throws -> (String, String)? {
        guard SnowPolicy.matches(id, "[1-9][0-9]{5,15}"),
              let url = URL(string: "https://itunes.apple.com/lookup?id=" + id + "&country=cn") else {
            return nil
        }
        struct Record: Decodable {
            let trackId: Int64
            let bundleId: String
            let version: String
            let releaseNotes: String?
        }
        struct Lookup: Decodable { let results: [Record] }
        let data = try await read(URLRequest(url: url), maxBytes: 512 * 1024)
        let response = try JSONDecoder().decode(Lookup.self, from: data)
        guard let app = response.results.first(where: {
            String($0.trackId) == id && $0.bundleId == Bundle.main.bundleIdentifier
        }) else { return nil }
        return (app.version, String((app.releaseNotes ?? "").prefix(1500)))
    }
}
