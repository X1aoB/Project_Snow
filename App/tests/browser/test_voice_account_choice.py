"""Two independent profiles. Admin voices, identities and waveforms are all fixtures."""
from playwright.sync_api import expect

from tests.browser.site import FENNI, LIFU
from tests.browser.test_account import SYNC, fill_in, register
from tests.test_private_voices import put_shelf
from tests.test_voice_draw import FakeBailian


def owner(device, site, monkeypatch):
    vendor = FakeBailian()
    monkeypatch.setattr(site.app.state, "voice_sockets", vendor.socket)
    name = register(device)
    device.run(SYNC)
    store = site.app.state.account_gate.accounts
    store.appoint(name + "@example.test")
    with store._begin() as db:
        uid = store._identity(db, "email", name + "@example.test")["account_id"]
    put_shelf(store, uid, LIFU, FENNI)
    device.run("await host.loadAccount()")
    device.until("return !!host.state.account?.private_voice && !!window.projectSnowVoice")
    return name, vendor


def switch(device, expected):
    device.run("host.go('page','voices')")
    button = device.page.get_by_role("switch", name="自动合成语音")
    expect(button).to_have_attribute("aria-checked", str(expected).lower())
    with device.page.expect_response("**/public/v2/account/voice-auto") as change:
        button.click()
    assert change.value.ok
    expect(button).to_have_attribute("aria-checked", str(not expected).lower())


def test_cross_device_disable_blocks_stale_automatic_purchase_but_not_later_reenable(visitor, site, monkeypatch):
    desk = visitor()
    name, vendor = owner(desk, site, monkeypatch)
    phone = visitor(phone=True, expected=("409 /public/v2/voices/private/speak",))
    fill_in(phone, name)
    phone.until("return !!host.state.account?.private_voice && !!window.projectSnowVoice && !host.busy()")
    phone.run("await host.openCharacter(value)", FENNI)
    if not phone.run("return host.configured()"):
        phone.connect()
    phone.until("return !host.busy()")
    switch(desk, True)
    # This profile has not resumed, refreshed or pulled cloud records.
    assert phone.run("return window.projectSnowVoice.automatic()")
    phone.page.locator("#toggle-voice-ask").tap()
    with phone.page.expect_response("**/public/v2/voices/private/speak") as attempt:
        phone.say("测试这一次的语音开关")
    assert attempt.value.status == 409 and attempt.value.json()["detail"]["code"] == "voice_automatic_off"
    phone.until("return !host.busy() && !window.projectSnowVoice.automatic()")
    assert not vendor.calls and not phone.page.locator("dialog[open]").count()
    switch(phone, False)
    desk.run("document.dispatchEvent(new Event('visibilitychange'))")
    desk.until("return window.projectSnowVoice.automatic()")
    expect(desk.page.get_by_role("switch", name="自动合成语音")).to_have_attribute("aria-checked", "true")
    assert not vendor.calls


def test_migrate_legacy_off_once_then_follow_another_device(visitor, site, monkeypatch):
    desk = visitor()
    name, vendor = owner(desk, site, monkeypatch)
    desk.run("host.localPreferences.setItem('project-snow-public:voice-auto','off')")
    changes = []
    desk.page.on("request", lambda req: changes.append(1) if req.url.endswith("/account/voice-auto") else None)
    desk.page.reload()
    desk.until("return !!window.projectSnowVoice && host.state.account?.voice_auto?.revision===1")
    assert not desk.run("return window.projectSnowVoice.automatic()")
    phone = visitor(phone=True)
    fill_in(phone, name)
    phone.until("return !!host.state.account?.private_voice && !!window.projectSnowVoice && !host.busy()")
    switch(phone, False)
    desk.page.reload()
    desk.until("return !!window.projectSnowVoice && host.state.account?.voice_auto?.revision===2")
    assert desk.run("return window.projectSnowVoice.automatic()")
    assert len(changes) == 1 and not vendor.calls
