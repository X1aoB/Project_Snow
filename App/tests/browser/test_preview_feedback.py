"""2.0.0 preview, on a loopback-only site with temporary records and fake providers."""
import os
import threading
from pathlib import Path

import pytest

from tests.browser.site import FENNI, LIFU, MIYA, Site
from tests.browser.test_groups import say, settled, start_group
from tests.browser.test_conversation import lose_answer


class PreviewSite(Site):
    def __init__(self, folder, **changes):
        super().__init__(folder, **changes)
        self.app.state.install_preview_activities()
        self.app.router.routes.sort(key=lambda route: getattr(route, "name", "") == "public_frontend")

    @staticmethod
    async def _in_front(request, call_next):
        request.state.local_activities = request.url.path.startswith("/public/v2/activities/")
        return await Site._in_front(request, call_next)


@pytest.fixture(scope="module")
def running_site(tmp_path_factory):
    with PreviewSite(tmp_path_factory.mktemp("local-app")).running() as site:
        yield site


def shot(me, name):
    if folder := os.environ.get("FEEDBACK_SHOTS"):
        target = Path(folder) / (name + ".png")
        target.parent.mkdir(parents=True, exist_ok=True)
        me.page.screenshot(path=target, animations="disabled")


def preview(me, *, demo=False):
    def configure(route):
        reply = route.fetch()
        config = reply.json()
        config["local_connected"] = True
        if config.get("proactive_messages"):
            config["proactive_messages"]["default_enabled"] = False
        route.fulfill(response=reply, json=config)
    me.scene_settled()
    me.page.route("**/public/v1/config*", configure)
    me.page.reload()
    me.until("return host?.state.config?.local_connected && host.state.characters.length && !host.busy()")
    if demo:
        me.run("""Object.assign(host.state, {credential:host.constants.LOCAL_DEMO_SESSION,
            model:"snow-local-demo",provider:"openai",credentialExpiresAt:Date.now()+3600000});host.renderHome();""")
    else:
        me.connect()
    me.run("host.go('home');host.renderHome()")
    me.page.locator(".home-tiles").get_by_text("活动手账", exact=True).wait_for()
    return me.page


def click(container, text):
    container.get_by_role("button", name=text, exact=True).click()


@pytest.mark.parametrize("phone", [False, True])
def test_home_entry_and_truth_without_a_communicator_group(visitor, site, phone):
    me = visitor(phone=phone)
    p = preview(me, demo=True)
    if phone:
        p.set_viewport_size({"width": 320, "height": 720})
        p.locator("[data-tab=list]").tap()
    else:
        p.locator("#open-settings").click()
        p.locator("#page-surface").wait_for()
    home = p.locator("#go-home")
    if phone:
        assert home.is_hidden()
        home = p.locator("[data-tab=home]")
    assert "首页" in home.inner_text() and home.bounding_box()["height"] >= 44
    shot(me, "home-" + ("touch" if phone else "desktop"))
    if phone:
        home.tap()
    else:
        home.focus()
        home.press("Enter")
        p.locator("#home-surface").wait_for()
        p.locator("#open-settings").click()
        home.click()
    p.locator(".home-tiles").get_by_text("基地日常").click()
    sheet = p.locator("dialog.activity-sheet[open]")
    click(sheet, "找人一起玩")
    sheet.locator("[data-kind=truth]").click()
    assert not sheet.locator(".play-page").evaluate(
        "node=>Array.from(node.childNodes).some(n=>n.nodeType===3 && n.textContent.trim()==='0')")
    sheet.get_by_role("radio", name="面对面小聚").click()
    assert not sheet.get_by_role("button", name="进入小聚并开始").is_enabled()
    for cid in (LIFU, FENNI):
        sheet.locator(f'.play-people button[data-cid="{cid}"]').click()
    shot(me, "truth-pick-" + ("touch" if phone else "desktop"))
    click(sheet, "进入小聚并开始")
    room = p.locator(".group-composer .play-chat-controls")
    stage = p.locator("#stage-dialogue .play-chat-stage")
    stage.get_by_text("小吉", exact=True).wait_for()
    assert room.is_visible() and not sheet.count()
    assert "里芙" in room.inner_text()
    click(room, "跳过我的回答")
    stage.get_by_text("里芙", exact=True).wait_for()
    assert "芬妮" in room.inner_text()
    click(room, "暂停")
    p.locator("#stage-activities").click()
    stage.get_by_text("里芙", exact=True).wait_for()
    shot(me, "truth-game-" + ("touch" if phone else "desktop"))
    click(room, "问芬妮")
    room.get_by_role("button", name="结束本局", exact=True).wait_for()
    assert not room.get_by_role("button", name="记入手账").count()
    assert stage.locator(".plate").inner_text() == "芬妮"
    click(stage, "前一句")
    assert stage.locator(".plate").inner_text() == "里芙"
    click(room, "结束本局")
    room.wait_for(state="detached")
    me.until("return !(await host.storeGet('app_state','activity_book_v1:guest'))?.entries?.length")
    assert not me.run("return host.groups().rows().length")
    assert me.run("return host.groups().gathering.participants.length === 2")
    assert p.locator(".group-composer textarea[aria-label]").first.is_editable()
    assert not site.spent


@pytest.mark.parametrize("phone", [True, False])
def test_gather_invitation_recovers_from_busy_and_warns_about_extra_people(visitor, phone):
    me = visitor(phone=phone)
    p = preview(me)
    p.locator(".home-tiles").get_by_text("发起小聚").click()
    box = p.locator("dialog[open]")
    me.run("host.state.presenceResolvePending = true")
    for cid in (FENNI, LIFU, MIYA):
        box.locator(f'.pick[data-id="{cid}"]').click()
    start = box.get_by_role("button", name="开始小聚")
    assert start.is_disabled()
    me.run("host.state.presenceResolvePending = false")
    me.until("return !document.querySelector('dialog[open] .sheet-foot .primary').disabled", seconds=2)
    assert not box.locator(".gather-warning").is_visible()
    fourth = box.locator('.pick[aria-pressed="false"]').first
    fourth.tap() if phone else fourth.click()
    assert box.locator(".gather-warning").is_visible() and "额度" in box.locator(".gather-warning").inner_text()
    assert start.is_enabled() and start.is_visible() and box.evaluate("el=>el.scrollWidth<=el.clientWidth+1")
    box.locator('.pick[aria-pressed="true"]').last.click()
    assert not box.locator(".gather-warning").is_visible()
    click(box, "开始小聚")
    p.locator("#chat-app[data-surface='in_person:gathering']").wait_for()
    assert not p.locator('[data-stage-quick="skip"]').is_visible()
    settled(me, 3)


@pytest.mark.parametrize("phone", [True, False])
def test_standalone_gathering_greets_then_read_only_in_memories(visitor, site, phone):
    me = visitor(phone=phone)
    p = preview(me)
    p.locator(".home-tiles").get_by_text("发起小聚").click()
    box = p.locator("dialog[open]")
    for cid in (FENNI, LIFU, MIYA):
        box.locator(f'.pick[data-id="{cid}"]').click()
    click(box, "开始小聚")
    p.locator("#chat-app[data-surface='in_person:gathering']").wait_for()
    rows = settled(me, 3)
    p.locator("#stage-speech").get_by_text("大家好呀。").wait_for()
    assert {r["who"] for r in rows if r["role"] == "character"} == {FENNI, LIFU, MIYA}
    assert [name for name, _ in site.spent] == ["group"] * 3
    assert me.run("return host.groups().rows().length") == 0
    shot(me, "meet-" + ("touch" if phone else "desktop"))
    hide = p.locator(".gathering-hud .hud-hide")
    hide.tap() if phone else hide.click()
    p.locator("#chat-app.ui-hidden #restore-stage-ui").wait_for()
    assert not p.locator(".group-composer").is_visible()
    assert me.run("""const e=document.querySelector('.gathering-actors');
        const box=e.getBoundingClientRect(), parent=e.parentElement.getBoundingClientRect();
        return Math.abs(box.bottom-parent.bottom) <= 2 &&
            [...e.querySelectorAll('.group-static-art')].every(img=> getComputedStyle(img).maskImage==='none')""")
    shot(me, "meet-clear-" + ("touch" if phone else "desktop"))
    p.locator("#restore-stage-ui").click()
    click(p, "结束小聚")
    memory = p.locator(".meeting-memories[open]")
    memory.locator(".memory-line").nth(2).wait_for()
    assert memory.locator("textarea, input, [type=submit]").count() == 0
    assert not p.locator(".group-composer").is_visible()
    click(memory, "看完了")
    p.locator(".home-tiles").get_by_text("基地日常").click()
    p.locator("dialog.activity-sheet[open]").get_by_text("小聚回忆", exact=True).click()
    memory.locator(".door").first.click()
    assert memory.locator(".memory-line").count() == 3
    shot(me, "memory-" + ("touch" if phone else "desktop"))
    click(memory, "看完了")
    assert me.run("""const groups=host.groups(), id=(await groups.client.store.state()).groups[0].groupId;
        try {await groups.client.send(id,{blocks:[{type:'message',text:'测试'}]});return false;}
        catch (e){return e.message==="gathering_closed";}""")
    assert len(site.spent) == 3


def quote(p, selector, index=0):
    p.locator(selector).nth(index).locator("[data-message-menu]").click()
    p.get_by_role("menuitem", name="引用", exact=True).click()


def test_single_quote_cancel_reselect_and_send(visitor, site):
    me = visitor(phone=True)
    p = preview(me)
    me.run("return host.openCharacter(value)", FENNI)
    me.say("纸飞机")
    msg = "#timeline .message.assistant"
    p.locator(msg).first.wait_for()
    chips = p.locator("#reply-chips")
    for _ in range(3):
        quote(p, msg)
        click(chips, "去掉芬妮")
        assert chips.locator(".chip").count() == 1
        click(chips, "去掉引用")
        assert not chips.is_visible()
    quote(p, msg)
    me.run("return host.openCharacter(value)", LIFU)
    assert not chips.is_visible()
    me.run("return host.openCharacter(value)", FENNI)
    assert chips.locator(".chip").count() == 2
    click(chips, "去掉芬妮")
    me.say("再来一次")
    p.locator(msg).nth(1).wait_for()
    assert "引用芬妮" in site.spent[-1][1] and "@芬妮" not in site.spent[-1][1]
    assert not chips.is_visible()


def test_group_quote_cancel_change_author_and_preserve_explicit_mentions(visitor):
    me = visitor(phone=True)
    p = preview(me)
    start_group(me, LIFU, FENNI, MIYA)
    say(me, "大家一起去散步，各自挑一处想去的地方吧。")
    settled(me, 3)
    msg = ".group-surface .message.assistant"
    p.locator(msg).nth(2).wait_for()
    names = p.locator(msg + " .who-said").all_inner_texts()
    assert len(set(names)) == 3
    chips = p.locator(".group-composer .draft-chips")
    field = p.locator(".group-composer textarea[aria-label]").first
    field.fill("@" + names[2] + " 一起去吧")
    for i in (0, 1, 0, 1):
        quote(p, msg, i)
        assert "@" + names[i] in chips.inner_text()
        click(chips, "去掉" + names[i])
        assert "@" + names[i] not in chips.inner_text()
        assert "引用" in chips.inner_text()
    quote(p, msg, 0)
    quote(p, msg, 1)
    assert "@" + names[0] not in chips.inner_text()
    assert "@" + names[1] in chips.inner_text() and "@" + names[2] in chips.inner_text()
    shot(me, "quote-touch")
    click(chips, "去掉引用")
    assert chips.locator(".chip").count() == 1 and "@" + names[2] in chips.inner_text()
    click(chips, "去掉" + names[2])
    assert field.input_value().strip() == "一起去吧" and not chips.is_visible()
    quote(p, msg, 1)
    author = p.locator(msg).nth(1).get_attribute("data-snow-character")
    p.locator(".group-composer .csend").tap()
    settled(me, 4)
    sent = me.run("""const state=await host.groups().client.store.state();
        return state.records.find(r=>r.snapshot.envelope.chat?.round_seq===2).snapshot.envelope.chat;""")
    assert sent["mentions"] == [author] and sent["quote"]["character_id"] == author
    assert not chips.is_visible()


@pytest.mark.parametrize("phone", [True, False])
def test_encounter_uses_real_stage_and_returns_to_memory(visitor, phone):
    me = visitor(phone=phone)
    p = preview(me)
    p.locator(".home-tiles").get_by_text("基地日常").click()
    sheet = p.locator("dialog.activity-sheet[open]")
    sheet.locator(".play-spot").first.click()
    assert sheet.locator(".play-options, [role=switch]").count() == 0
    opening, modes, histories = "鞋边这颗亮片，看起来像从你那儿跑来的。", [], []

    def arrival(route):
        body = route.request.post_data_json
        modes.append(body.get("arrival_mode"))
        route.fulfill(json={"arrival_id": body["arrival_id"], "character_id": body["character_id"],
                            "decision": "noticed", "model_called": True, "usage": {"provider_calls": 1},
                            "reaction": {"expression_state": "amused", "stage_motion": "none",
                                         "content_blocks": [{"type": "speech", "text": opening}]}})

    def sent(req):
        if req.url.endswith("/public/v2/chat/stream"):
            data = req.post_data_json
            histories.append(data.get("chat", data).get("recent_history", []))

    p.route("**/public/v2/presence/arrival", arrival)
    p.on("request", sent)
    click(sheet, "过去看看")
    stage = p.locator("#composer .encounter-strip")
    stage.get_by_role("button", name="记入手账").wait_for()
    assert not sheet.count() and p.locator(".encounter-panel").count() == 0
    assert p.locator("#chat-app").get_attribute("data-channel") == "in_person"
    assert p.locator("#message-input").is_editable() and p.locator("#toggle-action").is_visible()
    assert me.run("return host.state.scene.co_located && host.presenceOf(host.state.selected).location === host.here()")
    p.locator("#arrival-curtain").wait_for(state="hidden")
    me.until("return !host.busy()")
    assert modes == ["encounter"] and p.locator("#stage-dialogue").is_visible()
    shot(me, "encounter-" + ("touch" if phone else "desktop"))
    me.say("亮片是哪里来的？")
    me.until("return !host.busy() && host.currentThread().messages.some(m=>m.role==='assistant' && m.source!=='presence_arrival' && m.source!=='scene_action' && m.status==='sent')")
    assert opening in str(histories[0])
    click(stage, "记入手账")
    stage.wait_for(state="detached")
    with p.expect_request("**/public/v2/chat/stream"):
        me.say("那就先留着吧")
    me.until("return !host.busy()")
    assert modes == ["encounter"] and len(histories) == 2
    assert opening in str(histories[1]) and "亮片是哪里来的" in str(histories[1])
    p.locator("#stage-activities").click()
    click(sheet, "活动手账")
    sheet.locator(".play-shelf button").first.click()
    sheet.locator(".play-page-card").wait_for()
    assert sheet.locator(".play-line").count() == 3
    assert "那就先留着吧" not in sheet.inner_text()
    click(sheet, "关闭")
    assert p.locator("#stage-activities").is_visible() and not stage.count()


def test_older_encounter_clips_across_pages_and_stops_at_the_next_visit(visitor):
    me = visitor(phone=True)
    p = preview(me)
    sheet = p.locator("dialog.activity-sheet[open]")
    seen = []

    def first_line(route):
        body = route.request.post_data_json
        seen.append(body["arrival_mode"])
        route.fulfill(json={"arrival_id": body["arrival_id"], "character_id": body["character_id"],
                            "decision": "noticed", "usage": {"provider_calls": 1}, "reaction": {
                                "expression_state":"amused", "stage_motion":"none",
                                "content_blocks":[{"type":"speech","text":"只收进这次偶遇。"}]}})

    p.route("**/public/v2/presence/arrival", first_line)
    p.on("request", lambda req: seen.append("note") if req.url.endswith("/activities/note") else None)
    p.locator(".home-tiles").get_by_text("基地日常").click()
    sheet.locator(".play-spot").first.click()
    click(sheet, "过去看看")
    p.locator("#composer .encounter-strip").wait_for()
    me.until("""const lib=await import('/modules/activity-journal.js');
      return !host.busy() && lib.readBook(host).rounds.some(r=>r.phase==='chat' && r.segment);""")
    me.run("""const lib=await import('/modules/activity-journal.js'), t=host.currentThread();
      const opener=t.messages.find(m=>m.source==='presence_arrival'), at=Date.now()+50;
      const messages=Array.from({length:69},(_,i)=>({...opener, id:host.newId(), requestId:host.newId(), createdAt:at+i,
        source:i===66?'scene_action':'chat', content:'', contentBlocks:[{type:'speech',text:i<66?'第'+i+'句。':'后一次的场景。'}]}));
      await host.writeHistoryRows({messages}); t.messages=messages.slice(-60); t.hasOlderMessages=true;
      await lib.writeBook(host,lib.session(host),v=>{v.rounds[0].day='2020-01-01';});
      host.emit('history-changed'); host.go('home');""")
    p.locator(".home-tiles").get_by_text("基地日常").click()
    sheet.locator("section").filter(has_text="继续上次").locator(".play-row").first.click()
    assert sheet.get_by_role("button", name="回到她身边").count() == 0
    click(sheet, "把上次偶遇记入手账")
    sheet.locator(".play-page-card").wait_for()
    assert sheet.locator(".play-line").count() == 67
    assert "只收进这次偶遇" in sheet.inner_text() and "第65句" in sheet.inner_text()
    assert "后一次的场景" not in sheet.inner_text()
    assert seen == ["encounter"]


def test_activity_notes_fold_without_truncating_earlier_entries(visitor):
    me = visitor(phone=True)
    p = preview(me)
    me.run("""const lib=await import('/modules/activity-journal.js'); await lib.ensureBook(host);
        const book=lib.session(host);
        await lib.writeBook(host,book,draft=>{draft.entries=Array.from({length:9},(_,i)=>({
          id:host.newId(),kind:'truth',title:'第 '+(9-i)+' 页',people:[value],lines:[],at:Date.now()-i*86400000
        }));});""", FENNI)
    p.locator(".home-tiles").get_by_text("基地日常").click()
    box = p.locator("dialog.activity-sheet[open]")
    click(box, "活动手账")
    assert box.locator(".play-shelf button").count() == 3
    click(box, "展开更早的手账（6）")
    box.get_by_text("第 1 页").click()
    click(box, "返回列表")
    assert box.locator(".play-shelf button").count() == 9
    click(box, "收起，只看最近 3 份")
    assert box.locator(".play-shelf button").count() == 3
    assert me.run("return (await host.storeGet('app_state','activity_book_v1:guest')).entries.length") == 9


@pytest.mark.parametrize("reduced,recover", [(True, False), (False, False), (True, True)])
def test_distinct_bubble_frames_and_switch_without_replay(visitor, site, monkeypatch, reduced, recover):
    me = visitor()
    p = preview(me)
    p.emulate_media(reduced_motion="reduce" if reduced else "no-preference")
    me.run("return host.openCharacter(value)", FENNI)
    parts = ["风又起来了。", "那架纸飞机呢？", "我去捡！"]
    monkeypatch.setattr(site, "reply", lambda text: "\n\n".join(parts))
    me.run("""const start=performance.now(),log=window.bubbleLog=[];
        function tick(){
          const text=document.querySelector('#timeline').innerText, count=value.filter(v=>text.includes(v)).length;
          if(count && log.at(-1)?.count!==count)log.push({count,at:performance.now()-start});
          if(count<3 && performance.now()-start<7000) requestAnimationFrame(tick);
        }
        requestAnimationFrame(tick);""", parts)
    if recover:
        lose_answer(p, "**/public/v2/chat/stream")
    me.say("阳台上呢？")
    samples = me.until("return window.bubbleLog.at(-1)?.count===3 && window.bubbleLog")
    assert [s["count"] for s in samples] == [1,2,3]
    assert samples[0]["at"] >= 630
    assert all(b["at"]-a["at"] >= 600 for a,b in zip(samples, samples[1:]))
    assert samples[-1]["at"] < (6800 if recover else 5000)
    me.say("再飞一圈")
    me.until("return document.querySelector('#timeline').innerText.split(value).length===3", parts[0])
    me.run("return host.openCharacter(value)", MIYA)
    p.wait_for_timeout(500)
    assert parts[2] not in p.locator("#timeline").inner_text()
    me.run("return host.openCharacter(value)", FENNI)
    assert p.locator("#timeline").inner_text().count(parts[2]) == 2
    assert site.count("chat") == 2


def test_meeting_launched_from_group_leaves_original_thread_alone(visitor):
    me = visitor(phone=True)
    p = preview(me)
    start_group(me, FENNI, LIFU, MIYA)
    group_id = me.run("return host.groups().selectedId")
    shot(me,"group-actions")
    p.locator(".start-gathering").click()
    click(p.locator("dialog[open]"), "开始小聚")
    settled(me, 3)
    click(p, "结束小聚")
    click(p.locator(".meeting-memories[open]"), "看完了")
    p.locator(".group-surface").wait_for()
    assert group_id == me.run("return host.groups().selectedId")
    assert p.locator(".group-surface .message").count() == 0
    assert me.run("return host.groups().rows().map(row=>row.id)") == [group_id]
    assert me.run("return host.groups().rows()[0].unread || 0") == 0
    say(me, "大家一起去散步，各自挑一处想去的地方吧。")
    settled(me,6)
    p.locator(".group-surface .message.assistant").nth(2).wait_for()
    assert p.locator(".group-surface .message.assistant").count() == 3


@pytest.mark.parametrize("phone", [False, True])
def test_readable_stage_at_each_size_with_paging(visitor, phone):
    me = visitor(phone=phone)
    p = preview(me)
    assert me.run("return host.visitCharacter(value)", FENNI)
    p.locator("#arrival-curtain").wait_for(state="hidden")
    me.until("return (await host.logic()).reading.enabled()")
    assert me.run("return (await host.logic()).reading.autoEnabled()")
    p.locator('[data-stage-quick=auto]').click()
    assert not me.run("return (await host.logic()).reading.autoEnabled()")
    sizes = [(320,640),(390,844),(740,360)] if phone else [(1280,800)]
    for width, height in sizes:
        p.set_viewport_size({"width": width, "height": height})
        for size in ("small","normal","large","larger"):
            result = me.run("""const logic=await host.logic(), key=crypto.randomUUID(), text='小心，刚才那架纸飞机又绕回来了。你看，它落到树梢上啦！'.repeat(6),
                lead='她停住脚步，顺着光望向窗外，轻轻拉了拉你的衣袖。'.repeat(2);
                const $=id=>document.getElementById(id), next=()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)));
                host.state.featurePreferences.viewPreferences={textSize:value};
                host.syncReadingSize();
                await next();
                $('stage-narration').textContent=lead;
                const ok=logic.reading.present({message:{id:key,characterId:host.state.selected,contentBlocks:[{type:'speech',text}]},
                  key,lead,animate:false});
                await next();
                const font=parseFloat(getComputedStyle($('stage-speech')).fontSize);
                const pages=[], clips=[], button=$('stage-activities').getBoundingClientRect(), box=$('stage-dialogue').getBoundingClientRect();
                for(let i=0;i<46;i++){
                  const page=$('stage-speech').querySelector('.snow-page');if(!page)break;
                  const r=page.getBoundingClientRect(), meter=document.querySelector('.snow-page-meter')?.getBoundingClientRect();
                  const floor=meter?.height ? meter.top : box.bottom;
                  if(page.scrollWidth>page.clientWidth+1 || page.scrollHeight>page.clientHeight+1 ||
                    r.bottom>floor+1 || r.left<0 || r.right>innerWidth || button.right>innerWidth) clips.push([i,page.clientHeight,page.scrollHeight,r.bottom,floor]);
                  pages.push(page.textContent);
                  if(!logic.reading.active())break;
                  $('stage-dialogue').click();
                }
                return {ok,clips,readable:pages.join('')===lead+text || (pages.join('')===text && $('stage-narration').textContent===lead),
                  count:pages.length,font,expected:Math.round((innerWidth<=820?17:18)*({small:.93,normal:1,large:1.13,larger:1.27}[value])*100)/100};""",size)
            assert result["ok"] and result["readable"] and not result["clips"], (width,size,result)
            assert abs(result["font"]-result["expected"]) < 0.05 and 1 < result["count"] < 40
            if size == "larger":
                shot(me, f"stage-{width}")
    p.reload()
    me.until("return host?.state.config?.local_connected && host.state.writerOwned")
    assert not me.run("return (await host.logic()).reading.autoEnabled()")
@pytest.mark.parametrize("phone", [True, False])
def test_feedback_contact_optional_and_settings_label(visitor, phone):
    me = visitor(phone=phone)
    p = preview(me)
    if phone:
        p.locator("[data-tab=me]").tap()
    else:
        button = p.locator("#open-settings")
        assert button.inner_text().strip() == "设置"
        assert button.locator("use").get_attribute("href") == "#i-gear"
        button.click()
    p.locator(".pbody" if phone else ".pnav").get_by_text("隐私与关于", exact=True).click()
    p.locator("#page-surface").get_by_text("写反馈", exact=True).click()
    contact = p.locator("#feedback-form").get_by_label("联系方式（选填），QQ 号")
    contact.wait_for()
    assert not contact.evaluate("node => node.required")
    assert "不想留" not in p.locator("#feedback-form").inner_text()
    shot(me, "contact-" + ("touch" if phone else "desktop"))
    received = []

    def intercept(route):
        body = route.request.post_data_json
        received.append((body["qq"], body["include_conversation_context"]))
        route.fulfill(json={"feedback_code": "PREVIEW-TEST"})

    p.route("**/public/v1/feedback", intercept)
    form = p.locator("dialog[open]")
    form.get_by_label("反馈内容").fill("本机表单校验测试")
    contact.fill("123")
    click(form, "提交")
    form.get_by_text("请填写 5 到 12 位数字的 QQ 号，或清空此项。").wait_for()
    assert not received
    contact.fill("")
    click(form, "提交")
    p.get_by_text("PREVIEW-TEST", exact=False).wait_for()
    assert received == [("", False)]


def test_character_notebook_older_pages_can_be_folded_again(visitor):
    me = visitor(phone=True)
    p = preview(me)
    me.run("""await host.openCharacter(value);
        const memories=Array.from({length:48},(_,i)=>({memory:{memory_id:"page"+i,kind:"user_statement",
          value:"第 "+(48-i)+" 页",occurred_at:new Date(Date.now()-i*86400000).toISOString()}}));
        const {dialogueRecordKey}=await import('/dialogue-context.js');
        const key=dialogueRecordKey(value), row={key,characterId:value,sessionContextPackage:"",memories};
        host.state.dialogueByCharacter.set(value,row);
        await host.saveFeatureState(key,row);""", FENNI)
    p.locator("#active-character").click()
    p.locator("#info-panel").get_by_text("翻开手账").click()
    book = p.locator("dialog[open] .notebook")
    pages = book.locator("article.pg:visible")
    assert pages.count() == 3 and "第 48 页" in pages.first.inner_text()
    click(book,"展开更早的手账（45）")
    assert pages.count() == 43
    click(book, "再往前翻")
    assert pages.count() == 48 and "第 1 页" in pages.last.inner_text()
    click(book,"收起，只看最近 3 页")
    assert pages.count() == 3
    shot(me, "notebook-touch")
    click(book,"展开更早的手账（45）")
    assert pages.count() == 48
    assert me.run("return (await (await host.logic()).memories.list(value)).length", FENNI) == 48


@pytest.mark.parametrize("recover", [False, True])
def test_group_confirmed_speakers_painted_one_at_a_time(visitor, site, recover):
    me = visitor(phone=True)
    p = preview(me)
    start_group(me, FENNI, MIYA, LIFU)
    if recover:
        lose_answer(p, "**/public/v2/group/chat/stream")
    me.run("""const t=performance.now(), log=window.letterFrames=[];
        function tick(){
          const ids=[...document.querySelectorAll('.group-surface .message.assistant')].map(node=>node.dataset.snowCharacter);
          if(ids.length && ids.length!==log.at(-1)?.ids.length) log.push({at:performance.now()-t,ids});
          if(ids.length<3 && performance.now()-t<11000)requestAnimationFrame(tick);
        }
        requestAnimationFrame(tick);""")
    say(me,"大家一起去散步，各自挑一处想去的地方吧。")
    if recover:
        me.until("""return window.letterFrames.length || document.querySelector('[data-round=recover]')""")
        retry = p.locator("[data-round=recover]")
        if retry.is_visible():
            retry.click()
    rows=settled(me,3)
    frames=me.until("return window.letterFrames.at(-1)?.ids.length===3 && window.letterFrames")
    order=[r["who"] for r in rows if r["role"]=="character"]
    assert len(order)==3 and len(set(order))==3 and site.count("group")==3
    assert [s["ids"] for s in frames]==[order[:1],order[:2],order]
    assert frames[0]["at"] >= 600
    assert all(b["at"]-a["at"] >= 600 for a,b in zip(frames, frames[1:]))
    assert len({r["request"] for r in rows})==1


def test_exit_while_a_greeting_is_in_flight_stops_the_rest(visitor, site, monkeypatch):
    me = visitor(phone=True)
    p = preview(me)
    started, release = threading.Event(), threading.Event()
    handler = site.app.state.group_service
    # Hold local source preparation before a fake model call is made.
    original = handler.sources.speaker_rules
    def pause(*args,**kwargs):
        started.set()
        assert release.wait(timeout=12)
        return original(*args,**kwargs)
    monkeypatch.setattr(handler.sources,"speaker_rules",pause)
    p.locator(".home-tiles").get_by_text("发起小聚").click()
    box=p.locator("dialog[open]")
    for cid in (FENNI, MIYA, LIFU):
        box.locator(f'.pick[data-id="{cid}"]').click()
    click(box, "开始小聚")
    try:
        p.locator(".in-scene.round").wait_for()
        for _ in range(60):
            if started.is_set():
                break
            p.wait_for_timeout(25)
        assert started.is_set()
        # The request event alone races the server: one call may have been reserved
        # before the stop reached storage. Hold preparation through the actual stop ACK.
        with p.expect_response("**/public/v2/group/chat/stop") as ack:
            click(p,"结束小聚")
        assert ack.value.ok and ack.value.json()["disposition"] == "stopped"
        panel=p.locator("dialog.meeting-memories[open]")
        panel.wait_for()
    finally:
        release.set()
    me.until("return !host.groups().busy && !host.groups().unresolved")
    assert not p.locator(".group-composer").is_visible() and not p.locator(".gathering-actors").count()
    assert me.run("return (await host.groups().client.store.state()).records[0].stopped")
    assert me.run("return host.groups().rows().length") == 0 and site.count("group") == 0
    assert panel.locator(".memory-line").count() == 0
    panel.get_by_text("这次没有收到发言。", exact=True).wait_for()
def test_multiple_groups_and_old_gathering_rows_do_not_cross_the_indexed_history(visitor, site):
    me=visitor()
    p=preview(me)
    start_group(me,FENNI,LIFU,MIYA)
    primary=me.run("return host.groups().selectedId")
    say(me,"大家一起去散步，各自挑一处想去的地方吧。")
    settled(me,3)
    me.until("return !host.groups().busy")
    old=me.run("""const client=host.groups().client;
        const {newGroup,chatSnapshot}=await import('/modules/group-protocol.mjs');
        const second=await client.store.create(newGroup(value,id=>id,'旧群聊'));
        const begin=async(group,bits)=>client.store.begin(chatSnapshot(group,[],client.host.context(group),bits));
        const meeting=await begin(second,{gathering:{id:host.newId(),participants:value},blocks:[{type:'speech',text:'旧聚会'}]});
        const terminal={disposition:'complete',usage:{provider_calls:1}};
        await client.store.commit(meeting,[{utterance_index:0,character_id:value[0],content_blocks:[{type:'speech',text:'只在回忆'}]}],{terminal});
        await client.refresh();
        return second.groupId;""",[FENNI,LIFU])
    me.run("return host.groups().openGroup(value)",old)
    assert not p.locator(".group-surface .message").count()
    assert "只在回忆" not in p.locator(".group-surface").inner_text()
    assert me.run("return host.groups().search('只在回忆').length")==0
    click(p.locator(".group-activities"),"小聚回忆")
    panel=p.locator("dialog.meeting-memories[open]")
    panel.locator(".door").first.click()
    assert "只在回忆" in panel.inner_text()
    click(panel,"看完了")
    me.run("""const client=host.groups().client, begin=client.store.state.bind(client.store);
        window.groupReads=[];
        client.store.state=(id)=>{window.groupReads.push(id);return begin(id);};
        // The idle callback for a short previous chat can run after a switch.
        client.scheduleSummary(value);
        await client.flushSummary();""",primary)
    say(me,"大家一起去散步，各自挑一处想去的地方吧。")
    p.locator(".group-surface .message.assistant").nth(1).wait_for()
    me.until("return !host.groups().busy")
    assert me.run("return window.groupReads.every(id=>id===value)&&window.groupReads.length>=3",old)
    assert me.run("""const {records,messages}=await host.groups().client.store.state(value);
        const body=records.find(r=>r.snapshot.envelope.chat.round_seq===2).snapshot.envelope.chat;
        return body.recent_history.length===0 && messages.every(m=>m.groupId===value);""",old)
    me.run("return host.groups().openGroup(value)",primary)
    assert p.locator(".group-surface .message.assistant").count()==3
    assert len(me.run("return host.groups().rows()"))==2
    assert site.count("group")==5


def test_all_truth_topics_have_specific_offline_answers(visitor):
    me=visitor()
    preview(me,demo=True)
    assert me.run("""const {topic}=await import('/modules/activity-deck.js');
        const {CAST,samples}=await import('/modules/activity-cast.js'), names=Object.keys(CAST);
        const lines=q=>samples({kind:'truth',id:'test',options:[],question:q},names,id=>id).answers.map(a=>a.text);
        const answers=Array.from({length:5},(_,i)=>lines(topic('truth',i).text));
        return names.length===22 && answers.every(group=>new Set(group).size===22&&group.every(v=>v&&v!=='跳过'))
          && answers[2][names.indexOf('里芙')].includes("双人")
          && answers[4][names.indexOf('芬妮')].includes("人群")
          && lines("未识别的自拟题").every(v=>v==='跳过');""")
def test_everyone_skips_truth_keeps_seats_for_a_fresh_question(visitor, site):
    me = visitor(phone=True)
    p = preview(me, demo=True)
    p.locator(".home-tiles").get_by_text("基地日常").tap()
    sheet = p.locator("dialog.activity-sheet[open]")
    click(sheet, "找人一起玩")
    sheet.locator("[data-kind=truth]").tap()
    for cid in (MIYA, FENNI):
        sheet.locator(f'.play-people button[data-cid="{cid}"]').tap()
    assert sheet.locator(".play-order").inner_text() == "米娅 → 芬妮"
    sheet.locator(".play-custom summary").tap()
    sheet.get_by_label("自己出题").fill("测试专用题，大家都跳过。")
    click(sheet, "建群并开始")
    room = p.locator(".play-chat-controls")
    click(room, "跳过我的回答")
    click(room, "跳过这一位")
    room.get_by_text("这题大家都跳过啦。", exact=False).wait_for()
    assert p.locator(".play-chat-feed article").count() == 3
    assert not room.get_by_text("记入手账", exact=True).count()
    click(room, "再来一局")
    sheet.locator(".play-order").wait_for()
    assert sheet.locator(".play-order").inner_text() == "米娅 → 芬妮"
    assert "测试专用" not in sheet.locator(".play-question").inner_text()
    assert not me.run("return (await host.storeGet('app_state','activity_book_v1:guest'))?.entries?.length")
    assert not site.spent
def test_gathering_auto_pages_on_short_screen_over_a_private_text_chat(visitor, site, monkeypatch):
    me = visitor(phone=True)
    p = preview(me)
    p.set_viewport_size({"width": 740, "height": 360})
    p.emulate_media(reduced_motion="reduce")
    me.run("""host.state.featurePreferences.viewPreferences={textSize:"larger"}; host.syncReadingSize();
        await (await host.logic()).reading.setPreferences({textSpeed:"instant",autoDelay:"short"});""")
    # Force a page break even with narrower fallback glyphs on headless Linux.
    words = "你看，今天那架纸飞机飞得真高。" * 7 + "到了，正好我们一起去接她。"
    monkeypatch.setattr(site, "group_line", lambda who: words if site.count("group") == 1 else "一起去吧。")
    p.locator(".home-tiles").get_by_text("发起小聚").tap()
    panel = p.locator("dialog[open]")
    for cid in (FENNI, MIYA, LIFU):
        panel.locator(f'.pick[data-id="{cid}"]').tap()
    click(panel, "开始小聚")
    p.locator("#stage-speaker").get_by_text("芬妮", exact=True).wait_for()
    assert me.run("return host.snapshot().channel==='text' && (await host.logic()).reading.autoEnabled()")
    pages = me.until("""const name=document.querySelector('#stage-speaker').innerText;
        const page=document.querySelector('#stage-speech .snow-page');
        window.autoPages ||= [];
        const number=Number.parseInt(document.querySelector('.snow-page-count')?.innerText,10)||1;
        if (page && name==='芬妮' && page.innerText && number>window.autoPages.length) {
          if (number!==window.autoPages.length+1) throw Error("skipped page");
          if (page.scrollHeight>page.clientHeight+1) throw Error("clipped page");
          window.autoPages.push(page.innerText);
        }
        return name==='米娅' && window.autoPages;""", seconds=18)
    assert len(pages) > 1 and "".join(pages) == words
    p.locator("#stage-speaker").get_by_text("里芙", exact=True).wait_for()
    shot(me, "landscape-gathering")
    assert site.count("group") == 3
    p.set_viewport_size({"width": 320, "height": 640})
    # Her words rest on the composer: no gap between the two, and neither covers the other.
    joined = """return Math.abs(document.querySelector('#stage-dialogue').getBoundingClientRect().bottom -
        document.querySelector('.group-composer').getBoundingClientRect().top) <= 1.5;"""
    me.until(joined)
    p.locator(".group-composer textarea[aria-label]").fill("大家，慢点走。我在找一架掉到树梢上的纸飞机。")
    me.until(joined)
    click(p, "结束小聚")
