"""A player can keep talking in quiet hours, including after a definite no-speaker failure."""
import pytest

from tests.browser.site import FENNI, LIFU, MIYA
from tests.browser.test_gathering_dialogue import invite
from tests.browser.test_groups import settled, start_group
from tests.browser.test_preview_feedback import preview
from tests.browser.test_preview_voices import running_site  # noqa: F401


def during_quiet_hours(me):
    # Choose a real IANA zone currently observing 02:xx. Do not move server
    # time, credential deadlines or the Hong Kong schedule day.
    assert me.run("""const hour=new Date().getUTCHours(), gap=(2-hour+35)%24-11;
        const timeZone=gap?'Etc/GMT'+(gap<0?'+':'-')+Math.abs(gap):'UTC';
        const quietHours={enabled:true,start:'00:00',end:'08:00',timeZone};
        await host.saveUiPreferences({viewPreferences:{quietHours}},true);
        host.emit('quiet-hours-changed',{});
        const {invitationTime}=await import('/modules/proactive-clock.mjs');
        const now=invitationTime(host.state.featurePreferences);
        return now.quiet && [2,3].includes(now.hour)""")


@pytest.mark.parametrize("mode", ["message", "face", "group", "gathering"])
def test_manual_turn_after_rejected_reply_never_requires_clearing_history(visitor, site, mode):
    group = mode in ("group", "gathering")
    endpoint = "/public/v2/" + ("group/" if group else "") + "chat/stream"
    me = visitor(phone=True, expected=("422 " + endpoint,))
    page = preview(me)
    during_quiet_hours(me)
    me.run("await (await host.logic()).reading.setPreferences({textSpeed:'instant',autoDelay:'short'})")
    if mode == "message":
        me.run("await host.openCharacter(value)", FENNI)
    elif mode == "face":
        assert me.run("return host.visitCharacter(value)", FENNI)
        page.locator("#arrival-curtain").wait_for(state="hidden")
    elif mode == "gathering":
        invite(me)
        settled(me, 3)
        page.locator(".round-meter", has_text="本轮发言结束").wait_for(timeout=15000)
    else:
        start_group(me, LIFU, MIYA)
    field = page.locator(".group-composer .composer-row textarea" if group else "#message-input")
    button = page.locator(".group-composer .csend" if group else "#send-message")
    history = ("return (await host.groups().client.store.state()).messages.filter(m=>m.role==='character')"
               if group else "return (await host.messagesOf(value)).filter(m=>m.role==='assistant')")

    def ids():
        # A single request can add both a direction and a line of dialogue.
        values = me.run(history + ".map(m=>m.id)", FENNI)
        assert all(values) and len(set(values)) == len(values)
        return values

    def send(text):
        field.fill(text)
        me.until("return !host.busy()")
        assert button.is_enabled()
        button.tap()

    def received(previous):
        me.until("if(host.busy())return false;" + history + ".length>" + str(len(previous)), FENNI)
        if mode == "gathering":
            page.locator(".round-meter", has_text="本轮发言结束").wait_for(timeout=15000)
        assert set(previous).issubset(ids())

    before = ids()
    send("我刚刚泡了杯茶。")
    received(before)
    saved = ids()
    assert saved
    charged = len(site.spent)
    routed = []

    def reject(route):
        routed.append(True)
        route.fulfill(status=422, json={"detail": {
            "code": "generation_validation" if group else "upstream_invalid_response"
        }})

    page.route("**" + endpoint, reject, times=1)
    with page.expect_response(lambda r: r.url.endswith(endpoint) and r.status == 422):
        send("茶杯放在窗边了。")
    me.until("return !host.busy() && !host.groups()?.unresolved")
    if group:
        target = page.locator(".round.in-scene" if mode == "gathering" else ".round-trouble")
        target.get_by_text("这一轮没有人说上话", exact=False).first.wait_for()
    assert routed == [True] and len(site.spent) == charged
    assert set(saved).issubset(ids())
    send("要不要来块饼干？")
    received(saved)
    assert len(site.spent) > charged
    assert site.count("letter") == 0
