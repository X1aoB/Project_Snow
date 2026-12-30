"""Narrow live composers, including actual voice controls, with synthetic audio only."""
import pytest

from tests.browser.site import FENNI, LIFU
from tests.browser.test_device_navigation import BACK, SHELL
from tests.browser.test_groups import settled, start_group
from tests.browser.test_preview_feedback import preview, shot
from tests.browser.test_preview_voices import choose, running_site  # noqa: F401
from tests.browser.test_surface_welcome import anchor


def fits(field):
    assert field.get_attribute("placeholder") == "发点什么"
    assert field.evaluate("""node => {
        const style = getComputedStyle(node), pen = document.createElement('canvas').getContext('2d');
        pen.font = style.fontSize + ' ' + style.fontFamily;
        const usable = node.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
        return usable + 1 >= pen.measureText(node.placeholder).width
            && node.form.scrollWidth <= node.form.clientWidth + 1;
    }""")


def test_delayed_picture_styles_do_not_squeeze_voice_or_discard_the_draft(visitor):
    me = visitor(phone=True, viewport={"width": 320, "height": 720})
    page = me.page
    page.add_init_script(SHELL)
    preview(me)
    choose(me)
    pending = []
    page.route("**/ui/chat-image*.css*", lambda route: pending.append(route))
    try:
        with page.expect_request("**/ui/chat-image*.css*"):
            me.run("""document.documentElement.style.setProperty("--fs", "1.27");
                await host.openCharacter(value);""", FENNI)
        page.locator("#toggle-voice-ask").click()
        field = page.locator("#message-input")
        assert len(pending) == 1
        fits(field)
        field.fill("测试草稿")
    finally:
        for route in pending:
            route.continue_()
    page.locator("#composer .photo-input").wait_for()
    fits(field)
    assert field.input_value() == "测试草稿"
    assert page.locator("#toggle-voice-ask").get_attribute("aria-pressed") == "true"


@pytest.mark.parametrize("native", [False, True], ids=["web", "app"])
def test_single_group_meeting_and_gathering_fit_with_voice(visitor, native):
    me = visitor(phone=True, viewport={"width": 320, "height": 720})
    page = me.page
    if native:
        page.add_init_script(SHELL)
    preview(me)
    choose(me)
    me.run("host.go('home')")
    page.locator(".welcome .xiaoji").click()
    page.get_by_text("小吉教程", exact=True).click()
    for n, target in enumerate(("line", "visit", "gather", "mic", "user"), 1):
        if n > 1:
            page.get_by_text("下一步", exact=True).click()
        anchor(me, n, "voice-320" if native else None)
        assert page.locator("[data-tour-active]").get_attribute("data-tour") == target
    page.get_by_text("上一步", exact=True).click()
    step = page.locator(".tour-step").inner_text()
    assert "抽一个" in step and "生成和删除音色免费" in step and "按百炼用量计费" in step
    page.keyboard.press("Escape")
    me.run("""host.go("home");
        document.documentElement.style.setProperty("--fs","1.27");
        await host.openCharacter(value);""", FENNI)
    single = page.locator("#message-input")
    page.locator("#toggle-voice-ask").click()
    fits(single)
    if native:
        page.locator("#toast").wait_for(state="hidden")
        shot(me, "composer-single")
    page.set_viewport_size({"width": 1024, "height": 780})
    me.until("return document.querySelector('#message-input').placeholder.includes('语音')")
    page.set_viewport_size({"width": 320, "height": 720})
    me.until("return document.querySelector('#message-input').placeholder === '发点什么'")
    assert me.run("return host.visitCharacter(value)", FENNI)
    page.locator("#arrival-curtain").wait_for(state="hidden")
    me.until("return !host.busy()")
    fits(single)
    if native:
        assert me.run(BACK)
        assert me.run("return location.hash === '#home'")
    start_group(me, FENNI, LIFU)
    field = page.locator(".group-composer .composer-row textarea")
    page.locator(".group-voice").click()
    fits(field)
    if native:
        shot(me, "composer-group")
    # Choose a public gathering location independently of today's solo scene.
    page.locator(".start-gathering").click()
    box = page.locator("dialog[open]")
    place = me.run("return host.movementCatalog().find(item => item.display_name && !item.display_name.includes('房间')).display_name")
    box.get_by_role("radio", name=place, exact=True).click()
    box.locator(".sheet-foot .primary").click()
    page.locator("#chat-app[data-surface='in_person:gathering']").wait_for()
    fits(field)
    settled(me, 2)
    me.until("return !host.busy() && !host.groups().busy")
    if native:
        shot(me, "composer-gathering")
