"""Actual browser paths with generated, temporary data and no provider credentials."""
import pytest

from tests.browser.site import FENNI, LIFU, MIYA, NAMES
from tests.browser.test_groups import say, settled, start_group
from tests.browser.test_preview_feedback import preview, running_site  # noqa: F401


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
    # This mock replaces verify(), which normally builds the checked lookup.
    monkeypatch.setattr(pack, "_reactions", {item["asset_id"]: item for item in stickers})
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


def test_large_group_addresses_everyone_without_scheduling_six_paid_replies(visitor, site):
    me = visitor(phone=True)
    p = preview(me)
    players = list(NAMES.values())[:6]
    p.locator(".home-tiles").get_by_text("新建群聊", exact=True).tap()
    editor = p.get_by_role("dialog", name="新建群聊", exact=True)
    editor.get_by_role("textbox", name="群名").fill("训练后小聚")
    for player in players:
        editor.locator(f'.pick[data-id="{player}"]').tap()
    assert "超过 5 位" in editor.get_by_role("status").inner_text()
    editor.get_by_role("button", name="创建群聊", exact=True).tap()
    warning = p.get_by_role("dialog", name="大群聊天会消耗更多额度", exact=True)
    warning.get_by_text("已选 6 位角色，超过 5 位。", exact=False).wait_for()
    assert warning.get_by_role("button", name="取消", exact=True).is_visible()
    assert not site.spent and me.run("return !(await host.groups().client.store.state()).groups.length")
    warning.get_by_role("button", name="取消", exact=True).tap()
    warning.wait_for(state="detached")
    assert editor.get_by_role("textbox", name="群名").input_value() == "训练后小聚"
    selected = editor.locator('.pick[aria-pressed="true"]').evaluate_all("nodes => nodes.map(node => node.dataset.id)")
    assert len(selected) == 6 and set(selected) == set(players)
    assert not site.spent and me.run("return !(await host.groups().client.store.state()).groups.length")
    editor.get_by_role("button", name="创建群聊", exact=True).tap()
    warning.get_by_text("已选 6 位角色，超过 5 位。", exact=False).wait_for()
    assert not site.spent and me.run("return !(await host.groups().client.store.state()).groups.length")
    warning.get_by_role("button", name="继续", exact=True).tap()
    warning.wait_for(state="detached")
    editor.wait_for(state="detached")
    p.locator("#chat-app[data-surface='text:text']").wait_for()
    form = p.locator(".group-composer")
    asked = form.get_by_role("textbox", name="输入消息")
    for index in range(2):
        asked.fill("@")
        p.locator("#group-mentions [role=option]").filter(has_text="所有人").tap()
        me.until("""return document.querySelector('.group-composer textarea[aria-label]').value === '@所有人 '""")
        asked.press_sequentially("今晚谁想看星星？")
        form.get_by_text("@所有人 · 本轮最多 3 位回复", exact=True).wait_for()
        assert form.evaluate("e=>e.scrollWidth<=e.clientWidth+1")
        form.evaluate("e=>e.requestSubmit()")
        rows = settled(me, (index + 1) * 3)
        assert not warning.count()
        assert len([row for row in rows if row["role"] == "character"]) == (index + 1) * 3
        # Finish the already-generated visual queue without another model call.
        p.locator(".group-surface").get_by_role("button", name="看已收到的消息").click()
        me.until("return !host.busy()")
    turns = me.run("""const {records}=await host.groups().client.store.state();
        return records.filter(r=>r.operation==='chat').map(r=>r.snapshot.envelope.chat)
            .sort((a,b)=>a.round_seq-b.round_seq).map(x=>x.mentions)""")
    # Wire mentions are promises to speak. Rotate the invited trio before
    # dispatch, without sending names that will be silently skipped.
    assert len(turns) == 2 and all(len(t) == len(set(t)) == 3 for t in turns)
    assert not set(turns[0]).intersection(turns[1])
    assert set(turns[0] + turns[1]) == set(players)
    assert [row["who"] for row in rows if row["role"] == "character"] == turns[0] + turns[1]
    assert {row["who"] for row in rows if row["role"] == "character"} == set(players)


def test_typing_starts_after_confirmation_and_scales_per_bubble(visitor, site, monkeypatch):
    me = visitor()
    page = preview(me)
    me.run("return host.openCharacter(value)", FENNI)
    short, long = "好呀。", "等我把架子上那盒刚烤好的饼干也带上吧。"
    monkeypatch.setattr(site, "reply", lambda _: short + "\n\n" + long)
    sidebar = page.locator(f'#character-list [data-character="{FENNI}"] .row-last')
    me.run("""window.earlyPreview = false;
      const list = document.querySelector("#character-list");
      const watch = new MutationObserver(() => {
        const row = list.querySelector('[data-character="' + value.id + '"] .row-last');
        for (const line of value.lines) if (row?.textContent.includes(line) && !document.querySelector("#timeline").textContent.includes(line)) window.earlyPreview = true;
      }); watch.observe(list,{childList:true,subtree:true,characterData:true});""", {"lines":[short,long], "id":FENNI})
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
    assert sidebar.text_content().strip() == short
    page.locator("#timeline").get_by_text(long, exact=True).wait_for()
    second = me.run("return performance.now() - window.atConfirmation") - first
    assert sidebar.text_content().strip() == long and not me.run("return window.earlyPreview")
    assert 600 <= first < 1900 and second > first + 500 and second < 4000
    me.say("还有呢？")
    page.locator("#fast-forward-reply").click()
    me.until("return document.querySelector('#timeline').innerText.split(value).length===3", long, seconds=2)
    assert site.count("chat") == 2
