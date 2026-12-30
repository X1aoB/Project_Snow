import XCTest
@testable import SnowCore

final class SnowPolicyTests: XCTestCase {
    private let id = "12345678-1234-4567-8123-123456789012"

    func testDocumentAndChallengeAreDisjoint() {
        XCTAssertTrue(SnowPolicy.document(SnowPolicy.home))
        XCTAssertTrue(SnowPolicy.document(URL(string: SnowPolicy.origin + "/index.html#home")))
        for text in ["https://snow.xiaob.dev.evil.invalid/", "https://u@snow.xiaob.dev/",
                     "https://snow.xiaob.dev:444/", "https://snow.xiaob.dev/official/",
                     "https://snow.xiaob.dev/?x", "https://snow.xiaob.dev/%69ndex.html", "file:///index.html"] {
            XCTAssertFalse(SnowPolicy.document(URL(string: text)))
        }
        let challenge = URL(string: "https://challenges.cloudflare.com/test")
        XCTAssertTrue(SnowPolicy.frame(challenge))
        XCTAssertFalse(SnowPolicy.document(challenge))
        XCTAssertFalse(SnowPolicy.frame(URL(string: "https://challenges.cloudflare.com.evil.invalid/")))
        XCTAssertTrue(SnowPolicy.external(URL(string: SnowPolicy.origin + "/privacy/")))
        XCTAssertFalse(SnowPolicy.external(URL(string: SnowPolicy.origin + "/privacy/?x")))
    }

    func testOnlyFixedInformationPagesCanLeaveTheWebView() {
        for address in ["https://xiaob.dev/projects/project-snow/",
                        "https://help.aliyun.com/zh/model-studio/model-pricing"] {
            let page = URL(string: address)
            XCTAssertTrue(SnowPolicy.external(page))
            XCTAssertFalse(SnowPolicy.document(page))
            XCTAssertFalse(SnowPolicy.frame(page))
            for invalid in [address + "extra", address + "?next=x", address + "#info",
                            address.replacingOccurrences(of: "https:", with: "http:"),
                            address.replacingOccurrences(of: "https://", with: "https://u@"),
                            address.replacingOccurrences(of: "://", with: "://other.test/")] {
                XCTAssertFalse(SnowPolicy.external(URL(string: invalid)))
            }
        }
        XCTAssertFalse(SnowPolicy.external(URL(string: "https://api.example.com/v1")))
        XCTAssertFalse(SnowPolicy.external(URL(string: "https://xiaob.dev/")))
    }

    func testResidentAndVersionBoundaries() {
        XCTAssertEqual(SnowPolicy.mime("/shared/brand/xiaoji-icon-192.png"), "image/png")
        XCTAssertEqual(SnowPolicy.mime("/spine-stage/release/actor.atlas"), "text/plain")
        for path in ["/media/../a.webp", "/assets/x.js", "/media/%2e%2E.json",
                     "/assets/a.png?x", "/public/v2/account", "/media//x.json", "/assets/a.svg"] {
            XCTAssertNil(SnowPolicy.mime(path))
        }
        XCTAssertTrue(SnowPolicy.newer("2.10.0", than: "2.9.1"))
        XCTAssertFalse(SnowPolicy.newer("2.1", than: "2.1.0"))
        XCTAssertFalse(SnowPolicy.newer("2.1.0-beta", than: "2.0.0"))
    }

    func testLocalLineRestrictions() {
        var line = LocalLine(credential: String(repeating: "x", count: 150), provider: "test",
                             model: "demo", expiresAt: 2000, retention: "2h")
        XCTAssertTrue(line.valid(at: 1000))
        XCTAssertFalse(line.valid(at: 2000))
        line = LocalLine(credential: "acct1." + line.credential, provider: "test",
                         model: "demo", expiresAt: 2000, retention: "2h")
        XCTAssertFalse(line.valid(at: 1000))
        line = LocalLine(credential: String(repeating: "z", count: 120), provider: "relay",
                         model: "demo", expiresAt: 2000, retention: "2h",
                         relayBase: "https://example.invalid/v1", relayHost: "example.invalid")
        XCTAssertTrue(line.valid(at: 1000))
        line.relayBase = "https://person@example.invalid/v1"
        XCTAssertFalse(line.valid(at: 1000))
    }

    func testDelayedLoginAndRepeatedPushClicks() {
        var queue = ArrivalQueue()
        queue.enqueue("other")
        XCTAssertNil(queue.pending)
        queue.enqueue(id)
        queue.ready = true
        queue.foreground = true
        XCTAssertNil(queue.next())
        queue.signedIn = true
        XCTAssertEqual(queue.next(), id)
        queue.enqueue(id)
        XCTAssertNil(queue.next())
        queue.foreground = false
        queue.enqueue("22345678-1234-4567-8123-123456789012")
        XCTAssertNil(queue.next())
        queue.leave()
        XCTAssertNil(queue.pending)
    }
}
