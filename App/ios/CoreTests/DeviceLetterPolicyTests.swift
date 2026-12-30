import Foundation
import XCTest
@testable import SnowCore

final class DeviceLetterPolicyTests: XCTestCase {
    let noon: Int64 = 1_767_268_800_000
    let half: Int64 = 1_800_000
    let stamp = Data(repeating: 9, count: 32)
    let account = AccountBinding(owner: String(repeating: "b", count: 64),
                                 session: "00000001-0000-4000-8000-100000000000")!
    let installation = "11111111-2222-4333-8444-555555555555"
    var expires: Int64 { noon + 86_400_000 }
    var line: LocalLine {
        LocalLine(credential: String(repeating: "q", count: 152), provider: "fixture", model: "synthetic",
                  expiresAt: expires, retention: "24h")
    }

    func clock(_ zone: String = "UTC", enabled: Bool = true, start: String = "22:00",
               end: String = "06:00") -> LetterClock {
        LetterClock(.init(enabled: enabled, start: start, end: end, timeZone: zone))!
    }

    func granted(_ clock: LetterClock? = nil) -> DeviceLetterState {
        var state = DeviceLetterState(account)
        XCTAssertTrue(state.approving(expires: expires, now: noon))
        let value = DeviceLetterState.Grant(stamp: stamp, expires: expires, permit: "a.b", clock: clock ?? self.clock())
        XCTAssertTrue(state.accepted(value, now: noon))
        return state
    }

    func receipt(_ id: String, _ status: String = "completed", wait: Int = 0) throws -> LetterReceipt {
        let called = ["processing", "missing", "unknown"].contains(status)
            ? "null" : status == "skipped" ? "false" : "true"
        let count = called == "null" ? "null" : called == "true" ? "1" : "0"
        let json = """
        {"request_id":"\(id)","status":"\(status)","delivered":\(status == "completed"),"model_called":\(called),
         "usage":{"provider_calls":\(count)},"wait_seconds":\(wait)}
        """
        return try XCTUnwrap(LetterReceipt.read(Data(json.utf8), request: id))
    }

    func testFixedOperationsExcludeLineFromLookupAndWithdrawal() throws {
        let id = UUID().uuidString.lowercased()
        let grant = clock(enabled: false)
        let cases: [(LetterOperation, String, Set<String>)] = [
            (.challenge(line, grant), "challenge", []),
            (.consent(line, grant, nonce: "a.b"), "consent",
             ["nonce", "accepted_cost_notice", "accepted_inbox_30d", "notice_version"]),
            (.send(line, grant, permit: "a.b", request: id), "send", ["permit", "request_id"]),
            (.clock(line, grant, permit: "a.b"), "clock", ["permit"]),
            (.receipt(id), "receipt", ["request_id"]),
            (.revoke, "revoke", [])
        ]
        for (action, name, extra) in cases {
            let payload = try XCTUnwrap(action.payload(installation: installation, now: noon))
            let readOnly = name == "receipt" || name == "revoke"
            var keys = extra.union(["installation_id"])
            if !readOnly { keys.formUnion(["credential", "model", "provider"]) }
            XCTAssertEqual(payload.action, name)
            XCTAssertEqual(Set(payload.body.keys), keys)
            XCTAssertEqual(payload.clock?.header, readOnly ? nil : "off")
            XCTAssertEqual(payload.clock?.zone, readOnly ? nil : "UTC")
            XCTAssertNil(action.payload(installation: "malformed", now: noon))
            if !readOnly { XCTAssertNil(action.payload(installation: installation, now: expires)) }
        }
        XCTAssertEqual(clock().header, "22:00-06:00")
        let invalid = LetterOperation.send(line, clock(), permit: "bad", request: id)
        XCTAssertNil(invalid.payload(installation: installation, now: noon))
        let silent = LetterOperation.send(line, clock(start: "10:00", end: "14:00"), permit: "a.b", request: id)
        XCTAssertNil(silent.payload(installation: installation, now: noon))
        XCTAssertNil(LetterOperation.receipt("../send").payload(installation: installation, now: noon))
    }

    func testDeviceLineMatchesServerProviderAndModelBeforeChallenge() {
        func eligible(_ name: String, provider: String = "openai") -> Bool {
            let retained = LocalLine(credential: line.credential, provider: provider, model: name,
                                     expiresAt: expires, retention: "24h")
            // This stricter check applies only to a paid device operation.
            XCTAssertTrue(retained.valid(at: noon))
            return LetterOperation.challenge(retained, clock()).payload(installation: installation, now: noon) != nil
        }
        XCTAssertFalse(eligible("fixture", provider: "OpenAI"))
        XCTAssertFalse(eligible(""))
        XCTAssertFalse(eligible(" fixture"))
        XCTAssertFalse(eligible("fixture\u{00a0}"))
        XCTAssertTrue(eligible("fixture model"))
        // Pydantic counts Unicode scalars, while Swift String.count counts graphemes.
        let limit = String(repeating: "a\u{0301}", count: 100)
        XCTAssertTrue(eligible(limit))
        XCTAssertFalse(eligible(limit + "a"))
    }

    func testProofAndReceiptRejectExtraFieldsInconsistentUsageOrExtendedDeadline() throws {
        let data = Data("{\"nonce\":\"abc.xyz\",\"expires_ms\":\(expires)}".utf8)
        XCTAssertNotNil(LetterProof.read(data, challenge: true, now: noon, ceiling: expires))
        XCTAssertNil(LetterProof.read(data, challenge: false, now: noon, ceiling: expires))
        let proof = Data("{\"permit\":\"abc.xyz\",\"expires_ms\":\(expires)}".utf8)
        for value in [expires - 1, expires + 1] {
            XCTAssertNil(LetterProof.read(proof, challenge: false, now: noon, ceiling: value))
        }
        XCTAssertTrue(LetterProof.withdrew(Data(#"{"enabled":false}"#.utf8)))
        XCTAssertFalse(LetterProof.withdrew(Data(#"{"enabled":0}"#.utf8)))
        let valid = """
        {"request_id":"\(installation)","status":"completed","model_called":true,"delivered":true,
         "wait_seconds":0,"usage":{"provider_calls":1}}
        """
        XCTAssertNotNil(LetterReceipt.read(Data(valid.utf8), request: installation))
        XCTAssertNil(LetterReceipt.read(Data(valid.utf8), request: account.session))
        for (before, after) in [("completed", "unknown"), ("completed", "missing"), ("completed", "other"),
                                ("true", "1"), ("provider_calls\":1", "provider_calls\":0"),
                                ("usage\"", "text\":\"synthetic\",\"usage\""), ("seconds\":0", "seconds\":7201")] {
            let bad = valid.replacingOccurrences(of: before, with: after)
            XCTAssertNil(LetterReceipt.read(Data(bad.utf8), request: installation))
        }
    }

    func testCrashAfterReservationCanOnlyLookupTheOriginalRequestEvenAfterClose() throws {
        var ledger = DeviceLetterBook()
        var state = granted()
        let id = try XCTUnwrap(state.reserve(now: noon, stamp: stamp))
        ledger[account] = state
        let bytes = try JSONEncoder().encode(ledger)
        let restored = try DeviceLetterBook.read(bytes)
        state = try XCTUnwrap(restored.active)
        XCTAssertEqual(state.attempt?.id, id)
        XCTAssertFalse(String(decoding: bytes, as: UTF8.self).contains(line.credential))
        XCTAssertNil(state.reserve(now: noon + 2 * half, stamp: stamp))
        XCTAssertFalse(state.reconcile(try receipt(account.session), lookup: true, now: noon + 1))
        XCTAssertFalse(state.reconcile(try receipt(id, "processing"), lookup: true, now: noon + 2))
        state.close()
        XCTAssertNil(state.grant)
        XCTAssertTrue(state.pending)
        XCTAssertFalse(state.approving(expires: expires, now: noon + half))
        XCTAssertEqual(state.attempt?.id, id)
        XCTAssertTrue(state.reconcile(try receipt(id), lookup: true, now: noon + half))
        XCTAssertNil(state.attempt)
        XCTAssertTrue(state.pending)
        state.withdrew()
        XCTAssertFalse(state.pending)
        XCTAssertNil(state.reserve(now: noon + 2 * half, stamp: stamp))
        XCTAssertThrowsError(try DeviceLetterBook.read(bytes.dropLast()))
    }

    func testFailureUnknownAndMissingNeverRefundSlotsOrResend() throws {
        var state = granted()
        let first = try XCTUnwrap(state.reserve(now: noon, stamp: stamp))
        state.reconcile(try receipt(first, "failed"), lookup: false, now: noon)
        XCTAssertNil(state.reserve(now: noon + half - 1, stamp: stamp))
        let second = try XCTUnwrap(state.reserve(now: noon + half, stamp: stamp))
        XCTAssertNotEqual(first, second)
        state.reconcile(try receipt(second, "unknown"), lookup: false, now: noon + half)
        XCTAssertEqual(state.attempt?.id, second)
        state.reconcile(try receipt(second, "unknown"), lookup: true, now: noon + half + 60_000)
        XCTAssertEqual(state.unknown.map(\.id), [second])
        let third = try XCTUnwrap(state.reserve(now: noon + 2 * half, stamp: stamp))
        state.reconcile(try receipt(third, "missing"), lookup: true, now: noon + 2 * half + 60_000)
        XCTAssertEqual(state.attempt?.id, third)
        state.reconcile(try receipt(third, "missing"), lookup: true, now: noon + 3 * half)
        XCTAssertEqual(state.unknown.map(\.id), [second, third])
        XCTAssertNil(state.reserve(now: noon + 4 * half - 1, stamp: stamp))
        let fourth = try XCTUnwrap(state.reserve(now: noon + 4 * half, stamp: stamp))
        XCTAssertNotEqual(fourth, third)
        state.reconcile(try receipt(fourth, "skipped", wait: 7200), lookup: false, now: noon + 4 * half)
        XCTAssertNil(state.reserve(now: noon + 8 * half - 1, stamp: stamp))
    }

    func testConsentLossAndSessionChangesCannotResurrectPreviousGrant() throws {
        var state = DeviceLetterState(account)
        XCTAssertTrue(state.approving(expires: expires, now: noon))
        XCTAssertTrue(state.pending)
        XCTAssertNil(state.reserve(now: noon, stamp: stamp))
        XCTAssertFalse(state.approving(expires: expires, now: noon + 1))
        state.withdrew()
        XCTAssertFalse(state.accepted(try XCTUnwrap(granted().grant), now: noon + 2))
        for other in [AccountBinding(owner: account.owner, session: installation),
                      AccountBinding(owner: String(repeating: "a", count: 64), session: installation), nil] {
            var ledger = DeviceLetterBook()
            ledger[account] = granted()
            ledger.select(other, now: noon)
            XCTAssertNil(ledger.active)
            ledger.select(account, now: noon + 1)
            XCTAssertNil(ledger[account].grant)
            XCTAssertTrue(ledger[account].pending)
        }
    }

    func testClockBindingIsPausedDurablyAndCannotDriftOrRenew() throws {
        var state = granted()
        let target = clock("Asia/Shanghai")
        state.prefer(target)
        XCTAssertEqual(state.snapshot(available: true, eligible: true)["reason"] as? String, "clock")
        XCTAssertNil(state.reserve(now: noon, stamp: stamp))
        XCTAssertFalse(state.confirm(clock()))
        XCTAssertTrue(state.confirm(target))
        let saved = try JSONEncoder().encode(state)
        state = try JSONDecoder().decode(DeviceLetterState.self, from: saved)
        XCTAssertTrue(state.pending)
        XCTAssertEqual(state.grant?.change, target)
        XCTAssertFalse(state.rebound(to: clock(), permit: "e.f", expires: expires, now: noon))
        XCTAssertFalse(state.rebound(to: target, permit: "e.f", expires: expires + 1, now: noon))
        var stale = state
        stale.prefer(clock())
        XCTAssertNil(stale.grant)
        XCTAssertFalse(stale.rebound(to: target, permit: "e.f", expires: expires, now: noon))
        XCTAssertTrue(state.rebound(to: target, permit: "e.f", expires: expires, now: noon))
        XCTAssertFalse(state.pending)
        XCTAssertEqual(state.grant?.clock, target)
        XCTAssertNotNil(state.reserve(now: noon, stamp: stamp))
        let local = try XCTUnwrap(LetterClock(.init(enabled: false, start: "00:00", end: "08:00",
                                                   timeZone: "local"), local: "UTC"))
        XCTAssertFalse(local.current(local: "Asia/Shanghai"))
    }

    func testFingerprintQuietHoursAndExpirationCanOnlyPreventSending() {
        var state = granted(clock(start: "10:00", end: "13:00"))
        XCTAssertNil(state.reserve(now: noon, stamp: stamp))
        XCTAssertNil(state.reserve(now: noon + 2 * half, stamp: Data(repeating: 8, count: 32)))
        XCTAssertEqual(state.recent.count, 0)
        XCTAssertNil(state.reserve(now: expires, stamp: stamp))
        XCTAssertNil(state.grant)
        XCTAssertNil(state.reserve(now: noon, stamp: stamp))
        let keys = Set(state.snapshot(available: true, eligible: false).keys)
        XCTAssertEqual(keys, ["available", "enabled", "pending", "reason", "expiresAt"])
        XCTAssertEqual(state.snapshot(available: true, eligible: false)["reason"] as? String, "expired")
    }
}
