"""Check the actual group editor with and without the Android shell's wrapping rules."""

import pytest

from tests.browser.site import FENNI, LIFU
from tests.browser.test_groups import settled, start_group
from tests.browser.test_preview_feedback import preview
from tests.browser.test_preview_voices import choose, running_site  # noqa: F401

# Only the external layout contract from Android 9. CI does not require an APK.
PHONE_CSS = """
@media (max-width: 600px) {
  #chat-app .group-composer .composer-row {
    display: flex; align-items: center; gap: 6px; flex-wrap: wrap;
  }
  #chat-app .group-composer .composer-row .cbtn {
    min-width: 38px; min-height: 40px; flex: none; margin: 0;
  }
  #chat-app .group-composer .composer-row .cbtn.wide {
    width: auto; height: auto; padding: 6px 10px; font-size: 13px; white-space: nowrap;
  }
  #chat-app .group-composer .composer-row textarea {
    order: 1; flex: 1 0 calc(100% - 52px); min-width: 0; padding-inline: 12px;
  }
  #chat-app .group-composer .composer-row .csend {
    order: 2; flex: 0 0 44px; width: 44px; height: 44px; min-width: 44px; padding: 0;
  }
  #chat-app .group-composer .csend span { display: none; }
  #chat-app .group-composer .csend .i { display: block; }
}
"""

CHECK = """(row, twoRows) => {
  const field = row.querySelector("textarea"), send = row.querySelector(".csend");
  const tools = [...row.querySelectorAll(".cbtn:not([hidden])")];
  const input = field.getBoundingClientRect(), button = send.getBoundingClientRect();
  const hit = e => {
    const r = e.getBoundingClientRect();
    return e.contains(document.elementFromPoint(r.x+r.width/2, r.y+r.height/2));
  };
  const style = getComputedStyle(field), ctx = document.createElement("canvas").getContext("2d");
  ctx.font = style.fontSize+" "+style.fontFamily;
  const room = field.clientWidth-parseFloat(style.paddingLeft)-parseFloat(style.paddingRight);
  return {
    sameRow: input.right <= button.left &&
      input.top < button.y+button.height/2 && input.bottom > button.y+button.height/2,
    toolRow: tools.every(tool => {
      const r = tool.getBoundingClientRect();
      return twoRows ? r.bottom <= input.top
        : r.right <= input.left && r.top < input.y+input.height/2 && r.bottom > input.y+input.height/2;
    }),
    fits: row.scrollWidth <= row.clientWidth+1 && button.right <= innerWidth && button.bottom <= innerHeight,
    accessible: [field, send, ...tools].every(hit),
    hint: innerWidth > 600 || field.placeholder === "发点什么" &&
      ctx.measureText(field.placeholder).width <= room+1
  };
}"""


# The least and the most crowded row of each layout. The other combinations lie between them.
@pytest.mark.parametrize("android,multiple,pictures", [
    (True, False, False), (True, True, True), (False, True, False), (False, True, True),
], ids=["android-mention", "android-everything", "web-tools", "web-everything"])
def test_group_input_and_send_stay_together(visitor, site, android, multiple, pictures):
    me = visitor(phone=True)
    page = preview(me)
    if android:
        page.route(
            "**/__snow_android/9/phone.css", lambda r: r.fulfill(content_type="text/css", body=PHONE_CSS)
        )
        me.run("document.documentElement.dataset.snowPhone = 'android'")
        page.add_style_tag(url="/__snow_android/9/phone.css")
    if not pictures:
        me.run("host.state.config.image_input.enabled = false")
    if multiple:
        choose(me)
    else:
        me.run("host.state.config.group_chat.features.stickers = false")
    start_group(me, LIFU, FENNI)
    row = page.locator(".group-composer .composer-row")
    field, send = row.locator("textarea"), row.locator(".csend")
    if pictures:
        row.get_by_role("button", name="发送图片").wait_for()
    assert row.locator(".cbtn:visible").count() == (3 if multiple else 1) + int(pictures)
    me.run("""host.state.featurePreferences.viewPreferences = {textSize:"larger"};
        host.syncReadingSize()""")
    sizes = [(320, 700), (360, 800), (412, 915), (600, 820), (601, 820), (844, 390), (1280, 800), (390, 844)]
    if pictures:
        sizes.extend([(421, 815), (470, 820), (471, 820)])
    for width, height in sizes:
        page.set_viewport_size({"width": width, "height": height})
        for draft in ("", "一起看雪"):
            field.fill(draft)
            me.run("await new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))")
            assert send.is_enabled() == bool(draft)
            tool_row = (android and (multiple or pictures) and width <= 600) or (pictures and width <= 470)
            checks = row.evaluate(CHECK, tool_row)
            assert all(checks.values()), (width, bool(draft), checks)
    assert not site.spent
    send.click()
    messages = settled(me, 1)
    assert len([m for m in messages if m["role"] == "user"]) == 1
    assert not field.input_value()
    assert not site.count("voice")
