"""Loopback group failures with a real saved server receipt and a synthetic provider."""
import httpx
import pytest

from tests.browser.site import FENNI, LIFU, MIYA
from tests.browser.test_gathering_dialogue import invite
from tests.browser.test_groups import say, settled, start_group
from tests.browser.test_overnight_manual import during_quiet_hours
from tests.browser.test_preview_feedback import preview, running_site  # noqa: F401


PATH = "/public/v2/group/chat/stream"


def fail_one_call(site, monkeypatch):
    pool = site.app.state.provider_http
    original = pool.post

    async def fail(url, **kwargs):
        monkeypatch.setattr(pool, "post", original)
        site.spent.append(("synthetic_failure", ""))
        return httpx.Response(503, json={"error": "synthetic"}, request=httpx.Request("POST", url))

    monkeypatch.setattr(pool, "post", fail)


@pytest.mark.parametrize("mode", ["group", "gathering", "memories"])
def test_only_manual_confirmation_after_a_durable_failure_releases_a_new_message(visitor, site, monkeypatch, mode):
    me = visitor(phone=True, viewport={"width": 320, "height": 780}, expected=("502 " + PATH, "503 " + PATH))
    page = preview(me)
    me.scene_settled()
    during_quiet_hours(me)
    me.run("await (await host.logic()).reading.setPreferences({textSpeed:'instant',autoDelay:'short'})")
    if mode == "group":
        start_group(me, LIFU, MIYA)
        say(me, "晚上好")
    elif mode == "gathering":
        invite(me)
    if mode != "memories":
        settled(me, 1)
        if mode == "gathering":
            page.locator(".round-meter", has_text="本轮发言结束").wait_for(timeout=15000)
    me.until("return !host.busy() && !host.groups().unresolved")
    before = me.run("return (await host.groups().client.store.state()).messages.map(m=>m.id)")
    requests = []

    def observe(request):
        if request.url.endswith(PATH):
            chat = request.post_data_json["chat"]
            requests.append((chat["request_id"], request.headers.get("x-snow-recovery-only"),
                             request.headers.get("x-snow-group-terminal"), "credential" in chat))

    page.on("request", observe)
    fail_one_call(site, monkeypatch)
    if mode == "memories":
        invite(me)
    else:
        say(me, "这条要保留")
    recover = page.get_by_role("button", name="看看结果", exact=True)
    recover.wait_for()
    assert len(requests) == site.count("synthetic_failure") == 1
    charged = len(site.spent)
    original = requests[0][0]
    assert requests[0] == (original, None, None, True)
    assert not page.get_by_role("button", name="再发一次", exact=True).count()
    field = page.locator(".group-composer .composer-row textarea")
    submit = page.locator(".group-composer .csend")
    if mode == "memories":
        page.get_by_role("button", name="结束小聚").click()
        recover = page.get_by_role("button", name="核对本轮结果", exact=True)
    else:
        field.fill("新消息草稿")
        assert submit.is_disabled()
    dialog = page.get_by_role("dialog", name="已查到本轮失败记录")
    keep = dialog.get_by_role("button", name="保留本轮记录，另发新消息")
    recover.tap()
    keep.wait_for()
    assert "可能已计费" in dialog.inner_text()
    assert keep.evaluate("b=>b.getBoundingClientRect().right<=innerWidth && b.scrollWidth<=b.clientWidth+1")
    dialog.get_by_role("button", name="暂不处理").tap()
    me.until("return !host.groups().client.reviewing && host.groups().unresolved && !host.busy()")
    if mode == "group":
        # A previous tab/session's prompt must never release the next writer.
        recover.tap()
        keep.wait_for()
        me.run("""window.originalAccount=host.state.account;
            host.state.account={...host.state.account,session_id:'changed-synthetic-session'}""")
        keep.tap()
        me.until("return !host.groups().client.reviewing && host.groups().unresolved")
        me.run("host.state.account=window.originalAccount")
        group = me.run("return host.groups().selectedId")
        me.until("return (await host.groups().client.store.state()).groups[0].drafts?.text?.text==='新消息草稿'")
        page.reload()
        me.scene_settled()
        me.run("await host.openGroup(value)", group)
        if not me.run("return host.configured()"):
            me.connect()
        assert submit.is_disabled() and field.input_value() == "新消息草稿"
    recover.tap()
    keep.tap()
    me.until("return !host.groups().client.reviewing && !host.groups().unresolved && !host.busy()")
    page.get_by_text("本轮未完成，已保留记录", exact=False).first.wait_for()
    assert requests[1:] == [(original, "1", "1", False)] * (3 if mode == "group" else 2)
    assert len(site.spent) == charged
    assert me.run("""const state=await host.groups().client.store.state(), [id,prior]=value;
        const row=state.records.find(r=>r.requestId===id);
        return row.phase==='expired' && row.usage.accounting_status==='unknown' && row.usage.provider_calls===1 &&
          row.snapshot.envelope.chat.request_id===id && state.messages.length===prior.length+1 &&
          prior.every(key=>state.messages.some(m=>m.id===key))""", [original, before])
    if mode == "memories":
        assert not recover.count()
        return
    assert field.input_value() == "新消息草稿" and submit.is_enabled()
    submit.tap()
    me.until("""const state=await host.groups().client.store.state();
        return !host.busy() && !host.groups().unresolved && state.messages.some(m=>m.role==='character' &&
          !value.includes(m.id))""", before)
    assert requests[-1][0] != original and requests[-1][1:] == (None, None, True)
    assert len([r for r in requests if r[3]]) == 2
    if mode == "group":
        assert page.locator(".round-trouble", has_text="上次可能已计费").count() == 1


def test_late_review_after_room_switch_does_not_prompt_or_consume_the_next_draft(visitor, site, monkeypatch):
    me = visitor(phone=True, viewport={"width": 320, "height": 780}, expected=("502 " + PATH, "503 " + PATH))
    page = preview(me)
    during_quiet_hours(me)
    start_group(me, LIFU, FENNI)
    other = me.run("return host.groups().selectedId")
    start_group(me, LIFU, MIYA)
    first = me.run("return host.groups().selectedId")
    fail_one_call(site, monkeypatch)
    say(me, "请保留本轮")
    recover = page.get_by_role("button", name="看看结果", exact=True)
    recover.wait_for()
    field = page.locator(".group-composer .composer-row textarea")
    submit = page.locator(".group-composer .csend")
    field.fill("原群草稿")
    assert submit.is_disabled()
    me.run("""const client=host.groups().client, send=client.fetcher;
        client.fetcher=async (...args)=>{
            client.fetcher=send;
            const receipt=await send(...args);
            await new Promise(done=>window.releaseReview=done);
            return receipt;
        }""")
    recover.tap()
    me.until("return !!window.releaseReview")
    me.run("await host.openGroup(value)", other)
    field.fill("另一群草稿")
    me.run("window.releaseReview()")
    me.until("return !host.busy() && !host.groups().client.reviewing && host.groups().unresolved")
    assert not page.get_by_role("dialog", name="已查到本轮失败记录").count()
    assert submit.is_enabled() and field.input_value() == "另一群草稿"
    assert len(site.spent) == site.count("synthetic_failure") == 1
    submit.tap()
    me.until("""const state=await host.groups().client.store.state(value);
        return !host.busy() && state.messages.some(m=>m.role==='character')""", other)
    me.run("await host.openCharacter(value)", FENNI)
    me.say("私聊也能继续")
    me.until("return !host.busy() && (await host.messagesOf(value)).some(m=>m.role==='assistant')", FENNI)
    assert site.count("chat") == 1 and site.count("letter") == 0
    paid = len(site.spent)
    me.run("await host.openGroup(value)", first)
    assert field.input_value() == "原群草稿" and submit.is_disabled()
    recover.tap()
    page.get_by_role("button", name="保留本轮记录，另发新消息").tap()
    me.until("return !host.busy() && !host.groups().unresolved")
    assert field.input_value() == "原群草稿" and submit.is_enabled()
    assert len(site.spent) == paid
