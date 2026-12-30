"""Read the composited pixels. The original image can still be correct under a filter."""
import io

import pytest
from PIL import Image

from tests.browser.site import LIFU
from tests.browser.test_release_home import synthetic_photos

CHENXING = "98322bd505f4"


def swatch():
    photo = Image.new("RGB", (96, 96), (244, 208, 180))
    photo.paste((31, 47, 74), (0, 48, 96, 96))
    out = io.BytesIO()
    photo.save(out, format="WEBP", lossless=True)
    return out.getvalue()


def verify_paint(target):
    target.scroll_into_view_if_needed()
    # A lazy image may be rebound while WebKit resolves decode(). Wait for
    # the displayed source to finish loading, then check actual painted pixels.
    target.locator("img[src]").evaluate("""async image => {
        for (let frame = 0; frame < 180; frame++) {
            if (image.complete && image.naturalWidth && image.currentSrc) {
                const src = image.currentSrc;
                await new Promise(requestAnimationFrame);
                if (image.complete && image.naturalWidth && image.currentSrc === src) return;
            }
            await new Promise(requestAnimationFrame);
        }
        throw Error("contact portrait did not load");
    }""")
    scheme = target.evaluate("el => getComputedStyle(el.querySelector('img')).colorScheme")
    assert set(scheme.split()) == {"only", "light"}
    image = Image.open(io.BytesIO(target.screenshot(caret="initial"))).convert("RGB")
    x, y = image.width // 2, image.height // 2
    light, deep = image.getpixel((x, y - 9)), image.getpixel((x, y + 9))
    assert light[0] > 210 and deep[0] < 65 and light[1] - deep[1] > 125, (light, deep)
    return target.locator("img").evaluate("image => image.currentSrc")


@pytest.mark.parametrize("tone,force,phone", [
    ("dark", False, True), ("light", False, False), ("system", False, True),
    ("light", True, False), ("system", True, True),
])
def test_contact_art_keeps_its_colors_during_selection_and_reuse(visitor, tone, force, phone):
    me = visitor(phone=phone, color_scheme="dark")
    page = me.page
    me.scene_settled()
    synthetic_photos(page)
    body = swatch()
    page.route("**/synthetic-face/*", lambda route: route.fulfill(content_type="image/webp", body=body))
    if force:
        cdp = me.context.new_cdp_session(page)
        cdp.send("Emulation.setAutoDarkModeOverride", {"enabled": True})
    page.evaluate("tone => localStorage.setItem('project-snow-public:tone',tone)", tone)
    page.reload()
    me.scene_settled()
    me.run("host.go('list')")
    rows = page.locator("#character-list")
    contact = rows.locator(f'[data-character="{CHENXING}"]')
    photo = contact.locator(".portrait")
    webkit = me.context.browser.browser_type.name == "webkit"
    if webkit:
        # WebKit Playwright inserts "body {}" to synchronize each snapshot.
        # Keep CSP unchanged. Count that exact blocked rule per screenshot,
        # and fail on any other policy violation or extra injected style.
        page.evaluate("""() => {
            window.captureRules = [];
            new MutationObserver(rows => rows.forEach(row => {
                for (const node of row.addedNodes) {
                    if (node.tagName === 'STYLE') captureRules.push(node.textContent);
                }
            })).observe(document, {subtree: true, childList: true});
        }""")
    before = verify_paint(photo)
    assert contact.get_attribute("aria-current") == "false"
    contact.hover()
    assert verify_paint(photo) == before
    page.mouse.down()
    try:
        assert verify_paint(photo) == before
    finally:
        page.mouse.up()
    me.until("return host.state.selected === value && !host.busy()", CHENXING)
    if not phone:  # The list stays beside the conversation and shows who is open. A phone hides it.
        page.mouse.move(700, 400)
        assert contact.get_attribute("aria-current") == "true"
        assert contact.evaluate("row => getComputedStyle(row).backgroundColor") != "rgba(0, 0, 0, 0)"
        assert verify_paint(photo) == before
        for view, current in (("home", "false"), ("chat", "true"), ("page", "false")):
            me.run("host.go(value)", view)
            assert contact.get_attribute("aria-current") == current, view
        # Someone else, straight from home: the row of the person before must not stay marked.
        me.run(
            "host.go('home'); host.renderCharacters?.(); await wait(60); await host.openCharacter(value)",
            LIFU,
        )
        marked = (
            "return [...document.querySelectorAll('#character-list [aria-current=true]')]"
            ".map(row => row.dataset.character).join()"
        )
        me.until(marked + " === value", LIFU)
        me.run("await host.openCharacter(value)", CHENXING)
        me.until(marked + " === value", CHENXING)
    me.run("host.go('list')")
    assert verify_paint(photo) == before
    search = page.locator("#character-search")
    search.fill("里芙")
    contact.wait_for(state="detached")
    assert verify_paint(rows.locator(f'[data-character="{LIFU}"] .portrait')) != before
    search.fill("辰星")
    assert verify_paint(photo) == before
    assert contact.get_attribute("aria-current") == ("false" if phone else "true")
    if webkit:
        snapshots = 6 if phone else 7
        assert page.evaluate("captureRules") == ["body {}"] * snapshots
        driver = "policy style-src-elem inline  5"
        me.until("await new Promise(requestAnimationFrame); return true")
        assert [message for message in me.errors if message.startswith("policy ")] == [driver] * snapshots
        me.expected.append(driver)
