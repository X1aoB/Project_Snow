import XCTest
@testable import SnowCore

final class NoticePolicyTests: XCTestCase {
    private let now: Int64 = 1_850_000_000_000
    private let owner = String(repeating: "d", count: 64)

    private func account() throws -> AccountBinding {
        try XCTUnwrap(AccountBinding(owner: owner, session: UUID().uuidString.lowercased()))
    }

    func testLocalTapRequiresReadySessionAndOneUseBeforeTimeout() throws {
        let binding = try account()
        let item = CloudSubscription.Item(kind: "thread", room: "actor", created_ms: now)
        let notice = LocalNotice(.records, account: binding, at: now, cursor: "123456789abc.42", item: item)
        let saved = try JSONDecoder().decode(LocalNotice.self, from: JSONEncoder().encode(notice))
        var tap = NoticeTap()
        tap.queue(saved)
        XCTAssertNil(tap.take(notice.ticket, account: binding, now: now))
        XCTAssertEqual(tap.next(binding, now: now), notice.ticket)
        XCTAssertNil(tap.next(binding, now: now))
        XCTAssertNil(tap.take(binding.session, account: binding, now: now))
        let first = try XCTUnwrap(tap.take(notice.ticket, account: binding, now: now + 1))
        XCTAssertEqual(first.destination(now: now)["room"] as? String, "actor")
        XCTAssertEqual(first.destination(now: now + 6 * 3_600_000 + 1)["kind"] as? String, "list")
        XCTAssertNil(tap.take(notice.ticket, account: binding, now: now))
        tap.queue(saved)
        XCTAssertNil(tap.next(try account(), now: now))
        XCTAssertNil(tap.next(binding, now: now))
        tap.queue(saved)
        XCTAssertNotNil(tap.next(binding, now: now))
        XCTAssertNil(tap.take(notice.ticket, account: binding, now: now + 45_001))
        XCTAssertNil(tap.take(notice.ticket, account: binding, now: now))
    }

    func testReminderCannotCarryAConversationOrCrossLogin() throws {
        let binding = try account()
        let notice = LocalNotice(.reminder, account: binding, at: now, cursor: "123456789abc.1",
                                 item: .init(kind: "group", room: "group", created_ms: now))
        XCTAssertFalse(notice.matches(binding, now: now - 1))
        XCTAssertFalse(notice.matches(nil, now: now))
        XCTAssertFalse(notice.matches(try account(), now: now))
        XCTAssertTrue(notice.matches(binding, now: now))
        XCTAssertEqual(notice.destination(now: now) as? [String: String], ["kind": "list"])
        XCTAssertFalse(notice.matches(binding, now: now + 6 * 3_600_000 + 1))
    }

    func testPushConsentNeverMigratesEvenAcrossLoginsForTheSameAccount() throws {
        let initial = try account()
        let consent = PushConsent(initial)
        let saved = try JSONEncoder().encode(consent)
        let loaded = try XCTUnwrap(PushConsent.stored(saved))
        XCTAssertEqual(consent, loaded)
        XCTAssertTrue(loaded.permits(initial))
        XCTAssertFalse(loaded.permits(nil))
        XCTAssertFalse(loaded.canWithdraw(nil))
        let anotherSession = try account()
        XCTAssertFalse(loaded.permits(anotherSession))
        XCTAssertTrue(loaded.canWithdraw(anotherSession))
        let anotherOwner = AccountBinding(owner: String(repeating: "e", count: 64), session: initial.session)
        XCTAssertFalse(loaded.permits(anotherOwner))
        XCTAssertFalse(loaded.canWithdraw(anotherOwner))
        XCTAssertNotEqual(loaded.id, PushConsent(initial).id)
    }

    func testOwnerOnlyAndMalformedKeychainDataCannotAuthorizeRegistration() throws {
        XCTAssertNil(PushConsent.stored(nil))
        XCTAssertNil(PushConsent.stored(Data(owner.utf8)))
        let binding = try account()
        let valid = ["owner": owner, "session": binding.session, "id": UUID().uuidString.lowercased()]
        for field in valid.keys {
            var broken = valid
            broken[field] = "malformed"
            XCTAssertNil(PushConsent.stored(try JSONEncoder().encode(broken)))
        }
    }

    func testLatePermitCannotRegisterAndAnEarlierWriteFinishesBeforeRevocation() async {
        @MainActor func exercise() async -> [String] {
            let queue = PushSubmissions()
            var calls = [String]()
            var live = true
            let stale = await PushSubmissions.register(current: { live }, prepare: {
                live = false
                return "superseded"
            }, confirm: { _ in XCTFail("Spent a superseded permit") })
            XCTAssertNil(stale)
            live = true
            queue.submit {
                let result = await PushSubmissions.register(current: { live }, prepare: {
                    calls.append("prepare")
                    return "current"
                }, confirm: { permit in
                    XCTAssertEqual(permit, "current")
                    calls.append("confirm")
                    live = false
                    await Task.yield()
                    calls.append("acknowledge")
                })
                XCTAssertNil(result)
            }
            let revoke = queue.submit { calls.append("revoke") }
            await revoke.value
            return calls
        }
        let calls = await exercise()
        XCTAssertEqual(calls, ["prepare", "confirm", "acknowledge", "revoke"])
    }

    func testWebStateKeepsLocalChoicePermissionAndRegistrationSeparate() {
        var state = NoticeRegistration()
        for status in [NoticeRegistration.Status.off, .pending, .ready, .failed, .revoking] {
            state.start(status)
            for permission in [NoticePermission.unknown, .denied, .allowed] {
                for enabled in [true, false] {
                    let data = state.snapshot(permission: permission, reminder: enabled)
                    XCTAssertEqual(data.keys.sorted(), ["permission", "registration", "reminder"])
                    XCTAssertEqual(data["permission"] as? String, permission.rawValue)
                    XCTAssertEqual(data["registration"] as? String, status.rawValue)
                    XCTAssertEqual(data["reminder"] as? Bool, enabled && permission == .allowed)
                }
            }
        }
    }

    func testRegistrationRequiresCurrentServerReceipt() {
        var state = NoticeRegistration()
        XCTAssertEqual(state.status.rawValue, "off")
        let old = state.start(.pending)
        let current = state.start(.pending)
        state.finish(old, accepted: true)
        XCTAssertEqual(state.status.rawValue, "pending")
        state.finish(current, accepted: false)
        XCTAssertEqual(state.status.rawValue, "failed")
        let retry = state.start(.pending)
        state.finish(retry, accepted: true)
        XCTAssertEqual(state.status.rawValue, "ready")
        state.finish(current, accepted: false)
        XCTAssertEqual(state.status, .ready)
    }

    func testRevocationIsPendingUntilConfirmedAndCannotChangeAnotherSession() {
        var state = NoticeRegistration()
        let request = state.start(.pending)
        let revoke = state.start(.revoking)
        state.finish(request, accepted: true)
        XCTAssertEqual(state.status.rawValue, "revoking")
        state.finish(revoke, accepted: false)
        XCTAssertEqual(state.status, .revoking)
        let retry = state.start(.revoking)
        state.finish(retry, accepted: true)
        XCTAssertEqual(state.status, .off)
        let obsolete = state.start(.pending)
        state.start(.off)
        state.finish(obsolete, accepted: true)
        XCTAssertEqual(state.status, .off)
    }

    func testARealBindingAndSeparateConsentAreRequired() throws {
        var reminder = LocalReminder()
        let due = now + 1_000
        reminder.bind(nil, consent: true)
        XCTAssertFalse(reminder.enabled)
        XCTAssertFalse(reminder.plan(due, now: now))
        let current = try account()
        reminder.bind(current, consent: false)
        XCTAssertFalse(reminder.plan(due, now: now))
        reminder.bind(current, consent: true)
        XCTAssertTrue(reminder.plan(due, now: now))
        let ticket = reminder.revision
        reminder.bind(try account(), consent: false)
        XCTAssertNil(reminder.delay(for: ticket, now: now))
        XCTAssertFalse(reminder.plan(due, now: now))
        reminder.bind(current, consent: true)
        XCTAssertNil(reminder.due)
        XCTAssertTrue(reminder.plan(due, now: now))
        reminder.bind(nil, consent: false)
        XCTAssertNil(reminder.due)
        XCTAssertFalse(reminder.enabled)
    }

    func testSingleDeadlineReplacementAndWithdrawalInvalidateDelayedAdds() throws {
        var reminder = LocalReminder()
        reminder.bind(try account(), consent: true)
        XCTAssertTrue(reminder.plan(now + 1_000, now: now))
        let first = reminder.revision
        XCTAssertTrue(reminder.plan(now + 2_400, now: now))
        XCTAssertNil(reminder.delay(for: first, now: now))
        let second = reminder.revision
        XCTAssertEqual(reminder.delay(for: second, now: now + 900), 1.5)
        XCTAssertTrue(reminder.plan(0, now: now))
        XCTAssertNil(reminder.delay(for: second, now: now))
        XCTAssertTrue(reminder.enabled)
        XCTAssertNil(reminder.due)
    }

    func testOnlyFutureMillisInTheNext130MinutesAreAcceptedAndRechecked() throws {
        var reminder = LocalReminder()
        reminder.bind(try account(), consent: true)
        let end = now + 130 * 60_000
        for invalid in [Int64.min, -1, now - 1, now, end + 1, Int64.max] {
            XCTAssertTrue(reminder.plan(end, now: now))
            XCTAssertEqual(reminder.delay(for: reminder.revision, now: now), 7_800)
            XCTAssertNil(reminder.delay(for: reminder.revision, now: now - 1))
            XCTAssertFalse(reminder.plan(invalid, now: now))
            XCTAssertNil(reminder.due)
        }
        XCTAssertFalse(reminder.plan(Int64.max, now: Int64.min))
        XCTAssertTrue(reminder.plan(now + 1, now: now))
        XCTAssertNil(reminder.delay(for: reminder.revision, now: now + 1))
        XCTAssertTrue(reminder.expire(now: now + 1))
        XCTAssertNil(reminder.due)
        XCTAssertFalse(reminder.plan(now + 1, now: now))
        XCTAssertTrue(reminder.plan(now + 2, now: now))
        XCTAssertFalse(reminder.expire(now: now))
    }
}
