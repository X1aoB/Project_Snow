"""Every page and sheet on a computer and on a phone, and the messages that arrive on their own."""
import pytest

from tests.browser.site import LIFU, MIYA
from tests.browser.test_account import register
from tests.browser.test_groups import start_group

PAGES = ("account", "line", "chat", "view", "voice", "usage", "favorites", "about")
SHEETS = {"connect": "void host.openConnect();", "feedback": "void host.openFeedback();", "together": "void host.openTogether();", "sign in": "const { openLogin } = await import('/ui/login.js'); void openLogin(host, {});",
          "storage": "const { openStorage } = await import('/ui/backup.js'); void openStorage(host);", "terms": "const { openDocument } = await import('/ui/legal.js'); void openDocument('terms');",
          "new group": "void host.groups().composeGroup([]);", "profile": "host.openDrawer('info-panel');"}
PROBLEMS = """const seen = node => node.checkVisibility({ visibilityProperty: true }) && !node.closest('[inert]'), named = node => (node.getAttribute('aria-label') || node.innerText || node.title || node.placeholder || node.labels?.[0]?.innerText || '').trim();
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


def test_up_to_three_people_write_on_their_own_and_nobody_once_it_is_switched_off(visitor, site):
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
    me.connect()
    arrived = "return host.state.characters.filter(item => host.unread(item.character_id)).length"
    assert me.until(f"const count = await (async () => {{ {arrived} }})(); return count === 3 && count;", seconds=25) == 3
    assert site.count("letter") == 3
    assert me.run("return window.letterCommits") == [1, 1, 1]
    me.run("host.go('home')")
    # The home lists all three, without showing their messages one after another: the first in 「此刻」, the others as faces.
    me.until("return [...document.querySelectorAll('#home-surface button')].filter(button => button.offsetParent && "
             "/回复/.test(button.getAttribute('aria-label') || button.textContent)).length === 3")
    assert me.page.locator("#home-surface .news, #home-surface .feed").count() == 0
    me.page.reload()
    me.started()
    me.page.wait_for_timeout(3000)
    assert site.count("letter") == 3 and me.run(arrived) == 3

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
    other.page.wait_for_timeout(3000)
    assert site.count("letter") == 3 and other.run(arrived) == 0
