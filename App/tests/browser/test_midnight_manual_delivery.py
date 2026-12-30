"""The manual composer keeps history across midnight. A rejected POST cannot bill or repeat."""
from datetime import datetime, timedelta
import json
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest

from backend.snow_app.public_security import sign_state
from tests.browser.site import LIFU, MIYA
from tests.browser.test_groups import start_group, say as group_say


def fixed_time(page, instant):
    if hasattr(page, "clock"):
        page.clock.set_fixed_time(instant)
        return
    # Playwright 1.44 drives Chromium 91. Keep timers and performance.now
    # running, just as set_fixed_time does, while advancing the wall clock.
    page.evaluate("""ms => {
        const Native = window.originalWallDate || (window.originalWallDate = Date);
        window.Date = new Proxy(Native, {
            apply: () => new Native(ms).toString(),
            construct: (target, args, type) => Reflect.construct(target, args.length ? args : [ms], type),
            get: (target, key) => key === 'now' ? () => ms : target[key],
        });
    }""", int(instant.timestamp() * 1000))


def at_midnight(visitor, path):
    me = visitor(expected=(f"409 {path}",), timezone_id="Asia/Hong_Kong")
    me.scene_settled()
    midnight = datetime.now(ZoneInfo("Asia/Hong_Kong")).replace(hour=0, minute=0, second=0, microsecond=0)
    fixed_time(me.page, midnight - timedelta(seconds=2))
    return me, midnight


@pytest.mark.parametrize("code", ["state_subject_mismatch", "session_context_conflict"])
@pytest.mark.parametrize("decision", ["start_today", "continue_previous"])
def test_rejected_manual_send_crossing_midnight_retires_only_the_invalid_package(visitor, site, code, decision):
    path = "/public/v2/chat/stream"
    me, midnight = at_midnight(visitor, path)
    me.run("await host.openCharacter(value)", LIFU)
    me.scene_settled()
    me.connect()
    me.run("host.state.dayContinuityPreference = value", decision)
    attempts = []
    service = site.app.state.chat_service
    foreign_world = sign_state(site.app.state.public_settings, service._default_state("synthetic-other-subject"))

    def send(route):
        data = route.request.post_data_json
        chat = data["chat"]
        attempts.append((chat["request_id"], "x-snow-recovery-only" in route.request.headers, chat["continuity_decision"],
                         bool(chat["state_package"]), bool(data["session_context_package"])))
        if len(attempts) == 2:
            fixed_time(me.page, midnight + timedelta(seconds=2))
            # Simulate an obsolete binding. Let the isolated service itself
            # validate the fixture and produce its actual 409 response.
            if code == "state_subject_mismatch":
                chat["state_package"] = foreign_world
            else:
                data["segment_id"] = str(uuid4())
            route.continue_(post_data=json.dumps(data))
        else:
            route.fallback()

    me.page.route("**" + path, send)
    me.say("合成第一轮")
    me.until("return !host.busy() && (await host.messagesOf(value)).filter(r => r.role==='assistant').length===1", LIFU)
    me.say("合成跨日轮次")
    me.until("return !host.busy() && (await host.messagesOf(value)).some(r => r.status==='failed')", LIFU)
    assert f"409 {path}" in me.errors
    assert len(attempts) == 2 and attempts[1][3:] == (True, True)
    assert site.count("chat") == 1
    assert me.run("""const record = host.state.dialogueByCharacter.get(value);
        const rows = await host.messagesOf(value);
        return !record.sessionContextPackage && !rows.find(m => m.status === 'failed').requestSnapshot;""", LIFU)
    assert me.run("return (await host.messagesOf(value)).find(m => m.status==='failed').errorCode", LIFU) == code
    if code == "state_subject_mismatch":
        assert me.run("return !host.state.worldPackage && !(await host.storeGet('app_state','world'))")
    me.say("合成下一轮")
    me.until("return !host.busy() && (await host.messagesOf(value)).filter(r => r.role==='assistant').length===2", LIFU)
    assert len(attempts) == 3 and len({row[0] for row in attempts}) == 3
    assert attempts[-1][2] == decision
    assert not any(row[1] for row in attempts) and site.count("chat") == 2
    expected = sorted([("user", "sent"), ("assistant", "sent")] * 2 + [("user", "failed")])
    # A fixed clock gives simultaneous messages the same timestamp.
    assert sorted((row["role"], row["status"]) for row in me.messages(LIFU)) == expected
    me.page.reload()
    me.scene_settled()
    assert sorted((row["role"], row["status"]) for row in me.messages(LIFU)) == expected
    assert site.count("chat") == 2


def test_group_midnight_409_keeps_history_and_only_the_next_manual_send_can_pay(visitor, site, monkeypatch):
    path = "/public/v2/group/chat/stream"
    me, midnight = at_midnight(visitor, path)
    monkeypatch.setattr("backend.snow_app.group_routes.site_now", lambda: midnight + timedelta(seconds=2))
    start_group(me, LIFU, MIYA)
    attempts = []

    def send(route):
        data = route.request.post_data_json["chat"]
        attempts.append((data["request_id"], "x-snow-recovery-only" in route.request.headers))
        if len(attempts) == 1:
            fixed_time(me.page, midnight + timedelta(seconds=2))
        # The service already uses today's day. Yesterday's frozen body must
        # therefore be rejected, even though the screen has since advanced.
        route.fallback()

    me.page.route("**" + path, send)
    group_say(me, "合成跨日群聊")
    read = "const data = await host.groups().client.store.state(); "
    me.until(read + "return data.records.some(r => r.phase==='failed' && r.errorCode==='group_day_changed')")
    assert f"409 {path}" in me.errors
    assert len(attempts) == 1 and not site.spent
    # IndexedDB can finish before the composer has handled the 409. Wait for
    # the actual send button to accept the next click, including in WebKit.
    composer = me.page.locator(".group-composer")
    composer.locator("textarea[aria-label]").first.fill("合成下一轮")
    composer.locator(".csend").click(timeout=5000)
    me.until(read + "return data.records.some(r => r.phase==='committed')")
    assert len(attempts) == 2 and attempts[0][0] != attempts[1][0] and not any(row[1] for row in attempts)
    assert me.run(read + "return data.messages.filter(m => m.role==='user').length") == 2
    assert site.spent


def test_paid_reply_lost_at_midnight_only_recovers_its_original_id_and_day(visitor, site):
    path = "/public/v2/chat/stream"
    me, midnight = at_midnight(visitor, path)
    me.run("await host.openCharacter(value)", LIFU)
    me.scene_settled()
    me.connect()
    attempts = []

    def send(route):
        data = route.request.post_data_json["chat"]
        attempts.append((data["request_id"], data["local_day_key"],
                         route.request.headers.get("x-snow-recovery-only") == "1"))
        if len(attempts) == 1:
            assert route.fetch().ok
            fixed_time(me.page, midnight + timedelta(seconds=2))
            route.abort()
        else:
            route.fallback()

    me.page.route("**" + path, send)
    me.say("合成迟到回执")
    me.until("return !host.busy() && (await host.messagesOf(value)).some(r => r.role==='assistant')", LIFU)
    original = attempts[0]
    assert original[1] == (midnight.date() - timedelta(days=1)).isoformat()
    assert attempts == [(*original[:2], False), (*original[:2], True)]
    assert site.count("chat") == 1 and len(me.messages(LIFU)) == 2
