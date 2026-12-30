"""The page as it ships, with its own worker, on an isolated loopback site.

No route interception (which would change caching behavior), paid API, real
visitor data, hardware permissions or claim of a physical iPhone test.
"""
import time
from contextlib import contextmanager

import pytest

from scripts.preview_pwa import Trial
from tests.browser.site import LIFU


class _NetworkCut:
    """Drop the synthetic loopback connection, including worker requests.

    Chromium 91's DevTools offline switch affects the document but does not
    always propagate to its worker's separate network process. This middleware
    runs only on the test server, never in the manual preview or application.
    """

    def __init__(self, app, instance):
        self.app = app
        self.instance = instance

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and self.instance.network_cut:
            transport = receive.__self__.transport
            self.instance.dropped += 1
            transport.abort()
            return
        return await self.app(scope, receive, send)


@pytest.fixture(scope="module")
def trial(tmp_path_factory):
    instance = Trial(tmp_path_factory.mktemp("pwa-test"))
    instance.network_cut = False
    instance.dropped = 0
    instance.site.app.add_middleware(_NetworkCut, instance=instance)
    with instance.site.running():
        yield instance


def eventually(page, expression, expected=True, timeout=15):
    # Use individual evaluations. A waitForFunction poll can require CSP unsafe-eval.
    until = time.monotonic() + timeout
    while True:
        result = page.evaluate(expression)
        if result == expected:
            return
        assert time.monotonic() < until, (expression, result)
        page.wait_for_timeout(70)


@contextmanager
def phone(chrome, trial, *, standalone=False, no_worker=False, welcome=False, old_clone="missing"):
    context = chrome.new_context(viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True,
                                 locale="zh-CN", reduced_motion="reduce")
    context.set_default_timeout(15000)
    context.add_init_script("""
        window.recordingAttempts = 0;
        if (navigator.mediaDevices) {
          navigator.mediaDevices.getUserMedia = async () => {
             recordingAttempts++; throw Error('No recording');
          };
        }
        window.violations = [];
        document.addEventListener('securitypolicyviolation', e => violations.push(e.effectiveDirective));
    """)
    # Older browsers lack the property, and an extension can leave an empty one behind.
    context.add_init_script("delete globalThis.structuredClone;" if old_clone == "missing" else
                            "Object.defineProperty(globalThis, 'structuredClone', {value: undefined, writable: true, configurable: true});")
    if not welcome:
        context.add_init_script("""
            localStorage.setItem('project-snow-public:welcome:2', 'seen');
            localStorage.setItem('project-snow-public:tour:1', 'done');
        """)
    if standalone:
        context.add_init_script("Object.defineProperty(navigator, 'standalone', {value:true});")
    if no_worker:
        context.add_init_script("delete Navigator.prototype.serviceWorker;")
    errors = []
    trial.new_visitor()
    page = context.new_page()
    page.on("pageerror", lambda err: errors.append(type(err).__name__))
    try:
        response = page.goto(trial.origin + "/")
        assert response.status == 200 and response.headers["x-snow-preview"] == "synthetic-pwa"
        assert "microphone=()" in response.headers["permissions-policy"]
        eventually(page, "!!window.__snowPwaProbe?.connected")
        eventually(page, "!['checking',undefined].includes(window.__snowPwaProbe?.state)")
        assert page.evaluate("recordingAttempts === 0 && !violations.length")
        assert not errors
        yield page
        assert not errors
    finally:
        context.close()


def require_worker(page, trial):
    if page.evaluate("!('serviceWorker' in navigator)"):
        pytest.skip("This engine has no service worker implementation on loopback")
    assert page.evaluate("__snowPwaProbe.state") == "ready"
    eventually(page, "!!navigator.serviceWorker.controller")
    eventually(page, "__snowPwaProbe.active()", trial.bundle.release)


@pytest.mark.parametrize("standalone,old_clone", [(False, "missing"), (True, "empty")])
def test_new_device_and_restored_page_in_each_display_mode(chrome, trial, standalone, old_clone):
    with phone(chrome, trial, standalone=standalone, welcome=True, old_clone=old_clone) as page:
        assert page.title() == "小吉终端"
        assert page.locator('link[rel="manifest"]').get_attribute("href") == "/manifest.webmanifest"
        assert page.locator('link[rel="apple-touch-icon"]').get_attribute("href") == "/pwa/icon-180.png"
        assert page.locator('meta[name="apple-mobile-web-app-capable"]').get_attribute("content") == "yes"
        assert page.evaluate("import('/ui/web-app.js').then(app => app.standalone())") is standalone
        assert page.evaluate("__projectSnowTest.host.state.characters.length") == 22
        assert page.evaluate("""() => {
          const original = {items: new Map([['a',new Set([7])]]), bytes:new Uint8Array([2,3])};
          const clone = structuredClone(original);
          return clone.items.get('a').has(7) && clone.bytes[1]===3 && clone.bytes !== original.bytes;
        }""")
        if page.evaluate("'serviceWorker' in navigator"):
            require_worker(page, trial)
            assert page.evaluate("caches.keys()") == []
        page.evaluate("""() => {
          for(const name of ['pagehide','pageshow']) {
            const ev=new Event(name);
            Object.defineProperty(ev,'persisted',{value:true});
            dispatchEvent(ev);
          }
        }""")
        eventually(page, "__snowPwaProbe.restores", 1)
        assert page.evaluate("__projectSnowTest.host.state.characters.length") == 22
        assert page.evaluate("recordingAttempts") == 0


def test_unsupported_worker_keeps_web_usable(chrome, trial):
    with phone(chrome, trial, no_worker=True) as page:
        assert page.evaluate("__snowPwaProbe.state") == "unsupported"
        trial.change_build(20)
        look_again(page)
        page.locator("#build-update-banner").wait_for()
        with page.expect_navigation():
            page.locator("#apply-build-update").click()
        eventually(page, "!!window.__snowPwaProbe?.connected")
        assert page.evaluate("__projectSnowTest.host.state.characters.length") == 22
        assert page.evaluate("!__projectSnowTest.host.busy()")


def look_again(page):
    """What coming back to the page does. The first look has to be over, or there is nothing to compare with."""
    eventually(page, """performance.getEntriesByType('resource').some(item => item.name.endsWith('/public/v1/build-info'))
        && !!document.querySelector('#network-banner')""")
    page.wait_for_timeout(200)
    with page.expect_response("**/pwa/version.json"):
        page.evaluate("dispatchEvent(new Event('focus'))")


def reachable(page, *selectors):
    """Each control is on the screen and nothing lies on top of it."""
    return page.evaluate("""selectors => selectors.map(selector => {
        const node = [...document.querySelectorAll(selector)].find(item => item.offsetWidth), box = node.getBoundingClientRect();
        const top = document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2);
        return box.top >= 0 && box.bottom <= innerHeight + 1 && (node.contains(top) || top?.contains(node)) ? "" : selector;
    }).filter(Boolean)""", list(selectors))


def open_chat(page):
    page.evaluate("id => __projectSnowTest.host.openCharacter(id)", LIFU)
    field = page.locator("#message-input")
    field.wait_for(state="visible")
    return field


def test_reconnect_and_keyboard_do_not_resend_a_paid_turn(chrome, trial):
    with phone(chrome, trial, standalone=True) as page:
        field = open_chat(page)
        base = trial.site.count("chat")
        field.fill("合成验收")
        page.set_viewport_size({"width": 390, "height": 502})
        assert field.input_value() == "合成验收"
        eventually(page, """() => {
          const el=document.querySelector('#message-input'), r=el.getBoundingClientRect();
          return r.height > 20 && r.top >= 0 && r.bottom <= innerHeight+1 && r.right <= innerWidth+1;
        }""")
        page.locator("#send-message").click()
        eventually(page, f"""async () => {{
           const h=__projectSnowTest.host;
           return !h.busy() && (await h.messagesOf('{LIFU}')).some(
             x=>x.role==='assistant' && x.status==='sent');
        }}""")
        assert trial.site.count("chat") == base + 1
        field.fill("未发送")
        page.context.set_offline(True)
        notice = page.locator("#network-banner")
        try:
            notice.wait_for()
            assert field.input_value() == "未发送"
            assert reachable(page, "#send-message", "#message-input") == []
        finally:
            page.context.set_offline(False)
        notice.wait_for(state="hidden")
        assert field.input_value() == "未发送"
        assert trial.site.count("chat") == base + 1
        assert page.evaluate("recordingAttempts") == 0
        if page.evaluate("'caches' in window"):
            assert page.evaluate("caches.keys()") == []


def test_cold_offline_navigation_then_reconnect_without_replay(chrome, trial):
    with phone(chrome, trial) as page:
        require_worker(page, trial)
        base = list(trial.site.spent)
        trial.network_cut = True
        try:
            assert page.evaluate("""async () => {
              try { await fetch('/public/v1/config', {cache:'no-store'}); return false; }
              catch (_) { return true; }
            }""")
            response = page.goto(trial.origin + "/index.html")
            assert response.status == 503
            assert response.headers["cache-control"] == "no-store"
            assert "default-src 'none'" in response.headers["content-security-policy"]
            assert "microphone=()" in response.headers["permissions-policy"]
            assert page.locator("h1").inner_text() == "当前离线"
            assert page.locator("a").get_attribute("href") == "/"
            assert page.locator("script,form,input,textarea,iframe").count() == 0
            assert page.evaluate("document.querySelector('img').naturalWidth") == 180
            assert page.evaluate("caches.keys()") == [] and page.evaluate("violations") == []
            assert trial.dropped >= 2
        finally:
            trial.network_cut = False
        page.locator("a").click()
        eventually(page, "!!window.__snowPwaProbe?.connected")
        require_worker(page, trial)
        assert page.title() == "小吉终端" and trial.site.spent == base


def test_real_http_errors_and_non_app_urls_are_not_offline_pages(chrome, trial):
    with phone(chrome, trial) as page:
        require_worker(page, trial)
        for path in ("/public/v1/config", "/pwa/version.json", "/privacy/", "/app.js", "/?preview=1"):
            result = page.evaluate("""async path => {
              const r=await fetch(path,{cache:'no-store'});
              const fallback=(await r.text()).includes('小吉终端 · 当前离线');
              return [r.status,r.headers.get('cache-control'),fallback];
            }""", path)
            assert result == [200, "no-store", False]
        assert page.evaluate("""async () => {
          const r = await fetch('/public/v1/byok/session',{method:'POST',body:'{}'});
          return r.status;
        }""") == 403
        trial.maintenance = True
        try:
            response = page.goto(trial.origin + "/index.html")
            assert response.status == 503
            assert page.locator("body").inner_text() == "QA maintenance"
        finally:
            trial.maintenance = False


def test_the_offline_row_moves_the_page_instead_of_covering_it(chrome, trial):
    with phone(chrome, trial) as page:
        open_chat(page)
        page.evaluate("""() => {
            const card = document.querySelector('#current-rendezvous');
            card.hidden = false;
            card.innerHTML = '<button type="button" id="qa-date">今晚见面</button>';
        }""")
        controls = [".chat-header button", "#current-rendezvous button", "#message-input", "#send-message"]
        before = page.evaluate("document.querySelector('.chat-panel').getBoundingClientRect().top")
        assert reachable(page, *controls) == []
        page.context.set_offline(True)
        try:
            page.locator("#network-banner").wait_for()
            assert reachable(page, *controls) == []
            row = page.locator(".banners").bounding_box()
            panel = page.locator(".chat-panel").bounding_box()
            assert row["height"] >= 36 and abs(panel["y"] - row["y"] - row["height"]) <= 1
            assert panel["y"] + panel["height"] <= 845
        finally:
            page.context.set_offline(False)
        page.locator("#network-banner").wait_for(state="hidden")
        assert page.evaluate("document.querySelector('.chat-panel').getBoundingClientRect().top") == before


def test_an_update_waits_for_her_answer_and_keeps_the_draft(chrome, trial):
    with phone(chrome, trial) as page:
        require_worker(page, trial)
        original, loads = trial.bundle.release, []
        field = open_chat(page)
        field.fill("草稿仍在")
        trial.change_build(1)
        latest = trial.bundle.release
        assert original != latest
        page.on("load", lambda: loads.append(1))
        look_again(page)
        offer = page.locator("#build-update-banner")
        offer.wait_for()
        assert "先保存草稿" in offer.inner_text() and reachable(page, "#apply-build-update", "#send-message") == []
        # The new worker is fetched at once, but nothing changes until someone agrees.
        eventually(page, "__snowPwaProbe.waiting()", latest)
        assert page.evaluate("__snowPwaProbe.active()") == original
        page.evaluate("""async release => (await navigator.serviceWorker.ready).waiting
            .postMessage({type:'SNOW_ACTIVATE',release})""", original)
        page.wait_for_timeout(150)
        assert page.evaluate("__snowPwaProbe.active()") == original
        baseline = trial.site.count("chat")
        trial.site.hold.clear()
        try:
            field.fill("模拟进行中的请求")
            page.locator("#send-message").click()
            eventually(page, "!!__projectSnowTest.host.busy()")
            page.locator("#apply-build-update").click()
            page.get_by_text("等她说完就能更新。").wait_for()
            assert page.evaluate("__snowPwaProbe.active()") == original and not loads
        finally:
            trial.site.hold.set()
        eventually(page, "!__projectSnowTest.host.busy()")
        assert trial.site.count("chat") == baseline + 1
        field.fill("草稿仍在")
        with page.expect_navigation():
            page.locator("#apply-build-update").click()
        eventually(page, "!!window.__snowPwaProbe?.connected")
        eventually(page, "__snowPwaProbe.active()", latest)
        assert page.evaluate("__snowPwaProbe.waiting()") is None
        assert open_chat(page).input_value() == "草稿仍在"
        look_again(page)
        page.wait_for_timeout(300)
        assert len(loads) == 1 and page.locator("#build-update-banner").is_hidden()
        assert page.evaluate("caches.keys()") == []
        assert trial.site.count("chat") == baseline + 1


def test_only_the_page_that_agreed_is_loaded_again(chrome, trial):
    with phone(chrome, trial) as page:
        require_worker(page, trial)
        other = page.context.new_page()
        other.goto(trial.origin + "/")
        eventually(other, "!!document.querySelector('#network-banner')")
        began = other.evaluate("performance.timeOrigin")
        page.bring_to_front()
        trial.change_build(2)
        look_again(page)
        page.locator("#build-update-banner").wait_for()
        with page.expect_navigation():
            page.locator("#apply-build-update").click()
        eventually(page, "!!window.__snowPwaProbe?.connected")
        eventually(page, "__snowPwaProbe.active()", trial.bundle.release)
        assert other.evaluate("performance.timeOrigin") == began
        assert page.evaluate("__snowPwaProbe.registered()") == 1


def test_an_offer_put_off_stays_away_until_the_next_release(chrome, trial):
    with phone(chrome, trial) as page:
        offer = page.locator("#build-update-banner")
        look_again(page)
        page.wait_for_timeout(300)
        assert offer.is_hidden()
        trial.change_build(3)
        look_again(page)
        offer.wait_for()
        page.get_by_role("button", name="稍后更新").click()
        assert offer.is_hidden()
        look_again(page)
        page.wait_for_timeout(300)
        assert offer.is_hidden()
        trial.change_build(4)
        look_again(page)
        offer.wait_for()


def test_a_part_that_is_gone_after_a_release_asks_for_a_reload(chrome, trial):
    with phone(chrome, trial) as page:
        look_again(page)
        page.wait_for_timeout(300)
        absent = "import('/ui/dom.js').then(dom => dom.loadOptionalModule('/ui/renamed-part.js')).catch(() => 0)"
        # The same release: a bad connection, not an update.
        with page.expect_response("**/pwa/version.json"):
            page.evaluate(absent)
        page.wait_for_timeout(300)
        assert page.locator("#build-update-banner").is_hidden()
        trial.change_build(5)
        page.evaluate(absent)
        page.locator("#build-update-banner").wait_for()
        assert "刷新后才能打开" in page.locator("#build-update-copy").inner_text()


def test_a_release_without_a_worker_leaves_none_behind(chrome, trial):
    with phone(chrome, trial) as page:
        require_worker(page, trial)
        trial.change_build(6, worker=False)
        try:
            page.reload()
            eventually(page, "__snowPwaProbe?.state", "unavailable")
            eventually(page, "__snowPwaProbe.registered()", 0)
            assert page.evaluate("__projectSnowTest.host.state.characters.length") == 22
        finally:
            trial.change_build(7)


@pytest.mark.parametrize("standalone", [False, True])
def test_the_way_to_the_home_screen_is_offered_only_in_a_browser(chrome, trial, standalone):
    with phone(chrome, trial, standalone=standalone) as page:
        page.evaluate("__projectSnowTest.host.go('page', 'me')")
        page.get_by_role("button", name="账号与记录").first.wait_for()
        entry = page.get_by_role("button", name="添加到主屏幕")
        if standalone or not page.evaluate("isSecureContext"):
            assert entry.count() == 0
            return
        entry.click()
        guide = page.locator("dialog.install-guide[open]")
        assert guide.locator(".step-list li").count() == 3
        guide.get_by_role("radio", name="iPhone、iPad").click()
        assert "作为网页 App 打开" in guide.inner_text() and "这个浏览器里的记录不会跟过去" in guide.inner_text()
        assert reachable(page, "dialog.install-guide .btn.primary") == []
        guide.get_by_role("button", name="检查记录").click()
        guide.wait_for(state="detached")
        assert page.locator(".pbody h1").inner_text() == "账号与记录"


def test_guest_on_home_does_not_fetch_private_feed(chrome, trial):
    with phone(chrome, trial) as page:
        eventually(page, """() => {
            const h=__projectSnowTest.host, c=h.state.config;
            return (!c.heim_circle?.enabled && !c.world_circle?.enabled) || !!h.circleHome;
        }""")
        assert page.evaluate("!__projectSnowTest.host.state.account?.signed_in")
        page.wait_for_timeout(350)
        assert page.evaluate("""() => performance.getEntriesByType('resource').every(r=>
          !/\\/public\\/v2\\/(heim|world)\\/feed/.test(r.name))""")
        assert not page.context.cookies(trial.origin)
