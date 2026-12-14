"""Browser feedback of 2026-12-10 on the local 2.0.0, each checked in a real browser.

The Spine frame rate and texture size are checked in public_frontend_src/tests (no WebGL here); the 384-pixel
faces in tests/test_public_media.py; the painted backgrounds in tests/test_scene_art.py; the voice page in
tests/browser/test_voice_draw.py, which runs a site with voices.
"""
import re
from itertools import count

from tests.browser.site import LIFU
from tests.browser.test_account import fill_in

NAMES = count(1)
OPEN_LOGIN = "const { openLogin } = await import('/ui/login.js'); void openLogin(host, { mode: value });"
SIGNED_IN = "return host.state.account?.signed_in === true"


def test_nothing_under_your_own_picture_until_you_sign_in(visitor, site):
    me = visitor()
    assert me.page.get_by_text("记录只在这台设备").count() == 0
    assert me.page.locator("#me-note").is_hidden() and me.page.locator("#me-name").inner_text() == "分析员"
    name = f"named{next(NAMES)}"
    fill_in(me, name, new=True, username="小吉的朋友")
    me.until(SIGNED_IN)
    me.until("return document.querySelector('#me-name').textContent === '小吉的朋友' && !document.querySelector('#me-note').hidden")
    me.run("host.go('home')")
    me.until("return document.querySelector('.hello h1')?.textContent.endsWith('，小吉的朋友')")
    me.run("host.setAccount({signed_in:false})")
    me.until("return document.querySelector('.hello h1')?.textContent.endsWith('，分析员')")


def test_the_please_sign_in_bubble_leaves_with_the_pointer(visitor, site):
    me = visitor()
    me.run("void host.openConnect();")
    shown = "return getComputedStyle(document.querySelector('#hosting-hint')).visibility === 'visible'"
    # The box is off until signing in; a tap on it is what asks for the bubble.
    me.page.locator("dialog[open] label.tick.off").click(force=True)
    me.until(shown)
    me.page.mouse.move(4, 4)
    me.until("return getComputedStyle(document.querySelector('#hosting-hint')).visibility === 'hidden'")
    me.page.locator("dialog[open] label.tick.off").hover()
    me.until(shown)  # pointing at it again still explains


def test_more_vendors_open_and_close_again(visitor, site):
    me = visitor()
    me.run("void host.openConnect();")
    sheet = me.page.locator("dialog[open]")
    vendors = sheet.locator(".prov button")
    vendors.first.wait_for()
    closed = vendors.count()
    sheet.get_by_role("button", name=re.compile("^更多")).click()
    assert vendors.count() > closed
    sheet.get_by_role("button", name="收起").click()
    assert vendors.count() == closed and sheet.get_by_role("button", name=re.compile("^更多")).get_attribute("aria-expanded") == "false"


def test_a_blue_button_stays_blue_under_the_pointer(visitor, site):
    me = visitor()
    me.run(OPEN_LOGIN, "register")
    button = me.page.locator("dialog[open] button[type=submit]")
    button.hover()
    me.page.wait_for_timeout(200)
    background, color = button.evaluate("el => { const style = getComputedStyle(el); return [style.backgroundImage, style.color]; }")
    assert "gradient" in background and color == "rgb(255, 255, 255)"


def test_signing_up_takes_an_address_and_a_name_others_may_share(visitor, site):
    first, second = visitor(), visitor()
    taken = f"shared{next(NAMES)}"
    fill_in(first, taken, new=True, username="同名的分析员")
    fill_in(second, f"shared{next(NAMES)}", new=True, username="同名的分析员")
    first.until(SIGNED_IN)
    second.until(SIGNED_IN)
    third = visitor()
    fill_in(third, taken, new=True, username="别人", taken=True)
    sheet = third.page.locator("dialog[open]")
    sheet.get_by_text("这个邮箱已经注册过了").wait_for()
    assert sheet.locator("h2").inner_text() == "登录"  # and its code, not used up, signs in
    sheet.get_by_role("checkbox", name="我已阅读并同意").check()
    sheet.locator("button[type=submit]").click()
    third.until(SIGNED_IN)


def test_a_site_that_cannot_mail_takes_no_sign_ups(visitor, site):
    # 12-10 「需要发邮件」: every address is proved by a code; without mail the page says so and asks nothing.
    me = visitor()
    me.run("host.state.config.accounts.email = false;")
    me.run(OPEN_LOGIN, "register")
    sheet = me.page.locator("dialog[open]")
    sheet.get_by_text("暂时不能注册").wait_for()
    assert sheet.locator("input:visible").count() == 0 and sheet.locator("button[type=submit]").is_hidden()
    sheet.get_by_role("button", name="去登录").click()
    assert sheet.locator("h2").inner_text() == "登录" and sheet.get_by_text("邮箱验证码").count() == 0
    assert sheet.locator("input[type=password]").is_visible()  # an address and its password still sign in


def test_meeting_her_shows_xiaoji_on_the_way(visitor, site):
    me = visitor()
    me.run("await host.openCharacter(value)", LIFU)
    me.connect()
    me.run("await host.visitCharacter(value)", LIFU)
    me.until("return document.querySelector('#chat-app').dataset.channel === 'in_person' && document.querySelector('#arrival-curtain').hidden")
    curtain = me.page.locator("#arrival-curtain")
    assert curtain.locator(".curtain-face img").get_attribute("src") == "/shared/brand/xiaoji-icon-192.png"
    assert curtain.locator(".portrait").count() == 0  # not her picture
    face, picture = me.run("""const curtain = document.querySelector('#arrival-curtain'); curtain.hidden = false;
      const sizes = ['.curtain-face', '.curtain-face img'].map(part => { const box = curtain.querySelector(part).getBoundingClientRect(); return [Math.round(box.width), Math.round(box.height)]; });
      curtain.hidden = true; return sizes;""")
    assert face == picture and face[0] > 40  # the picture fills its circle
