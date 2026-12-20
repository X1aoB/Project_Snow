"""Browser feedback of 2026-12-09 on the local 2.0.0, each checked in a real browser."""
import time
from itertools import count

from tests.browser.site import FENNI, LIFU
from tests.browser.test_account import fill_in

NAMES = count(1)
OPEN_LOGIN = "const { openLogin } = await import('/ui/login.js'); void openLogin(host, { mode: value });"


def test_the_home_is_no_chat_stream_and_favourites_are_not_a_tab(visitor, site):
    for phone in (False, True):
        me = visitor(phone=phone)
        me.run("host.go('home')")
        spotlight = me.page.locator(".spotlight")
        spotlight.get_by_role("button", name="接通线路").wait_for()  # before a line, she says how to reach her
        me.connect()
        spotlight.get_by_role("button", name="去见她").wait_for()
        assert me.page.locator(".news, .feed, .home .message").count() == 0
        assert me.page.locator(".tabs [data-tab=favorites], #open-favorites").count() == 0
        if phone:
            assert me.page.locator(".tabs [data-tab]").all_inner_texts() == ["首页", "消息", "我的"]


def test_a_gathering_starts_from_the_home_on_one_page(visitor, site):
    me = visitor(phone=True)
    me.run("host.go('home')")
    me.page.locator(".home-tiles").get_by_text("发起小聚").click()
    sheet = me.page.locator("dialog[open]")
    sheet.locator(".place-pills button").first.wait_for()
    assert sheet.locator(".place-cards").count() == 0
    # Only the sheet itself scrolls: no list inside it has a scroll of its own.
    inner = me.run("""return [...document.querySelectorAll('dialog[open] .sheet-body *')].filter(node => {
      const style = getComputedStyle(node); return /(auto|scroll)/.test(style.overflowY + style.overflowX) && node.scrollHeight > node.clientHeight + 1; }).length;""")
    assert inner == 0
    sheet.locator(".place-pills button").nth(1).click()
    assert sheet.locator(".gather-banner b").inner_text() == sheet.locator(".place-pills button").nth(1).inner_text()
    picks = sheet.locator(".pick")
    picks.nth(0).click()
    picks.nth(1).click()
    assert sheet.get_by_role("button", name="开始小聚").is_enabled()


def test_signing_in_and_registering_are_two_pages(visitor, site):
    me = visitor()
    me.run(OPEN_LOGIN, "sign-in")
    sheet = me.page.locator("dialog[open]")
    assert sheet.locator("h2").inner_text() == "登录"
    assert sheet.get_by_text("先不登录").count() == 0 and sheet.get_by_text("不登录也能聊天").count() == 0
    assert sheet.get_by_role("checkbox", name="记住本设备").is_checked()
    sheet.get_by_text("邮箱密码").click()
    sheet.get_by_role("button", name="注册一个").click()
    assert sheet.locator("h2").inner_text() == "注册账号"
    assert not sheet.locator("input[type=password]").count()
    assert sheet.locator("li[aria-current=step]").inner_text().endswith("验证邮箱")
    assert sheet.get_by_role("button", name="获取验证码").is_visible()
    sheet.get_by_role("button", name="去登录").click()
    assert sheet.locator("h2").inner_text() == "登录"


def test_remember_this_device_keeps_the_sign_in_for_thirty_days(visitor, site):
    for remember in (True, False):
        me = visitor()
        fill_in(me, f"device{next(NAMES)}", new=True, remember=remember)
        me.until("return host.state.account?.signed_in === true")
        cookie = next(item for item in me.context.cookies() if item["name"].startswith("snow_session"))
        if remember:
            assert 29 * 86_400 < cookie["expires"] - time.time() <= 30 * 86_400
        else:
            assert cookie["expires"] == -1  # gone with the browser


def test_her_card_shows_who_she_is_and_no_go_together(visitor, site):
    me = visitor()
    me.run("await host.openCharacter(value); host.openDrawer('info-panel');", FENNI)
    card = me.page.locator("#info-panel")
    card.locator(".facts").wait_for()
    facts = dict(zip(card.locator(".facts dt").all_inner_texts(), card.locator(".facts dd").all_inner_texts()))
    assert facts["全名"] == "芬妮·戈尔登" and facts["身高"] == "166cm" and "7月30日" in facts["生日"]
    assert "装甲" not in facts
    assert card.locator(".armory h3").inner_text() == "装甲"
    assert "辉耀" in card.locator(".armor-names li").all_inner_texts()
    assert card.get_by_text("芬妮·戈尔登", exact=True).count() == 1
    assert card.get_by_role("button", name="一起去").count() == 0


def test_meeting_her_lifts_a_curtain_and_the_communicator_can_be_put_away(visitor, site):
    me = visitor()
    me.run("await host.openCharacter(value)", LIFU)
    me.connect()
    me.run("window.curtains = []; new MutationObserver(() => window.curtains.push(document.querySelector('#arrival-curtain').hidden))"
           ".observe(document.querySelector('#arrival-curtain'), { attributes: true, attributeFilter: ['hidden'] });")
    me.run("await host.visitCharacter(value)", LIFU)
    me.until("return document.querySelector('#chat-app').dataset.channel === 'in_person' && document.querySelector('#arrival-curtain').hidden")
    assert me.run("return window.curtains") [:2] == [False, True]  # up on the way, down when she is there
    me.page.locator("#open-communicator").click()
    me.page.locator("#contact-panel").get_by_role("button", name="收起通讯器，回到她身边").click()
    assert me.run("return document.querySelector('#chat-app').dataset.channel") == "in_person"  # still with her
    me.page.locator("#open-communicator").click()
    me.page.locator("#communicator-scrim").click(position={"x": 1200, "y": 400})
    assert not me.run("return document.querySelector('#chat-app').classList.contains('communicator-open')")
    mask = me.run("const art = document.querySelector('#stage-character-art'); const style = getComputedStyle(art); return style.maskImage || style.webkitMaskImage;")
    assert mask == "none"  # The body now extends below the viewport, even with the dialogue hidden.


def test_the_terms_describe_the_voice_that_was_decided(visitor, site):
    me = visitor()
    me.run("const { openDocument } = await import('/ui/legal.js'); void openDocument('terms');")
    text = me.page.locator("dialog[open] .legal").inner_text()
    for clause in ("一、协议的适用", "五、角色声音", "角色声音仅向年满 18 周岁的用户提供", "参考录音", "试听与朗读需要合成语音", "你自己的阿里云百炼账户", "普通文字消息不提供朗读", "记住本设备"):
        assert clause in text, clause
    assert "声音额度" not in text
