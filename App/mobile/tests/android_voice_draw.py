"""Use the mobile UI and the loopback DemoBailian only, with no stored key or live voice."""
import re
from urllib.parse import urlsplit


def public_voice(page, wait, actor):
    from mobile.tests.phone_cloud import register
    from tests.browser.site import KEY

    calls = []
    def collect(request):
        path = urlsplit(request.url).path
        if path.startswith("/public/v2/voices/") and request.method == "POST":
            calls.append(path.removeprefix("/public/v2/voices/").split("/")[0])
    page.on("request", collect)
    register(page, "standalone")
    wait("testUI.host.state.account?.signed_in && !testUI.host.state.changingAccount")
    wait("testUI.host.state.config?.voice_draw?.characters?.length > 0")
    assert page.evaluate("!testUI.host.state.account.private_voice && testUI.host.state.account.account.role !== 'admin'")
    page.locator(".tabs [data-tab=me]").tap()
    page.locator("#page-surface .pbody").get_by_text("角色声音", exact=True).first.tap()
    panel = page.locator(".pbody")
    panel.get_by_role("heading", name="角色声音", exact=True).first.wait_for()
    panel.locator(".cast-grid").wait_for()
    panel.get_by_role("button", name="填写", exact=True).tap()
    dialog = page.locator("dialog[open]")
    assert re.search("扣费|费用|消耗.*额度", dialog.inner_text())
    hosted = dialog.get_by_role("checkbox", name=re.compile("加密存到我的账号"))
    if hosted.count():
        hosted.uncheck()
    dialog.get_by_role("checkbox", name=re.compile("保存后自动合成语音")).uncheck()
    dialog.get_by_label("百炼 API Key").fill(KEY)
    dialog.locator("select").select_option("tab")
    assert not calls
    dialog.get_by_role("button", name="保存", exact=True).tap()
    panel.get_by_text("已经填好", exact=True).wait_for()
    wait("window.projectSnowVoice && !projectSnowVoice.automatic()")
    panel.get_by_label("选择复刻角色").select_option(actor)
    draw = panel.get_by_role("button", name="抽一个", exact=True)
    draw.wait_for()
    assert "draw" not in calls and "speak" not in calls and "preview" not in calls
    draw.tap()
    panel.get_by_role("button", name="就是她了", exact=True).wait_for()
    assert calls.count("draw")==1 and not set(calls).intersection(("private", "speak", "preview"))
    return dict(public_roster=True, ordinary_login=True, settings_button=True, fee_notice=True,
                account_key_storage=False, automatic_speech=False, explicit_draws=1,
                private_voice_calls=0, speech_calls=0, external_provider_calls=0)
