"""Confirm the exact server scope before deleting a chat replica."""

import pytest
from sqlalchemy import text

from tests.browser.test_account import SYNC, register


def account_switch(me):
    me.run("host.go('page','account')")
    control = me.page.get_by_role("switch", name="把聊天记录存到云端")
    control.wait_for()
    return control


@pytest.mark.parametrize("scope", ["chat", "legacy", "stale"])
def test_chat_only_disable_is_explicit_and_never_retries_with_an_empty_scope(visitor, site, scope):
    me = visitor(expected=("403 /public/v2/records/disable",))
    name = register(me)
    me.until("return !host.state.changingAccount && host.state.cloud?.at && !host.state.cloud.working")
    me.run(SYNC)
    # Let the 15-minute confirmation window lapse for this synthetic account.
    session = me.run("return host.state.account.session_id")
    with site.test_database.begin() as db:
        result = db.execute(
            text("UPDATE acct_session SET confirmed_ms=0 WHERE session_id=:s"), {"s": session}
        )
        assert result.rowcount == 1
    timeline = me.run("return host.state.account.records.timeline")
    assert len(timeline) == 12
    if scope == "legacy":
        # A legacy server omits both fields on *every* account refresh, including
        # a late first sync or the handover after proof of identity.
        me.run("""const send=host.v2, legacy=r=>{
            if(r){delete r.chat_only_disable;delete r.timeline;delete r.letter_clear_through;}
        };
        host.v2=async(...args)=>{
            const result=await send(...args);
            if(args[0]==='/account')legacy(result?.records);
            return result;
        };
        legacy(host.state.account.records);""")
    elif scope == "stale":
        me.expected.append("409 /public/v2/records/disable")
    expected = timeline
    requests = []

    def capture(req):
        if req.url.endswith("/public/v2/records/disable"):
            requests.append((req.post_data_json, bool(req.headers.get("x-snow-record-session"))))

    me.page.on("request", capture)
    control = account_switch(me)
    control.click()
    sheet = me.page.get_by_role("dialog", name="关掉云端记录？")
    message = sheet.inner_text()
    assert "仍可能产生费用" in message and "重新上传" in message
    assert ("保留账号收件箱" if scope != "legacy" else "同时删除") in message
    if scope == "stale":
        # Model another device replacing the cloud timeline while the dialog is open.
        timeline = "a" * 12 if timeline != "a" * 12 else "b" * 12
        with site.test_database.begin() as db:
            changed = db.execute(
                text(
                    "UPDATE sync_space SET timeline=:new WHERE timeline=:original AND account_id="
                    "(SELECT account_id FROM acct_session WHERE session_id=:session)"
                ),
                {"original": expected, "new": timeline, "session": session},
            )
            assert changed.rowcount == 1
    sheet.get_by_role("button", name="关掉并删除").click()
    proof = me.page.get_by_role("dialog", name="再确认一次是你")
    proof.get_by_text("邮箱密码").click()
    proof.locator("input[type=password]").fill(f"test-{name}")
    proof.locator("button[type=submit]").click()
    if scope == "stale":
        me.page.locator("#toast").get_by_text("本次未删除", exact=False).wait_for()
        assert me.run("return host.state.account.records.timeline") == timeline
    else:
        me.until("return !host.state.account.records.enabled")
    body = {} if scope == "legacy" else {"scope": "chat", "timeline": expected}
    assert requests == [(body, True), (body, True)]
    assert not site.spent


def test_new_cloud_copy_invalidates_open_dialog_even_before_calling_server(visitor):
    me = visitor()
    register(me)
    me.until("return !host.state.changingAccount && host.state.cloud?.at && !host.state.cloud.working")
    me.run(SYNC)
    requests = []
    me.page.on("request", lambda r: requests.append(1) if r.url.endswith("/records/disable") else None)
    account_switch(me).click()
    sheet = me.page.get_by_role("dialog", name="关掉云端记录？")
    sheet.wait_for()
    me.run("""const r=host.state.account.records;
        host.state.account.records={...r,timeline:r.timeline.startsWith("a")?"b".repeat(12):"a".repeat(12)};""")
    sheet.get_by_role("button", name="关掉并删除").click()
    me.page.locator("#toast").get_by_text("本次未删除", exact=False).wait_for()
    assert not requests and me.run("return host.state.account.records.enabled")
