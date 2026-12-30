"""Check the iOS help routes with a loopback site, no provider calls or external navigation."""
import pytest

from tests.browser.site import FENNI
from tests.browser.test_ios_voice_resume import PORT
from tests.browser.test_phone_lifecycle import app, phone_visitor  # noqa: F401
from tests.browser.test_preview_voices import running_site, voices  # noqa: F401


def handset(visitor):
    me = app(visitor, bridge=PORT)
    me.scene_settled()
    me.page.set_viewport_size({"width": 320, "height": 704})
    return me


@pytest.mark.parametrize("voice", [False, True], ids=["chat", "voice"])
def test_ios_key_instructions_keep_unsaved_form_and_do_not_open_another_window(visitor, site, voice):
    me = handset(visitor)
    p = me.page
    if voice:
        panel = voices(me)
        panel.get_by_role("button", name="在哪找百炼 Key").click()
        p.get_by_role("button", name="返回填写").click()
        panel.get_by_role("button", name="填写", exact=True).click()
    else:
        me.run("void host.openConnect({provider:'deepseek'})")
    draft = p.locator("dialog[open]").first
    key = draft.locator("input[type=password]")
    key.fill("unsaved-test-input")
    if voice:
        draft.locator("select").select_option("tab")
    draft.get_by_role("button", name="在哪找百炼 Key" if voice else "在哪找 Key").tap()
    helpbox = p.get_by_role("dialog", name="找到已有的 API Key")
    helpbox.wait_for()
    assert "unsaved-test-input" not in helpbox.inner_text()
    expected = "北京地域" if voice else "DeepSeek"
    assert expected in helpbox.inner_text()
    assert not helpbox.locator("a").count()
    assert not draft.locator("a[target='_blank']").count()
    assert helpbox.evaluate("el=>el.scrollWidth<=el.clientWidth+1")
    helpbox.get_by_role("button", name="返回填写").tap()
    assert key.input_value() == "unsaved-test-input" and key.get_attribute("type") == "password"
    if voice:
        assert draft.locator("select").input_value() == "tab"
    assert len(p.context.pages) == 1 and not site.spent


def test_ios_explains_quota_in_place_without_submitting_again(visitor, site):
    me = handset(visitor)
    me.connect()
    p = me.page
    me.run("await host.openCharacter(value)", FENNI)
    sent = []

    def quota(route):
        sent.append(True)
        route.fulfill(status=429, json={"detail": {"code": "provider_quota_exhausted"}})

    me.expected.append("429 /public/v2/chat/stream")
    p.route("**/public/v2/chat/stream", quota)
    me.say("今晚见")
    fix = p.get_by_role("button", name="查看额度说明")
    fix.wait_for(timeout=5500)
    p.locator("#message-input").fill("未发出的草稿")
    fix.click()
    p.get_by_role("dialog", name="检查线路额度").get_by_role("button", name="返回对话").tap()
    assert p.locator("#message-input").input_value() == "未发出的草稿"
    assert not p.locator("#timeline a[target='_blank']").count()
    assert len(p.context.pages) == 1 and len(sent) == 1 and not site.spent
    assert me.errors.count("429 /public/v2/chat/stream") == 1
