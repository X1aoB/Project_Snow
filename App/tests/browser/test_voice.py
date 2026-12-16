"""Account-scoped cache and group speech on a synthetic, user-owned voice line."""
import pytest

from tests.browser.site import FENNI, LIFU, MIYA, NAMES
from tests.browser.test_account import register
from tests.browser.test_groups import say, settled, start_group
from tests.browser.test_preview_voices import choose, preview, running_site  # noqa: F401


VOICE_TOTALS = """const {voiceUsage}=await import('/ui/voice-usage.js'), {dayKey}=await import('/ui/dom.js');
const {total}=await voiceUsage(host,new Set([dayKey()]));
return [total.speech,total.uncertain,total.characters];"""


def test_clearing_a_second_users_voice_files_leaves_the_first_users_cache_and_usage(visitor):
    from tests.browser.test_account_spaces import sign_out
    from tests.browser.test_account import fill_in

    me = visitor(phone=True)
    first = register(me)
    me.until("return !!window.projectSnowVoice && !host.state.changingAccount")
    put = """const name=host.storageName('project-snow-voice-1'), cache=await caches.open(name);
        await cache.put('/voice-files/test', new Response(value));return name;"""
    key = me.run(put, "first")
    me.run("""const {voiceReceipt}=await import('/ui/voice-usage.js');
        const unknown=voiceReceipt(host,value,'speech');
        unknown(null);unknown(new Response(),'不能当成功');
        const done=voiceReceipt(host,value,'speech');
        done(new Response(),'确认');done(new Response(),'不重复');
        """, LIFU)
    assert me.run(VOICE_TOTALS) == [1, 1, 2]
    assert me.run("""const {dayKey}=await import('/ui/dom.js');
        const keys=(await host.storeAll('app_state')).map(row=>row.key).filter(k=>k.startsWith('voice_usage_v1:'));
        return keys.length===1 && keys[0]==='voice_usage_v1:'+dayKey()+':'+value;""", LIFU)
    sign_out(me)
    register(me)
    me.until("return !!window.projectSnowVoice && !host.state.changingAccount")
    second_key = me.run(put, "second")
    assert key != second_key and me.run(VOICE_TOTALS) == [0, 0, 0]
    me.run("await window.projectSnowVoice.forget()")
    assert me.run("return await caches.has(value[0]) && !await caches.has(value[1])", [key, second_key])
    sign_out(me)
    with me.page.expect_event("domcontentloaded"):
        fill_in(me, first)
    me.started()
    assert me.run(VOICE_TOTALS) == [1, 1, 2]
    assert me.run("""const cache=await caches.open(host.storageName('project-snow-voice-1'));
        return await (await cache.match('/voice-files/test')).text()""") == "first"


@pytest.mark.parametrize("phone", [True, False])
def test_all_with_one_voice_in_a_group(visitor, site, phone):
    me = visitor(phone=phone)
    p = preview(me)
    choose(me)
    me.run("return host.openCharacter(value)", MIYA)
    others = [x for x in NAMES.values() if x not in (FENNI, MIYA, LIFU)][:2]
    start_group(me, FENNI, *others)
    form = p.locator(".group-composer")
    field = form.get_by_role("textbox", name="输入消息")
    field.fill("@")
    form.get_by_role("option", name="所有人").click()
    assert field.input_value().strip() == "@所有人"
    form.get_by_role("button", name="去掉所有人").click()
    assert not field.input_value().strip()
    field.fill("“@所有人”只是我的笔记")
    assert not form.locator(".draft-chips .chip").count()
    form.get_by_role("button", name="本轮用语音回复").click()
    assert form.evaluate("form=>form.scrollWidth <= form.clientWidth + 2")
    say(me, "@所有人 今天去散步吗？")
    rows = settled(me, 3)
    assert {r["who"] for r in rows if r["role"] == "character"} == set([FENNI, *others])
    group = p.locator(".group-surface")
    group.locator(".message.assistant").nth(2).wait_for()
    assert group.locator(".message.user .at").all_text_contents() == ["@所有人"]
    assert group.locator(".voice-note").count() == 1
    assert group.locator(f'[data-snow-character="{FENNI}"] .voice-note').count() == 1
    assert form.get_by_role("button", name="本轮用语音回复").get_attribute("aria-pressed") == "false"
    group.get_by_role("button", name="转文字").click()
    group.locator(".voice-text").wait_for()
    assert group.locator(".voice-text").inner_text() == site.group_line(FENNI)
    assert site.count("voice") == 1
    req = me.run("""const {records}=await host.groups().client.store.state();
                     return records.find(r=>r.operation==='chat').snapshot.envelope.chat""")
    assert set(req["mentions"]) == set([FENNI, *others]) and "voiceMembers" not in req
    me.run("const g=host.groups(); const id=g.selectedId; g.leave(); return g.openGroup(id)")
    group.locator(".voice-note").click()
    p.wait_for_timeout(400)
    assert site.count("voice") == 1
    say(me, "大家各自想去哪里？")
    settled(me, 6)
    group.get_by_role("button", name="看已收到的消息").click()
    assert group.locator(".voice-note").count() == 1 and site.count("voice") == 1
