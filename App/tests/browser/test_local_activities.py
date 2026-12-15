"""Local activities run on a synthetic site with a scrubbed model boundary."""
import re
from uuid import uuid4

import pytest

from tests.browser.site import LIFU, FENNI, MIYA
from tests.browser.test_groups import start_group


def setup(me, kind, *, offline=True):
    me.run("""host.state.config.local_connected=true;
        host.state.featurePreferences.proactivePreferences = {enabled:false};
        if (host.state.config.proactive_messages) host.state.config.proactive_messages.default_enabled=false;
        if (value) Object.assign(host.state, {credential:host.constants.LOCAL_DEMO_SESSION,
            model:"snow-local-demo",provider:"openai",credentialExpiresAt:Date.now()+3600000});""", offline)
    start_group(me, LIFU, FENNI, MIYA)
    p = me.page
    p.locator(".start-games").click()
    sheet = p.locator("dialog.activity-sheet[open]")
    sheet.locator('[data-kind="' + kind + '"]').click()
    assert sheet.locator('.play-people [aria-pressed=true]').count() == 3
    return sheet


def click(sheet, label):
    sheet.get_by_role("button", name=label, exact=True).click()


@pytest.mark.parametrize("kind", ["match", "poll", "story", "truth"])
def test_four_local_games_reveal_pause_and_save_separately(visitor, site, kind):
    user = visitor(phone=True)
    user.page.route("**/public/v2/activities/note", lambda route: route.fulfill(json={"memories": {}}))
    sheet = setup(user, kind)
    # Keep the synthetic game offline. This visitor has now configured a synthetic line.
    user.run("Object.assign(host.state,{credential:'fixture-local-line',model:'fixture-model'})")
    click(sheet, "在这里开始")
    room = user.page.locator(".group-composer .play-chat-controls")
    feed = user.page.locator(".group-surface .timeline .play-chat-feed")
    room.wait_for()
    assert not sheet.count()
    assert feed.locator("[data-speaker=host]").is_visible()
    click(room, "暂停")
    user.page.locator(".start-games").click()
    room.wait_for()
    if kind in {"match", "poll"}:
        room.locator(".play-chat-choices button").first.click()
        reveal = "一起翻牌" if kind == "match" else "公布票数"
        room.get_by_role("button", name=reveal).wait_for()
        assert feed.locator("article").count() == 1
        click(room, reveal)
        if kind == "match":
            feed.locator("article").nth(4).wait_for()
        else:
            room.get_by_role("button", name="记入手账", exact=True).wait_for()
            assert feed.locator("article").count() == 1
            assert sum(map(int, re.findall(r"(\d+) 票", room.inner_text()))) == 4
    elif kind == "story":
        room.locator("textarea").fill("这是一个虚构开头。")
        click(room, "交给她")
        # A quick response must still allow stopping during the typing delay.
        room.get_by_role("button", name="直接看", exact=True).wait_for()
        click(room, "停在这句")
        click(room, "继续接龙")
        feed.locator("article").nth(4).wait_for()
    else:
        click(room, "跳过我的回答")
        click(room, "跳过这一位")
        room.locator(".play-chat-choices .primary").click()
        feed.locator("article").nth(3).wait_for()
    click(room, "收入故事集" if kind == "story" else "记入手账")
    room.wait_for(state="detached")
    assert not user.run("return (await host.groups().client.store.state()).messages.length")
    user.run("await host.openActivities({notebook:value})", "stories" if kind == "story" else "*")
    sheet.locator(".play-shelf button").first.click()
    sheet.locator(".play-page-card").wait_for()
    entry = user.run("return (await host.storeGet('app_state','activity_book_v1:guest')).entries[0]")
    assert entry["kind"] == kind and "credential" not in entry
    if kind == "poll":
        assert not entry["lines"] and not {"answers", "choice", "pick"} & entry.keys()
    if kind == "story":
        assert len(entry["lines"]) == 4 and "memories" not in entry
    click(sheet, "移除记录")
    click(user.page.locator("dialog[open]").last, "移除")
    user.until("return !(await host.storeGet('app_state','activity_book_v1:guest')).entries.length")
    assert not site.spent


def test_model_receipt_after_disconnection_never_resubmits_even_on_resume(visitor):
    me = visitor()
    ids = []
    def model(route):
        request = route.request.post_data_json
        ids.append(request["request_id"])
        assert request["published"] == [] and "answer" not in request
        route.abort()
    def lookup(route):
        assert route.request.post_data_json == {"request_id":ids[0]}
        route.fulfill(json={"request_id": ids[0], "counts": [1,2], "usage":{"provider_calls":3}})
    me.page.route("**/public/v2/activities/play", model)
    me.page.route("**/public/v2/activities/receipt", lookup)
    sheet = setup(me, "poll", offline=False)
    sheet.locator("summary").click()
    sheet.get_by_label("选项1").fill("一")
    sheet.get_by_label("选项2").fill("二")
    click(sheet, "在这里开始")
    room = me.page.locator(".play-chat-controls")
    room.locator(".play-chat-choices button").last.click()
    room.get_by_text("上一条结果还没取到", exact=False).wait_for()
    click(room, "暂停")
    me.page.locator(".start-games").click()
    click(room, "查询原结果")
    # Lost anonymous vote remains private. Recasting never calls the model.
    click(room, "二")
    click(room, "公布票数")
    room.get_by_text("一 1 票 · 二 3 票", exact=False).wait_for()
    assert len(ids) == 1
    assert me.run("""const book=await host.storeGet("app_state","activity_book_v1:guest");
        return !JSON.stringify(book).includes(host.state.credential) && !book.rounds[0].pending;""")


def test_story_improvisation_is_one_topic_then_each_reader_sees_the_real_prefix(visitor):
    me = visitor()
    seen = []
    def model(route):
        req = route.request.post_data_json
        seen.append((req["phase"], len(req["participants"]), list(req["published"])))
        route.fulfill(json={"request_id": req["request_id"], "answers":[{"text":"片段" + str(len(seen))}],
                            "usage":{"provider_calls":1}})
    me.page.route("**/public/v2/activities/play", model)
    sheet = setup(me, "story", offline=False)
    sheet.get_by_role("switch", name="即兴出题").click()
    click(sheet, "在这里开始")
    room = me.page.locator(".play-chat-controls")
    room.locator("textarea").fill("我的开头")
    click(room, "交给她")
    room.get_by_role("button", name="收入故事集").wait_for()
    assert seen == [("topic",3,[]), ("react",1,["我的开头"]), ("react",1,["我的开头","片段2"]),
                    ("react",1,["我的开头","片段2","片段3"])]


def test_local_book_follows_ownership_not_login_session_and_rejects_stale_writes(visitor):
    me = visitor()
    assert me.run("""const journal=await import('/modules/activity-journal.js');
        const name=host.state.account;
        const set=(who,sid)=>{host.state.account={signed_in:true,session_id:sid,records:{owner_tag:who}}};
        set('one','a'); await journal.ensureBook(host);
        const before=journal.session(host), cid=host.state.characters[0].character_id;
        await journal.writeBook(host,before,b=>b.entries.push({kind:'date',id:value,people:[cid],scope:'date:'+cid}));
        set('two','a'); await journal.ensureBook(host);
        if (journal.readBook(host).entries.length) return false;
        try { await journal.writeBook(host,before,book=>book.entries.length=0);return false; } catch {}
        set('one','b');await journal.ensureBook(host);
        if (journal.readBook(host).entries[0].id!==value) return false;
        await journal.clearActivities(host,['thread:'+cid]);
        const ok=!journal.readBook(host).entries.length;
        host.state.account=name;
        return ok;""", str(uuid4()))


def test_guest_book_keeps_prior_entries_but_cannot_commit_a_late_result(visitor):
    me = visitor()
    me.scene_settled()
    me.connect()
    assert me.run("""const j=await import('/modules/activity-journal.js');
        await j.ensureBook(host, true);
        const book=j.session(host), key=book.key;
        if (!host.canRecordNotebook() || !key.endsWith(':guest')) return false;
        const card=id=>({id,kind:'date',people:[value],scope:'date:'+value});
        await j.writeBook(host, book, data=>data.entries.push(card('a'), card('b')));
        const writing=j.writeBook(host,book,data=>data.entries.unshift(card('late')));
        host.clearCredential();
        if (host.canRecordNotebook()) return false;
        try { await writing; return false; } catch(e) { if(e.message!=='notebook_locked') throw e; }
        await j.saveRound(host,book,card('transient'));
        if (book.value.rounds.length!==1) return false;
        await j.writeBook(host,book,data=>data.entries.splice(0,1));
        const stored=await host.storeGet('app_state',key);
        if (stored.entries.length!==1 || stored.entries[0].id!=='b' || stored.rounds.length) return false;
        await j.ensureBook(host,true);
        const current=j.readBook(host);
        return current.entries.length===1 && current.entries[0].id==='b' && !current.rounds.length;""", LIFU)


def test_short_map_keeps_encounters_and_people_inside_each_room(visitor):
    me = visitor(phone=True)
    me.run("""host.state.config.local_connected=true;
      const {openMap}=await import('/ui/map.js');
      await openMap({...host,here:()=>"",signedPendingRendezvous:()=>({value:null}),
        presenceOf:id=>({location:id===value?"休息区":"基地外",activity:"散步"}),
        sceneVisualKey:place=>place==="休息区"?"lounge":"generic"});""", LIFU)
    for width, height in [(515, 641), (568, 320), (640, 360), (844, 390), (932, 430), (390, 844)]:
        me.page.set_viewport_size({"width": width, "height": height})
        for deck, key in enumerate(["lounge", "generic"]):
            me.page.locator(".floor-tabs button").nth(deck).click()
            room = me.page.locator(f'.base-zone[data-room="{key}"]')
            assert room.locator(".zone-event").is_visible()
            assert room.evaluate("""el=>{
                const bounds=el.getBoundingClientRect(), rect=s=>el.querySelector(s).getBoundingClientRect();
                const name=rect(".room-name b"), star=rect(".zone-event");
                if (Math.min(name.right,star.right)-Math.max(name.left,star.left)>1 &&
                    Math.min(name.bottom,star.bottom)-Math.max(name.top,star.top)>1) return false;
                return [rect(".room-name"),rect(".room-faces"),star].every(r=>
                    r.top>=bounds.top-1&&r.left>=bounds.left-1&&r.bottom<=bounds.bottom+1&&r.right<=bounds.right+1);
            }"""), (width, height, key)
            if height <= 450:
                assert me.page.locator(".base-zone").evaluate_all("""zones=>zones.every(el=>
                    el.getBoundingClientRect().bottom<=el.closest('.sheet-body').getBoundingClientRect().bottom+1)""")


@pytest.mark.parametrize("width", [320, 390, 1280])
def test_map_invitation_uses_the_selected_place_and_never_auto_sends(visitor, width):
    me = visitor(phone=width < 700)
    page = me.page
    page.set_viewport_size({"width": width, "height": 724})
    posted = []
    page.on("request", lambda r: posted.append(True) if r.method == "POST" and
            any(path in r.url for path in ("/chat/", "/activities/", "/presence/")) else None)
    me.run("""host.state.config.local_connected=true;
      const {openMap}=await import('/ui/map.js');
      const map={...host, presenceOf:()=>({location:"资料室",activity:"看书"}), here:()=>"",
        movementCatalog:()=>[{location_id:"park",display_name:"公园"}]};
      await openMap(map);""")
    page.locator(".floor-tabs button").last.click()
    page.locator('[data-room="park"]').click()
    page.locator(".map-date").click()
    search = page.locator(".map-lookup input")
    search.fill(me.run("return host.characterById(value).display_name", FENNI))
    search.press("Enter")
    sheet = page.locator("dialog.activity-sheet[open]")
    sheet.get_by_role("button", name="发出邀请", exact=True).wait_for()
    assert sheet.locator(".play-places [aria-pressed=true]").get_attribute("data-id") == "park"
    assert me.run("return [...document.querySelectorAll('.activity-sheet .sheet-body')].every(n=>n.scrollWidth<=n.clientWidth+1)")
    assert not posted


def test_local_scene_deck_branches_and_character_lines_are_distinct(visitor):
    me = visitor()
    counts = me.run("""const {sceneCards} = await import('/modules/activity-deck.js');
        const {CAST,samples} = await import('/modules/activity-cast.js');
        const cards=new Map();
        const zones="observation lounge archive canteen corridor quarters training medical beach hot_spring arcade healing park street bar mall generic";
        for (const zone of zones.split(" ")) for (const period of ["morning","late"]) {
          for (const cue of sceneCards(zone,period)) cards.set(cue.id,cue);
        }
        const outcomes = new Set();
        for (const cue of cards.values()) {
          for (const text of cue.options) {
            const result=samples({...cue,kind:'encounter',lines:[{text}]},['1'],()=> '里芙').answers[0];
            if (!result.beat || !result.text.includes('亲爱的')) throw Error(cue.id);
            outcomes.add(result.beat);
          }
        }
        for (const name of Object.keys(CAST)) {
          const scenarios=[0,1,2].map(step=>samples({kind:'date',id:'test',lines:[{text:'自由输入'}],
             options:[],stops:Array(step)}, ['1'],()=>name).answers[0]);
          if (new Set(scenarios.map(v=>v.text)).size !== 3 || scenarios.some(v=>v.beat)) throw Error(name);
        }
        return [cards.size, outcomes.size, Object.keys(CAST).length];""")
    assert counts == [40, 80, 22]


def test_home_games_choose_first_then_create_or_reuse_a_group_without_sending(visitor):
    me = visitor(phone=True)
    me.run("""host.state.config.local_connected = true;
        Object.assign(host.state, {credential:host.constants.LOCAL_DEMO_SESSION,model:"snow-local-demo",
            provider:"openai",credentialExpiresAt:Date.now()+3600000});
        host.go("home");host.renderHome();""")
    page = me.page
    posted = []
    page.on("request", lambda r: posted.append(True) if r.method == "POST" and
        any(path in r.url for path in ("/chat/", "/activities/", "/presence/")) else None)
    assert not page.locator(".play-now").count()
    page.locator(".home-tiles").get_by_text("基地日常").click()
    sheet = page.locator("dialog.activity-sheet[open]")
    click(sheet, "找人一起玩")
    assert sheet.locator(".play-game").count() == 4
    sheet.locator("[data-kind=story]").click()
    for cid in [LIFU, FENNI]:
        sheet.locator(f'.play-people [data-cid="{cid}"]').click()
    click(sheet, "建群并开始")
    room = page.locator(".group-composer .play-chat-controls")
    room.get_by_text("故事接龙").wait_for()
    click(room, "结束本局")
    click(page.get_by_role("dialog"), "结束")
    me.run("host.go('home')")
    page.locator(".home-tiles").get_by_text("基地日常").click()
    click(sheet, "找人一起玩")
    sheet.locator("[data-kind=poll]").click()
    sheet.locator(".play-row").first.click()
    assert "匿名投票" in sheet.locator("h2").inner_text()
    click(sheet, "在这里开始")
    room.get_by_text("匿名投票").wait_for()
    assert len(me.run("return host.groups().rows()")) == 1
    assert not posted


def test_unreadable_book_can_be_retried_without_replacing_it_with_an_empty_book(visitor):
    me = visitor()
    assert me.run("""const journal=await import('/modules/activity-journal.js');
        let n=0, writes=0;
        const fake={...host, emit:()=>{}, saveFeatureState:()=>{writes++},storeGet:async()=>{
            n++; if (n===1) throw Error('unreadable'); if (n===2) return {entries:{}};
            return {entries:[{title:'保留'}],rounds:[],seen:[]};
        }};
        for(let i=0;i<2;i++) {
          try {await journal.ensureBook(fake);return false;} catch {}
          try {journal.session(fake);return false;} catch {}
        }
        await journal.ensureBook(fake);
        return n===3 && writes===0 && journal.readBook(fake).entries[0].title==='保留';""")
