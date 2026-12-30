"""Public home entries and the production line boundary, with a synthetic site."""
import json

import pytest

from tests.browser.site import FENNI
from tests.browser.test_device_navigation import BACK, SHELL


def synthetic_photos(page):
    photos = set()

    def contacts(route):
        response = route.fetch()
        payload = response.json()
        for i, char in enumerate(payload["characters"]):
            src = f"/synthetic-face/{i}.svg"
            char["avatar"] = {"src": src, "thumbnail_src": src, "face_src": src}
        route.fulfill(response=response, json=payload)

    def photo(route):
        photos.add(route.request.url)
        route.fulfill(content_type="image/svg+xml", body='<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32"/>')

    page.route("**/public/v1/characters", contacts)
    page.route("**/synthetic-face/*", photo)
    return photos


@pytest.mark.parametrize("phone", [False, True])
def test_home_does_not_compete_with_the_hidden_contact_list(visitor, phone):
    me = visitor(phone=phone)
    page = me.page
    me.scene_settled()
    photos = synthetic_photos(page)
    page.reload()
    me.scene_settled()
    page.locator(".map-key").wait_for()
    images = page.locator("#character-list img[data-contact-src]")
    assert images.count() >= 20 and not page.locator("#character-list img[src]").count()
    # The next birthday and three small faces on the map card. The first scene read may move people once.
    assert len(photos) <= 7
    if phone:
        page.set_viewport_size({"width": 820, "height": 900})
        page.wait_for_timeout(900)
        assert page.locator("#contact-panel").is_hidden()
        assert not page.locator("#character-list img[src]").count() and len(photos) <= 7
    else:
        assert page.locator("#contact-panel").is_visible()
        me.until("return !!document.querySelector('#character-list .portrait.has-image img[src]')")
        assert 0 < page.locator("#character-list img[src]").count() < images.count()
        assert len(photos) < images.count()
    me.run("host.go('list')")
    me.until("return !!document.querySelector('#character-list .portrait.has-image img[src]')")
    assert 0 < len(photos) < images.count()


@pytest.mark.parametrize("phone", [False, True])
def test_return_from_visit_observes_newly_visible_faces_only(visitor, phone):
    me = visitor(phone=phone)
    page = me.page
    me.scene_settled()
    if phone:
        page.add_init_script(SHELL)
    synthetic_photos(page)
    page.reload()
    me.scene_settled()
    me.connect()
    page.locator(".spotlight [data-tour=visit]").click()
    page.locator("#chat-app[data-channel=in_person]").wait_for()
    page.locator("#arrival-curtain").wait_for(state="hidden")
    me.until("return !host.busy()")
    if phone:
        assert me.run(BACK)
    else:
        page.go_back()
    me.until("return location.hash === '#home' && document.querySelector('#chat-app').dataset.channel === 'text'")
    if phone:
        assert not page.locator('#character-list img[src]').count()
        page.locator('.tabs [data-tab=list]').tap()
    rows = page.locator('#character-list')
    rows.wait_for()
    me.until("return !!document.querySelector('#character-list .portrait.has-image img[src]')")
    initial = rows.locator('img[src]').count()
    assert 0 < initial < rows.locator('img[data-contact-src]').count()
    last = rows.locator('img[data-contact-src]').last
    assert not last.get_attribute('src')
    rows.evaluate('el => el.scrollTop = el.scrollHeight')
    me.until("""const el = [...document.querySelectorAll('#character-list img[data-contact-src]')].at(-1);
        return el.complete && el.naturalWidth > 0 && !!el.closest('.has-image')""")
    # Once both ends have actually been seen, even all 22 may fit in two screens.
    assert rows.locator('img[src]').count() > initial


def test_first_visit_can_open_map_while_the_scene_read_is_pending(visitor, site):
    me = visitor()
    me.scene_settled()
    page, held = me.page, []
    page.add_init_script("""document.addEventListener('readystatechange',()=>{
      if(document.readyState==='interactive')localStorage.removeItem('project-snow-public:welcome:2');
    });""")
    page.route("**/public/v2/scene/action", lambda route: held.append(route))
    try:
        with page.expect_request("**/public/v2/scene/action"):
            page.reload()
        page.get_by_role("button", name="先随便看看", exact=True).click(timeout=4500)
        page.locator(".birthday-note").wait_for(timeout=4500)
        page.locator(".map-key").click()
        page.locator("dialog.map-sheet[open]").wait_for(timeout=4500)
        assert len(held) == 1 and not site.spent
        page.keyboard.press("Escape")
    finally:
        page.unroute("**/public/v2/scene/action")
        for route in held:
            route.continue_()
    me.scene_settled()


def test_a_missed_idle_import_can_load_on_first_click(visitor):
    me = visitor()
    me.scene_settled()
    page, tries = me.page, []
    page.add_init_script("Object.defineProperty(navigator,'connection',{value:{effectiveType:'4g'}})")

    def script(route):
        tries.append(route.request.url)
        if len(tries) == 1:
            route.abort()
        else:
            route.continue_()

    page.route("**/ui/feedback.js*", script)
    with page.expect_event("requestfailed", predicate=lambda r: r.url.endswith("/ui/feedback.js")):
        page.reload()
    me.scene_settled()
    page.locator(".terminal-links").get_by_text("写反馈", exact=True).click()
    page.locator("#feedback-form").wait_for()
    assert len(tries) == 2 and "?retry=" in tries[-1]


def public_activities(me):
    def config(route):
        response = route.fetch()
        payload = response.json()
        payload["group_chat"]["features"]["activities"] = True
        # A stale preview flag on the nested group section must never sign in.
        payload["group_chat"]["local_preview"] = True
        route.fulfill(response=response, json=payload)
    me.page.route("**/public/v1/config", config)
    me.scene_settled()
    me.page.reload()
    me.until("return host?.state.writerOwned && !!host.state.characters.length && host.hasActivities()")
    assert me.run("return !host.configured() && !host.state.config.group_chat.local_preview")


@pytest.mark.parametrize("phone", [False, True])
def test_missing_line_opens_setup_and_no_simulated_round(visitor, site, phone):
    me = visitor(phone=phone)
    p = me.page
    sent = []
    p.on("request", lambda r: sent.append(r.method) if r.method == "POST" and
         any(part in r.url for part in ("/activities/", "/group/chat/", "/chat/stream")) else None)
    public_activities(me)
    p.locator(".spotlight").get_by_role("button", name="接通线路").click()
    p.locator(".line-needed").get_by_role("button", name="请登录").wait_for()
    assert "请配置 API 或登录" in p.locator(".line-needed").inner_text()
    p.keyboard.press("Escape")
    p.locator(".home-tiles").get_by_text("基地日常").click()
    sheet = p.locator("dialog.activity-sheet[open]")
    sheet.get_by_role("button", name="找人一起玩").click()
    sheet.locator("[data-kind=truth]").click()
    sheet.get_by_text("接通线路再开始", exact=True).wait_for()
    assert "本地模拟" not in sheet.inner_text()
    sheet.get_by_role("button", name="配置 API").click()
    p.locator(".line-needed").wait_for()
    p.keyboard.press("Escape")
    me.run("await host.openCharacter(value)", FENNI)
    field = p.locator("#message-input")
    if phone:
        assert field.get_attribute("placeholder") == "发点什么"
    else:
        assert "配置 API" in field.get_attribute("placeholder")
    field.fill("保留草稿")
    p.locator("#send-message").click()
    p.locator(".line-needed").wait_for()
    assert field.input_value() == "保留草稿"
    assert not sent and not site.spent


LINKS = [
    (None, True),
    ({"effectiveType": "4g"}, True),
    ({"effectiveType": "4g", "saveData": True}, False),
    ({"effectiveType": "3g", "rtt": 400, "downlink": 1.4}, True),
    ({"effectiveType": "3g", "rtt": 600, "downlink": 1}, True),
    ({"effectiveType": "3g", "rtt": 400, "downlink": 1.4, "saveData": True}, False),
    ({"effectiveType": "3g", "rtt": 400, "downlink": .8}, False),
    ({"effectiveType": "3g", "rtt": 900, "downlink": 1.4}, False),
    ({"effectiveType": "3g"}, False),
    ({"effectiveType": "2g", "rtt": 400, "downlink": 1.4}, False),
    ({"effectiveType": "slow-2g"}, False),
]


@pytest.mark.parametrize(("link", "warm"), [LINKS[1], LINKS[5]], ids=["fast", "saving"])
def test_home_warms_only_code_and_respects_data_saver(visitor, site, link, warm):
    me = visitor()
    page = me.page
    requests = []
    me.scene_settled()
    assert me.run("""const {roomToSpare} = await import('/ui/home.js');
        return value.map(roomToSpare)""", [link for link, _ in LINKS]) == [room for _, room in LINKS]
    page.add_init_script("Object.defineProperty(navigator,'connection',{value:" + json.dumps(link) + "})")
    page.on("request", lambda r: requests.append(r.url.rsplit("/", 1)[-1])
            if r.url.endswith(("/ui/map.js", "/ui/feedback.js")) else None)
    page.reload()
    feedback = page.locator(".terminal-links").get_by_text("写反馈", exact=True)
    feedback.wait_for()
    if warm:
        me.until("return performance.getEntriesByType('resource').some(r=>r.name.endsWith('/ui/feedback.js'))")
        assert sorted(requests) == ["feedback.js", "map.js"]
    else:
        feedback.hover()
        page.locator(".map-key").focus()
        me.scene_settled()
        assert not requests
    assert not page.locator("dialog[open]").count() and not site.spent
    feedback.click()
    page.locator("#feedback-form").wait_for()
    assert requests.count("feedback.js") == 1
    assert not site.spent


@pytest.mark.parametrize("width", [1280, 390, 320])
def test_next_birthday_starts_a_draft_and_the_caption_fits(visitor, site, width):
    me = visitor(phone=width < 800)
    p = me.page
    p.set_viewport_size({"width": width, "height": 780})
    p.locator(".birthday-note").wait_for()
    me.scene_settled()
    assert me.run("""const list=host.state.birthdayCalendar;
        return list.length===22 && list.every((x,i)=>!i||list[i-1].days<=x.days)""")
    assert me.run("""const {daysUntil}=await import('/ui/feed.js');
        const next={month:1,day:1}, leap={month:2,day:29};
        return [daysUntil(next,Date.parse('2026-12-31T15:59:59Z')),daysUntil(next,Date.parse('2026-12-31T16:00:00Z')),
           daysUntil(leap,Date.parse('2028-02-28T15:00:00Z'))]""") == [1, 0, 1]
    assert p.locator(".home-tiles .map-key").evaluate("node=>getComputedStyle(node).backgroundImage!=='none'")
    assert p.locator("#home-surface").get_by_role("button", name="基地地图").count() == 1
    # A scene/feed update can replace the header between resolving a locator
    # and measuring the old handle. Check the live, unique title in one frame.
    height = me.run("""const titles = document.querySelectorAll('#home-surface .hello');
        const e = titles[0];
        return titles.length === 1 && e.isConnected && getComputedStyle(e).visibility === 'visible'
            && e.getClientRects().length ? e.getBoundingClientRect().height : null""")
    assert height is not None and 0 < height < 130
    assert not p.locator("#home-surface .where-all").count()
    assert me.run("""return [...document.querySelectorAll('.home-tiles small')].every(
        e=>!e.clientWidth||e.scrollWidth<=e.clientWidth+1)""")
    for i in range(2):
        if width < 800:
            p.locator(".birthday-note").tap()
        else:
            p.locator(".birthday-note").press("Enter")
        roster = p.locator("dialog.roster-sheet[open]")
        roster.wait_for()
        assert roster.locator(".access-point").count() == 22
        roster.get_by_text("芬妮", exact=True).click()
        field = p.locator("#message-input")
        me.until("return document.querySelector('#message-input').value.length>0")
        if i == 0:
            assert field.input_value() == "生日快乐，芬妮！"
            p.locator(".greet .pola .cap").wait_for()
            assert me.run("""document.documentElement.style.setProperty('--fs','1.4');
                const e=document.querySelector('.greet .pola .cap');
                e.textContent='在训练区 · 在反复练习今天刚学会的动作';
                return e.scrollHeight<=e.clientHeight+1 && e.scrollWidth<=e.clientWidth+1 &&
                  e.getBoundingClientRect().bottom<=e.parentElement.getBoundingClientRect().bottom+1""")
            field.fill("先保留这一条")
            me.run("await host.saveDraftNow();host.go('home')")
        else:
            assert field.input_value() == "先保留这一条"
    assert not site.spent


@pytest.mark.parametrize("phone", [False, True])
def test_account_and_feedback_have_the_same_press_feedback(visitor, phone):
    me = visitor(phone=phone)
    p = me.page
    p.emulate_media(reduced_motion="no-preference")
    me.run("""document.documentElement.dataset.motionLevel="auto";
        window.pressSeen=[];document.addEventListener('pointerdown',e=>{
          const el=e.target.closest('button.access-point');
          if(el) window.pressSeen.push(el.classList.contains('pressed-light'));
        },true)""")
    for title in ("写反馈", "登录或注册"):
        entry = p.locator(".terminal-links").get_by_text(title, exact=True)
        entry.tap() if phone else entry.click()
        if title == "写反馈":
            p.locator("dialog[open] #feedback-form").wait_for()
            p.keyboard.press("Escape")
        else:
            me.until("return location.hash.includes('account')")
    assert me.run("return window.pressSeen") == [True, True]
