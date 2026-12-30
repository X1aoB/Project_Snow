"""Navigation, the floor plan and the costume boundary with synthetic data only."""
import pytest

from tests.browser.site import FENNI, LIFU
from tests.browser.test_groups import start_group, say
from tests.browser.test_pages import PROBLEMS


def test_busy_presence_opens_local_messages_without_reissuing_a_scene_action(visitor, site):
    me = visitor(expected=("429 /public/v2/scene/action",))
    page = me.page
    me.until("return window.__projectSnowTest.firstScreenSettled() && !host.state.selectionController && !host.busy()")
    goal = me.run("return host.state.selected === value[0] ? value[1] : value[0]", [LIFU, FENNI])
    seen = []

    def decline(route):
        seen.append(bool(route.request.headers.get("x-snow-recovery-only")))
        route.fulfill(status=429, json={"detail": {
            "code": "subject_generation_busy", "retry_after_seconds": 2, "retryable": True,
        }})

    page.route("**/public/v2/scene/action", decline)
    assert me.run("await host.openCharacter(value); return host.state.selected === value", goal)
    assert seen == [False]
    assert me.run("""return !host.state.dialogueByCharacter.get(value)?.sceneActionSnapshot
        && !host.state.sceneActionByCharacter.size""", goal)
    retry = page.get_by_role("button", name="重新读取", exact=True)
    assert retry.is_visible()
    page.unroute("**/public/v2/scene/action")
    retry.click()
    retry.wait_for(state="hidden")
    me.until("return !host.busy()")
    assert me.run("return host.state.selected === value && !!host.state.sceneByCharacter.get(value)", goal)
    assert not site.spent


def test_a_refused_scene_read_is_asked_again_without_a_click(visitor, site):
    """Another device, a letter or a character's post may hold the account's only turn. The read is free, so the page asks again."""
    me = visitor(expected=("429 /public/v2/scene/action",))
    me.scene_settled()
    spotlight, seen = me.page.locator("#home-surface .spotlight"), []
    star = spotlight.get_attribute("data-snow-character")
    # The page asks for the person met last. Let that be the one on the home.
    assert me.run("await host.openCharacter(value); host.go('home'); return host.state.selected === value", star)
    me.until("return !host.busy() && host.state.featurePreferences?.lastCharacterId === value", star)

    def busy_twice(route):
        seen.append(bool(route.request.headers.get("x-snow-recovery-only")))
        if len(seen) > 2:
            answer = route.fetch()
            found = answer.json()
            found["scene_state"]["character_location"] = "合成观景台"
            return route.fulfill(response=answer, json=found)
        route.fulfill(status=429, json={"detail": {
            "code": "subject_generation_busy", "retry_after_seconds": 2, "retryable": True,
        }})

    me.page.route("**/public/v2/scene/action", busy_twice)
    me.page.reload()
    me.until("return document.querySelector('#request-status').textContent.includes('这个账号还有一条在处理')")
    spotlight.get_by_text("合成观景台").wait_for(timeout=20000)
    assert seen == [False] * 3
    assert not site.spent


@pytest.mark.parametrize("method", ["mouse", "space"])
def test_incoming_letter_does_not_cancel_a_pressed_map_button(visitor, site, method):
    me = visitor()
    page = me.page
    me.run("""host.go("home"); await new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)));""")
    tile = page.locator(".home-tiles .tile").filter(has_text="基地地图")
    tile.wait_for()
    if method == "space":
        tile.focus()
        page.keyboard.down("Space")
    else:
        tile.hover()
        page.mouse.down()
    # An incoming letter changes the home signature while the key is down.
    me.run("""host.setProactiveWriting("测试");
        await new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)));""")
    if method == "space":
        page.keyboard.up("Space")
    else:
        page.mouse.up()
    page.locator("dialog.map-sheet[open]").wait_for()
    me.until("""return document.querySelector(".home-main .writing")?.textContent.includes("测试")""")
    assert not site.spent


@pytest.mark.parametrize("when", ["before-space", "held-space", "held-mouse"])
def test_map_activation_across_the_first_announcement(visitor, site, when):
    me = visitor(viewport={"width": 1280, "height": 420})  # low enough that the home has to scroll
    page, held = me.page, []
    me.scene_settled()
    # The initial scene can settle before its optional feed starts. Hold the
    # new document's only feed request rather than the outgoing document's.
    me.until("return !!host.state.update && host.state.birthdayCalendar?.length === 22")
    page.route("**/announcements.json", lambda route: held.append(route), times=1)
    try:
        with page.expect_request("**/announcements.json"):
            page.reload(wait_until="domcontentloaded")
        me.scene_settled()
        tile = page.locator(".home-tiles .map-key")
        tile.wait_for()
        assert len(held) == 1 and not me.run("return !!host.state.update")
        me.run("""window.mapClicks = [];
            document.addEventListener("click", e => {
              if (e.target.closest(".map-key")) mapClicks.push(e.isTrusted);
            }, true);""")
        if when == "held-mouse":
            tile.hover()
        else:
            tile.focus()
            assert tile.evaluate("button => button === document.activeElement")
        before = me.run("""window.firstTile = document.querySelector(".map-key");
            const home = document.querySelector("#home-surface");
            if (value) home.scrollTop = 32;
            return home.scrollTop""", when == "before-space")
        if when == "held-space":
            page.keyboard.down("Space")
        if when == "held-mouse":
            page.mouse.down()
    finally:
        for route in held:
            route.fallback()

    # An in-flight key or pointer defers painting, but not receipt of the feed.
    me.until("return !!host.state.update")
    if when == "before-space":
        page.locator(".today-card.update").wait_for()
        assert before > 0 and me.run("return document.querySelector('#home-surface').scrollTop") == before
        assert tile.evaluate("button => !firstTile.isConnected && button === document.activeElement")
        page.keyboard.down("Space")
    me.run("""window.pressedTile = document.querySelector(".map-key");
        host.setProactiveWriting("测试");
        await new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)));""")
    assert me.run("""return pressedTile.isConnected && !mapClicks.length &&
        !document.querySelector(".home-main .writing, dialog.map-sheet[open]")""")
    if when != "before-space":
        assert me.run("return pressedTile === firstTile && !document.querySelector('.today-card.update')")
    if when == "held-mouse":
        page.mouse.up()
    else:
        page.keyboard.up("Space")
    page.locator("dialog.map-sheet[open]").wait_for()
    me.until("""return document.querySelector('.today-card.update') &&
        document.querySelector('.home-main .writing')?.textContent.includes('测试')""")
    assert me.run("return mapClicks") == [True]
    assert not site.spent


def test_map_refresh_respects_focus_in_the_sidebar_dialog_and_another_view(visitor, site):
    me = visitor()
    page = me.page
    me.scene_settled()
    page.locator(".today-card.update").wait_for()
    tile = page.locator(".home-tiles .map-key")
    search = page.locator("#character-search")
    tile.focus()
    search.focus()
    me.run("host.setProactiveWriting('测试')")
    page.locator(".home-main .writing").wait_for()
    assert search.evaluate("field => field === document.activeElement")

    tile.focus()
    page.locator(".welcome .xiaoji").press("Enter")
    page.locator("dialog.xiaoji-sheet[open]").wait_for()
    assert me.run("""window.inDialog = document.activeElement;
        return !!inDialog.closest('dialog.xiaoji-sheet[open]')""")
    me.run("host.setProactiveWriting('')")
    page.locator(".home-main .writing").wait_for(state="detached")
    assert me.run("return inDialog.isConnected && inDialog === document.activeElement")
    page.keyboard.press("Escape")
    page.locator("dialog.xiaoji-sheet").wait_for(state="detached")

    tile.focus()
    me.run("""host.setProactiveWriting('测试'); host.go('list')""")
    search.focus()
    me.run("host.go('home')")
    page.locator(".home-main .writing").wait_for()
    assert search.evaluate("field => field === document.activeElement")
    assert not page.locator("dialog.map-sheet[open]").count()
    assert not site.spent


@pytest.mark.parametrize("width", [320, 390, 821, 1280])
def test_locating_people_on_either_deck_never_moves_anybody(visitor, site, width):
    me = visitor(phone=width < 700)
    page = me.page
    page.set_viewport_size({"width": width, "height": 748})
    me.run("""const {openMap}=await import("/ui/map.js");
        const view={...host, here:()=>"", presenceOf:id=>({location:id===value ? "海滩":"基地餐厅",activity:"休息"})};
        await openMap(view,"","海滩");""", FENNI)
    plan = page.locator(".campus")
    assert plan.locator(".base-zone").count() == 9
    assert plan.locator('.base-zone[aria-pressed="true"]').get_attribute("data-room") == "beach"
    assert plan.locator(".base-visitors .person").count() == 1
    people = plan.get_by_label("定位角色")
    people.select_option(LIFU)
    assert plan.locator(".base-zone").count() == 8
    active = plan.locator('.base-zone[aria-pressed="true"]')
    assert active.get_attribute("data-room") == "canteen"
    assert plan.locator(".wayfinding .trail").count() == 1
    assert plan.locator(".wayfinding .lamp").get_attribute("cy") == ("395" if width < 560 else "360")
    assert plan.locator(".person").first.get_attribute("data-snow-character") == LIFU
    assert active.locator(".room-count").inner_text() == str(plan.locator(".person").count())
    assert not me.run(PROBLEMS)
    assert me.run("""const areas=Array.from(document.querySelectorAll(".base-zone"));
        return areas.every(a=>{
          const box=a.getBoundingClientRect(), title=a.querySelector("b").getBoundingClientRect();
          return title.left>=box.left-1 && title.right<=box.right+1 && title.bottom<=box.bottom+1;
        })""")
    plan.locator(".person").first.click()
    page.get_by_role("menuitem", name="去见她").wait_for()
    page.keyboard.press("Escape")
    assert plan.locator(".person").first.evaluate("button=>button===document.activeElement")
    before = plan.locator(".base-plan").bounding_box()
    plan.locator('[data-room="medical"]').click()
    assert people.input_value() == ""
    assert plan.locator(".wayfinding .lamp").get_attribute("cy") == ("221" if width < 560 else "252")
    if width <= 820:
        assert abs(plan.locator(".base-plan").bounding_box()["y"] - before["y"]) < 1
    assert plan.get_by_text("此刻这里没有人。").is_visible()
    assert not plan.locator(".vacant-times").count()
    assert not site.spent


def example_landscapes(page):
    """The map loads occupied rooms lazily. Serve the synthetic assets before the first paint."""
    from io import BytesIO
    from PIL import Image

    data, requests = BytesIO(), []
    Image.new("RGB", (12, 8), "#add7eb").save(data, "WEBP")

    def image(route):
        requests.append(route.request.url.rsplit("/", 2)[1:])
        route.fulfill(content_type="image/webp", body=data.getvalue())

    page.route("**/assets/scene-art/example/**", image)
    return requests


@pytest.mark.parametrize("width,height,activities", [
    (320, 568, False), (320, 568, True), (390, 844, True),
    (568, 320, True), (812, 375, True), (844, 390, True),
])
def test_short_screens_show_the_room_and_the_first_visitor_together(visitor, site, width, height, activities):
    me = visitor(phone=True)
    page = me.page
    page.set_viewport_size({"width": width, "height": height})
    requests = example_landscapes(page)
    me.run("""const {openMap}=await import("/ui/map.js");
        const place={periods:["dawn"]};
        const scene_art={base:"/assets/scene-art/example",places:{quarters:place,analyst:place}};
        const view={...host,state:{...host.state,config:{...host.state.config,scene_art}},
          here:()=>"",hasActivities:()=>value.activities,currentPeriod:()=>"dawn",
          movementCatalog:()=>[{location_id:"character_room"}],
          sceneVisualKey:k=>k==="宿舍"?"quarters":"arcade",
          presenceOf:id=>({location:id===value.person?"宿舍":"游戏厅",activity:"休息"})};
        await openMap(view,"","宿舍");""", {"person": LIFU, "activities": activities})
    plan = page.locator(".campus")
    assert plan.locator(".room-landscape button:not(.map-date)").count() == 2
    assert plan.get_by_role("button", name="约她到宿舍").count() == int(activities)
    if activities:
        plan.locator('[data-room="quarters"] .room-tint.ready').wait_for(state="attached")
        assert ["quarters", "dawn.webp"] in requests
    else:
        assert not plan.locator(".room-tint").count()
    assert plan.locator('.person').first.get_attribute("data-snow-character") == LIFU
    bounds = me.run("""const rect=s=>document.querySelector('.map-sheet '+s).getBoundingClientRect();
        const sheet=rect('.sheet-body'), first=rect('.base-visitors .person'), last=rect('[data-room=training]');
        return { visible: sheet.bottom-Math.max(first.bottom,last.bottom),
          gap: rect('.plan-nav .field').left-rect('.floor-tabs').right,
          separation:Math.max(first.top-last.bottom,first.left-last.right) };""")
    assert min(bounds.values()) >= -1, bounds
    plan.locator(".floor-tabs button").last.click()
    assert plan.locator('[data-room=arcade][aria-pressed=true]').count() == 1
    assert me.run("""const item=document.querySelector('[data-room=arcade]'), room=item.getBoundingClientRect();
        return [...item.querySelectorAll('.room-name,.room-faces,.room-count')].every(n=>{
          const r=n.getBoundingClientRect();
          return r.left>=room.left-1 && r.right<=room.right+1 && r.top>=room.top-1 && r.bottom<=room.bottom+1;
        });""")
    assert not me.run(PROBLEMS) and not site.spent


@pytest.mark.parametrize("width", [320, 390, 821, 1280])
def test_vacant_room_uses_linework_until_a_period_is_chosen(visitor, site, width):
    me = visitor(phone=width < 700)
    page = me.page
    page.set_viewport_size({"width": width, "height": 745})
    requests = example_landscapes(page)
    me.run("""const {openMap}=await import("/ui/map.js");
        host.state.config.scene_art={base:"/assets/scene-art/example",places:{
           beach:{periods:Object.keys(host.periodNames)},hot_spring:{periods:["dawn","late"]}}};
        await openMap({...host,currentPeriod:()=>"morning",presenceOf:()=>({location:"医务室"})},"","海滩");""")
    sheet = page.locator("dialog.map-sheet")
    assert sheet.locator(".vacant-times button").count() == 6
    sheet.locator('[data-room="hot_spring"]').click()
    assert sheet.locator(".vacant-times button").all_inner_texts() == ["清晨", "深夜"]
    assert sheet.locator(".vacant-summary svg").is_visible()
    assert not requests and not me.run(PROBLEMS)
    sheet.get_by_role("button", name="查看温泉的深夜风景").click()
    me.until("""return !!document.querySelector('.view-picture img[alt="温泉 · 深夜"]')?.naturalWidth""")
    assert requests == [["hot_spring", "late.webp"]]
    sheet.get_by_role("radio", name="找她们").click()
    assert sheet.locator('[data-room="hot_spring"][aria-pressed="true"]').is_visible()
    assert not me.run(PROBLEMS) and not site.spent


def test_local_map_shortcut_opens_once_without_starting_a_chat(visitor, site):
    me = visitor(phone=True)
    me.run("""host.state.config.local_connected=true; host.go("home","map");""")
    me.page.locator("dialog.map-sheet[open]").wait_for()
    assert me.run("return location.hash") == "#home"
    me.page.keyboard.press("Escape")
    me.run('host.go("home")')
    assert not me.page.locator("dialog.map-sheet[open]").count()
    assert not site.spent


@pytest.fixture
def serve_test_asset(site):
    """Observe only the presence of our synthetic HttpOnly gate on the wire.

    WebKit's interception hook runs before the browser attaches cookies. The
    real synthetic HTTP listener is the authority for credential forwarding.
    """
    from starlette.responses import Response
    from starlette.routing import Route

    mounted = []

    def serve(path, data, mime, observe):
        async def send_asset(request):
            observe(request.cookies.get("test_gate") == "synthetic")
            return Response(data, media_type=mime, headers={"Cache-Control": "no-store"})

        entry = Route(path, send_asset, methods=["GET"])
        site.app.router.routes.insert(0, entry)
        mounted.append(entry)

    try:
        yield serve
    finally:
        for entry in mounted:
            site.app.router.routes.remove(entry)


def test_private_stage_index_is_same_origin_and_still_checks_approval(serve_test_asset, visitor, site):
    me = visitor()
    seen = []
    me.context.add_cookies([dict(name="test_gate", value="synthetic", url=site.origin,
                                 httpOnly=True, sameSite="Strict")])

    serve_test_asset("/spine-stage/index.json", b'{"schema":"unapproved"}', "application/json", seen.append)
    assert "test_gate=" not in me.page.evaluate("document.cookie")
    assert me.run("""const {createApprovedSource}=await import('/modules/character-stage/approved-source.mjs');
        try { createApprovedSource('https://unrelated.invalid/stage/'); return false; }
        catch(e) { if (e.message!=='stage_origin') return false; }
        const source=createApprovedSource();
        try { await source.loadAssets('a'.repeat(12),2048,new AbortController().signal); return false; }
        catch(e) { return e.message==='stage_approval_set'; }
        finally { source.dispose(); }""")
    assert seen == [True] and not site.spent


@pytest.mark.parametrize("released", [False, True])
def test_guide_wardrobe_does_not_enter_or_read_a_conversation(serve_test_asset, visitor, site, released):
    import hashlib
    import json
    from io import BytesIO
    from PIL import Image
    from tests.browser.site import NAMES

    me = visitor(phone=True)
    page = me.page
    version = "2026.12.12.1"
    base = ("/wardrobe/" if released else "/_local/wardrobe/") + version + "/"

    # A private release serves the same inventory, but the gateway admits
    # only requests carrying its HttpOnly host cookie. No JS token access.
    received = []
    if released:
        page.context.add_cookies([dict(name="test_gate", value="synthetic", url=site.origin,
                                       httpOnly=True, sameSite="Strict")])

    def asset(data, suffix, mime):
        digest = hashlib.sha256(data).hexdigest()
        path = f"objects/{digest}.{suffix}"
        def observe(sent):
            if released:
                received.append((path, sent))

        serve_test_asset(base + path, data, mime, observe)
        return dict(path=path, sha256=digest, bytes=len(data))

    raw = BytesIO()
    Image.new("RGB", (8, 10), "#bfd9ff").save(raw, "WEBP")
    preview = asset(raw.getvalue(), "webp", "image/webp")
    rig = asset(b"{}", "json", "application/json")
    looks = {cid: [dict(id=f"look-{i}", title="试穿装束", armor="装甲", asset=rig, thumbnail=preview, still=preview)]
             for i, cid in enumerate(NAMES.values())}
    body = dict(schema="snow.local-wardrobe/1", version=version, characters=looks)
    if released:
        def image(width):
            raw = BytesIO()
            Image.new("RGBA", (width, width * 2), "#a8cbec").save(raw, "WEBP")
            return asset(raw.getvalue(), "webp", "image/webp")
        small, home, face = image(24), image(60), image(14)
        body["previews"] = {cid: dict(thumbnail=small, portrait=home, face=face) for cid in looks}
    manifest = asset(json.dumps(body).encode(), "json", "application/json")

    def configure(route):
        response = route.fetch()
        config = response.json()
        if released:
            config.update(wardrobe=dict(base=base, manifest=manifest))
        else:
            config.update(local_connected=True, local_wardrobe=dict(base=base, manifest=manifest))
            config["group_chat"]["local_preview"] = True
        route.fulfill(response=response, json=config)

    page.route("**/public/v1/config", configure)
    settled = """return host?.state.writerOwned && window.__projectSnowTest.firstScreenSettled()
        && !host.busy() && !host.state.sceneActionByCharacter.size
        && ![...host.state.dialogueByCharacter.values()].some(item=>item?.sceneActionSnapshot)"""
    me.until(settled)
    page.reload()
    me.until(settled + " && !!host.wardrobe?.()")
    if released:
        assert (manifest["path"], True) in received
        assert "test_gate=" not in page.evaluate("document.cookie")
    me.run("await host.openCharacter(value)", FENNI)
    page.locator("#message-input").fill("草稿留着")
    me.run("""await host.saveDraftNow(); host.go("home");
        await host.saveUiPreferences({unread:{[value]:3}});
        if (!host.state.config.local_connected) return;
        const {openPreview}=await import("/ui/preview.js");
        await openPreview(host,host.characterById(value));""", LIFU)
    guide = page.get_by_role("dialog", name="本机前瞻指南")
    if released:
        page.locator(".terminal-links").get_by_text("切换皮肤", exact=True).tap()
        picture = page.locator(".roster-sheet .roster-figure img").first
        picture.wait_for()
        assert picture.evaluate("e => e.naturalWidth") == 24
        assert (small["path"], True) in received
        assert me.run("return await host.homePortrait(host.characterById(value))", LIFU).endswith(home["path"])
        page.locator(".roster-sheet").get_by_text("里芙", exact=True).tap()
    else:
        guide.get_by_role("button", name="试穿装甲").click()
    closet = page.get_by_role("dialog", name="里芙的衣橱")
    outfit = closet.get_by_role("button", name="装甲 · 试穿装束")
    outfit.click()
    assert me.run("return !host.wardrobe().current(value)", LIFU)
    closet.get_by_role("button", name="穿戴这套").click()
    assert outfit.get_attribute("aria-current") == "true"
    if released:
        assert all(sent for _, sent in received)
    closet.get_by_role("button", name="返回", exact=True).click()
    if not released:
        assert guide.get_by_role("combobox", name="选择角色").input_value() == LIFU
    assert me.run("""return location.hash==="#home" && host.state.selected===value[0]
        && host.unread(value[1])===3 && host.wardrobe().current(value[1])?.title==="试穿装束"
        && [...host.state.drafts.values()].includes("草稿留着");""", [FENNI, LIFU])
    assert not site.spent


def test_dock_drag_selects_only_on_release_and_can_be_cancelled(visitor, site):
    me = visitor(phone=True)
    page = me.page
    page.emulate_media(reduced_motion="no-preference")
    me.run("host.applyMotionPreference();host.go('home');")
    start = page.locator(".tabs [data-tab=home]").bounding_box()
    end = page.locator(".tabs [data-tab=me]").bounding_box()
    a, b = [v["x"] + v["width"] / 2 for v in (start, end)]
    y = start["y"] + start["height"] / 2
    page.mouse.move(a,y)
    page.mouse.down()
    page.mouse.move(b,y,steps=8)
    assert page.locator(".tabs").get_attribute("data-dragging") == "true"
    assert page.locator(".tabs [aria-current]").get_attribute("data-tab") == "home"
    page.mouse.up()
    me.until("return location.hash==='#page/me'")
    page.mouse.move(b,y)
    page.mouse.down()
    page.mouse.move(a,y,steps=6)
    page.mouse.move(a,y-130,steps=6)
    page.mouse.up()
    assert page.locator(".tabs [aria-current]").get_attribute("data-tab") == "me"
    assert page.locator(".tabs").get_attribute("data-dragging") is None
    page.emulate_media(reduced_motion="reduce")
    page.locator(".tabs [data-tab=list]").click()
    assert page.locator(".tabs [aria-current]").get_attribute("data-tab") == "list"
    assert not site.spent


def test_segmented_motion_never_overrides_a_later_choice_or_keyboard_navigation(visitor):
    me = visitor()
    me.page.emulate_media(reduced_motion="no-preference")
    me.run("""host.applyMotionPreference();
        const {segmented,sheet}=await import('/ui/dom.js');
        const options=[['one','选项一'],['two','选项二'],['three','选项三']];
        const group=segmented('设置',options,'one',key=>key==='two'?new Promise(r=>window.releaseChoice=r):true);
        sheet({title:"设置",body:[group]});
        group.children[1].click();group.children[2].click();await wait(20);window.releaseChoice(true);await wait(20);""")
    seg = me.page.locator("dialog[open] .seg")
    assert seg.locator("[aria-checked=true]").inner_text() == "选项三"
    seg.get_by_role("radio", name="选项三").press("ArrowRight")
    assert seg.locator("[aria-checked=true]").inner_text() == "选项一"
    assert seg.locator("[tabindex='0']").count() == 1
    me.page.emulate_media(reduced_motion="reduce")
    answer = me.run("""const group=document.querySelector('dialog .seg');group.show('two');
        return group.getAnimations({subtree:true}).filter(x=>x.effect?.pseudoElement==='::before').length;""")
    assert answer == 0


@pytest.mark.parametrize("phone", [False, True])
def test_own_avatar_for_a_message_and_a_group_message(visitor, phone):
    me = visitor(phone=phone)
    me.run("await host.openCharacter(value)", LIFU)
    me.connect()
    me.say("今天天气不错。")
    check = """const row=document.querySelector(value+" .message.user");
      const avatar=row?.querySelector('.message-avatar .analyst-portrait');
      if(!avatar || !row.querySelector('.message-body'))return false;
      const pic=avatar.getBoundingClientRect(), msg=row.querySelector('.message-body').getBoundingClientRect();
      return pic.width>=28 && pic.x>=msg.right-1 && pic.right<=innerWidth+1;"""
    me.until(check, "#timeline")
    me.until("return !host.busy()")
    start_group(me, LIFU, FENNI)
    say(me, "要来喝下午茶吗？")
    me.until(check, ".group-surface")
    assert not me.run(PROBLEMS)


def test_public_preview_cannot_borrow_another_origin_or_load_an_unverified_outfit(visitor):
    me = visitor()
    assert me.run("""const {hasLocalWardrobe,readWardrobe}=await import('/modules/character-stage/wardrobe-source.mjs');
    const cfg={local_connected:true,local_wardrobe:{base:"/_local/wardrobe/2026.12.12.1/",
      manifest:{path:"objects/missing.json",bytes:42,sha256:"a".repeat(64)}}};
    if(!hasLocalWardrobe(cfg) || hasLocalWardrobe({...cfg,local_connected:false}) ||
       hasLocalWardrobe({...cfg,local_wardrobe:{base:"https://example.test/_local/wardrobe/2026.12.12.1/"}}))return false;
    try { await readWardrobe(cfg,host.localPreferences); } catch(error) { return error.message==="wardrobe_object"; }
    return false;""")
    assert me.page.locator("#stage-wardrobe").is_hidden()


def test_animated_menu_fits_the_viewport_even_above_a_low_anchor(visitor):
    # A resize deliberately dismisses menus. Start at the test size so a
    # pending resize event cannot close this one while it animates.
    me = visitor(phone=True, viewport={"width": 320, "height": 390}, reduced_motion="no-preference")
    me.scene_settled()
    me.run("""host.applyMotionPreference();
        const {h,menu}=await import('/ui/dom.js');
        const anchor=h("button",{style:{position:"fixed",bottom:"2px",right:"0px"}},"菜单");
        document.body.append(anchor);
        menu(anchor,Array.from({length:12},(_,i)=>({label:"选项"+i,run(){}})));
        const list=document.querySelector('.menu');
        await Promise.allSettled(list.getAnimations().map(a=>a.finished));""")
    menu = me.page.get_by_role("menu")
    bounds = menu.bounding_box()
    assert bounds["x"] >= 7 and bounds["x"] + bounds["width"] <= 313
    assert bounds["y"] >= 7 and bounds["y"] + bounds["height"] <= 383
    me.page.keyboard.press("End")
    assert menu.get_by_role("menuitem").last.evaluate("b=>b===document.activeElement&&b.getBoundingClientRect().bottom<innerHeight")
    me.page.keyboard.press("Escape")
    assert not menu.count()


def test_a_sticker_by_itself_and_with_text_both_keep_the_senders_picture(visitor, site, monkeypatch):
    me = visitor(phone=True)
    page = me.page
    sprite = "/media/test/reaction.svg"
    page.route("**" + sprite, lambda route: route.fulfill(
        content_type="image/svg+xml", body='<svg xmlns="http://www.w3.org/2000/svg" width="48" height="48"><circle r="24" cx="24" cy="24"/></svg>'))
    sticker = dict(asset_id="fixture-wave", caption="挥手", section="角色", character_ids=[LIFU], display_src=sprite, src=sprite, thumbnail_src=sprite)
    catalog = site.app.state.chat_service.stickers
    monkeypatch.setattr(catalog, "list", lambda **kwargs: {"status": "ok", "stickers": [sticker], "total": 1, "next_cursor": None})
    monkeypatch.setattr(catalog, "resolve", lambda asset_id: sticker if asset_id == sticker["asset_id"] else None)
    me.run("await host.openCharacter(value)", LIFU)
    me.connect()
    for group in (False, True):
        if group:
            start_group(me, LIFU, FENNI)
        page.locator(".group-composer [aria-label='表情']" if group else "#toggle-sticker").click()
        page.locator(".sticker button:not(.keep)").first.click()
        if group:
            say(me, "好呀")
        else:
            page.locator("#send-message").click()
        me.until("""const sticker=document.querySelector(value+" .message.user .content-sticker img");
            const pic=sticker?.closest('.message')?.querySelector('.message-avatar .analyst-portrait');
            return sticker?.naturalWidth>0 && pic?.getBoundingClientRect().width>=28
              && pic.getBoundingClientRect().left>=sticker.getBoundingClientRect().right-1;""",
                 ".group-surface" if group else "#timeline")
        me.until("return !host.busy()")
        assert not me.run(PROBLEMS)


def test_local_demo_yields_to_the_selected_api_and_a_real_model_request(visitor, site):
    from tests.browser.site import KEY

    me = visitor(phone=True)
    me.run("""host.state.config.local_connected = true;
        Object.assign(host.state, {credential:host.constants.LOCAL_DEMO_SESSION,
            model:"snow-local-demo",provider:"openai",credentialExpiresAt:Date.now()+3600000});
        host.go("page","line");""")
    body = me.page.locator(".pbody")
    body.get_by_role("button", name="接入 API").click()
    dialog = me.page.locator("dialog[open]")
    dialog.get_by_role("radio", name="DeepSeek").click()
    dialog.get_by_label("API Key", exact=True).fill(KEY)
    dialog.get_by_role("button", name="接通", exact=True).click()
    dialog.wait_for(state="detached")
    body.get_by_role("button", name="换一条线路").wait_for()
    assert me.run("""return host.configured() && host.state.provider==='deepseek'
        && host.state.credential!==host.constants.LOCAL_DEMO_SESSION && host.state.model.startsWith("deepseek")
        && ![sessionStorage,localStorage].some(s=>JSON.stringify(s).includes(value))""", KEY)
    assert not site.spent
    me.run("await host.openCharacter(value)", LIFU)
    me.say("去看风景吗？")
    me.page.locator("#timeline").get_by_text("我听见了：去看风景吗？").wait_for()
    assert [kind for kind, _ in site.spent] == ["chat"]


@pytest.mark.parametrize("width", [320, 820, 1280])
def test_annex_counts_stay_inside_even_the_narrowest_room(visitor, width):
    me = visitor(phone=width <= 820)
    me.page.set_viewport_size({"width": width, "height": 850})
    me.run("""const {openMap}=await import("/ui/map.js");
        const view={...host, here:()=>"",sceneVisualKey:place=>place,
          presenceOf:id=>({location:host.state.characters.findIndex(c=>c.character_id===id)%2?"bar":"generic",activity:"在这里"})};
        await openMap(view,"","generic");""")
    assert me.run("""const rooms=[...document.querySelectorAll(".campus .base-zone[data-busy=true]")];
        return rooms.length===2&&rooms.every(n=>{
           const count=n.querySelector(".room-count").getBoundingClientRect(), zone=n.getBoundingClientRect();
           return count.right<=zone.right+1 && count.left>=zone.left-1 && count.bottom<=zone.bottom+1
            && count.top>=zone.top-1;
        });""")


def test_queued_letter_rechecks_the_signed_location_after_a_visit(visitor):
    me = visitor()
    assert me.run("""const { letters } = await import('/ui/news.js');
        const characters = host.state.characters.slice(0, 2);
        const present = Object.fromEntries(characters.map(row => [row.character_id, {location:'走廊'}]));
        let here='观景区', sent=0, stored={nextAt:Date.now()-1}, eligibleAfter;
        const planned=[];
        const env={state:{config:{proactive_messages:{letters:{enabled:true,max_per_visit:2}}},
                characters, threads:new Map(), writerOwned:true,featurePreferences:{viewPreferences:{quietHours:{enabled:false}}}},
            emit:(type, value)=>{if (type==='letter-planned') planned.push(value.nextAt);},
            v2:()=>({recent:[],wait_seconds:0,remaining:3}),
            worldPresence:()=>present, here:()=>here, unread:()=>false, signedPendingRendezvous:()=>({}),
            characterById:host.characterById, configured:()=>true, setProactiveWriting:()=>{},
            storeGet:()=>stored, dbGetThread:()=>({messages:[]}), saveFeatureState:(_,v)=>{stored=structuredClone(v)}};
        const mock={refresh:()=>{}, preferences:()=>({enabled:true}), recoverLetters:()=>{}, letter:async(id, opts)=>{
            if (!opts.stillEligible()) throw Error('not eligible');
            sent++; here='走廊';
            // The scheduler catches delivery errors. Assert this outside that catch.
            eligibleAfter=opts.stillEligible();
            return {ok:true};
        }};
        await letters(env,mock);
        await letters(env,mock);
        return sent===1 && eligibleAfter===false && stored.nextAt>Date.now()+30*60000 &&
            planned.length===3 && planned[0]<planned[1] && planned[1]===stored.nextAt && planned[2]===stored.nextAt;""")


def test_picker_uses_chat_projection_respects_ime_and_rejects_specialised_endpoints(visitor):
    me = visitor(phone=True)
    page = me.page
    me.run("""const {pickModel}=await import('/ui/model-picker.js');
        const catalogue = {models:['qwen3-tts','omitted'],chat_models:['qwen3-tts','qwen-vl-ocr','qwen-plus',
          'qwen3-vl','deepseek-reasoner','x/voice-1','gpt-mini','qwen2.5-32b-instruct'],
          recommended_chat:'qwen-plus'};
        window.__picked=null;
        void pickModel({...host,state:{...host.state,provider:'dashscope',model:'qwen3-vl'},
          api: async()=>catalogue}).then(id=>window.__picked=id);""")
    picker = page.locator("dialog.model-picker[open]")
    picker.locator(".line-model").first.wait_for()
    assert picker.get_by_role("option").count() == 5
    assert picker.get_by_role("option").first.get_attribute("aria-selected") == "true"
    picker.get_by_role("button", name="QWEN", exact=True).click()
    assert picker.get_by_role("option").count() == 3
    search = picker.get_by_label("型号", exact=True)
    search.fill("32b")
    assert picker.get_by_role("option").count() == 1
    search.dispatch_event("keydown", {"key":"Enter", "isComposing":True})
    assert me.run("return window.__picked===null")
    search.press("ArrowDown")
    assert me.run("return document.activeElement.matches('.line-model')")
    page.keyboard.press("ArrowUp")
    assert me.run("return document.activeElement.matches('input[type=search]')")
    search.press("Enter")
    me.until("return window.__picked==='qwen2.5-32b-instruct'")


def test_inline_mentions_keep_offsets_and_ignore_quotes_and_emails(visitor):
    me = visitor()
    assert me.run("""const {inlineMentions,mentionAt,searchGroups,transcript} = await import('/modules/group-history.mjs');
        const ids=[0,1],nameOf=id=>['里芙','芬妮'][id];
        const text='💬「@里芙 看看」 ＠芬妮你呢，@里芙 也来！ test@芬妮';
        const found=inlineMentions(text,ids,nameOf);
        const valid = found.map(tag=>text.slice(tag.start,tag.end)).join() === '＠芬妮,@里芙'
          && found.map(tag=>tag.id).join()==='1,0' && mentionAt('＠里',2).query==='里';
        const group={title:'测试',groupId:'room'};
        const data={groups:[group],messages:[{groupId:'room',role:'user',createdAt:'2026-01-01',
            contentBlocks:[{type:'message',text}]}]};
        return valid && searchGroups(data,'访客',{userName:'访客'})[0]?.speaker==='访客'
          && transcript(group,data.messages,nameOf,'访客').includes('访客')""")
