"""Every page and sheet on a computer and on a phone, and the messages that arrive on their own."""
from datetime import UTC, datetime, timedelta

import pytest

from tests.browser.site import LIFU, MIYA
from tests.browser.test_account import SYNC, fill_in, register
from tests.browser.test_groups import start_group

PAGES = ("account", "line", "chat", "view", "voice", "usage", "favorites", "about")
SHEETS = {"connect": "void host.openConnect();", "feedback": "void host.openFeedback();", "together": "void host.openTogether();", "sign in": "const { openLogin } = await import('/ui/login.js'); void openLogin(host, {});",
          "storage": "const { openStorage } = await import('/ui/backup.js'); void openStorage(host);", "terms": "const { openDocument } = await import('/ui/legal.js'); void openDocument('terms');",
          "new group": "void host.groups().composeGroup([]);", "profile": "host.openDrawer('info-panel');"}
# Test helper only. Chromium 91 predates checkVisibility. Inspect its actual
# layout boxes without installing a test polyfill into the page under test.
SEEN = """const seen = node => {
  if (node.closest('[inert]')) return false;
  if (typeof node.checkVisibility === 'function') return node.checkVisibility({visibilityProperty:true});
  if (!node.getClientRects().length || getComputedStyle(node).visibility !== 'visible') return false;
  for (let owner = node.parentElement; owner; owner = owner.parentElement)
    if (getComputedStyle(owner).contentVisibility === 'hidden') return false;
  return true;
};
"""
PROBLEMS = SEEN + """const named = node => (node.getAttribute('aria-label') || node.innerText || node.title || node.placeholder || node.labels?.[0]?.innerText || '').trim();
const wide = [document.scrollingElement, ...document.querySelectorAll('dialog[open], .pbody, .sheet-body, .drawer:not([hidden]), .home')].filter(node => seen(node) && node.scrollWidth > node.clientWidth + 1).map(node => `too wide: ${node.className || node.tagName} ${node.scrollWidth} > ${node.clientWidth}`);
return [...wide, ...[...document.querySelectorAll('button, a[href], input:not([type=hidden]), select, textarea')].filter(node => seen(node) && !named(node)).map(node => `no name: ${node.outerHTML.slice(0, 160)}`)];"""


@pytest.mark.parametrize("phone", [False, True], ids=["computer", "phone"])
def test_every_page_and_sheet_fits_and_names_its_controls(visitor, phone):
    me = visitor(phone=phone)
    register(me)
    start_group(me, LIFU, MIYA)
    problems = {"group": me.run(PROBLEMS)}
    me.run("host.go('home'); await wait(300);")
    problems["home"] = me.run(PROBLEMS)
    me.run("host.go('list'); await wait(200);")
    problems["list"] = me.run(PROBLEMS)
    for name in (*PAGES, *(["me"] if phone else [])):
        me.run("host.go('page', value);", name)
        me.page.locator(".pbody h1").wait_for()
        me.page.wait_for_timeout(250)
        problems[name] = me.run(PROBLEMS)
    me.run("await host.openCharacter(value);", LIFU)
    problems["chat"] = me.run(PROBLEMS)
    for name, code in SHEETS.items():
        me.run(code)
        me.page.wait_for_timeout(500)
        assert me.run("return Boolean(document.querySelector('dialog[open], .drawer:not([hidden])'))"), name
        problems[name] = me.run(PROBLEMS)
        me.run("document.querySelectorAll('dialog[open]').forEach(item => item.close()); host.closeDrawers(); await wait(120);")
    assert {name: found for name, found in problems.items() if found} == {}


@pytest.mark.parametrize("phone", [False, True], ids=["computer", "phone"])
def test_input_cache_details_follow_real_chat_and_survive_reload(visitor, site, monkeypatch, phone):
    async def measured(*args, **kwargs):
        result = await site._chat(*args, **kwargs)
        result["usage"].update(prompt_tokens=100, completion_tokens=20, prompt_cache_hit_tokens=73,
                               prompt_cache_miss_tokens=27)
        return result

    monkeypatch.setattr(site.app.state.chat_service, "chat", measured)
    me = visitor(phone=phone)
    me.scene_settled()
    me.run("await host.openCharacter(value)", LIFU)
    me.connect()
    me.say("合成来信")
    me.page.locator("#timeline").get_by_text("我听见了：合成来信").wait_for()
    me.until("return !host.busy()")
    me.page.reload()
    me.started()
    me.scene_settled()
    me.run("host.go('page','usage')")
    note = me.page.get_by_text("输入缓存命中率 73.0%")
    note.wait_for()
    assert "命中 73 · 未命中 27" in note.inner_text()
    assert note.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    me.page.get_by_role("radio", name="今天", exact=True).click()
    note.wait_for()
    assert site.spent == [("chat", "合成来信")]


def test_a_dialog_gives_the_focus_back(visitor):
    me = visitor()
    me.run("await host.openCharacter(value)", LIFU)
    button = me.page.locator("#open-movement-shortcuts")
    button.focus()
    me.page.keyboard.press("Enter")
    me.page.locator("dialog[open]").wait_for()
    me.page.keyboard.press("Escape")
    me.page.locator("dialog[open]").wait_for(state="detached")
    assert me.run("return document.activeElement.id") == "open-movement-shortcuts"


@pytest.mark.parametrize("phone", [False, True], ids=["computer", "phone"])
def test_change_quiet_period_and_skip_settings(visitor, phone):
    me = visitor(phone=phone, timezone_id="Asia/Tokyo")
    me.scene_settled()
    me.run("host.go('page', 'chat')")
    page = me.page
    skip = page.get_by_role("switch", name="显示「跳过」按钮")
    assert skip.get_attribute("aria-checked") == "false"
    skip.click()
    page.get_by_role("button", name="调整时段").click()
    sheet = page.get_by_role("dialog", name="主动消息免打扰")
    assert sheet.get_by_label("开始时间").input_value() == "00:00"
    assert sheet.get_by_label("结束时间").input_value() == "08:00"
    assert sheet.get_by_label("免打扰时区").input_value() == "local"
    assert me.run(PROBLEMS) == []
    sheet.get_by_label("开始时间").fill("08:00")
    assert sheet.get_by_role("button", name="保存").is_disabled()
    sheet.get_by_label("开始时间").fill("22:45")
    sheet.get_by_label("结束时间").fill("06:15")
    sheet.get_by_label("免打扰时区").select_option("America/New_York")
    assert "持续到第二天" in sheet.inner_text()
    sheet.get_by_role("button", name="保存").click()
    sheet.wait_for(state="detached")
    page.reload()
    me.started()
    assert skip.get_attribute("aria-checked") == "true"
    page.get_by_text("22:45 至 06:15 · 纽约", exact=True).wait_for()
    page.get_by_role("button", name="调整时段").click()
    sheet.get_by_role("switch", name="定时免打扰").click()
    assert sheet.get_by_label("结束时间").is_disabled()
    sheet.get_by_role("button", name="保存").click()
    me.until("return host.state.featurePreferences?.viewPreferences?.quietHours?.enabled === false")


def test_invitation_is_shared_by_account_and_checks_quiet_before_connecting(visitor, site, monkeypatch):
    first = visitor(letters=True, timezone_id="America/New_York")
    second = visitor(letters=True, phone=True, timezone_id="Asia/Shanghai")
    name = register(first)
    # One account-hosted route, opened once. Replacing it on each device would revoke the first handle.
    first.run(SYNC)
    first.connect()
    first.until("return host.configured() && !!host.state.account?.line")
    fill_in(second, name)
    second.until("return host.state.account?.signed_in && !!host.state.cloud?.at")
    # Share one instant with the synthetic cooldown store. Keep the signed
    # site day and credentials current, even on a delayed scheduled runner.
    now = datetime.now(UTC)
    monkeypatch.setattr("backend.snow_app.proactive_store._now", lambda: now)
    for device in (first, second):
        device.scene_settled()
        if not device.run("return host.configured()"):
            device.connect()
        device.until("return host.configured() && !host.busy() && !host.state.staleProactiveWorld")
        device.page.clock.set_fixed_time(now)
        # One overdue slot per device. Turning off quiet hours can wake the
        # regular scheduler, so never overwrite a deadline it has just claimed.
        assert device.run("""const stamp=h=>String((h+24)%24).padStart(2,'0')+':00', hour=new Date().getHours();
          await host.saveUiPreferences({viewPreferences:{quietHours:{enabled:true,start:stamp(hour-1),end:stamp(hour+1),timeZone:'local'}}},true);
          const { letters }=await import('/ui/news.js');
          const { proactive }=await host.features();
          window.scheduleReads=0;
          const v2=host.v2;
          host.v2=(url,...args)=>{if(url==='/proactive/schedule')++window.scheduleReads;return v2(url,...args);};
          window.invite=()=>letters(host,proactive);
          window.nextDelay=async()=>(await host.storeGet('app_state','letters_visit_v1')).nextAt-Date.now();
          await host.saveFeatureState('letters_visit_v1',{nextAt:Date.now()-1});
          await invite();
          return await nextDelay();""") == -1
        assert device.run("return window.scheduleReads") == 0
    assert site.count("letter") == 0
    for device in (first, second):
        device.run("""await host.saveUiPreferences({viewPreferences:{quietHours:{enabled:false}}},true);
            await invite();""")
        device.until("return window.scheduleReads === 1 && await nextDelay() > 29 * 60000")
        assert device.run("return window.scheduleReads") == 1
        assert site.count("letter") == 1
    assert first.run("return (await host.v2('/proactive/schedule')).recent") == second.run("return (await host.v2('/proactive/schedule')).recent")


def test_up_to_three_people_write_on_their_own_and_nobody_once_it_is_switched_off(visitor, site, monkeypatch):
    now = datetime.now(UTC)
    monkeypatch.setattr("backend.snow_app.proactive_store._now", lambda: now)
    me = visitor(letters=True, expected=("429 /public/v2/letters",))
    # Refreshing as soon as an unread badge appears must not lose that badge.
    # Observe the real IndexedDB transactions, without delaying any writes.
    me.run("""const put = IDBObjectStore.prototype.put, saved = new WeakMap();
        window.letterCommits = [];
        IDBObjectStore.prototype.put = function(value, ...args) {
            const tx = this.transaction;
            if (this.name === 'app_state' && value.key === 'ui_preferences')
                saved.set(tx, value.unread);
            if (this.name === 'messages' && value.source === 'letter') {
                const id = value.characterId;
                tx.addEventListener('complete', () => window.letterCommits.push(saved.get(tx)?.[id] || 0));
            }
            return put.call(this, value, ...args);
        };""")
    me.scene_settled()
    me.run("await host.saveUiPreferences({viewPreferences:{quietHours:{enabled:false}}},true)")
    me.connect()
    me.until("return host.configured() && !host.busy()")
    arrived = "return host.state.characters.filter(item => host.unread(item.character_id)).length"
    # Advance only the invitation clocks, never the credential or the world's signed date.
    due = """const {letters}=await import('/ui/news.js');
        const {proactive}=await host.features();
        await host.saveFeatureState("letters_visit_v1",{nextAt:Date.now()-1});
        await letters(host,proactive);
        return (await host.storeGet('app_state','letters_visit_v1')).nextAt-Date.now()"""
    me.until("return (await host.storeGet('app_state','letters_visit_v1'))?.nextAt > Date.now()")
    assert me.run(arrived) == 0
    for turn in range(3):
        if turn:
            assert me.run(due) > 29 * 60000  # A second online device sees the shared slot is still taken.
            assert site.count("letter") == turn
            now += timedelta(minutes=31)
        assert me.run(due) > 30 * 60000
        assert me.until(f"const count = await (async () => {{ {arrived} }})(); return count === {turn+1} && count;") == turn + 1
    now += timedelta(minutes=31)
    assert me.run(due) > 26 * 60000
    assert site.count("letter") == 3
    assert me.run("return window.letterCommits") == [1, 1, 1]
    # Control only the home card. Do not move the signed day, credential or message clocks.
    me.until("return host.state.birthdayCalendar?.length === 22")
    me.run("host.state.birthdaysToday = []; host.go('home'); host.renderHome()")
    # The home lists all three, without showing their messages one after another: the first in 「此刻」, the others as faces.
    me.until("return [...document.querySelectorAll('#home-surface button')].filter(button => button.offsetParent && "
             "/回复/.test(button.getAttribute('aria-label') || button.textContent)).length === 3")
    assert me.page.locator("#home-surface .news, #home-surface .feed").count() == 0
    # When one sender is today's birthday, her wish replaces just her reply shortcut.
    sender = me.run("""const sender = host.state.characters.find(c => host.unread(c.character_id));
        host.state.birthdaysToday = [sender]; host.renderHome(); return sender.character_id""")
    hero = me.page.locator(f'.spotlight[data-snow-character="{sender}"]')
    hero.get_by_role("button", name="说生日快乐", exact=True).wait_for()
    assert me.page.locator("#home-surface .waiting-list .chip-face:visible").count() == 2
    assert me.run(arrived) == 3
    me.page.reload()
    me.started()
    me.page.wait_for_timeout(3000)
    assert site.count("letter") == 3 and me.run(arrived) == 3
    me.run("host.go('list')")
    row = me.page.locator(f'#character-list [data-character="{sender}"]')
    assert row.locator(".badge").inner_text() == "1"
    row.click()
    me.until("""return host.state.selected === value && !host.unread(value)
        && host.currentThread().messages.some(m => m.source === 'letter')""", sender)
    assert me.run(arrived) == 2 and site.count("letter") == 3

    other = visitor(letters=True)
    other.scene_settled()
    # Reproduce a user turning letters off before deferred features finish loading.
    module = "**/modules/snow-feature-runtime.js"
    other.page.route(module, lambda route: route.fulfill(content_type="text/javascript", body="""
        export {installFeatureRuntime} from '/modules/snow-feature-runtime.js?implementation';
        await new Promise(resolve => { window.resumeFeatures=resolve; });
    """))
    other.page.reload(wait_until="domcontentloaded")
    other.until("return typeof window.resumeFeatures==='function'")
    other.run("host.go('page', 'chat')")
    switch = other.page.get_by_role("switch", name="她们主动发消息")
    switch.click()
    try:
        other.run("""const {showPage}=await import('/ui/pages.js');
            await showPage(host,document.getElementById('page-surface'),'chat');""")
        assert switch.get_attribute("aria-busy") == "true"
        assert switch.get_attribute("aria-checked") == "false"
    finally:
        other.run("window.resumeFeatures()")
        other.page.unroute(module)
    other.page.locator("[role=switch][aria-label='她们主动发消息'][aria-checked=false]:not([aria-busy])").wait_for()
    other.scene_settled()
    other.page.reload()
    other.started()
    other.page.locator("[role=switch][aria-label='她们主动发消息'][aria-checked=false]").wait_for()
    other.connect()
    other.run("await host.saveUiPreferences({viewPreferences:{quietHours:{enabled:false}}},true)")
    assert other.run(due) <= 0
    other.page.wait_for_timeout(500)
    assert site.count("letter") == 3 and other.run(arrived) == 0
