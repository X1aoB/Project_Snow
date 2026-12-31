"""Upgrade a saved 2.0 line through the real phone UI with no worker or provider."""
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import text

from backend.snow_app.accounts import hosted_letters
from backend.snow_app.accounts.store import AccountStore
from backend.snow_app.heim_circle import auto, auto_grants, plan
from tests.browser.site import Site
from tests.browser.test_account import fill_in
from tests.browser.test_circles import Reader
from tests.browser.test_phone_letter_access import settings
from tests.browser.test_phone_letter_worker import BRIDGE
from tests.browser.test_phone_lifecycle import app
from tests.browser.test_phone_lifecycle import phone_visitor as phone_visitor


@pytest.fixture(scope="module")
def running_site(tmp_path_factory):
    with Site(tmp_path_factory.mktemp("hosted-upgrade"), heim_auto_v1=True, heim_auto_worker_v1=True,
              background_letters_enabled=True).running() as instance:
        yield instance


@pytest.mark.parametrize("entry", ["heim", "letters", "apk12", "apk13"])
def test_upgrade_keeps_both_grants_off_until_individual_cost_confirmation(visitor, site, monkeypatch, entry):
    paid = AsyncMock(side_effect=AssertionError("no scheduled generation in this test"))
    monkeypatch.setattr(auto, "simple_completion", paid)
    monkeypatch.setattr(plan, "daily", lambda *a, **kw: [])
    if entry.startswith("apk"):
        features = "SnowPhone.letterWorker = false;"
        if entry == "apk13":
            features += "SnowPhone.accountLetters = true; SnowPhone.localLetterConsent = true;"
        me = app(visitor, bridge=BRIDGE + features, letters=True)
    else:
        me = visitor(phone=True)
    me.scene_settled()
    fill_in(me, "upgrade" + entry, new=True, sync=False)
    me.until("return host.state.account?.signed_in && !host.state.changingAccount && !!host.background")
    me.connect()
    me.until("return host.configured() && host.state.account?.line?.credential === host.state.credential")
    me.run("window.savedLine = {...host.state.account.line}")
    with site.test_database.begin() as db:
        account = db.execute(text("SELECT account_id FROM acct_session WHERE session_id=:s"),
                             {"s": me.run("return host.state.account.session_id")}).scalar_one()
        assert db.execute(text("""UPDATE acct_consent SET version='2026-12-08'
            WHERE document='key_hosting' AND account_id=:a"""), {"a": account}).rowcount == 1
        if entry == "letters":
            db.execute(text("UPDATE acct_line SET model='' WHERE account_id=:a"), {"a": account})
    # Publish only the two readiness markers in the temporary database.
    store = AccountStore(site.test_database, site.app.state.account_gate.accounts.keys)
    config = site.app.state.heim_auto.settings
    hosted_letters.heartbeat(config, store)
    auto_grants.heartbeat(config, store)
    # Exercise the same refresh as the app. Keep the promise rooted in the
    # WebView while its loopback routes are handled on the test thread.
    me.run("window.upgradeRefresh = host.loadAccount()")
    me.until("return host.state.account?.accepted?.key_hosting === false")
    assert me.run("return (await window.upgradeRefresh)?.signed_in")
    if entry == "heim":
        panel = Reader(me).go("heim").view
    else:
        panel = settings(me)
        if entry == "letters":
            panel.get_by_role("button", name="选择型号", exact=True).click()
            me.page.locator("dialog.model-picker[open] .line-model").first.click()
            me.page.locator("dialog.model-picker[open]").wait_for(state="detached")
            me.until("return host.configured() && !!host.state.account.line.model")
        assert panel.get_by_role("switch", name="后台主动来信").is_disabled()
    review = panel.get_by_role("button", name="确认线路托管", exact=True)
    dialog = me.page.get_by_role("dialog", name="确认当前线路托管？")
    review.click()
    dialog.get_by_role("button", name="暂不确认").click()
    assert not me.run("return (await host.v2('/account')).accepted.key_hosting")
    review.click()
    dialog.get_by_role("button", name="《API Key 托管说明》").click()
    me.page.get_by_role("button", name="知道了", exact=True).click()
    dialog.get_by_role("button", name="同意并确认托管").click()
    me.until("return host.state.account?.accepted?.key_hosting")
    assert me.run("""const line=host.state.account.line;return line.credential===savedLine.credential &&
        line.expires_ms===savedLine.expires_ms && line.model===host.state.model &&
        !(await host.background.refresh(true)).enabled""")
    reader = Reader(me)
    if entry != "heim":
        reader.go("heim")
    reader.hit("开启自动互动")
    background = reader.box.locator(".heim-background input")
    assert not background.is_checked()
    assert not reader.box.locator(".heim-approval input").is_checked()
    assert reader.box.get_by_role("button", name="确认并开启").is_disabled()
    if entry == "heim":
        background.check()
    reader.box.locator(".heim-approval input").check()
    reader.submit("确认并开启")
    reader.view.get_by_text("后台运行" if entry == "heim" else "打开时运行", exact=True).wait_for()
    assert not me.run("return (await host.background.refresh(true)).enabled")
    body = settings(me)
    switch = body.get_by_role("switch", name="后台主动来信", exact=True)
    approvals = []

    def observe(request):
        if request.method == "POST" and request.url.endswith("/letters/background"):
            approvals.append(request.post_data_json.get("replace_phone_ticket"))
    me.page.on("request", observe)
    switch.click()
    me.page.get_by_role("button", name="先不开", exact=True).click()
    assert not me.run("return (await host.background.refresh(true)).enabled")
    assert not approvals
    switch.click()
    me.page.get_by_role("button", name="确认费用并开启", exact=True).click()
    me.until("return host.background.view().enabled && !host.background.view().changing")
    assert approvals == [True if entry == "apk12" else None]
    switch.click()
    me.until("return !host.background.view().enabled && !host.background.view().changing")
    reader.go("heim").hit("关闭自动互动")
    reader.view.get_by_text("未开启", exact=True).wait_for()
    paid.assert_not_awaited()
    assert site.spent == []
