"""Actual browser paths with generated, temporary data and no provider credentials."""
import pytest

from tests.browser.site import FENNI, LIFU, MIYA, NAMES
from tests.browser.test_account import register
from tests.browser.test_groups import say, settled, start_group
from tests.browser.test_preview_feedback import preview, running_site  # noqa: F401
from tests.browser.test_voice import top_up


def test_streamed_text_does_not_consume_tess_final_expression(visitor):
    me = visitor(reduced_motion="no-preference")
    page = preview(me)
    page.route("**/modules/character-stage/product.mjs", lambda route: route.fulfill(
        content_type="text/javascript", body="""export async function mountSingleStage() {
          window.stageProbe = [];
          const seen = new Set();
          return {dispose(){}, setSpeaking(){}, present(event) {
            if (seen.has(event.requestId)) return;
            seen.add(event.requestId); window.stageProbe.push(event);
          }};
        }"""))
    me.run("host.state.config.group_chat.features.spine = true; host.state.featurePreferences.dynamicPortraits = true;")
    assert me.run("return host.visitCharacter(value)", NAMES["苔丝"])
    page.locator("#arrival-curtain").wait_for(state="hidden")
    me.until("return Boolean(window.stageProbe)")
    result = me.run("""const thread=host.currentThread();
      for (const [i,cue] of ["relieved", "embarrassed", "embarrassed", "gentle_smile"].entries()) {
        const item = host.normalizeMessage({id:'piece'+i,requestId:'cue'+i,characterId:thread.characterId,
          conversationSegmentId:thread.conversationSegmentId,role:'assistant',status:'pending',
          communicationChannel:'in_person',contentBlocks:[{type:'speech', text:'测试'}]});
        thread.messages.push(item);host.renderStage();
        Object.assign(item,{status:'sent',expressionState:cue});
        host.renderStage();host.renderStage();
      }
      return window.stageProbe.filter(i=>i.requestId.startsWith('cue')).map(i=>i.expressionState);""")
    assert result == ["relieved", "embarrassed", "embarrassed", "gentle_smile"]


def test_stickers_do_not_follow_the_last_private_chat(visitor, site, monkeypatch):
    pack = site.app.state.chat_service.stickers
    stickers = [{"asset_id": f"fixture_{i}", "character_ids": [cid], "caption": label, "path": "fixture.png"}
                for i, (cid, label) in enumerate([(LIFU, "小雪花"), (MIYA, "小兔子"), (FENNI, "小星星")])]
    monkeypatch.setattr(pack, "verify", lambda: {"status": "ok"})
    monkeypatch.setattr(pack, "_cached_manifest", {"stickers": stickers})
    me = visitor(phone=True)
    page = preview(me)
    page.route("**/fixture.png", lambda route: route.fulfill(status=200, content_type="image/png", body=b""))
    me.run("return host.openCharacter(value)", LIFU)
    page.locator("#toggle-sticker").click()
    sheet = page.locator("dialog[open]")
    sheet.locator(".sticker [title=小雪花]").wait_for()
    page.keyboard.press("Escape")
    start_group(me, MIYA, FENNI)
    page.locator(".group-composer").get_by_role("button", name="表情", exact=True).click()
    sheet.get_by_role("tab", name="群成员").wait_for()
    sheet.locator(".sticker [title=小兔子]").wait_for()
    assert set(sheet.locator(".sticker [title]").evaluate_all("list=>list.map(i=>i.title)")) == {"小兔子", "小星星"}
    sheet.locator(".sticker [title=小星星]").click()
    assert "小星星" in page.locator(".group-composer .draft-chips").inner_text()
    me.run("return host.openCharacter(value)", LIFU)
    page.locator("#toggle-sticker").click()
    sheet.locator(".sticker [title=小雪花]").wait_for()
    assert sheet.locator(".sticker img").count() == 1


def test_large_group_addresses_everyone_without_scheduling_six_paid_replies(visitor):
    me = visitor(phone=True)
    p = preview(me)
    players = list(NAMES.values())[:6]
    start_group(me, *players)
    form = p.locator(".group-composer")
    asked = form.get_by_role("textbox", name="输入消息")
    for index in range(2):
        asked.fill("@所有人 今晚谁想看星星？")
        form.get_by_text("@所有人 · 本轮最多 3 位回复", exact=True).wait_for()
        assert form.evaluate("e=>e.scrollWidth<=e.clientWidth+1")
        form.evaluate("e=>e.requestSubmit()")
        rows = settled(me, (index + 1) * 3)
        assert len([row for row in rows if row["role"] == "character"]) == (index + 1) * 3
        # Finish the already-generated visual queue without another model call.
        p.locator(".group-surface").get_by_role("button", name="看已收到的消息").click()
        me.until("return !host.busy()")
    turns = me.run("""const {records}=await host.groups().client.store.state();
        return records.filter(r=>r.operation==='chat').map(r=>r.snapshot.envelope.chat)
            .sort((a,b)=>a.round_seq-b.round_seq).map(x=>x.mentions)""")
    assert len(turns) == 2 and all(len(t) == len(players) and set(t) == set(players) for t in turns)
    assert not set(turns[0][:3]).intersection(turns[1][:3])
    assert {row["who"] for row in rows if row["role"] == "character"} == set(players)


@pytest.mark.parametrize("phone", [True, False])
def test_all_with_one_voice_in_a_group(visitor, site, phone):
    me = visitor(phone=phone)
    register(me)
    top_up(me)
    p = preview(me)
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
    assert site.count("speech") == 1
    req = me.run("""const {records}=await host.groups().client.store.state();
                     return records.find(r=>r.operation==='chat').snapshot.envelope.chat""")
    assert set(req["mentions"]) == set([FENNI, *others]) and "voiceMembers" not in req
    me.run("const g=host.groups(); const id=g.selectedId; g.leave(); return g.openGroup(id)")
    group.locator(".voice-note").click()
    p.wait_for_timeout(400)
    assert site.count("speech") == 1
    say(me, "大家各自想去哪里？")
    settled(me, 6)
    group.get_by_role("button", name="看已收到的消息").click()
    assert group.locator(".voice-note").count() == 1 and site.count("speech") == 1


def test_typing_starts_after_confirmation_and_scales_per_bubble(visitor, site, monkeypatch):
    me = visitor()
    page = preview(me)
    me.run("return host.openCharacter(value)", FENNI)
    short, long = "好呀。", "等我把架子上那盒刚烤好的饼干也带上吧。"
    monkeypatch.setattr(site, "reply", lambda _: short + "\n\n" + long)
    site.hold.clear()
    try:
        me.say("去河边吗？")
        page.wait_for_timeout(1450)
        assert short not in page.locator("#timeline").inner_text()
        me.run("window.atConfirmation = performance.now()")
    finally:
        site.hold.set()
    page.locator("#timeline").get_by_text(short, exact=True).wait_for()
    first = me.run("return performance.now() - window.atConfirmation")
    page.locator("#timeline").get_by_text(long, exact=True).wait_for()
    second = me.run("return performance.now() - window.atConfirmation") - first
    assert 600 <= first < 1900 and second > first + 500 and second < 4000
    me.say("还有呢？")
    page.locator("#fast-forward-reply").click()
    me.until("return document.querySelector('#timeline').innerText.split(value).length===3", long, seconds=2)
    assert site.count("chat") == 2
