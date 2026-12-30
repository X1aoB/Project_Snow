"""Device tutorial, local-day home and opt-in website navigation. Synthetic visitors only."""
from urllib.parse import urlsplit

import pytest

from tests.browser.site import LIFU
from tests.browser.test_account import fill_in, register
from tests.browser.test_device_navigation import BACK, SHELL
from tests.browser.test_pages import PROBLEMS
from tests.browser.test_phone_lifecycle import PHONE, app
from tests.browser.test_preview_feedback import shot


def tour(me):
    # close() drops [open] synchronously. Wait for the actual element to
    # detach so the close handler has restored focus and the original label.
    dialog = me.page.locator("dialog.xiaoji-tour")
    dialog.locator(".tour-step").wait_for()
    return dialog


# Independently check the painted connector and the button it actually points
# to. A marker on a hidden or clipped target alone is not a usable tutorial.
ANCHORED = """const pick = sel => document.querySelector(sel);
    const layer = pick('dialog.xiaoji-tour[open]'), card = pick('.tour-bubble');
    const anchor = pick('[data-tour-active]'), line = pick('.tour-arrow');
    if (!layer || !anchor || !card || !line || layer.dataset.step !== String(value) ||
        !layer.contains(document.activeElement) || document.querySelectorAll('[data-tour-active]').length !== 1 ||
        anchor.disabled || anchor.getAttribute('aria-disabled') === 'true' || !anchor.matches('button') ||
        !anchor.getAttribute('aria-describedby')?.split(' ').includes('xiaoji-tour-copy')) return false;
    const v = visualViewport, rect = node => node.getBoundingClientRect();
    const a = rect(anchor), b = rect(card), link = rect(line), ring = rect(pick('.tour-ring'));
    const shown = r => r.width > 1 && r.height > 1 && r.top >= v.offsetTop - 1 && r.left >= v.offsetLeft - 1 &&
        r.bottom <= v.offsetTop + v.height + 1 && r.right <= v.offsetLeft + v.width + 1;
    const close = (x,y) => Math.abs(x-y) < 1.6;
    if (!shown(a) || !shown(b) || card.scrollWidth > card.clientWidth + 1 ||
        !close(ring.left,a.left-4) || !close(ring.top,a.top-4) ||
        !close(ring.right,a.right+4) || !close(ring.bottom,a.bottom+4)) return false;
    const x = +line.dataset.tipX, y = +line.dataset.tipY;
    const vertical = link.height > link.width;
    if (vertical) return x >= a.left && x <= a.right && close((link.left+link.right)/2,x) &&
        ((b.bottom < a.top-12 && close(y,a.top) && close(link.bottom,y) && close(link.top,b.bottom)) ||
         (b.top > a.bottom+12 && close(y,a.bottom) && close(link.top,y) && close(link.bottom,b.top)));
    return y >= a.top && y <= a.bottom && close((link.top+link.bottom)/2,y) &&
        ((b.right < a.left-12 && close(x,a.left) && close(link.right,x) && close(link.left,b.right)) ||
         (b.left > a.right+12 && close(x,a.right) && close(link.left,x) && close(link.right,b.left)));"""


def anchor(me, n, kind=None):
    me.until(ANCHORED, n, seconds=3)
    if kind:
        shot(me, f"step-{kind}-{n}")


@pytest.mark.parametrize("kind", ["desktop", "phone", "app"])
def test_first_signed_in_visit_close_resume_review_and_skip(visitor, site, kind):
    me = visitor(phone=kind != "desktop", new_device=True)
    me.scene_settled()
    p = me.page
    if kind == "app":
        p.add_init_script(SHELL)
        p.reload()
        me.until("return window.deviceReady")
    assert not p.locator(".tour-step").count()
    register(me)
    dialog = tour(me)
    assert "API Key" in dialog.inner_text()
    assert not me.run(PROBLEMS)
    anchor(me, 1, kind)
    dialog.get_by_text("下一步", exact=True).click()
    assert "消息列表" in dialog.inner_text()
    anchor(me, 2, kind)
    if kind == "app":
        assert me.run(BACK)
    else:
        dialog.get_by_role("button", name="关闭").click()
    dialog.wait_for(state="detached")
    assert me.run("""return localStorage.getItem('project-snow-public:tour:1') === '2' &&
        Object.keys(localStorage).filter(key=>key.includes(':tour:')).length === 1""")
    p.reload()
    me.scene_settled()
    p.wait_for_timeout(1000)
    assert not p.locator(".tour-step").count()
    p.locator(".welcome .xiaoji").click()
    p.get_by_text("继续教程", exact=True).click()
    dialog = tour(me)
    assert "消息列表" in dialog.inner_text()
    dialog.get_by_text("上一步", exact=True).click()
    assert "API Key" in dialog.inner_text()
    for step in (2, 3, 4):
        dialog.get_by_text("下一步", exact=True).click()
        anchor(me, step, kind if step != 2 else None)
        if step == 3:
            assert "小聚" in dialog.inner_text() and "群聊" in dialog.inner_text()
        if step == 4:
            assert me.run("return document.querySelector('[data-tour-active]').matches('#open-settings,[data-tab=me]')")
            assert ("「设置」" if kind == "desktop" else "「我的」") in dialog.inner_text()
    assert "没有开放语音抽奖" in dialog.inner_text() and "抽一个" not in dialog.inner_text()
    dialog.get_by_text("下一步", exact=True).click()
    anchor(me, 5, kind)
    assert "用量" in dialog.inner_text() and "同步" in dialog.inner_text()
    dialog.get_by_text("知道了", exact=True).click()
    dialog.wait_for(state="detached")
    me.run("host.go('page',value)", "about" if kind == "desktop" else "me")
    p.locator(".pbody").get_by_text("小吉教程", exact=True).click()
    dialog = tour(me)
    assert "API Key" in dialog.inner_text()
    dialog.get_by_text("跳过教程", exact=True).click()
    dialog.wait_for(state="detached")
    assert me.run("return localStorage.getItem('project-snow-public:tour:1') === 'done'")
    me.until("return location.hash === '#page/' + value", "about" if kind == "desktop" else "me")
    assert not p.locator('[data-tour-active], [aria-describedby~=xiaoji-tour-copy]').count()
    assert not site.spent


def test_lazy_circle_summary_keeps_the_current_home_controls(visitor, site):
    me = visitor(phone=True, viewport={"width": 320, "height": 568})
    me.scene_settled()
    page, held, styles = me.page, [], []
    page.route("**/ui/circle-home.js*", lambda route: held.append(route), times=1)
    try:
        with page.expect_request("**/ui/circle-home.js*"):
            page.reload(wait_until="domcontentloaded")
        me.scene_settled()
        page.locator("#home-surface .today-card.update").wait_for()
        me.until("return !!document.querySelector('#home-surface [data-tour=line]')")
        me.run("""const line = document.querySelector('#home-surface [data-tour=line]');
            line.setAttribute('aria-describedby', 'original-label');
            line.focus({preventScroll:true});
            window.homeBeforeCircles = {line, launcher:document.querySelector('.welcome .xiaoji')}""")
        assert len(held) == 1
        page.route("**/ui/circles.css*", lambda route: styles.append(route), times=1)
        with page.expect_request("**/ui/circles.css*"):
            held.pop().fallback()
        me.run("await wait(250)")
        # Without their styles the cards would flash as plain text.
        assert not page.locator(".circle-home").count()
    finally:
        for route in [*held, *styles]:
            route.fallback()
    page.locator("#home-surface .circle-home").wait_for()
    assert me.run("""const {line,launcher} = homeBeforeCircles;
        return line === document.querySelector('#home-surface [data-tour=line]') &&
            launcher === document.querySelector('.welcome .xiaoji') && document.activeElement === line &&
            line.getAttribute('aria-describedby') === 'original-label' &&
            ['.home-side > .circle-home', '.home-foot > .terminal-links']
              .every(part => document.querySelectorAll('#home-surface ' + part).length === 1)""")
    assert not site.spent


def test_live_anchor_follows_scroll_rotation_replacement_and_cleanup(visitor, site):
    me = visitor(phone=True, viewport={"width": 320, "height": 568}, reduced_motion="no-preference")
    me.scene_settled()
    p = me.page
    # This case labels a specific button before rotating. Wait for the first
    # feed render, which can replace the whole cover independently of rotation.
    p.locator("#home-surface .today-card.update").wait_for()
    me.run("""document.documentElement.style.setProperty('--safe-t','26px');
        document.documentElement.style.setProperty('--safe-b','18px');
        document.documentElement.style.setProperty('--fs','1.27');
        const btn = document.querySelector('[data-tour=line]');
        btn.setAttribute('aria-describedby','original-label');
        btn.addEventListener('click',()=> { window.accidentalClick = true });
        const {showTour} = await import('/ui/xiaoji.js');
        document.querySelector('.welcome .xiaoji').focus();
        await showTour(host);""")
    dialog = tour(me)
    anchor(me, 1, "narrow")
    btn = p.locator('[data-tour=line]')
    old = btn.bounding_box()
    p.mouse.click(old['x'] + 30, old['y'] + 14)
    assert not me.run("return window.accidentalClick")
    p.keyboard.press("Tab")
    me.until("return document.activeElement.closest('.xiaoji-tour') !== null")
    me.run("document.querySelector('#home-surface').scrollTop -= 42")
    me.until("return document.querySelector('[data-tour=line]').getBoundingClientRect().top > value", old["y"] + 10)
    anchor(me, 1)
    for width, height in [(772, 360), (768, 1024), (1280, 720), (320, 568)]:
        p.set_viewport_size({"width": width, "height": height})
        me.until("return Math.abs(visualViewport.width-value) < 1", width)
        anchor(me, 1, f"rotate-{width}")
    me.run("document.querySelector('[data-tour=line]').disabled = true")
    me.until("return document.querySelector('[data-tour-active]')?.dataset.tab === 'me'")
    anchor(me, 1)
    assert btn.get_attribute("aria-describedby") == "original-label"
    me.run("""const btn = document.querySelector('[data-tour=line]');
        btn.disabled = false;
        btn.replaceWith(btn.cloneNode(true));""")
    me.until("return document.querySelector('[data-tour-active]')?.dataset.tour === 'line'")
    anchor(me, 1)
    p.keyboard.press("Escape")
    dialog.wait_for(state="detached")
    assert btn.get_attribute("aria-describedby") == "original-label"
    assert not p.locator('[data-tour-active], .tour-arrow').count()
    assert me.run("""return document.getElementById('home-surface').scrollTop === 0 &&
        document.activeElement.matches('.welcome .xiaoji')""")
    assert not site.spent


@pytest.mark.parametrize("exit_to", ["launcher", "other", "changed-session"])
def test_late_home_feed_restores_only_the_replaced_tour_launcher(visitor, site, exit_to):
    me = visitor(phone=True, viewport={"width": 320, "height": 568}, reduced_motion="no-preference")
    me.scene_settled()
    # Do not let the first document consume the one-shot handler intended
    # for the reload. Scene settlement and home news complete independently.
    me.until("return !!host.state.update && host.state.birthdayCalendar?.length === 22")
    p, held = me.page, []
    p.route("**/announcements.json", lambda route: held.append(route), times=1)
    try:
        with p.expect_request("**/announcements.json"):
            p.reload(wait_until="domcontentloaded")
        me.scene_settled()
        me.until("return !!document.querySelector('[data-tour=line]')")
        assert len(held) == 1 and not me.run("return !!host.state.update")
        me.run("""const home = document.querySelector('#home-surface');
            const line = home.querySelector('[data-tour=line]');
            line.setAttribute('aria-describedby', 'original-label');
            window.beforeFeed = {line, launcher:home.querySelector('.xiaoji'), scroll:home.scrollTop,
                style:line.getAttribute('style'), clicks:0};
            home.addEventListener('click', e => {
                if (e.target.closest('[data-tour=line]')) beforeFeed.clicks++;
            });""")
        p.get_by_role("button", name="和小吉打招呼").press("Enter")
        p.get_by_role("button", name="小吉教程", exact=True).press("Enter")
        dialog = tour(me)
        anchor(me, 1)
        assert me.run("""return beforeFeed.line.getAttribute('aria-describedby')
            === 'original-label xiaoji-tour-copy'""")
    finally:
        for route in held:
            route.fallback()

    p.locator("#home-surface .today-card.update").wait_for()
    anchor(me, 1)
    assert me.run("""const line = document.querySelector('[data-tour=line]');
        return !beforeFeed.line.isConnected && !beforeFeed.launcher.isConnected &&
            !beforeFeed.line.hasAttribute('data-tour-active') &&
            beforeFeed.line.getAttribute('aria-describedby') === 'original-label' &&
            line.getAttribute('aria-describedby') === 'xiaoji-tour-copy'""")
    if exit_to == "other":
        me.run("""document.addEventListener('close', () =>
            document.querySelector('.today-card.update').focus({preventScroll:true}),
            {capture:true, once:true});""")
    elif exit_to == "changed-session":
        me.run("host.state.account = {...host.state.account, session_id:'other-synthetic-session'}")
    p.keyboard.press("Escape")
    dialog.wait_for(state="detached")
    assert me.run("""return beforeFeed.line.getAttribute('aria-describedby') === 'original-label' &&
        beforeFeed.line.getAttribute('style') === beforeFeed.style &&
        document.querySelector('[data-tour=line]').getAttribute('style') === beforeFeed.style &&
        !document.querySelector('[data-tour=line]').hasAttribute('aria-describedby') &&
        !document.querySelector('[data-tour-active], .tour-arrow, [aria-describedby~=xiaoji-tour-copy]') &&
        document.querySelector('#home-surface').scrollTop === beforeFeed.scroll && !beforeFeed.clicks""")
    assert me.run("return document.activeElement.matches('.welcome .xiaoji')") == (exit_to == "launcher")
    if exit_to == "other":
        assert me.run("return document.activeElement.matches('.today-card.update')")
    assert not site.spent


def test_menu_confirmation_and_missing_targets_do_not_start_invisible_guide(visitor, site):
    me = visitor(phone=True)
    me.scene_settled()
    p = me.page
    me.run("""const {menu, sheet} = await import('/ui/dom.js');
        const {showTour} = await import('/ui/xiaoji.js');
        window.begin = () => showTour(host);
        window.confirmation = () => sheet({title:'账号确认'});
        const control = document.querySelector('.welcome .xiaoji');
        menu(control,[{label:'模拟菜单', run:()=>{}}]);
        await begin()""")
    assert p.locator('.menu').is_visible() and not p.locator('.xiaoji-tour').count()
    p.keyboard.press("Escape")
    p.locator('.menu').wait_for(state="detached")
    me.run("confirmation(); await begin()")
    assert p.get_by_role("dialog", name="账号确认").is_visible() and not p.locator('.xiaoji-tour').count()
    p.keyboard.press("Escape")
    p.locator('dialog').wait_for(state="detached")
    me.run("await begin()")
    dialog = tour(me)
    anchor(me, 1)
    me.run("""document.querySelector('[data-tour=line]').remove();
        document.querySelector('.tabs [data-tab=me]').setAttribute('aria-disabled', 'true')""")
    dialog.wait_for(state="detached")
    assert not p.locator('[data-tour-active], .tour-arrow').count()
    assert not site.spent


def test_new_browser_gets_its_own_guide_after_account_login(visitor, site):
    first, other = visitor(), visitor(phone=True, new_device=True)
    name = register(first)
    first.until("return !host.state.cloud.working")
    first.run("host.localPreferences.setItem('project-snow-public:tour:1','3')")
    fill_in(other, name)
    dialog = tour(other)
    assert "API Key" in dialog.inner_text()
    assert first.run("return host.localPreferences.getItem('project-snow-public:tour:1') === '3'")
    assert not site.spent


@pytest.mark.parametrize("width,app", [(320, False), (390, False), (390, True), (768, False), (844, False), (1280, False)])
def test_local_greeting_and_explicit_same_tab_website(visitor, site, width, app):
    me = visitor(phone=width < 820, viewport={"width": width, "height": 390 if width == 844 else 805},
                 timezone_id="America/St_Johns")
    me.scene_settled()
    p, visits = me.page, []
    if app:
        p.add_init_script(SHELL)
        p.reload()
        me.until("return window.deviceReady")
        me.scene_settled()
    device = "app" if app else str(width)

    def website(route):
        visits.append(route.request.method)
        route.fulfill(content_type="text/html", body="<title>OK</title>")

    p.route("**/official/", website)
    assert me.run(r"""const header = document.querySelector('.hello .welcome');
        return header.firstElementChild.matches('button.xiaoji') && !!header.querySelector('h1')
            && /^\d{2}:\d{2}$/.test(header.querySelector('time').textContent)""")
    me.run("host.localPreferences.setItem(host.TONE_KEY,'light'); host.syncInterfaceTone()")
    assert me.run("""return ['.welcome h1','.welcome small'].every(selector => {
        const node = document.querySelector(selector), line = parseFloat(getComputedStyle(node).lineHeight);
        return node.getBoundingClientRect().height < line * 1.5;
    })""")
    shot(me, "home-light-" + device)
    me.connect()
    me.run("""host.state.config.local_connected = true;
        host.localPreferences.setItem(host.TONE_KEY,'dark'); host.syncInterfaceTone(); host.renderHome()""")
    assert p.locator('.welcome .line-status').inner_text() == '已接入 API'
    assert me.run("""const label = document.querySelector('.welcome .line-status'), range = document.createRange();
        range.selectNodeContents(label);
        const rect = label.getBoundingClientRect(), tools = document.querySelector('.home-tools').getBoundingClientRect();
        return range.getClientRects().length === 1 && rect.left >= 0 &&
            (rect.right <= tools.left || rect.bottom <= tools.top);""")  # the narrowest phones put the buttons below
    assert me.run("""return ['.welcome h1', '.welcome small > span'].every(selector => {
        const el=document.querySelector(selector);
        return el.getBoundingClientRect().height < parseFloat(getComputedStyle(el).lineHeight) * 1.5;
    })""")
    shot(me, "home-dark-" + device)
    for hour, greeting in [(4, "晚上"), (5, "早上"), (10, "早上"), (11, "中午"), (12, "中午"),
                           (16, "中午"), (17, "晚上"), (20, "晚上")]:
        me.run("""const date = new Date(); date.setHours(value,46,0,0);
            window.RealDate ||= Date;
            window.Date = class extends RealDate {
                constructor(...args){ super(...(args.length?args:[+date])); }
                static now(){ return +date; }
            };
            document.dispatchEvent(new Event("visibilitychange"));""", hour)
        assert p.locator(".welcome time").inner_text() == f"{hour:02d}:46"
        assert p.locator(".welcome .local-period").inner_text() == greeting
        assert p.locator(".welcome h1").text_content() == greeting + "好，分析员"
        if hour == 12:
            shot(me, "home-noon-" + device)
        p.locator(".welcome .xiaoji").click()
        box = p.get_by_role("dialog", name=greeting + "好，分析员", exact=True)
        box.wait_for()
        link = box.get_by_role("link", name="去官网看看")
        assert link.get_attribute("href") == "/official/" and not link.get_attribute("target")
        assert not visits and not site.spent and not me.run(PROBLEMS)
        if hour < 20:
            p.keyboard.press("Escape")
            box.wait_for(state="detached")
        else:
            shot(me, "hello-" + device)
            link.click()
            p.wait_for_url("**/official/")
    assert visits == ["GET"] and not site.spent


MIDNIGHT_ZONES = ["Pacific/Kiritimati", "America/Los_Angeles"]


def before_midnight(me):
    me.scene_settled()
    me.run("""const at = +new Date(2026, 1, 2, 23, 59, 50);
        const RealDate = Date;
        let time = at;
        window.Date = class extends RealDate {
            constructor(...args){ super(...(args.length ? args : [time])); }
            static now(){ return time; }
        };
        document.dispatchEvent(new Event("visibilitychange"));
        window.advance = () => {
          time += 12000;
          document.dispatchEvent(new Event("visibilitychange"));
        };""")


def stored_inbox(me):
    # Check the actual v4 stores, not the page's in-memory fallback or normalized view.
    return me.run("""const read = request => new Promise((resolve, reject) => {
          request.onsuccess = () => resolve(request.result);
          request.onerror = () => reject(request.error);
        });
        const db = await read(indexedDB.open(host.storageName("project-snow-public"), 4));
        try {
          const tx = db.transaction(["messages", "app_state"], "readonly");
          const [rows, prefs] = await Promise.all([read(tx.objectStore("messages").getAll()),
            read(tx.objectStore("app_state").get("ui_preferences"))]);
          return [rows.filter(row => row.characterId === value), prefs?.unread?.[value] ?? 0];
        } finally { db.close(); }""", LIFU)


def check_midnight(me, parts):
    p = me.page
    posts = []
    p.on("request", lambda r: posts.append(urlsplit(r.url).path) if r.method == "POST" else None)
    me.run("""host.state.birthdayCalendar = [];
        host.state.birthdaysToday = [];
        host.renderHome();""")
    p.locator(".spot-line").wait_for()
    assert p.locator(".hello p").is_visible()
    assert parts[0] in p.locator(".spot-line").inner_text()
    assert p.locator(".hello time").inner_text() == "23:59"
    dot = p.locator('[data-tab="list"] .tab-dot')
    assert dot.is_visible() and dot.inner_text() == str(len(parts))
    rows, unread = stored_inbox(me)
    assert len(rows) == 1 and unread == len(parts)
    assert [b["text"] for b in rows[0]["contentBlocks"]] == parts
    me.run("advance()")
    me.until("""return !document.querySelector('.hello p, .spot-line, .waiting')
        && !document.querySelector('#home-surface').textContent.includes('在等你回复')""")
    assert p.locator(".hello time").inner_text() == "00:00"
    assert me.run("""return host.unread(value.id) === value.n &&
        host.state.threads.get(value.id).messages.length === 1""", {"id": LIFU, "n": len(parts)})
    assert stored_inbox(me) == [rows, unread]
    assert dot.is_visible() and dot.inner_text() == str(unread)
    p.locator('[data-tab="list"]').click()
    row = p.locator(f'#character-list [data-character="{LIFU}"]')
    badge = row.locator(".badge")
    badge.wait_for()
    assert badge.inner_text() == dot.inner_text() == str(unread)
    assert not posts
    row.click()
    me.scene_settled()
    bubbles = p.locator("#timeline .assistant .content-message:visible")
    bubbles.last.wait_for()
    assert bubbles.all_inner_texts() == parts
    me.until("""return !host.unread(value) &&
        !(await host.storeGet("app_state", "ui_preferences"))?.unread?.[value]""", LIFU)
    assert stored_inbox(me) == [rows, 0]
    p.locator("#open-contacts").click()
    row.wait_for()
    assert not badge.count() and dot.is_hidden()
    # Entering the chat may resolve its scene, never request another message.
    assert set(posts) <= {"/public/v1/presence/resolve", "/public/v2/scene/action"}


@pytest.mark.parametrize("zone", MIDNIGHT_ZONES)
def test_midnight_removes_yesterdays_unread_home_preview_only(visitor, site, zone):
    me = visitor(phone=True, timezone_id=zone)
    before_midnight(me)
    # Pre-source records come through the IDB reader, which defaults their source to chat.
    me.run("""const thread = await host.dbGetThread(value);
        await host.dbPutThread(thread);
        await host.storePut("messages", {id:"local", role:"assistant", characterId:value, status:"sent",
          conversationSegmentId:thread.conversationSegmentId, communicationChannel:"text",
          createdAt:Date.now(), contentBlocks:[{type:"message",text:"synthetic-unread"}]});
        await host.saveUiPreferences({unread:{[value]:1}}, true);""", LIFU)
    assert "source" not in stored_inbox(me)[0][0]
    me.run("await host.reloadHistory()")
    assert me.run("return host.state.threads.get(value).messages[0].source", LIFU) == "chat"
    check_midnight(me, ["synthetic-unread"])
    assert not site.spent


@pytest.mark.parametrize("zone", MIDNIGHT_ZONES)
def test_midnight_keeps_split_letter_badges_until_read(visitor, site, zone):
    # Use the same post-response commit as a delivered letter. No line, permission or model call.
    me = app(lambda **options: visitor(timezone_id=zone, **options),
             bridge=PHONE + "SnowPhone.letterAllowed = () => false;")
    try:
        before_midnight(me)
        parts = ["合成信件甲", "合成信件乙", "合成信件丙"]
        me.run("""const request_id = crypto.randomUUID(), character_id = value.id;
            const receipt = {key:"proactive_usage_v1:" + request_id, requestId:request_id,
              characterId:character_id, createdAt:Date.now(), status:"completed", modelCalled:false};
            await host.phoneLetters.commit({request_id, character_id, source:"letter", status:"completed",
              message_id:"letter:" + request_id, content_blocks:value.parts.map(text => ({type:"message", text}))},
              {key:"letter_request_v1:" + request_id, letter:true, status:"completed", createdAt:Date.now(),
               envelope:{request_id, character_id, model:"synthetic"}, usageReceipt:receipt});""",
               {"id": LIFU, "parts": parts})
        assert me.run("""const [m] = host.state.threads.get(value).messages;
            return [m.source, m.bubbles]""", LIFU) == ["letter", 3]
        check_midnight(me, parts)
        assert not site.spent
    finally:
        me.page.unroute_all(behavior="wait")


@pytest.mark.parametrize("simulated,phone", [(True, True), (True, False), (False, True)])
def test_only_a_marked_local_demo_replaces_api_instructions(visitor, site, simulated, phone):
    me = visitor(phone=phone)
    me.scene_settled()
    me.connect()
    me.run("""Object.assign(host.state.config, {local_connected:true, simulated_review:value});
        host.renderHome();
        const {showTour} = await import("/ui/xiaoji.js");
        await showTour(host);""", simulated)
    box = tour(me)
    status = me.page.locator(".welcome .line-status").inner_text()
    assert status == ("本机模拟回复" if simulated else "已接入 API")
    if simulated:
        assert "别输入真实密钥" in box.inner_text() and "填写你自己的" not in box.inner_text()
        device = "demo-phone" if phone else "demo-desktop"
        for n in range(1, 6):
            if n > 1:
                box.get_by_text("下一步", exact=True).click()
            anchor(me, n, device)
            if n == 4:
                assert "不要填写真实的百炼密钥" in box.inner_text()
                assert ("「我的」" if phone else "「设置」") in box.inner_text()
    else:
        assert "API Key" in box.inner_text() and "模拟线路" not in box.inner_text()
    assert not site.spent
