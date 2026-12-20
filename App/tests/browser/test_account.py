"""Signing in, and the same records on two devices."""
import re
from itertools import count

import pytest

from tests.browser.site import LIFU, MIYA
from tests.browser.test_groups import start_group

NUMBERS = count(1)
LINES = "return (await host.messagesOf(value)).map(item => [item.role, item.status, item.contentBlocks.map(block => block.text).join(' ')]);"
SYNC = "const { syncNow } = await import('/ui/cloud.js'); await syncNow(host); return true;"


def fill_in(me, name, *, new=False, remember=True, username=None, taken=False, sync=True):
    """Sign up (12-09: an address proved by a code, a name that may repeat, the password twice) or sign in by address.

    The first try of a browser is answered with the human check, which this preview passes by itself. An existing account
    brings its own identity, so the scene signed for this browser is refused once and fetched again."""
    me.expected = [*me.expected, "403 /public/v2/account/", *([] if new else ["409 /public/v2/scene/action"])]
    me.run("const { openLogin } = await import('/ui/login.js'); void openLogin(host, { mode: value });", "register" if new else "sign-in")
    sheet = me.page.locator("dialog[open]")
    if new:
        sheet.locator("h2").get_by_text("注册账号").wait_for()
        assert not sheet.locator("input[type=password],input[autocomplete=one-time-code]").count()
        sheet.get_by_role("textbox", name="邮箱").fill(f"{name}@example.test")
        sheet.get_by_role("button", name="获取验证码").click()
        hint = sheet.get_by_text("本机预览不发邮件")
        hint.wait_for()
        sheet.get_by_role("textbox", name="6 位验证码").fill(re.search(r"\d{6}", hint.inner_text()).group())
        sheet.get_by_role("button", name="验证邮箱并继续").click()
        if taken:
            sheet.get_by_text("这个邮箱已经注册过了", exact=False).wait_for()
            return
        sheet.get_by_role("textbox", name="用户名").fill(username or name)
        assert sheet.locator("input[type=password]").count() == 2
        cloud = sheet.get_by_role("checkbox", name="注册后自动同步聊天记录")
        assert cloud.is_checked()
        cloud.set_checked(sync)
    else:
        sheet.get_by_text("邮箱密码").click()
        sheet.get_by_role("textbox", name="邮箱").fill(f"{name}@example.test")
    for field in sheet.locator("input[type=password]").all():  # registering asks twice
        field.fill(f"test-{name}")
    sheet.get_by_role("checkbox", name="我已阅读并同意").check()
    assert sheet.get_by_role("checkbox", name="记住本设备").is_checked()
    sheet.get_by_role("checkbox", name="记住本设备").set_checked(remember)
    sheet.locator("button[type=submit]").click()


def register(me):
    """A new account. What is already on this device goes into it."""
    name = f"tester{next(NUMBERS)}"
    had = me.run("return host.state.characters.some(item => host.state.threads.get(item.character_id)?.messages.length)")
    fill_in(me, name, new=True)
    if had:
        me.page.locator("dialog[open]").get_by_role("button", name="放进账号").click()
    me.until("return host.state.account?.signed_in && host.state.account.records.enabled")
    return name


def talk(me, person, text):
    me.run("await host.openCharacter(value)", person)
    if not me.run("return host.configured()"):
        me.connect()
    me.say(text)
    me.page.locator("#timeline").get_by_text(f"我听见了：{text}").wait_for()
    me.until("return !host.busy()")


@pytest.mark.parametrize("script", ["cloud.js", "cloud-sync.js"])
def test_interrupted_cloud_script_waits_for_manual_sync_then_resumes_tracking(visitor, script):
    me = visitor()
    register(me)
    me.run(SYNC)
    requests, loads = [], []

    def interrupt(route):
        loads.append(1)
        if len(loads) == 1:
            route.abort("internetdisconnected")
        else:
            route.continue_()

    page = me.page
    page.route(re.compile(r"/ui/" + re.escape(script) + r"(?:\?retry=\d+)?$"), interrupt)
    page.reload()
    me.scene_settled()
    page.locator("#toast").filter(has_text="云记录暂时没有加载出来").wait_for()
    page.on("request", lambda req: requests.append(req.method) if "/public/v2/records" in req.url else None)
    me.context.set_offline(True)
    me.until("return !navigator.onLine")
    me.context.set_offline(False)
    me.until("return navigator.onLine")
    me.run("host.go('page','account')")
    button = page.get_by_role("button", name="现在同步", exact=True)
    button.wait_for()
    assert not requests and len(loads) == 1
    previous = me.run("return host.state.cloud?.at || 0")
    with page.expect_response(lambda response: "/public/v2/records" in response.url) as response:
        button.click()
    assert response.value.ok
    me.until("return host.state.cloud?.at > value && !host.state.cloud.working", previous)
    assert requests and len(loads) == 2
    requests.clear()
    talk(me, LIFU, "刚回来")
    me.until("return host.state.cloud.pending")
    me.run("window.dispatchEvent(new Event('online'))")
    page.wait_for_timeout(1400)
    assert not requests and len(loads) == 2


def test_focus_does_not_sync_or_reset_current_turn_and_close_flushes(visitor):
    first, second = visitor(), visitor(phone=True)
    name = register(first)
    first.run(SYNC)
    talk(first, LIFU, "等我回来")
    calls = []
    first.page.on("request", lambda request: calls.append(request.method) if "/public/v2/records" in request.url else None)
    first.run("""window.accountResets=0; host.on("account-changed", () => ++window.accountResets);
      window.sameAccount = host.state.account; window.reloadedHistory=0;
      const reload = host.reloadHistory; host.reloadHistory = (...args) => { ++window.reloadedHistory; return reload(...args); };
      window.dispatchEvent(new Event("online"));""")
    with first.page.expect_response(lambda response: response.url.endswith("/public/v2/account")):
        first.run("document.dispatchEvent(new Event('visibilitychange'))")
    first.run("""window.dispatchEvent(new PageTransitionEvent('pagehide',{persisted:true}));
        if(!document.body.inert)throw Error("unprotected suspended account");
        window.dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}));""")
    first.until("return !document.body.inert && host.state.writerOwned && !!window.sameAccount")
    first.run("""window.dispatchEvent(new Event('focus'));
      window.dispatchEvent(new StorageEvent('storage',{key:'project-snow-public:session-change'}));""")
    first.until("return !document.body.inert && !!window.sameAccount")
    # Cross both the former foreground (1.2 s) and the idle (6 s) sync timers.
    first.page.wait_for_timeout(6300)
    assert not calls
    assert first.run("return !window.accountResets && !window.reloadedHistory && host.state.account===window.sameAccount && host.state.cloud.pending")
    # Use an actual navigation. A BFCache suspension is intentionally not a close.
    first.run("""const native=window.fetch;
      window.fetch = (url, options) => {
        if (options?.keepalive && url.endsWith('/records/push')) sessionStorage.setItem('closing-push','true');
        return native(url,options);
      };""")
    expected = first.run(LINES, LIFU)
    # Do not boot the app again. Only the exiting page could have uploaded these messages.
    first.page.route(f"{first.site.origin}/", lambda route: route.fulfill(content_type="text/html; charset=utf-8", body="<title>已离开</title>"), times=1)
    first.page.reload()
    assert first.page.title() == "已离开"
    assert first.page.evaluate("sessionStorage.getItem('closing-push')==='true'")
    fill_in(second, name)
    second.until("return (await host.messagesOf(value)).length===2", LIFU)
    assert second.run(LINES, LIFU) == expected


def test_reading_cloud_records_is_not_a_new_edit_and_changes_during_sync_are_kept(visitor):
    phone, desktop = visitor(phone=True), visitor()
    name = register(phone)
    phone.run(SYNC)
    talk(phone, LIFU, "一会儿见")
    start_group(phone, LIFU, MIYA)
    group_id = phone.run("return host.groups().selectedId")
    phone.run(SYNC)
    fill_in(desktop, name)
    desktop.until("return (await host.messagesOf(value)).length === 2 && !host.state.cloud.working", LIFU)
    desktop.until("return (await host.groups().client.store.state()).groups.some(row => row.groupId===value)", group_id)
    assert desktop.run("return host.recordStatus()") == "记录已同步"

    # A replay of an unrelated receipt has no local reminder to settle.
    assert desktop.run("""const logic = await host.logic();
        const answer = await logic.reminders.settle({requestId: "no-local-reminder", status: "done"});
        return answer.ok && !answer.changed && !host.state.cloud.pending;""")

    # A real local update, even during a pull, must still be queued.
    talk(phone, MIYA, "过会儿再聊")
    phone.run(SYNC)
    desktop.run("""const reload = host.reloadHistory;
      host.reloadHistory = async options => {
        host.reloadHistory = reload;
        await reload(options);
        await host.saveUiPreferences({viewPreferences:{quietHours:{enabled:true,start:"23:20",end:"08:00",timeZone:"local"}}},true);
      };""")
    desktop.run(SYNC)
    assert len(desktop.run(LINES, MIYA)) == 2
    assert desktop.run("return host.recordStatus()") == "等待同步"
    desktop.run(SYNC)
    assert desktop.run("return host.recordStatus()") == "记录已同步"
    desktop.run("""const client = host.groups().client;
      await client.store.updateLocal(value, group => { group.pinned = !group.pinned; });
      await client.refresh();""", group_id)
    assert desktop.run("return host.state.cloud.pending")


def test_two_devices_share_one_conversation(visitor, site):
    phone, computer = visitor(phone=True), visitor()
    talk(phone, LIFU, "我换了新手机")
    name = register(phone)
    phone.run(SYNC)
    fill_in(computer, name)
    computer.until("return (await host.messagesOf(value)).length === 2", LIFU)
    assert computer.run(LINES, LIFU) == phone.run(LINES, LIFU)

    talk(computer, LIFU, "现在换到电脑上说")
    talk(computer, MIYA, "也和你打个招呼")
    computer.run(SYNC)
    phone.run(SYNC)
    assert phone.run(LINES, LIFU) == computer.run(LINES, LIFU) and len(phone.run(LINES, MIYA)) == 2
    assert site.count("chat") == 3

    phone.run("await host.clearAllHistory()")
    phone.run(SYNC)
    computer.run(SYNC)
    assert computer.run(LINES, LIFU) == computer.run(LINES, MIYA) == []


def test_history_clear_names_the_other_devices_and_rechecks_its_scope(visitor):
    me = visitor()
    talk(me, LIFU, "合成样例")
    prompt = "void host.deleteCharacterHistory(value)"
    me.run(prompt, LIFU)
    sheet = me.page.locator("dialog[open]")
    sheet.get_by_text("只清空这台设备上的记录", exact=False).wait_for()
    sheet.get_by_role("button", name="取消").click()
    register(me)
    me.run(SYNC)
    me.run(prompt, LIFU)
    sheet.get_by_text("云端和其他已同步的设备", exact=False).wait_for()
    # The account can change between the warning and the click.
    me.run("host.setAccount(null)")
    sheet.get_by_role("button", name="清空", exact=True).click()
    me.page.get_by_text("账号或同步状态已改变，未清空记录。请重新确认。").wait_for()
    assert len(me.run(LINES, LIFU)) == 2


def test_declining_a_merge_leaves_this_device_out_until_explicitly_joined(visitor):
    laptop, phone = visitor(), visitor(phone=True)
    name = register(laptop)
    talk(phone, LIFU, "合成数据甲")
    fill_in(phone, name)
    phone.page.get_by_role("button", name="先不用", exact=True).click()
    phone.until("return host.state.cloud?.paused")
    talk(phone, MIYA, "合成数据乙")
    phone.run(SYNC)
    laptop.run(SYNC)
    assert laptop.run(LINES, LIFU) == laptop.run(LINES, MIYA) == []
    phone.run("host.go('page', 'account')")
    phone.page.get_by_role("button", name="加入同步").click()
    phone.page.get_by_role("button", name="放进账号").click()
    phone.until("return host.state.cloud?.at && !host.state.cloud.working")
    laptop.run(SYNC)
    assert len(laptop.run(LINES, LIFU)) == len(laptop.run(LINES, MIYA)) == 2


@pytest.mark.parametrize("already_enabled", [False, True])
def test_unreadable_groups_never_count_as_an_empty_device(visitor, site, already_enabled):
    me = visitor()
    name = register(visitor()) if already_enabled else f"tester{next(NUMBERS)}"
    start_group(me, LIFU, MIYA)
    assert me.run("return (await host.storeAll('messages')).length === 0 && host.groups().rows().length === 1")
    page = me.page
    # These reloads change only the group store. Interrupting an unrelated
    # scene read makes the next page reconcile a still-running request.
    # test_conversation covers navigation while that request is pending.
    me.scene_settled()
    page.route("**/ui/groups.js", lambda route: route.abort())
    page.reload()
    me.started()
    assert not me.run("return host.groupHistoryAvailable()")
    writes = []
    page.on("request", lambda r: writes.append(True) if r.method == "POST" and "/public/v2/records/" in r.url else None)
    fill_in(me, name, new=not already_enabled)
    me.until("return host.state.account?.signed_in && host.state.cloud?.paused && host.state.cloud.problem.includes('读不到')")
    assert me.run("return host.state.account.records.enabled") is already_enabled
    me.run(SYNC)
    assert not writes
    me.run("host.go('page','account')")
    join = (page.get_by_role("button", name="加入同步") if already_enabled
            else page.get_by_role("switch", name="把聊天记录存到云端"))
    join.wait_for()
    assert join.is_disabled()
    me.scene_settled()
    page.unroute("**/ui/groups.js")
    page.reload()
    me.until("return host?.state.account?.signed_in && host.groups()?.rows().length === 1 && host.groupHistoryAvailable()")
    me.run(SYNC)
    me.run("host.go('page','account')")
    join.click()
    prompt = page.get_by_role("dialog", name="把这台设备的记录放进账号？")
    prompt.get_by_text("1 个群", exact=True).wait_for()
    prompt.get_by_role("button", name="先不用").click()
    me.run(SYNC)
    assert not writes and not me.run("return host.state.cloud?.at")
    join.click()
    prompt.get_by_role("button", name="放进账号").click()
    me.until("return host.state.cloud?.at && !host.state.cloud.working")
    assert writes and not site.spent
    # Previously joined devices also cannot report a complete sync when their
    # group store fails again, even if the server has no new blocks this time.
    me.scene_settled()
    page.route("**/ui/groups.js", lambda route: route.abort())
    page.reload()
    me.until("return host?.state.account?.signed_in && !host.groupHistoryAvailable()")
    assert not me.run("const cloud = await import('/ui/cloud.js'); return await cloud.syncBeforeSignOut(host);")
    assert me.run("return host.state.cloud.pending && host.state.cloud.problem.includes('群聊')")


def use_temporary_group_storage(me):
    page = me.page
    me.until("return window.__projectSnowTest.firstScreenSettled() && !host.busy() && !!host.state.worldPackage")
    # Let the prior empty database be inspected, then fail only the group's
    # versioned open. The single-chat database is still healthy.
    page.add_init_script("""const openGroupFixture = IDBFactory.prototype.open;
        IDBFactory.prototype.open = function(name, ...rest) {
          if (name === 'project-snow-public-groups' && rest.length) throw Error('synthetic storage failure');
          return openGroupFixture.call(this, name, ...rest);
        };""")
    page.reload()
    me.until("""return !!host?.groups()?.client.store.memory && host.state.storageAvailable
        && window.__projectSnowTest.firstScreenSettled() && !host.busy()""")
    assert not me.run("return host.groupHistoryAvailable()")


def test_temporary_group_storage_cannot_auto_join_a_new_account(visitor, site):
    me = visitor()
    use_temporary_group_storage(me)
    writes = []
    me.page.on("request", lambda r: writes.append(True) if r.method == "POST" and "/public/v2/records/" in r.url else None)
    fill_in(me, f"tester{next(NUMBERS)}", new=True)
    me.until("return host.state.account?.signed_in && host.state.cloud?.paused && host.state.cloud.problem.includes('读不到')")
    me.run(SYNC)
    assert not writes and not site.spent
    assert not me.run("return host.state.account.records.enabled")


def test_clearing_all_removes_shared_favourites_but_keeps_device_preferences(visitor):
    one, two = visitor(), visitor(phone=True)
    name = register(one)
    talk(one, LIFU, "合成样例")
    one.run("""await host.saveUiPreferences({favoriteLines: [{messageId:'sample',characterId:value,blockIndex:0,
        start:0,end:2,text:'样例',createdAt:100}]}, true)""", LIFU)
    one.run(SYNC)
    fill_in(two, name)
    starred = "return (await host.storeGet('app_state','ui_preferences'))?.favoriteLines?.length || 0"
    two.until(starred)
    two.run("await host.saveUiPreferences({proactivePreferences:{enabled:false}},true)")
    two.run(SYNC)
    one.run("await host.clearAllHistory()")
    one.run(SYNC)
    two.run(SYNC)
    assert not two.run(starred)
    assert two.run("return (await host.storeGet('app_state','ui_preferences')).proactivePreferences.enabled === false")
    two.page.reload()
    two.started()
    two.until("return host.state.account?.signed_in")
    two.run(SYNC)
    one.run(SYNC)
    assert not two.run(starred) and not one.run(starred)
    assert not two.run(LINES, LIFU)


def test_a_device_with_only_favourites_still_asks_before_uploading(visitor):
    one, two = visitor(), visitor(phone=True)
    name = register(one)
    two.run("""await host.saveUiPreferences({favoriteLines: [{messageId:'sample',characterId:value,blockIndex:0,
        start:0,end:2,text:'样例',createdAt:100}]},true)""", LIFU)
    fill_in(two, name)
    two.page.get_by_role("button", name="先不用", exact=True).click()
    two.until("return host.state.cloud?.paused")
    two.run(SYNC)
    one.run(SYNC)
    assert not one.run("return (await host.storeGet('app_state','ui_preferences'))?.favoriteLines?.length")


def test_unsent_records_never_claim_success_or_disappear_on_sign_out(visitor):
    me = visitor(expected=("413 /public/v2/records/push",))
    register(me)
    me.run(SYNC)
    me.page.route("**/public/v2/records/push", lambda route: route.fulfill(status=413, json={"detail": {"code": "quota_exceeded"}}))
    talk(me, MIYA, "合成记录")
    me.run(SYNC)
    me.until("return host.recordStatus() === '同步未完成'")
    me.run("host.go('page', 'account')")
    me.page.get_by_text("云端空间满了。", exact=False).first.wait_for()
    me.page.locator(".pbody .card").get_by_role("button", name="退出", exact=True).click()
    dialog = me.page.locator("dialog[open]")
    dialog.locator("input[type=checkbox]").check()
    dialog.get_by_role("button", name="退出", exact=True).click()
    warning = me.page.get_by_role("dialog", name="还有记录没存到云端")
    warning.get_by_role("button", name="取消").click()
    assert len(me.run(LINES, MIYA)) == 2 and me.run("return host.state.account.signed_in")
    me.page.unroute("**/public/v2/records/push")
    me.run(SYNC)
    me.until("return host.recordStatus() === '记录已同步'")


def test_signing_out_can_leave_nothing_behind(visitor):
    me, other = visitor(), visitor()
    talk(me, LIFU, "这台电脑不是我的")
    name = register(me)
    me.run(SYNC)
    me.run("host.go('page', 'account')")
    me.page.locator(".pbody .card").get_by_role("button", name="退出", exact=True).click()
    sheet = me.page.locator("dialog[open]")
    sheet.locator("input[type=checkbox]").check()
    # A final cloud sync redraws the page several times. It must not reload
    # the device list while the server is revoking our own session.
    device_reads = []
    me.page.on("request", lambda req: device_reads.append(1) if req.url.endswith("/account/sessions") else None)
    # Simulate a sync-progress redraw before the dialog has been submitted.
    me.run("await (await import('/ui/account.js')).accountPage(host, () => {})")
    # A navigation response can arrive before the old document is replaced.
    # Subscribe before the click so the load belongs to the new guest page.
    with me.page.expect_event("load"):
        sheet.get_by_role("button", name="退出", exact=True).click()
    me.started()
    me.until("return !host.state.account?.signed_in && (await host.messagesOf(value)).length === 0", LIFU)
    assert not device_reads
    me.page.reload()
    me.started()
    assert me.run(LINES, LIFU) == [] and not me.run("return host.state.account?.signed_in")
    fill_in(other, name)
    other.until("return (await host.messagesOf(value)).length === 2", LIFU)


def test_a_key_kept_by_the_account_works_on_another_device_until_it_is_taken_back(visitor, site):
    first, second = visitor(), visitor()
    name = register(first)
    first.run("await host.openCharacter(value)", LIFU)
    first.run("void host.openConnect();")
    sheet = first.page.locator("dialog[open]")
    sheet.locator("input[type=password]").fill("sk-synthetic-browser-tests-only")
    assert sheet.get_by_label("加密存到我的账号").is_checked()
    assert sheet.get_by_label("记住 30 天").is_checked()
    sheet.get_by_role("button", name="接通", exact=True).click()
    sheet.wait_for(state="detached")
    fill_in(second, name)
    second.until("return host.configured()")
    talk(second, LIFU, "这里不用再填一次")
    assert site.count("chat") == 1
    first.run("host.go('page', 'line')")
    first.page.get_by_role("button", name="断开").click()
    first.page.locator("dialog[open]").get_by_role("button", name="断开").click()
    first.until("return !host.configured()")
    second.expected = [*second.expected, "401"]
    second.say("还能说话吗")
    second.page.locator("#timeline .trouble").get_by_role("button", name="重新接通").wait_for()
    second.until("return !host.configured()")
    assert site.count("chat") == 1


def test_preview_mail_check_preserves_the_entered_address_without_sending(visitor):
    me = visitor(phone=True)
    page = me.page
    sends = []
    page.on("request", lambda req: sends.append(True) if req.url.endswith("/account/code") else None)
    page.route("**/public/v1/config", lambda route: route.fulfill(json={"local_connected": True, "local_mail": "ready"}))
    me.run("""Object.assign(host.state.config,{local_connected:true,local_mail:'test'});
        const {openLogin}=await import('/ui/login.js');void openLogin(host,{mode:'register'});""")
    sheet = page.locator("dialog[open]")
    email = sheet.get_by_role("textbox", name="邮箱")
    sheet.get_by_role("button", name="填入测试邮箱").click()
    assert email.input_value().endswith("@example.test")
    email.fill("mailbox-owner@example.test")
    sheet.get_by_text("如何收取真实邮件").click()
    sheet.get_by_role("button", name="检查发件箱状态").click()
    sheet.get_by_text("已读取发件箱配置", exact=False).wait_for()
    assert sheet.get_by_text("已配置发件箱，验证码将发到你的邮箱。").is_visible()
    assert email.input_value() == "mailbox-owner@example.test" and not sends
    assert not sheet.locator("input[type=password],input[autocomplete=one-time-code]").count()


def test_a_late_letter_cannot_write_or_trigger_another_after_registration(visitor, site):
    me = visitor(letters=True)
    # The transport binds fetch as it starts. Hold a real, successful response
    # as it is read, while leaving the registration requests alone.
    me.run("""const read=Response.prototype.json;window.held=0;
        Response.prototype.json=async function(...args){
            const body=await read.apply(this,args);
            if(this.ok && this.url.endsWith('/public/v2/letters')){
                ++window.held;
                if(window.held===1)await new Promise(resolve=>{window.releaseLetter=resolve;});
            }
            return body;
        };""")
    me.scene_settled()
    me.run("""await host.saveUiPreferences({viewPreferences:{quietHours:{enabled:false}}},true);
        await host.saveFeatureState('letters_visit_v1',{nextAt:Date.now()-1});""")
    me.connect()
    me.until("return window.held===1", seconds=12)
    register(me)
    # A new account adopts the guest's scene. It must still be eligible for
    # future visits, without accepting the in-flight guest response.
    me.until("return !host.state.staleProactiveWorld")
    me.run("window.releaseLetter()")
    me.until("return !host.state.changingAccount")
    me.page.wait_for_timeout(2300)
    assert site.count("letter") == 1 and me.run("return window.held") == 1
    assert me.run("return !(await host.storeAll('messages')).some(m=>m.source==='letter')")


@pytest.mark.parametrize("phone", [False, True])
def test_new_privacy_date_clears_old_login_checkmark_without_enabling_hosting(visitor, phone):
    me = visitor(phone=phone)
    me.scene_settled()
    me.run("""const {openLogin}=await import('/ui/login.js');
        host.localPreferences.setItem('project-snow-public:agreed-documents','2026-12-10|2026-12-10');
        void openLogin(host);""")
    target = me.page.locator("dialog[open]").get_by_role("checkbox", name="我已阅读并同意")
    target.wait_for()
    assert not target.is_checked()
    assert me.run("""return !host.state.account.signed_in &&
        host.state.account.documents.privacy === '2026-12-20' &&
        host.state.config.privacy_policy.effective_at === host.state.account.documents.privacy &&
        host.state.account.documents.key_hosting === '2026-12-08'""")
    me.page.keyboard.press("Escape")
    me.page.locator("dialog[open]").wait_for(state="hidden")
    assert me.run("""return host.localPreferences.getItem('project-snow-public:agreed-documents')""") == "2026-12-10|2026-12-10"
