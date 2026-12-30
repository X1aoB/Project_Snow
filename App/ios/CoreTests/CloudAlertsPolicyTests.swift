import Foundation
import XCTest
@testable import SnowCore

final class CloudAlertsPolicyTests: XCTestCase {
    // 2026-01-01 12:00:00 UTC
    let noon: Int64 = 1_767_268_800_000
    let hour: Int64 = 3_600_000
    let initial = "fedcba987654.1"
    let next = "fedcba987654.9"

    func make(_ zone: String = "UTC", start: String = "22:00", end: String = "06:00") -> CloudSubscription {
        CloudSubscription(owner: String(repeating: "f", count: 64),
                          session: "12345678-1234-4567-8123-123456789012", cursor: initial, since: noon - 12 * hour,
                          filters: CloudFilters(quiet: .init(enabled: true, start: start, end: end, timeZone: zone),
                                                muted: ["one"]))
    }

    func item(_ when: Int64, _ kind: String = "thread", _ room: String = "one") -> [String: Any] {
        ["kind": kind, "room": room, "created_ms": when]
    }

    func page(_ rows: [[String: Any]], cursor: String? = nil, reset: Bool = false, more: Bool = false) -> Data {
        try! JSONSerialization.data(withJSONObject: [
            "cursor": cursor ?? next, "reset": reset, "more": more, "items": rows
        ])
    }

    func testOneHandoffPerSuccessfulForegroundSyncAndTransition() {
        var wake = CloudWake()
        let beforeSync = wake.resign()
        XCTAssertFalse(wake.confirm(beforeSync, cursor: initial, stored: initial))
        wake.foreground()
        wake.synced()
        XCTAssertFalse(wake.confirm(beforeSync, cursor: initial, stored: initial))
        let valid = wake.resign()
        XCTAssertFalse(wake.confirm(valid, cursor: next, stored: initial))
        XCTAssertFalse(wake.confirm(valid, cursor: "", stored: ""))
        XCTAssertTrue(wake.confirm(valid, cursor: initial, stored: initial))
        XCTAssertFalse(wake.confirm(valid, cursor: initial, stored: initial))
        XCTAssertTrue(wake.confirmed)
        let stale = wake.resign()
        XCTAssertFalse(wake.confirmed)
        let current = wake.resign()
        XCTAssertFalse(wake.confirm(stale, cursor: initial, stored: initial))
        XCTAssertTrue(wake.confirm(current, cursor: initial, stored: initial))
        wake.foreground()
        XCTAssertFalse(wake.confirmed)
    }

    func testPauseOrFailedVaultWriteCannotReuseAnOldSubscription() {
        var wake = CloudWake()
        wake.synced()
        let pending = wake.resign()
        wake.invalidate()
        XCTAssertFalse(wake.ready)
        XCTAssertFalse(wake.confirm(pending, cursor: initial, stored: initial))
        let second = wake.resign()
        XCTAssertFalse(wake.confirm(second, cursor: initial, stored: initial))
        wake.foreground()
        wake.synced()
        let valid = wake.resign()
        XCTAssertTrue(wake.confirm(valid, cursor: next, stored: next))
        wake.invalidate()
        XCTAssertFalse(wake.confirmed)
    }

    func testBoundCheckpointsOnly() throws {
        var tracker = make()
        let data = try JSONEncoder().encode(tracker)
        XCTAssertEqual(try JSONDecoder().decode(CloudSubscription.self, from: data), tracker)
        XCTAssertTrue(tracker.valid)
        XCTAssertEqual(CloudSubscription.position("123456789abc.0"), 0)
        XCTAssertEqual(CloudSubscription.position("123456789abc.9223372036854775807"), Int64.max)
        for invalid in ["", "abc.0", "123456789abc.01", "123456789abc.9223372036854775808", initial + "&q=0",
                        initial + "\n", "123456789ABC.1", "123456789abc.-1"] {
            XCTAssertFalse(tracker.acknowledge(invalid, now: noon))
        }
        XCTAssertTrue(tracker.acknowledge(next, now: noon))
        XCTAssertFalse(tracker.acknowledge(initial, now: noon + 1))
        XCTAssertEqual(tracker.cursor, next)
        XCTAssertTrue(tracker.acknowledge("123456789abc.0", now: noon + 2))
        XCTAssertEqual(tracker.since, noon + 2)
    }

    func testNoDuplicatesMutedOrExpired() {
        var tracker = make()
        let fresh = page([item(noon, "group", "one"), item(noon - 1), item(noon - 2, "group", "two")])
        XCTAssertEqual(tracker.consume(fresh, now: noon), .list)
        XCTAssertEqual(tracker.cursor, next)
        XCTAssertNil(tracker.consume(fresh, now: noon))
        XCTAssertEqual(tracker.consume(page([]), now: noon), .silent)
        for old in [page([item(noon, "group")]), page([item(noon - 6 * hour - 1)]), page([])] {
            tracker = make()
            XCTAssertEqual(tracker.consume(old, now: noon), .silent)
            XCTAssertEqual(tracker.cursor, next)
        }
        tracker = make()
        XCTAssertTrue(tracker.acknowledge(initial, now: noon))
        XCTAssertEqual(tracker.consume(page([item(noon)]), now: noon + 1000), .silent)
    }

    func testQuietWhenSentOrWhenReceivedAndAtMidnight() {
        var tracker = make("Asia/Shanghai")
        XCTAssertTrue(tracker.filters.quiet.silent(noon + 2 * hour))
        XCTAssertTrue(tracker.filters.quiet.silent(noon + 4 * hour))
        XCTAssertFalse(tracker.filters.quiet.silent(noon + 10 * hour))
        XCTAssertEqual(tracker.consume(page([item(noon)]), now: noon + 2 * hour), .silent)
        tracker = make("UTC", start: "09:00", end: "11:30")
        XCTAssertEqual(tracker.consume(page([item(noon - 2 * hour)]), now: noon), .silent)
        XCTAssertFalse(make("missing/tz").valid)
        XCTAssertFalse(make(start: "25:60").valid)
        XCTAssertFalse(make(start: "06:00").valid)
    }

    func testResetOrOverflowParksWithoutScanningHistory() {
        for payload in [page([], reset: true), page([], more: true)] {
            var tracker = make()
            XCTAssertEqual(tracker.consume(payload, now: noon), .silent)
            XCTAssertEqual(tracker.cursor, "")
            XCTAssertNil(tracker.consume(page([item(noon)]), now: noon))
            XCTAssertTrue(tracker.acknowledge(initial, now: noon))
            XCTAssertEqual(tracker.consume(page([item(noon + 10)]), now: noon + 1000),
                           .single(.init(kind: "thread", room: "one", created_ms: noon + 10)))
        }
    }

    func testOnlyOneUnambiguousRoomCanSupplyATarget() {
        var tracker = make()
        XCTAssertEqual(tracker.consume(page([item(noon, "group", "two")]), now: noon),
                       .single(.init(kind: "group", room: "two", created_ms: noon)))
        tracker = make()
        XCTAssertEqual(tracker.consume(page([item(noon), item(noon, "group")]), now: noon), .list)
    }

    func testUntrustedPagesNeverChangeTheSavedPosition() {
        var tracker = make()
        var unexpected = item(noon)
        unexpected["text"] = "not expected"
        let badPages = [Data(), Data(count: 32769), page([unexpected]), page([item(noon, "letter")]),
                        page([item(noon, "thread", "a/b")]), page([item(noon + 120_001)]),
                        page([item(noon), item(noon)]), page([item(noon)], reset: true),
                        page([], cursor: "000000000000.2"), page([], cursor: "fedcba987654.0"),
                        page((1...97).map { item(noon, "group", String($0)) })]
        for payload in badPages {
            XCTAssertNil(tracker.consume(payload, now: noon))
            XCTAssertEqual(tracker, make())
        }
    }
}
