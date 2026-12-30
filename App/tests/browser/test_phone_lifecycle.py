"""Native app events on the real page, with all requests fulfilled by the synthetic site."""
import json
from inspect import signature
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest

from tests.browser.site import FENNI, LIFU, MIYA
from tests.browser.test_groups import start_group
from tests.browser.test_invitation_wake import connected

APP = "https://snow.xiaob.dev"
PHONE = """
window.phoneReady = [];
window.phoneScopeSeen = false;
window.SnowNative = {postMessage(payload) {
  const {op, args} = JSON.parse(payload);
  if (op === "phoneScope") phoneScopeSeen = true;
  if (op === "ready") phoneReady.push({
    displayed: !!document.querySelector("#home-surface .welcome .xiaoji")?.offsetWidth
      && !document.querySelector("#home-surface .loader"),
    args, beforeLoad: document.readyState !== "complete",
  });
}};
window.SnowPhone = {
  pause() { dispatchEvent(new Event("snow:pause")); },
  resume() { dispatchEvent(new Event("snow:resume")); },
};
"""

# The normal loopback-only test handle is absent on the emulated release origin.
# Add observations at the end of the served module without rewriting any checks.
OBSERVE = """
window.__projectSnowTest = {host, firstScreenSettled: () => firstScreenSettled,
  async watchReading() {
    const {reading} = await ensureFeatures(), observe = reading.environment;
    window.readingStates = [];
    reading.environment = state => { readingStates.push([state.hidden, state.paused]); observe(state); };
  }
};
"""


@pytest.fixture(name="visitor")
def phone_visitor(visitor):
    pages = []

    def open_one(*args, **options):
        me = visitor(*args, **options)
        pages.append((me, me.site.origin))
        return me

    yield open_one
    for me, loopback in pages:
        # A simulated cold start may have replaced the initial page.
        page = me.page
        # Retire the virtual document before dropping its routes. Otherwise
        # late loads fall through to Visitor's deny rule during Context.close.
        # Keep a real loopback origin for the storage init scripts.
        if not page.is_closed() and not page.url.startswith(loopback + "/"):
            blank = loopback + "/__phone_done__"
            page.route(blank, lambda route: route.fulfill(
                content_type="text/html", body="<!doctype html><title>Done</title>"))
            page.goto(blank, wait_until="load")
            assert page.url == blank
        if not page.is_closed():
            page.unroute_all(behavior="wait")


_ASSET_PATHS = frozenset(entry["public_url"] for entry in json.loads(
    (Path(__file__).resolve().parents[2] / "public_frontend/assets-manifest.json").read_bytes())["assets"])


def phone_loopback(route, origin, resource, query):
    # A cold page reuses the first page's Playwright HTTP connection pool.
    # A reset on an idle socket must not strand an intercepted static import.
    # Retry only a manifest GET once on ECONNRESET. No retries on HTTP errors,
    # timeouts, navigation, APIs, or writes. Older diagnostic drivers lack this option.
    request = route.request
    options = {}
    if (request.method == "GET" and resource in _ASSET_PATHS and not resource.startswith("/public/")
            and "max_retries" in signature(route.fetch).parameters):
        options["max_retries"] = 1
    try:
        return route.fetch(url=origin + resource + ("?" + query if query else ""),
                           headers={**request.headers, "origin": origin, "referer": origin + "/"},
                           max_redirects=0, **options)
    except Exception:
        # Without an answer the page would wait for this file for ever, and the test with it.
        route.abort()
        raise


def test_phone_proxy_can_only_repeat_a_reset_on_a_known_static_get():
    class Probe:
        def fetch(self, *, url, headers, max_redirects, max_retries=0):
            assert url == origin + path + "?stamp" and max_redirects == 0
            assert headers == {"origin": origin, "referer": origin + "/"}
            return max_retries

    origin = "http://localhost"
    route = Probe()
    for method, path, retries in (
        ("GET", "/ui/interaction.js", 1),
        ("GET", "/shared/brand/xiaoji-icon-64.png", 1),
        ("GET", "/ui/not-in-manifest.js", 0),
        ("GET", "/", 0),
        ("GET", "/public/v2/letters", 0),
        ("POST", "/public/v2/letters", 0),
        ("POST", "/app.js", 0),
    ):
        route.request = SimpleNamespace(method=method, headers={})
        assert phone_loopback(route, origin, path, "stamp") == retries


def test_phone_proxy_answers_a_request_it_could_not_fetch():
    class Reset:
        request, answers = SimpleNamespace(method="GET", headers={}), []

        def fetch(self, **_):
            raise ConnectionResetError("reset")

        def abort(self):
            self.answers.append("refused")

    with pytest.raises(ConnectionResetError):
        phone_loopback(Reset(), "http://localhost", "/ui/interaction.js", "")
    assert Reset.answers == ["refused"]


def app(visitor, *, path="/", origin=APP, hold=None, bridge=PHONE, letters=False):
    me = visitor(phone=True, reduced_motion="no-preference", letters=letters)
    page = me.page
    page.add_init_script(bridge)

    def serve(route):
        target = urlsplit(route.request.url)
        resource = "/" if target.path == path else target.path
        # Hold the first load only. Returning home can request this icon again
        # after the test has released it. A second unanswered route would
        # prevent unroute_all(behavior="wait") from ever finishing.
        if hold is not None and not hold and resource == "/shared/brand/xiaoji-icon-64.png":
            hold.append(route)
            return
        response = phone_loopback(route, me.site.origin, resource, target.query)
        if resource == "/app.js":
            route.fulfill(response=response, body=response.text() + OBSERVE)
        else:
            route.fulfill(response=response)

    # Visitor blocks every external request. This rule only serves loopback fixtures.
    page.route(origin + "/**", serve)
    page.goto(origin + path + "#home", wait_until="domcontentloaded")
    me.started()
    return me


def test_phone_reads_the_release_once_and_only_displays_the_semantic_version(visitor, site):
    me = app(visitor)
    me.scene_settled()
    page = me.page
    me.until("return window.phoneScopeSeen && phoneReady.length")
    page.route("**/public/v1/build-info*", lambda route: route.fulfill(
        json={"app_version": "2.1.0", "revision": "deadbeef" * 5}))
    page.locator("#home-surface .today-card.update").click()
    page.locator(".pbody .release-note[open]").wait_for()
    assert "2.1.0 · 基地里的新鲜事" in page.locator(".release-note[open]").inner_text()
    assert "2.0.0 · 小吉终端正式发布" in page.locator(".pbody").text_content()
    assert page.locator(".release-note[open]").count() == 1
    assert page.locator(".pbody .sr").filter(has_text="版本").locator("small").inner_text() == "2.1.0"
    assert "deadbeef" not in page.locator(".pbody").text_content()
    me.run("host.go('home'); SnowPhone.pause(); SnowPhone.resume()")
    page.locator("#home-surface .xiaoji").wait_for()
    page.reload()
    me.started()
    me.until("return host.state.birthdayCalendar?.length === 22")
    assert not me.run("return !!host.state.update")
    assert not site.spent


def test_ready_after_first_view_without_waiting_for_images(visitor):
    held = []
    try:
        me = app(visitor, hold=held)
        me.until("return window.phoneScopeSeen")
        me.page.locator("#home-surface .xiaoji").wait_for()
        assert held
        me.until("return phoneReady.length", seconds=2)
        assert me.run("return phoneReady") == [{"displayed": True, "args": {}, "beforeLoad": True}]
    finally:
        for route in held:
            route.fulfill(status=204)
    me.scene_settled()
    me.run("host.go('list'); host.go('home'); dispatchEvent(new Event('snow:phone-sync')); await wait(100)")
    assert me.run("return phoneReady.length") == 1
    assert len(held) == 1


@pytest.mark.parametrize("group", [False, True])
def test_native_pause_persists_pending_draft_before_debounce(visitor, group):
    me = app(visitor, path="/index.html")
    me.scene_settled()
    if group:
        start_group(me, LIFU, MIYA)
    else:
        me.run("await host.openCharacter(value)", LIFU)
    field = ".group-composer textarea[aria-label]" if group else "#message-input"
    me.page.locator(field).first.wait_for()
    me.run("""
      const later = window.setTimeout, put = IDBObjectStore.prototype.put;
      window.commits = [];
      // Hold only the normal draft debounce. An independent save has to commit.
      window.setTimeout = (fn, ms, ...rest) => later(fn, [220, 400].includes(ms) ? 60000 : ms, ...rest);
      IDBObjectStore.prototype.put = function(row, ...rest) {
        if ((this.name === "app_state" && row.key === "drafts" && Object.values(row.values).includes("draft-check"))
          || (this.name === "groups" && row.drafts?.text?.text === "draft-check"))
          this.transaction.addEventListener("complete", () => {
            commits.push(this.name);
            const read = this.transaction.db.transaction(this.name).objectStore(this.name).get(row.key || row.groupId);
            read.onsuccess = () => {
              window.stored = this.name === "groups" ? read.result.drafts.text.text === "draft-check"
                : Object.values(read.result.values).includes("draft-check");
            };
          });
        return put.call(this, row, ...rest);
      };
      const input = document.querySelector(value);
      input.value = "draft-check";
      input.dispatchEvent(new Event("input", {bubbles:true}));
      SnowPhone.pause(); SnowPhone.pause();
    """, field)
    me.until("return window.stored", seconds=2)
    assert me.run("return !document.hidden")
    me.run("""
        Object.defineProperty(document, "hidden", {configurable:true, value:true});
        document.dispatchEvent(new Event("visibilitychange"));
        delete document.hidden;
        document.dispatchEvent(new Event("visibilitychange"));
        SnowPhone.resume();
        await wait(150);
    """)
    assert me.run("return commits") == ["groups" if group else "app_state"]
    assert me.run("return !document.hidden")
    assert not me.site.spent


@pytest.mark.parametrize("options", [
    {"origin": "https://wrong.invalid"},
    {"path": "/privacy/"},
    {"bridge": PHONE + "delete window.SnowNative;"},
])
def test_events_require_the_native_application_window(visitor, options):
    me = app(visitor, **options)
    me.scene_settled()
    assert me.run("""
      const root = document.documentElement;
      const prior = root.dataset.time;
      root.dataset.snowTime = prior === "night" ? "dawn" : "night";
      SnowPhone.pause(); SnowPhone.resume();
      await wait(100);
      return !phoneReady.length && root.dataset.time === prior;
    """)


def test_late_shell_sends_ready_once(visitor):
    me = app(visitor, bridge=PHONE + "window.late = SnowPhone; delete window.SnowPhone;")
    me.scene_settled()
    assert me.run("return !phoneReady.length")
    me.run("""window.SnowPhone = late;
        for (let n=0; n<3; n++) dispatchEvent(new Event("snow:phone-sync"));""")
    me.until("return phoneReady.length === 1")
    assert me.run("return phoneReady[0].displayed")


def test_resume_refreshes_reading_time_and_only_the_current_stage(visitor):
    me = app(visitor)
    me.scene_settled()
    me.connect()
    me.page.route("**/modules/character-stage/product.mjs", lambda route: route.fulfill(
        content_type="text/javascript", body="""export async function mountSingleStage(){
          window.mouth = [];
          return {dispose(){}, present(){}, setSpeaking(active){ mouth.push(active); }};
        }"""))
    me.run("""host.state.config.group_chat.features.spine = true;
        host.state.featurePreferences.dynamicPortraits = true;
        document.documentElement.dataset.snowTime = "morning";
        host.syncInterfaceTone();""")
    assert me.run("return host.visitCharacter(value)", FENNI)
    me.page.locator("#arrival-curtain").wait_for(state="hidden")
    me.until("return window.mouth?.length && !host.busy()")
    # A successful arrival can still be revealing its last words after the
    # network is idle. Count resume itself separately from the live case below.
    me.until("""const line = document.querySelector('#stage-speech');
        return host.currentThread().messages.some(m => m.source === 'presence_arrival' && m.status === 'sent')
          && line.textContent.trim() && !line.matches('.is-typing, .is-revealing') && !host.state.typewriter.timer""")
    before = len(me.site.spent)
    me.run("""
        await __projectSnowTest.watchReading();
        window.mouth = [];
        SnowPhone.pause(); SnowPhone.pause();
        document.documentElement.dataset.snowTime = "night";
        // Rendering while paused must not accidentally unpause the reader.
        const shell = document.querySelector("#chat-app");
        shell.classList.add("ui-hidden"); await wait(50);
        shell.classList.remove("ui-hidden"); await wait(50);
    """)
    assert me.run("return readingStates.length && readingStates.every(([hidden, paused]) => hidden && paused)")
    assert me.run("return document.documentElement.dataset.time") == "morning"
    assert me.run("return mouth.length") == 0
    me.run("SnowPhone.resume(); SnowPhone.pause(); SnowPhone.resume(); SnowPhone.resume()")
    me.until("return mouth.length")
    assert me.run("return readingStates.at(-1)") == [False, False]
    assert me.run("return mouth.length") == 1
    assert me.run("return !mouth[0]")
    assert me.run("return document.documentElement.dataset.tone") == "dark"
    assert me.run("return document.querySelector('#stage-time').textContent.trim()") == "· 夜晚"
    me.run("""
        SnowPhone.pause();
        Object.defineProperty(document, "hidden", {configurable:true, value:true});
        SnowPhone.resume();
        await wait(50);
    """)
    assert me.run("return readingStates.at(-1)") == [True, True]
    me.run("""
        delete document.hidden;
        document.dispatchEvent(new Event("visibilitychange"));
        host.go("home");
        await wait(150);
    """)
    assert me.run("return mouth.length") == 1
    assert len(me.site.spent) == before


def test_suspended_stage_follows_only_the_current_live_line_after_wake(visitor):
    me = app(visitor)
    me.scene_settled()
    me.connect()
    me.page.route("**/modules/character-stage/product.mjs", lambda route: route.fulfill(
        content_type="text/javascript", body="""window.stages = [];
        export async function mountSingleStage(host, {characterId}) {
          const slot = {characterId, calls: [], disposed: false};
          stages.push(slot);
          return { dispose(){ slot.disposed = true; }, present(v){ slot.id = v.requestId; },
                   setSpeaking(active){ slot.calls.push(active); } };
        }"""))
    me.run("""host.state.config.group_chat.features.spine = true;
        host.state.featurePreferences.dynamicPortraits = true;
        window.painted = () => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))""")

    def enter(actor):
        assert me.run("return host.visitCharacter(value)", actor)
        me.page.locator("#arrival-curtain").wait_for(state="hidden")
        me.until("""return !host.busy() && window.stages?.at(-1)?.characterId === value &&
            host.currentThread().messages.some(m => m.source === 'presence_arrival' && m.requestId === stages.at(-1).id)
            && !document.querySelector('#stage-speech').matches('.is-typing, .is-revealing')""", actor)

    enter(FENNI)
    before = len(me.site.spent)
    assert me.run("""const slot = stages.at(-1), speech = document.querySelector('#stage-speech');
        window.firstStage = slot;
        host.setMouth(slot.id, false);
        window.start = slot.calls.length;
        SnowPhone.pause();
        host.setMouth(slot.id, true);
        for (let i = 0; i < 4; ++i) {
          speech.classList.toggle('is-revealing');
          await Promise.resolve();
        }
        await painted();
        return slot.calls.length === start""")
    assert me.run("""SnowPhone.resume(); SnowPhone.pause(); SnowPhone.resume(); SnowPhone.resume();
        const speech = document.querySelector('#stage-speech');
        speech.classList.remove('is-typing');
        await painted();
        host.setMouth(firstStage.id, true);
        speech.classList.remove('is-typing');
        await painted();
        return firstStage.calls.slice(start)""") == [True]
    assert me.run("""host.setMouth(firstStage.id, false);
        host.setMouth(firstStage.id, false);
        return firstStage.calls.slice(start)""") == [True, False]
    assert me.run("""SnowPhone.pause(); host.setMouth(firstStage.id, true);
        SnowPhone.resume(); host.go('home'); await painted();
        return firstStage.calls.slice(start)""") == [True, False]
    assert len(me.site.spent) == before
    enter(LIFU)
    assert me.run("""const next = stages.at(-1);
        host.setMouth(next.id, false);
        const count = next.calls.length;
        host.setMouth(firstStage.id, true);
        host.setMouth(next.id, true);
        host.setMouth(firstStage.id, false);
        await painted();
        return firstStage.disposed && firstStage.calls.length === start + 2 &&
            next.calls.length === count + 1 && next.calls.at(-1)""")


@pytest.mark.parametrize("kind", ["letter", "group"])
def test_native_pause_holds_due_invitations_until_one_wake(visitor, site, kind):
    me = app(visitor, letters=True)
    connected(me)
    assert me.run("return delete document.hidden && !document.hidden")
    if kind == "group":
        start_group(me, LIFU, MIYA)
        me.run("""const {setWriting, setGroupWriting} = await import("/ui/news.js");
            await setWriting(host, false);
            await setGroupWriting(host, true);
            const {client, selectedId} = host.groups();
            await client.store.updateLocal(selectedId, g => {
                g.createdAt = g.lastMessageAt = new Date(Date.now()-5*3600000).toISOString();
            });
            await client.refresh();
            host.go("home");
            document.activeElement.blur();""")
    assert me.run("""const {writingOn, groupWritingOn} = await import("/ui/news.js");
        return value === "group" ? groupWritingOn(host) : writingOn(host);""", kind)
    assert not site.spent
    me.run("""
        window.hiddenEvents = 0;
        document.addEventListener("visibilitychange", () => ++hiddenEvents);
        SnowPhone.pause();
        window.due = Date.now() - 8*3600000;
        await host.saveFeatureState("letters_visit_v1", {nextAt:due});
        dispatchEvent(new Event("online"));
        dispatchEvent(new Event("focus"));
        await wait(2200);
    """)
    assert me.run("return !hiddenEvents && !document.hidden")
    assert site.count("letter") == site.count("group") == 0
    assert me.run("""return !scheduleReads && (await host.storeGet("app_state", "letters_visit_v1")).nextAt === due""")
    me.run("SnowPhone.resume(); SnowPhone.resume()")
    if kind == "group":
        me.until("""return (await host.groups().client.store.state()).messages.filter(m => m.role === "character").length === 2""")
    else:
        me.until("""return (await host.storeAll("messages")).filter(m => m.source === "letter").length === 1""")
    me.run("SnowPhone.pause(); SnowPhone.resume(); await wait(1700)")
    if kind == "group":
        assert site.count("group") == 2 and not site.count("letter")
        assert me.run("""return !scheduleReads && (await host.storeGet("app_state", "group_proactive_daily_v1")).rounds.length === 1""")
    else:
        assert site.count("letter") == 1 and not site.count("group")
        assert me.run("""return scheduleReads === 1 &&
            (await host.storeGet("app_state", "letters_visit_v1")).nextAt > Date.now() + 29*60000""")


def test_due_reminder_waits_for_resume_and_shows_local_time_once(visitor, site):
    me = app(visitor)
    me.scene_settled()
    # The clock is synthetic and stays away from the service's day boundary.
    assert me.run("""
        const {reminders} = await host.features(), {clock} = await import("/ui/dom.js");
        const now = Date.parse("2026-05-15T12:00:00+08:00");
        Date.now = () => now;
        const item = {character_id:value, rendezvous_id:"life-test", location_id:"test-location",
                      schedule_date:"2026-05-15"};
        host.state.worldPackage = btoa(JSON.stringify({pending_rendezvous:{[value]:item}}));
        await reminders.reconcile({authoritative:true, dayKey:item.schedule_date, items:[item]});
        window.expectedTime = clock(now + 400);
        const saved = await reminders.set({characterId:value, rendezvousId:item.rendezvous_id, remindAt:now+400});
        window.dueCount = 0;
        host.on("reminder-due", () => ++dueCount);
        SnowPhone.pause();
        Date.now = () => now + 1000;
        dispatchEvent(new Event("focus"));
        host.emit("world-changed");
        await wait(650);
        return saved.ok && !document.hidden && !dueCount && reminders.active()[0]?.status === "scheduled";
    """, LIFU)
    card = me.page.locator("aside.due")
    assert card.count() == 0
    me.run("SnowPhone.resume(); SnowPhone.resume()")
    card.wait_for()
    me.run("SnowPhone.pause(); SnowPhone.resume(); await wait(400)")
    assert me.run("""return dueCount === 1 && (await host.features()).reminders.active()[0]?.status === "fired" """)
    assert card.count() == 1
    assert card.locator("small").inner_text() == me.run("return expectedTime")
    card.get_by_role("button", name="知道了").click()
    me.until("return !(await host.features()).reminders.active().length")
    assert card.count() == 0
    # Legacy events may still carry epoch milliseconds rather than an ISO string.
    me.run("""host.emit("reminder-due", {reminder:{
        id:"legacy-fixture", characterId:value, remindAt:Date.now()
    }})""", LIFU)
    card.wait_for()
    assert card.locator("small").inner_text() == me.run("return expectedTime")
    card.get_by_role("button", name="知道了").click()
    assert card.count() == 0
    assert not site.spent
