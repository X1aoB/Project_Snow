"""Mobile font scaling must not make voice controls cover the composer."""

from pathlib import Path

import pytest

from tests.browser.site import FENNI, LIFU
from tests.browser.test_groups import start_group
from tests.browser.test_preview_voices import choose, preview, running_site  # noqa: F401

PHONE_CSS = Path(__file__).resolve().parents[2] / "mobile/android/app/src/release/assets/phone.css"

# Measure the actual text runs. A fixed-size span can look fine while its glyphs escape it.
MEASURE = """button => {
  const row = button.closest(".composer-row"), label = button.querySelector(":scope > span");
  const controls = [...row.querySelectorAll(".cbtn, textarea, .csend")]
    .filter(el => el.getClientRects().length);
  const box = button.getBoundingClientRect(), bounds = row.getBoundingClientRect();
  const inside = (r, b) => r.left >= b.left - .5 && r.top >= b.top - .5 &&
    r.right <= b.right + .5 && r.bottom <= b.bottom + .5;
  const nodes = document.createTreeWalker(label, NodeFilter.SHOW_TEXT), lines = [];
  for (let node; node = nodes.nextNode();) {
    const range = document.createRange();
    range.selectNodeContents(node);
    lines.push(...range.getClientRects());
  }
  const icon = button.querySelector(".i").getBoundingClientRect();
  const visible = lines.length ? lines : [icon];
  const rects = controls.map(el => el.getBoundingClientRect());
  return {
    title: label.textContent, pressed: button.getAttribute("aria-pressed"),
    font: parseFloat(getComputedStyle(label).fontSize),
    lines: new Set(lines.map(r => Math.round(r.top))).size,
    clearance: Math.min(...visible.flatMap(r =>
      [r.left - box.left, box.right - r.right, r.top - box.top, box.bottom - r.bottom])),
    fits: visible.every(r => r.width > 0 && r.height > 0 && inside(r, box)),
    reachable: controls.every((el,i) => {
      const r = rects[i];
      return inside(r, bounds) && r.left >= 0 && r.right <= innerWidth && r.bottom <= innerHeight &&
        el.contains(document.elementFromPoint(r.left+r.width/2, r.top+r.height/2));
    }),
    separate: rects.every((a,i) => rects.slice(i+1).every(b =>
      a.right <= b.left || b.right <= a.left || a.bottom <= b.top || b.bottom <= a.top))
  };
}"""


@pytest.mark.parametrize("group", [False, True], ids=["direct", "group"])
def test_mobile_voice_fit(visitor, site, group):
    me = visitor(phone=True)
    page = preview(me)
    css = "/__snow_android/13/phone.css"
    page.route("**" + css, lambda route: route.fulfill(content_type="text/css", body=PHONE_CSS.read_bytes()))
    me.run("document.documentElement.dataset.snowPhone = 'android'")
    page.add_style_tag(url=css)
    choose(me)
    if group:
        start_group(me, LIFU, FENNI)
        form = page.locator(".group-composer")
        button = form.locator(".cbtn.group-voice")
    else:
        me.run("return host.openCharacter(value)", FENNI)
        form = page.locator("#composer")
        button = form.locator(".cbtn#toggle-voice-ask")
    form.locator(".photo-input").wait_for()
    button.wait_for()

    for width in (320, 360, 390):
        page.set_viewport_size({"width": width, "height": 790})
        normal = None
        for scale in (100, 130):
            # Android may scale glyphs independently of the in-app reading preference.
            me.run(
                """const textSize = value === 100 ? "normal" : "larger";
                host.state.featurePreferences.viewPreferences = {textSize};
                host.syncReadingSize();
                document.documentElement.style.webkitTextSizeAdjust = value + "%";
                await document.fonts.ready;
                await new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)));
                """,
                scale,
            )
            for pressed in (False, True):
                result = button.evaluate(MEASURE)
                context = (width, scale, pressed, result)
                assert result["pressed"] == str(pressed).lower(), context
                assert result["title"] == ("已选语音" if pressed and not group else "语音回复"), context
                # Narrow group composers switch to a visible sound icon, retaining aria-pressed.
                assert 1 <= result["lines"] <= 2 or (group and width < 370 and not result["lines"]), context
                assert result["fits"] and result["reachable"] and result["separate"], context
                if not group:
                    # The empty field can scroll to the last placeholder glyph
                    # when Android text scaling wraps it onto a second line.
                    assert form.locator("#message-input").evaluate(
                        """el => !el.value && !!el.placeholder && !el.scrollTop &&
                            el.scrollHeight <= el.clientHeight + 1 && el.scrollWidth <= el.clientWidth + 1"""
                    ), context
                if scale == 100:
                    normal = result["font"]
                else:
                    assert result["font"] > normal, context
                button.tap()
    assert not site.spent
