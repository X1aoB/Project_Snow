"""One walk through every main screen in the largest type. Words and buttons must stay inside their boxes.

A screen that needs its own check for a cut-off button belongs in SCREENS, not in a new module.
"""
from pathlib import Path

import pytest

from tests.browser.site import FENNI, LIFU, MIYA
from tests.browser.test_preview_feedback import preview, running_site  # noqa: F401

SIZES = {True: [(320, 568), (390, 844), (844, 390)], False: [(900, 700), (1280, 800)]}
SCAN = """
const found = [], box = node => node.getBoundingClientRect(), top = [...document.querySelectorAll('dialog[open]')].at(-1) || document.body;
for (const node of top.querySelectorAll('button, a, input, textarea, select, h1, h2, h3, b, small, p, label, time, span')) {
  const r = box(node), style = getComputedStyle(node);
  const text = (node.innerText || node.value || node.getAttribute('aria-label') || '').trim().slice(0, 24);
  if (!text || r.width < 3 || r.height < 3 || style.visibility === 'hidden' || style.clipPath !== 'none' || node.closest('[inert], [hidden], #toast, svg')) continue;
  let left = 0, right = innerWidth, moves = false;
  for (let up = node.parentElement; up && !moves; up = up.parentElement) {
    const s = getComputedStyle(up), b = box(up);
    // A part that scrolls sideways may be longer than the screen. A name for a reader has no size.
    moves = /auto|scroll/.test(s.overflowX) || s.clipPath !== 'none';
    if (/hidden|clip/.test(s.overflowX)) { left = Math.max(left, b.left); right = Math.min(right, b.right); }
  }
  if (moves) continue;
  const name = `${text} (${node.className || node.tagName})`;
  if (r.right > right + 1.5 || r.left < left - 1.5) found.push('cut off: ' + name);
  else if (node.matches('button, a') && node.scrollWidth > node.clientWidth + 2) found.push('too wide: ' + name);
}
const greeting = document.querySelector('#timeline .greet');
if (greeting && greeting.getClientRects().length && box(greeting).top < box(greeting.parentElement).top - 1) found.push('the greeting starts above its list');
if (document.scrollingElement.scrollWidth > innerWidth + 1) found.push('the page scrolls sideways');
return [...new Set(found)];
"""


@pytest.mark.parametrize("part", ["home", "settings", "talking"])
@pytest.mark.parametrize("phone", [True, False])
def test_every_main_screen_fits_in_the_largest_type(visitor, phone, part):
    me = visitor(phone=phone)
    page, wrong = preview(me), {}
    me.run("host.state.featurePreferences.viewPreferences = {textSize: 'larger'}; host.syncReadingSize();")

    def look(name):
        for width, height in SIZES[phone]:
            page.set_viewport_size({"width": width, "height": height})
            me.run("await wait(90)")
            if found := me.run(SCAN):
                wrong[name, width, height] = found

    if part == "home":
        look("home")
        me.run("host.go('list'); await wait(120)")
        look("list")
        me.run("host.go('home', 'map')")
        page.locator("dialog.map-sheet[open]").wait_for()
        look("map")
    elif part == "settings":
        for name in ("me", "line", "chat", "view", "account", "about", "usage", "favorites"):
            me.run("host.go('page', value); await wait(200)", name)
            look(name)
    else:
        me.run("await host.openCharacter(value)", FENNI)
        look("nothing said yet")
        me.say("今天有点累，陪我坐一会儿吧。")
        me.until("return !host.busy()")
        look("chat")
        me.run("void host.groups().composeGroup(value)", [LIFU, MIYA])
        page.locator("dialog[open] button[type=submit]").wait_for()
        look("new group")
        page.keyboard.press("Escape")
        page.locator("dialog[open]").wait_for(state="detached")
        me.run("void host.groups().composeGroup(value, {gathering: true})", [LIFU, MIYA])
        page.locator("dialog[open] .gather-banner").wait_for()
        look("new gathering")
        assert me.run("""const [photo, banner] = ['.gather-banner .shot', '.gather-banner'].map(name => document.querySelector(name).getBoundingClientRect());
            return photo.height >= banner.height - 1 && photo.width >= banner.width - 1""")
        page.keyboard.press("Escape")
        page.locator("dialog[open]").wait_for(state="detached")
        me.run("void host.groups().composeGroup(value)", [LIFU, MIYA])
        page.locator("dialog[open] button[type=submit]").click()
        page.locator("#chat-app[data-surface='text:text']").wait_for()
        look("group")
        assert me.run("return host.visitCharacter(value)", FENNI)
        page.locator("#arrival-curtain").wait_for(state="hidden")
        look("face to face")
        page.locator("#stage-activities").click()
        sheet = page.locator("dialog.activity-sheet[open]")
        sheet.locator("[data-kind=truth]").click()
        look("activities")
        sheet.get_by_role("button", name="在这里开始").click()
        page.locator(".play-chat-controls textarea").wait_for()
        look("activity")
        written = "return [...document.querySelectorAll('.composer textarea')].filter(box => box.getClientRects().length).map(box => box.id || box.closest('div[class]').className)"
        assert len(me.run(written)) == 1, me.run(written)
    assert not wrong, "\n".join(f"{where}: {found}" for where, found in wrong.items())


UI = Path(__file__).parents[2] / "public_frontend"
PAINT = """
const keys = ['display','position','color','backgroundColor','backgroundImage','opacity','font','letterSpacing','margin','padding','border',
  'borderRadius','boxShadow','filter','transform','textAlign','alignItems','justifyContent','gridTemplateColumns','flex','flexWrap','gap',
  'zIndex','visibility','overflow','textDecorationLine','clipPath','minHeight','maxHeight','maxWidth'], seen = {};
for (const node of document.querySelectorAll('#chat-app *')) {
  if (!node.getClientRects().length || node.closest('svg') && node.tagName !== 'svg') continue;
  const style = getComputedStyle(node), path = [];
  for (let up = node; up.id !== 'chat-app'; up = up.parentElement) path.unshift(up.id || `${up.className.baseVal ?? up.className}:${[...up.parentElement.children].indexOf(up)}`);
  seen[path.join(' > ')] = Object.fromEntries(keys.map(key => [key, style[key]]));
}
return seen;
"""


@pytest.mark.parametrize("phone", [True, False])
def test_a_sheet_that_loads_later_changes_nothing_already_on_the_screen(visitor, phone):
    """Every dialog brings its own sheet and the sheet stays. A one-word class in one of them once turned
    the names in the list grey as soon as the settings had been opened."""
    me = visitor(phone=phone)
    me.scene_settled()
    me.run("await host.openCharacter(value)", FENNI)
    later = ["/" + path.relative_to(UI).as_posix() for path in sorted([*UI.glob("ui/*.css"), *UI.glob("modules/**/*.css")])]
    screens = {"home": "host.go('home')", "list": "host.go('list')", "chat": "host.go('chat')"}

    def paint():
        out = {}
        for name, go in screens.items():
            me.run(go + "; await wait(350)")
            out[name] = me.run(PAINT)
        return out

    before = paint()
    me.run("""for (const href of value) {
        const link = Object.assign(document.createElement('link'), {rel: 'stylesheet', href});
        await new Promise((done, fail) => { link.onload = done; link.onerror = fail; document.head.append(link); });
    }""", later)
    after = paint()
    changed = {f"{screen}: {path}": {key: (old, after[screen][path][key]) for key, old in style.items() if after[screen][path][key] != old}
               for screen, nodes in before.items() for path, style in nodes.items() if style != after[screen].get(path, style)}
    assert not changed, "\n".join(f"{path[-140:]} {what}" for path, what in list(changed.items())[:8])
