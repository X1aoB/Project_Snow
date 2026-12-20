"""The map's gallery is read-only. These tiny test pictures are generated in memory."""
from io import BytesIO

import pytest
from PIL import Image

from tests.browser.site import MIYA
from tests.browser.test_pages import PROBLEMS


@pytest.mark.parametrize("width", [320, 390, 1280])
def test_landscape_is_opt_in_and_never_changes_her_day(visitor, site, width):
    me = visitor(phone=width < 700)
    page = me.page
    page.set_viewport_size({"width": width, "height": 780})
    output = BytesIO()
    Image.new("RGB", (12, 8), "#aad3f2").save(output, "WEBP")
    requested = []

    def picture(route):
        requested.append(route.request.url.split("/")[-2:])
        if len(requested) == 2:
            route.fulfill(content_type="image/webp", body=b"damaged")
        else:
            route.fulfill(content_type="image/webp", body=output.getvalue())

    page.route("**/assets/scene-art/example/**", picture)
    me.run("""host.state.config.scene_art = { base: "/assets/scene-art/example", places: {
      beach: { periods: Object.keys(host.periodNames) }, analyst: { periods: ["dusk", "late"] } } };
      const { openMap } = await import('/ui/map.js'); await openMap(host);""")
    sheet = page.locator("dialog.map-sheet")
    assert not requested
    sheet.get_by_role("radio", name="看风景").click()
    sheet.locator(".view-picture img").wait_for()
    me.until("return !!document.querySelector('.view-picture img')?.naturalWidth")
    assert requested[0][0] == "analyst"
    sheet.get_by_label("下一个地点").click()
    sheet.get_by_role("button", name="重新加载").click()
    sheet.get_by_role("radio", name="清晨").click()
    sheet.get_by_role("radio", name="清晨").press("ArrowRight")
    me.until("""return !!document.querySelector('.view-picture img[alt="海滩 · 上午"]')?.naturalWidth""")
    assert requested[-1] == ["beach", "morning.webp"]
    assert not me.run(PROBLEMS)
    sheet.get_by_label("选择地点").select_option("analyst")
    assert sheet.get_by_role("radio", name="黄昏").get_attribute("aria-checked") == "true"
    sheet.get_by_role("radio", name="找她们").click()
    assert not sheet.locator(".view-album").is_visible()
    sheet.get_by_label("关闭").click()
    assert not site.spent


@pytest.mark.parametrize("width", [320, 1280])
def test_local_home_shows_actions_instead_of_loading_scenery_strips(visitor, site, width):
    me = visitor(phone=width < 700)
    page = me.page
    page.set_viewport_size({"width": width, "height": 800})
    public = page.get_by_role("region", name="我的终端")
    public.get_by_role("button", name="通讯线路").wait_for()
    assert public.get_by_role("button", name="写反馈").count() == 1
    assert public.get_by_role("button", name="登录或注册").count() == 1
    assert not public.get_by_role("button", name="声音复刻").count()
    me.run("""host.state.config.local_connected = true;
        host.state.config.voice_draw = {characters:[host.state.characters[0]]};
        host.state.config.scene_art = {base:'/assets/scene-art/strip',places:{beach:{periods:Object.keys(host.periodNames)}}};
        host.renderHome();""")
    row = page.get_by_role("region", name="我的终端")
    row.get_by_role("button", name="声音复刻").wait_for()
    assert not page.locator(".home-views, .view-card").count()
    assert row.get_by_role("button", name="声音复刻").count() == 1 and not me.run(PROBLEMS)
    row.get_by_role("button", name="登录或注册").click()
    page.get_by_role("heading", name="账号与记录").wait_for()
    assert not site.spent


def test_no_gallery_without_released_art(visitor):
    me = visitor()
    me.run("const { openMap } = await import('/ui/map.js'); await openMap(host);")
    assert not me.page.locator("dialog.map-sheet .seg").count()
    assert me.page.locator("dialog.map-sheet").is_visible()


@pytest.mark.parametrize("width", [320, 1280])
def test_preview_guide_is_local_only_and_navigates_without_sending(visitor, site, width):
    me = visitor(phone=width < 700)
    me.page.set_viewport_size({"width": width, "height": 720})
    guide = """const { openPreview } = await import('/ui/preview.js');
      await openPreview(host, host.state.characters[0]);"""
    me.run(guide)
    assert not me.page.locator("dialog[open]").count()
    me.run("host.state.config.offline_preview = true;" + guide)
    sheet = me.page.get_by_role("dialog", name="本机前瞻指南")
    assert sheet.is_visible() and not me.run(PROBLEMS)
    assert not sheet.get_by_text("看风景").count()
    sheet.get_by_role("button", name="去看看").click()
    me.page.get_by_role("button", name="加密导出").wait_for()
    assert not me.run(PROBLEMS) and not site.spent


@pytest.mark.parametrize("width", [320, 1280])
def test_offline_openers_only_fill_empty_in_person_drafts(visitor, site, width):
    me = visitor(phone=width < 700)
    me.page.set_viewport_size({"width": width, "height": 720})
    me.run("await host.openCharacter(value)", MIYA)
    me.connect()
    me.page.locator("#message-input").fill("原来的通讯器草稿")
    guide = """host.state.config.offline_preview = true;
        host.state.config.offline_openers = ["你刚刚在忙什么？", "今天有点累，陪我坐一会儿吧。"];
        const {openPreview} = await import('/ui/preview.js');
        await openPreview(host, host.state.characters[0]);"""

    def choose(index):
        me.run(guide)
        sheet = me.page.get_by_role("dialog", name="本机前瞻指南")
        sheet.get_by_role("combobox", name="选择角色").select_option(value=MIYA)
        sheet.get_by_role("combobox", name="开场白").select_option(index=index)
        assert not me.run(PROBLEMS)
        sheet.get_by_role("button", name="去见她").click()

    choose(1)
    me.until("return host.currentThread()?.channel==='in_person' && document.querySelector('#message-input').value==='你刚刚在忙什么？'")
    assert me.run("return [...host.state.drafts.values()].includes('原来的通讯器草稿')")
    me.page.locator("#message-input").fill("新写的面对面草稿")
    choose(2)
    me.page.get_by_text("已保留你原来的草稿。").wait_for()
    assert me.page.locator("#message-input").input_value() == "新写的面对面草稿"
    # Joining a location adds its own arrival notice. No opener is sent on the visitor's behalf.
    assert site.count("chat") == 0
    assert not any(message["role"] == "user" for message in me.messages(MIYA))


def test_gallery_links_are_offline_only_and_cannot_supply_text_or_actions(visitor, site):
    me = visitor()
    visit = """history.replaceState(null, "", "#home/preview/" + encodeURIComponent("米娅") + value);
        const { openPreview } = await import("/ui/preview.js");
        await openPreview(host, null, { gallery: true });"""
    me.run(visit, "")
    assert not me.page.locator("dialog[open]").count()
    me.run("host.state.config.offline_preview = true")
    for suffix in ("?text=example", "/send", "%", "unknown"):
        me.run(visit, suffix)
        assert not me.page.locator("dialog[open]").count()
    assert me.run("return host.state.writerOwned && !host.state.drafts.size")
    assert not site.spent


@pytest.mark.parametrize("width", [320, 1280])
def test_gallery_link_previews_an_opener_without_taking_the_other_tab(visitor, site, width):
    me = visitor(phone=width < 700)
    me.run("await host.openCharacter(value)", MIYA)
    me.connect()
    me.page.locator("#message-input").fill("原标签页里的草稿")

    def local_config(route):
        response = route.fetch()
        config = response.json()
        config["group_chat"]["local_preview"] = True
        config.update(offline_preview=True, offline_openers=["晚安，明天见。", "你刚刚在忙什么？"])
        route.fulfill(response=response, json=config)

    me.context.route("**/public/v1/config", local_config)
    other = me.open("#home/preview/米娅")
    other.set_viewport_size({"width": width, "height": 720})
    guide = other.get_by_role("dialog", name="本机前瞻指南")
    guide.wait_for()
    assert me.run("return location.hash === '#home' && !host.state.writerOwned", page=other)
    assert guide.get_by_role("combobox", name="选择角色").input_value() == MIYA
    opener = guide.get_by_role("combobox", name="开场白")
    assert opener.input_value() == "你刚刚在忙什么？"
    assert not me.run(PROBLEMS, page=other)
    go = guide.get_by_role("button", name="去见她")
    go.click()
    assert guide.is_visible() and me.run("return host.state.writerOwned")
    opener.select_option(index=1)
    guide.get_by_role("button", name="在这里继续").click()
    me.until("return !host.state.writerOwned")
    guide.get_by_role("button", name="在这里继续").wait_for(state="hidden")
    assert opener.input_value() == "晚安，明天见。"
    assert me.run("return host.state.writerOwned && !host.busy()", page=other)
    go.click()
    me.until("""return host.currentThread()?.channel === 'in_person' &&
        document.querySelector('#message-input').value === '晚安，明天见。'""", page=other)
    assert me.run("return [...host.state.drafts.values()].includes('原标签页里的草稿')", page=other)
    assert site.count("chat") == 0
    assert not me.run("return (await host.messagesOf(value)).some(m => m.role === 'user')", MIYA, page=other)


@pytest.mark.parametrize("width", [320, 1280])
def test_a_quiet_stage_restores_focus_and_resets_on_leaving(visitor, site, width):
    from tests.browser.test_dialogue_visits import arrivals

    me = visitor(phone=width < 700)
    # Opening the guide does not replace the connected line with the offline model.
    greetings, _ = arrivals(me)
    page = me.page
    page.set_viewport_size({"width": width, "height": 720})
    me.run("await host.openCharacter(value)", MIYA)
    me.connect()
    me.run("host.state.config.offline_preview = true; const {openPreview} = await import('/ui/preview.js'); await openPreview(host,host.state.characters[0]);")
    sheet = page.get_by_role("dialog", name="本机前瞻指南")
    sheet.get_by_role("combobox", name="选择角色").select_option(value=MIYA)
    sheet.get_by_role("button", name="去见她").click()
    page.locator("#stage-dialogue").wait_for()
    me.until("""return !host.busy() && host.state.selected === value && host.currentThread().channel === 'in_person'
        && host.currentThread().messages.some(m => m.source === 'presence_arrival' && m.status === 'sent')""", MIYA)
    assert len(greetings) == 1 and greetings[0][1] is None
    assert me.run("""const box = id => document.getElementById(id).getBoundingClientRect();
        return Math.abs(box('open-stage-contacts').top - box('open-communicator').top) < 1
          && box('stage-more').right <= innerWidth""")
    page.locator("#message-input").fill("还没写完的日记")
    anchor = page.locator("#stage-more" if width < 700 else "#toggle-stage-ui")
    anchor.click()
    if width < 700:
        page.get_by_role("menuitem", name="隐藏界面", exact=True).click()
    restore = page.get_by_role("button", name="显示界面", exact=True)
    assert restore.is_visible() and restore.evaluate("n => document.activeElement === n")
    assert not page.locator("#stage-dialogue").is_visible() and not page.locator("#message-input").is_visible()
    if width < 700:
        restore.tap()
    else:
        page.keyboard.press("Escape")
    assert anchor.evaluate("n => document.activeElement === n")
    assert page.locator("#message-input").input_value() == "还没写完的日记"
    page.keyboard.press("h")
    assert restore.is_visible()
    me.run("host.go('home'); host.go('chat')")
    assert not restore.is_visible() and page.locator("#stage-dialogue").is_visible()
    assert me.run("""const t = host.currentThread(), arrivals = t.messages.filter(m => m.source === 'presence_arrival');
        return host.state.selected === value.actor && t.channel === 'in_person' &&
            arrivals.length === 1 && arrivals[0].requestId === value.request""",
                  {"actor": MIYA, "request": greetings[0][0]})
    assert page.locator("#message-input").input_value() == "还没写完的日记"
    assert len(greetings) == 1
    assert not site.spent


@pytest.mark.parametrize("phone", [True, False])
def test_opening_a_stage_with_pending_styles_keeps_the_composer_in_sync(visitor, phone):
    me = visitor(phone=phone)
    page = me.page
    styles = []
    page.route("**/ui/scene.css*", lambda route: styles.append(route))
    me.run("await host.openCharacter(value)", MIYA)
    me.connect()
    page.locator("#go-in-person").click()
    page.locator("#scene-opening").wait_for(state="attached")
    # Deliver the initial ResizeObserver entries before the stage rules arrive.
    # The visitor fixture also checks for browser errors during this transition.
    me.run("await new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))")
    assert len(styles) == 1
    hit_targets = """return ['message-input', 'send-message', 'stage-more'].map(id => {
        const node = document.getElementById(id), rect = node.getBoundingClientRect();
        return node.contains(document.elementFromPoint(rect.x + rect.width/2, rect.y + rect.height/2));
    });"""
    assert me.run(hit_targets) == [False, False, False]
    styles[0].continue_()
    page.locator("#scene-opening").wait_for(state="detached")
    page.locator("#arrival-curtain").wait_for(state="hidden")
    me.until("return !host.busy()")
    assert me.run(hit_targets) == [True, True, True]
    synced = """return document.getElementById('in-person-surface').style.getPropertyValue('--composer-height')
        === document.getElementById('composer').offsetHeight + 'px'"""
    me.until(synced)
    page.locator("#toggle-action").click()
    page.locator("#analyst-action-field").wait_for()
    me.until(synced)
    page.locator("#stage-more").click()
    page.get_by_text("离开米娅身边，用通讯器聊", exact=True).click()
    me.until("return !host.busy() && host.currentThread().channel === 'text'")
    assert me.run(hit_targets) == [True, True, False]


def test_missing_stage_layout_keeps_controls_hidden_until_an_explicit_retry(visitor, site):
    from tests.browser.test_dialogue_visits import arrivals

    me = visitor(phone=True)
    greetings, _ = arrivals(me)
    page = me.page
    page.set_viewport_size({"width": 320, "height": 720})
    page.route("**/ui/scene.css*", lambda route: route.abort())
    me.run("await host.openCharacter(value)", MIYA)
    me.connect()
    me.run("await host.visitCharacter(value)", MIYA)
    retry = page.get_by_role("button", name="重新加载场景")
    retry.wait_for()
    assert page.get_by_role("button", name="返回首页", exact=True).is_visible()
    assert not page.locator("#stage-dialogue").is_visible()
    assert not page.locator("#open-stage-contacts").is_visible()
    calls = []
    page.on("request", lambda req: calls.append(1) if req.method == "POST" and "/scene/action" in req.url else None)
    page.unroute("**/ui/scene.css*")
    retry.click()
    page.locator("#stage-dialogue").wait_for()
    assert not page.locator("#scene-opening").count()
    assert me.run("""const box=id=>document.getElementById(id).getBoundingClientRect();
        return Math.abs(box("open-stage-contacts").top-box("open-communicator").top)<1
            && box("stage-more").right<=innerWidth""")
    assert len(greetings) == 1
    assert not calls and not site.spent


def test_local_note_only_downloads_the_words_the_visitor_typed(visitor, site):
    me = visitor()
    sent = []
    me.page.on("request", lambda request: sent.append(True) if "/feedback" in request.url and request.method == "POST" else None)
    me.run("""host.state.config.offline_preview = true;
        const { openPreview } = await import('/ui/preview.js');
        await openPreview(host, host.state.characters[0]);""")
    me.page.get_by_role("button", name="写反馈", exact=True).click()
    sheet = me.page.get_by_role("dialog", name="写反馈")
    save = sheet.get_by_role("button", name="保存到本机")
    assert save.is_disabled() and not sheet.locator("input").count()
    sheet.get_by_role("textbox").fill("  ")
    assert save.is_disabled()
    sample = "合成建议\n希望调整排版。"
    sheet.get_by_role("textbox").fill(sample)
    with me.page.expect_download() as filed:
        save.click()
    file = filed.value
    assert file.suggested_filename.endswith(".txt") and file.path().read_text(encoding="utf-8") == sample
    assert not sent and not site.spent


def test_offline_group_and_gathering_explain_that_there_are_no_provider_calls(visitor, site):
    me = visitor()
    me.run("host.state.config.offline_preview = true;")
    for meet in (False, True):
        me.run("await host.groups().composeGroup(host.state.characters.slice(0,2).map(c=>c.character_id), {gathering:value})", meet)
        sheet = me.page.locator("dialog[open]")
        assert "本机模拟，不计费" in sheet.inner_text() and "最多调用" not in sheet.inner_text()
        sheet.get_by_role("button", name="取消").click()
    assert not site.spent


def test_drawn_fallback_follows_the_latest_place_when_pictures_break(visitor, site):
    me = visitor()
    me.page.route("**/assets/scene-art/broken/**", lambda route: route.fulfill(content_type="image/webp", body=b"bad"))
    me.run("""host.state.config.scene_art = {base:"/assets/scene-art/broken", places: {
      beach: { periods: Object.keys(host.periodNames) }, lounge: { periods: Object.keys(host.periodNames) }}};
      const {mountScene} = await import('/ui/scene.js');
      window.testScene = await mountScene(host, {speaking:()=>false, busy:()=>false});
      window.testScene.move({key:"beach",location:"A"},()=>{});""")
    current = """return document.querySelector('#scene-stage[data-backdrop="drawn"] .snow-layer-far')?.dataset.scene === value"""
    me.until(current, "beach")
    me.run("""window.testScene.move({key:"lounge",location:"B"},()=>{});""")
    me.until(current, "lounge")
    assert not site.spent
