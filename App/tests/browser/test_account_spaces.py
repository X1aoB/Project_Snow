"""One real, isolated site, independent fixtures and no provider or mail traffic."""
import json
from datetime import datetime, timezone

from tests.browser.site import LIFU, MIYA
from tests.browser.test_account import LINES, SYNC, fill_in, register, talk
from tests.browser.test_groups import start_group


def sign_out(me):
    me.run("host.go('page','account')")
    me.page.locator(".pbody .card").get_by_role("button", name="退出", exact=True).click()
    box = me.page.get_by_role("dialog", name="退出登录？")
    assert not box.locator("input[type=checkbox]").is_checked()
    with me.page.expect_event("domcontentloaded"):
        box.get_by_role("button", name="退出", exact=True).click()
    me.started()
    me.until("return host.state.account?.signed_in === false")


def test_two_people_never_share_a_browser_archive_or_credentials(visitor):
    me = visitor(phone=True)
    first = register(me)
    talk(me, LIFU, "合成内容甲")
    start_group(me, LIFU, MIYA)
    me.run("host.localPreferences.setItem('project-snow-public:voice-takes', 'only-first')")
    me.run(SYNC)
    assert len(me.run(LINES, LIFU)) == 2
    sign_out(me)
    empty = """return !(await host.messagesOf(value)).length && !host.groups().rows().length
      && !host.localPreferences.getItem('project-snow-public:voice-takes') && !host.configured()"""
    assert me.run(empty, LIFU)
    register(me)
    assert me.run(empty, LIFU)
    talk(me, MIYA, "合成内容乙")
    me.run(SYNC)
    sign_out(me)
    # Clearing localStorage alone must not lose the archive binding.
    me.until("return window.__projectSnowTest.firstScreenSettled()")
    me.run("localStorage.clear()")
    me.page.reload()
    me.started()
    with me.page.expect_event("domcontentloaded"):
        fill_in(me, first)
    me.started()
    me.until("return host.state.account?.signed_in && host.groups()?.rows().length===1")
    assert len(me.run(LINES, LIFU)) == 2 and not me.run(LINES, MIYA)


def test_opt_out_at_registration_survives_a_second_sign_in(visitor):
    me = visitor()
    fill_in(me, "noauto14", new=True, sync=False)
    me.until("return host.state.account?.signed_in && !host.state.changingAccount")
    assert not me.run("return host.state.account.records.enabled")
    sign_out(me)
    with me.page.expect_event("domcontentloaded"):
        fill_in(me, "noauto14")
    me.started()
    assert not me.run("return host.state.account.records.enabled")


def legacy_group_archive():
    date = "2026-09-09T08:00:00Z"
    group_id = "b820e01e-7902-4031-9b7a-60853dc50911"
    request = "3c2b41cf-23e0-4961-9870-83f465d09288"
    record = dict(groupId=group_id, roundSeq=1, requestId=request, createdAt=date)
    return {
        "format": "project-snow-group-backup", "version": 1, "exportedAt": date,
        "groups": [dict(groupId=group_id, title="老版相册", members=[LIFU, MIYA], formerMembers=[],
                        createdAt=date, updatedAt=date, lastMessageAt=date, summary="", summaryThroughSeq=0)],
        "rounds": [dict(**record, phase="committed", updatedAt=date)],
        "messages": [
            dict(**record, id=f"{request}:{n - 1}", seq=n + 1, utteranceIndex=n - 1,
                 role="character" if cid else "user", characterId=cid, status="final", channel="text",
                 contentBlocks=[{"type": "message", "text": line}])
            for n, (cid, line) in enumerate(((None, "旧群聊测试"), (LIFU, "第一份回忆"), (MIYA, "第二份回忆")))
        ],
    }


def test_history_v1_file_is_a_merge_not_a_payment_or_a_transfer_between_accounts(visitor, site):
    me = visitor()
    # The first scene can still hold the single-writer gate on slow devices.
    # Exercise that refusal explicitly, then run two independent successful merges.
    me.scene_settled()
    # The shape and filename produced by exportHistory in v1.0.0.
    now = int(datetime.now(timezone.utc).timestamp() * 1000)
    backup = {"schema":"project-snow-history-1","databaseVersion":4,"exportedAt":"2026-09-09T08:00:00Z",
              "threads":[{"characterId":LIFU,"channel":"text","lastActiveAt":now}],
              "messages":[{"id":"fixture-old","characterId":LIFU,"createdAt":now,"role":"assistant",
                           "communicationChannel":"text","content":"旧版本测试消息","status":"sent","credential":"fixture"}],
              "appState":[{"key":"preferences"}], "groups":legacy_group_archive()}
    me.run("host.go('page','account')")

    def confirm_file():
        with me.page.expect_file_chooser() as chooser:
            me.page.get_by_role("button", name="选择文件").click()
        chooser.value.set_files({"name":"project-snow-history-2026-09-09.json","mimeType":"application/json",
                                 "buffer":json.dumps(backup).encode()})
        box = me.page.get_by_role("dialog", name="导入这份备份？")
        box.get_by_role("button", name="导入", exact=True).click()

    me.run("host.state.presenceResolvePending += 1")
    try:
        assert me.run("return host.busy()")
        confirm_file()
        me.page.get_by_text("等她们说完，或者回到正在使用的标签页再来。", exact=True).wait_for()
        assert me.run("""const group=await host.groups().client.store.state();
            return !(await host.messagesOf(value)).length && !group.groups.length &&
                !group.messages.length && !group.records.length;""", LIFU)
        assert not site.spent
    finally:
        me.run("host.state.presenceResolvePending -= 1")

    success = me.page.get_by_text("导入好了", exact=True).last
    for text in ("旧版本测试消息", "不应覆盖第一份记录"):
        backup["messages"][0]["content"] = text
        # The message count is already one on the second import. Require
        # a distinct completion notice before reloading the database.
        success.wait_for(state="hidden")
        me.until("return host.state.writerOwned && !host.busy()")
        confirm_file()
        me.until("return (await host.messagesOf(value)).length===1", LIFU)
        success.wait_for()
    me.page.reload()
    me.scene_settled()
    assert len(me.run(LINES, LIFU)) == 1
    assert me.run("const [m]=await host.messagesOf(value);return !m.credential && m.content==='旧版本测试消息'", LIFU)
    assert me.run("""const state=await host.groups().client.store.state();
        return state.groups.length===1 && state.messages.length===3 && state.records.length===1 &&
          state.messages.find(m=>m.seq===3).contentBlocks[0].text==="第二份回忆" &&
          !state.records[0].snapshot && !state.records[0].usage;""")
    assert not site.spent


def test_standalone_v1_group_archive_opens_in_the_current_account_only(visitor, site):
    me = visitor(phone=True)
    # Keep the first account sync in flight until the user chooses a file.
    me.run("""const read = host.v2;
        host.v2 = async (path, ...args) => {
          if (path.startsWith('/records?') && !window.finishFirstPull)
            await new Promise(resolve => { window.finishFirstPull = resolve; });
          return read(path, ...args);
        };""")
    register(me)
    me.until("return !!window.finishFirstPull")
    archive = legacy_group_archive()
    me.run("host.go('page','account')")
    with me.page.expect_file_chooser() as chooser:
        me.page.get_by_role("button", name="选择文件").click()
    chooser.value.set_files({"name": "group-history.json", "mimeType": "application/json",
                             "buffer": json.dumps(archive).encode()})
    me.run("window.finishFirstPull()")
    box = me.page.get_by_role("dialog", name="导入这份备份？")
    box.get_by_role("button", name="导入", exact=True).click()
    me.page.get_by_text("导入好了", exact=True).last.wait_for()
    me.run("await host.openGroup(value)", archive["groups"][0]["groupId"])
    me.page.locator(".group-surface").get_by_text("第二份回忆", exact=True).wait_for()
    sign_out(me)
    register(me)
    assert me.run("return !host.groups().rows().length && !(await host.groups().client.store.state()).messages.length")
    assert not site.spent


def test_another_tab_releases_previous_owners_content_at_sign_out(visitor):
    me = visitor()
    register(me)
    talk(me, LIFU, "切换账号示例")
    me.run(SYNC)
    other = me.open()
    me.until("return (await host.messagesOf(value)).length===2", LIFU, page=other)
    # Wait until this tab really holds both the private history and a feed.
    # IndexedDB can finish before the first feed read is authenticated.
    summary = other.locator('button[data-circle="heim"]')
    other.locator('button[data-circle="heim"][data-new]').wait_for()
    with other.expect_event("domcontentloaded"):
        sign_out(me)
    me.started(other)
    summary.get_by_text("登录后查看", exact=True).wait_for()
    assert summary.get_attribute("data-new") is None
    assert not summary.locator(".circle-excerpt").count()
    assert me.run("return !host.state.account?.signed_in && !(await host.messagesOf(value)).length", LIFU, page=other)


def simulate_pre_spaces_upgrade(me):
    # Only this fresh, disposable Playwright profile. Leave the original v4
    # messages, groups and any cloud meta.owner exactly as old clients did.
    me.until("return !host.busy() && !host.state.cloud?.working")
    assert me.run("""if(host.storageName('base')!=='base')return false;
        return new Promise((ok,fail)=>{
            const request=indexedDB.deleteDatabase('project-snow-public-spaces');
            request.onsuccess=()=>ok(true);request.onblocked=request.onerror=()=>fail(Error('blocked'));
        });""")
    me.page.reload()
    me.started()


def test_pre_spaces_cloud_owner_keeps_the_archive_even_with_login_disabled(visitor):
    me = visitor()
    name = register(me)
    talk(me, LIFU, "云端标记的旧库")
    start_group(me, LIFU, MIYA)
    me.run(SYNC)
    simulate_pre_spaces_upgrade(me)
    me.until("return host.state.account?.signed_in && host.groups()?.rows().length===1")
    assert len(me.run(LINES, LIFU)) == 2
    assert me.run("return host.storageName('base')==='base' && !host.legacyGuest()")
    me.until("return !host.busy() && !host.state.cloud?.working")

    def disabled(route):
        response = route.fetch()
        obj = response.json()
        obj["accounts"]["enabled"] = False
        route.fulfill(response=response, json=obj)

    me.page.route("**/public/v1/config*", disabled)
    me.page.reload()
    me.started()
    me.until("return !host.state.config.accounts?.enabled && !!host.groups()")
    assert not me.run(LINES, LIFU)
    assert not me.run("return host.groups().rows().length || host.configured()")
    me.page.unroute("**/public/v1/config*", disabled)
    me.page.reload()
    me.started()
    me.until("return host.state.account?.signed_in && host.groups()?.rows().length===1")
    assert len(me.run(LINES, LIFU)) == 2
    sign_out(me)
    assert not me.run(LINES, LIFU)
    register(me)
    assert not me.run(LINES, LIFU)
    sign_out(me)
    with me.page.expect_event("domcontentloaded"):
        fill_in(me, name)
    me.started()
    me.until("return host.state.account?.signed_in && host.groups()?.rows().length===1")
    assert len(me.run(LINES, LIFU)) == 2


def test_unattributed_v4_data_remains_exportable_without_automatic_binding(visitor):
    me = visitor(phone=True)
    talk(me, LIFU, "尚未标记归属")
    start_group(me, LIFU, MIYA)
    simulate_pre_spaces_upgrade(me)
    me.until("return host.legacyGuest() && host.groups()?.rows().length===1")
    assert len(me.run(LINES, LIFU)) == 2
    me.run("host.go('page','account')")
    me.page.get_by_text("这里有未绑定账号的旧版本记录", exact=False).wait_for()
    with me.page.expect_event("domcontentloaded"):
        fill_in(me, "oldguest14", new=True)
    me.started()
    me.until("return host.state.account?.signed_in && host.state.account.records?.enabled && !!host.groups()")
    assert not me.run(LINES, LIFU)
    assert not me.run("return host.groups().rows().length || host.legacyGuest() || host.configured()")
    me.scene_settled()
    sign_out(me)
    me.until("return host.legacyGuest() && host.groups()?.rows().length===1")
    me.scene_settled()
    assert me.run("return host.openCharacter(value)", LIFU)
    me.scene_settled()
    assert me.run("return !!host.state.scene && !host.state.account.signed_in")
    assert len(me.run(LINES, LIFU)) == 2


def test_missing_line_is_actionable_even_if_the_scene_conflicts(visitor, site):
    me = visitor(expected=("409 /public/v2/scene/action",))
    me.scene_settled()
    me.page.route("**/public/v2/scene/action", lambda r: r.fulfill(status=409, json={
        "detail":{"code":"session_context_conflict","stage":"state_validation"}}))
    other = MIYA if me.run("return host.state.selected") != MIYA else LIFU
    me.run("await host.openCharacter(value)",other)
    me.page.locator("#request-status").get_by_role("button",name="配置 API").click()
    me.page.locator("dialog[open] input[type=password]").first.wait_for()
    assert not site.spent
