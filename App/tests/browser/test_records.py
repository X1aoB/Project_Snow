"""What she remembers, what can be taken along as a file, and what a report contains."""
import json

from sqlalchemy import text

from tests.browser.site import LIFU, MIYA
from tests.browser.test_account import LINES, talk, use_temporary_group_storage
from tests.browser.test_groups import say as say_to_all
from tests.browser.test_groups import settled, start_group
from tests.browser.test_pages import PROBLEMS


def test_she_writes_it_down_and_forgets_it_when_asked(visitor):
    me = visitor()
    sent = []
    me.page.on("request", lambda request: sent.append(request.post_data_json) if request.url.endswith("/public/v2/chat/stream") else None)
    talk(me, LIFU, "我今天喝了热可可，没有加糖。")
    me.page.locator(".jot").click()
    note = me.page.locator("#info-panel .pg").first
    note.get_by_text("热可可").click()
    talk(me, LIFU, "你还记得我喝了什么吗")
    assert "热可可" in json.dumps(sent[-1]["memory_candidates"], ensure_ascii=False)
    me.run("host.openDrawer('info-panel')")
    note.get_by_text("热可可").click()
    note.get_by_role("button", name="请她忘掉").click()
    me.page.locator("#info-panel .pg.torn").wait_for()
    me.run("host.closeDrawers()")
    talk(me, LIFU, "那现在呢")
    assert "热可可" not in json.dumps([sent[-1]["memory_candidates"], sent[-1]["chat"].get("history_summary", "")], ensure_ascii=False)


def test_a_backup_fills_in_what_is_missing_and_nothing_twice(visitor, tmp_path, site):
    me, other = visitor(), visitor()
    talk(me, LIFU, "把这些带走")
    lines = "return (await host.groups().client.store.state()).messages.length"
    start_group(me, LIFU, MIYA)
    say_to_all(me, "大家也来")
    settled(me, 1)
    me.run("host.go('page', 'account')")
    with me.page.expect_download() as file:
        me.page.get_by_role("button", name="导出", exact=True).click()
    backup = tmp_path / "backup.json"
    file.value.save_as(backup)
    assert "sk-synthetic" not in backup.read_text(encoding="utf-8") and "credential" not in backup.read_text(encoding="utf-8")

    other.run("host.go('page', 'account')")
    for _ in range(2):
        with other.page.expect_file_chooser() as chooser:
            other.page.get_by_role("button", name="选择文件").click()
        chooser.value.set_files(backup)
        other.page.locator("dialog[open]").get_by_role("button", name="导入").click()
        other.page.locator("#toast").get_by_text("导入好了").wait_for()
        other.until("return !document.querySelector('dialog[open]')")
        assert other.run(LINES, LIFU) == me.run(LINES, LIFU) and other.run(lines) == me.run(lines)
        other.run("document.querySelector('#toast').textContent = ''")
    spent = len(site.spent)
    other.page.reload()
    other.until("return host?.groups()?.rows().length === 1")
    assert other.run(LINES, LIFU) == me.run(LINES, LIFU) and len(site.spent) == spent


def test_export_explains_an_unavailable_group_store_and_labels_the_partial_copy(visitor, site):
    me = visitor()
    talk(me, LIFU, "合成记录")
    start_group(me, LIFU, MIYA)
    me.until("return host.groups().rows().length === 1")
    spent = len(site.spent)
    page = me.page
    page.route("**/ui/groups.js", lambda route: route.abort())
    page.reload()
    me.started()
    assert not me.run("return host.groupHistoryAvailable()")
    me.run("host.go('page', 'account')")
    downloads = []
    page.on("download", lambda _: downloads.append(True))
    export = page.get_by_role("button", name="导出", exact=True)
    export.click()
    sheet = page.locator("dialog[open]")
    sheet.get_by_text("群聊记录暂时读不出来", exact=False).wait_for()
    sheet.get_by_role("button", name="取消").click()
    sheet.wait_for(state="hidden")
    assert not downloads
    export.click()
    with page.expect_download() as download:
        sheet.get_by_role("button", name="导出部分记录").click()
    assert "部分记录" in download.value.suggested_filename
    backup = json.loads(download.value.path().read_text(encoding="utf8"))
    assert len(backup["messages"]) == 2 and "groups" not in backup
    page.unroute("**/ui/groups.js")
    page.reload()
    me.until("return host?.groups()?.rows().length === 1")
    assert len(site.spent) == spent


def test_encrypted_backup_needs_a_password_and_consent_before_any_write(visitor, tmp_path, site):
    me, other = visitor(), visitor()
    talk(me, LIFU, "我今天喝了热可可，没有加糖。")
    expected = me.run(LINES, LIFU)
    get_notes = "return (await host.storeGet('app_state', 'dialogue_context_v1:' + value))?.memories?.length || 0"
    notes = me.run(get_notes, LIFU)
    assert notes > 0
    # A used sticker can be cached even if it has never been marked as a favourite.
    for person, name in ((me, "incoming"), (other, "here")):
        person.run("""host.state.favoriteStickerIds = new Set(['both', value]);
          host.state.favoriteStickers = new Map(['both', value, 'cache-only'].map(asset_id => [asset_id, {asset_id, caption: value}]));
          await host.saveUiPreferences({})""", name)
    favourites = "return (await host.storeGet('app_state', 'ui_preferences')).favoriteStickerIds"
    me.run("host.go('page', 'account')")
    other.run("host.go('page', 'account')")
    sent = []
    password = "  synthetic-passphrase  "
    for user in (me, other):
        user.page.on("request", lambda request: sent.append(password.strip() in (request.post_data or "")))
    spent = len(site.spent)
    me.page.get_by_role("button", name="加密导出").click()
    sheet = me.page.locator("dialog[open]")
    submit = sheet.get_by_role("button", name="加密并导出")
    sheet.get_by_label("备份密码", exact=True).fill(password)
    sheet.get_by_label("再输一次备份密码").fill("different")
    submit.click()
    sheet.get_by_text("两次输入的密码不一样。").wait_for()
    sheet.get_by_label("再输一次备份密码").fill(password)
    with me.page.expect_download() as file:
        submit.click()
    assert file.value.suggested_filename.endswith(".snow")
    backup = tmp_path / "backup.snow"
    file.value.save_as(backup)
    blob = backup.read_bytes()
    assert blob.startswith(b"SNOWBK") and password.encode() not in blob
    assert "热可可".encode() not in blob
    sheet = other.page.locator("dialog[open]")
    for cancel in (True, False):
        with other.page.expect_file_chooser() as chooser:
            other.page.get_by_role("button", name="选择文件").click()
        chooser.value.set_files(backup)
        entry = sheet.get_by_label("备份密码", exact=True)
        if cancel:
            entry.fill(password.strip())
            entry.press("Enter")
            sheet.get_by_text("密码不对，或文件已经损坏", exact=False).wait_for()
            assert not other.run(LINES, LIFU)
        entry.fill(password)
        entry.press("Enter")
        sheet.get_by_text("导入这份备份？").wait_for()
        sheet.get_by_text("2 项收藏", exact=False).wait_for()
        assert not other.run(LINES, LIFU)
        assert other.run(favourites) == ["both", "here"]
        sheet.get_by_role("button", name="取消" if cancel else "导入", exact=True).click()
        other.until("return !document.querySelector('dialog[open]')")
        if cancel:
            assert not other.run(LINES, LIFU) and not other.run(get_notes, LIFU)
    other.page.get_by_text("导入好了", exact=True).wait_for()
    assert other.run(LINES, LIFU) == expected and other.run(get_notes, LIFU) == notes
    assert other.run(favourites) == ["both", "here", "incoming"]
    assert other.run("return host.state.favoriteStickers.get('both')?.caption") == "here"
    assert len(site.spent) == spent and not any(sent)


def test_checking_an_encrypted_backup_is_read_only_even_on_a_different_device(visitor, site):
    source, other = visitor(phone=True), visitor()
    page = source.page
    page.set_viewport_size({"width": 320, "height": 720})
    talk(source, LIFU, "备份核对样例")
    start_group(source, LIFU, MIYA)
    say_to_all(source, "小聚核对样例")
    settled(source, 1)
    source.until("return !host.busy()")
    ids = source.run("return await host.backupMessageIds()")
    assert len(ids["single"]) == 2 and len(ids["group"]) >= 2
    spent = len(site.spent)
    source.run("host.go('page','account')")
    page.get_by_role("button", name="管理", exact=True).click()
    storage = page.get_by_role("dialog", name="这台设备上的记录")
    # The sheet opens only after the storage estimate and both message counts have resolved.
    storage.wait_for()
    assert not source.run(PROBLEMS)
    assert not storage.get_by_role("button", name="加密导出").count()
    assert not storage.get_by_role("button", name="核对备份").count()
    assert storage.locator("dd").all_inner_texts() == [f"{len(ids[k])} 条" for k in ("single", "group")]
    storage.get_by_role("button", name="返回").click()
    page.get_by_role("button", name="加密导出").click()
    password = "synthetic-only-passphrase"
    create = page.get_by_role("dialog", name="设置备份密码")
    create.get_by_label("备份密码", exact=True).fill(password)
    create.get_by_label("再输一次备份密码").fill(password)
    with page.expect_download() as saved:
        create.get_by_role("button", name="加密并导出").click()
    assert saved.value.suggested_filename.endswith(".snow")
    data = saved.value.path().read_bytes()
    other.run("host.go('page','account')")
    for me in (source, other):
        before = me.run("return await host.backupMessageIds()")
        posts = []
        me.page.on("request", lambda req, seen=posts: seen.append(True) if req.method == "POST"
                   and ("/records" in req.url or "/chat/" in req.url) else None)
        with me.page.expect_file_chooser() as picker:
            me.page.get_by_role("button", name="核对文件").click()
        picker.value.set_files({"name": "synthetic.snow", "mimeType": "application/octet-stream", "buffer": data})
        unlock = me.page.get_by_role("dialog", name="打开加密备份")
        unlock.get_by_text("只在本机核对", exact=False).wait_for()
        entry = unlock.get_by_label("备份密码", exact=True)
        entry.fill(password)
        entry.press("Enter")
        result = me.page.get_by_role("dialog", name="备份可以打开")
        result.get_by_text("1 个群", exact=False).wait_for()
        assert not result.get_by_role("button", name="导入").count() and not me.run(PROBLEMS)
        if me is source:
            assert result.inner_text().count("编号都在文件里") == 2
        else:
            assert result.inner_text().count("本机没有消息可对照") == 2
        result.get_by_role("button", name="知道了").click()
        assert before == me.run("return await host.backupMessageIds()") and not posts
    assert len(site.spent) == spent


def test_backup_check_finds_missing_ids_and_refuses_to_guess_when_a_store_cannot_be_read(visitor, site):
    me = visitor()
    talk(me, LIFU, "已存入备份")
    earlier = me.run("return await host.exportHistory()")
    talk(me, MIYA, "新消息")
    start_group(me, LIFU, MIYA)
    say_to_all(me, "新群聊")
    settled(me, 1)
    me.until("return !host.busy()")
    page = me.page
    ids = me.run("return await host.backupMessageIds()")
    assert len(ids["single"]) == 4 and len(ids["group"]) >= 2
    spent = len(site.spent)
    me.run("host.go('page','account')")

    def check():
        with page.expect_file_chooser() as picker:
            page.get_by_role("button", name="核对文件").click()
        picker.value.set_files({"name": "old.json", "mimeType": "application/json",
                                "buffer": json.dumps(earlier).encode("utf8")})
        result = page.get_by_role("dialog", name="备份可以打开")
        result.wait_for()
        return result

    result = check()
    assert "单聊　本机 4 条消息中，有 2 条的编号不在文件里" in result.inner_text()
    count = len(ids["group"])
    assert f"群聊　本机 {count} 条消息中，有 {count} 条的编号不在文件里" in result.inner_text()
    result.get_by_role("button", name="知道了").click()
    assert me.run("return await host.backupMessageIds()") == ids
    page.route("**/ui/groups.js", lambda route: route.abort())
    page.reload()
    me.started()
    me.run("host.go('page','account')")
    result = check()
    result.get_by_text("只核对了文件", exact=False).wait_for()
    assert "编号都在文件里" not in result.inner_text() and "本机没有消息" not in result.inner_text()
    assert len(site.spent) == spent


def test_temporary_group_storage_allows_checking_but_never_a_partial_import(visitor, site):
    source, me = visitor(), visitor()
    talk(source, LIFU, "另一浏览器的单聊")
    start_group(source, LIFU, MIYA)
    payload = source.run("""return { ...await host.exportHistory(),
        groups: await host.groups().client.store.exportBackup() }""")
    spent = len(site.spent)
    use_temporary_group_storage(me)
    me.run("host.go('page','account')")
    page = me.page
    for label in ("核对文件", "选择文件"):
        with page.expect_file_chooser() as picker:
            page.get_by_role("button", name=label).click()
        picker.value.set_files({"name": "backup.json", "mimeType": "application/json",
                                "buffer": json.dumps(payload).encode("utf8")})
        if label == "核对文件":
            result = page.get_by_role("dialog", name="备份可以打开")
            result.get_by_text("1 个群", exact=False).wait_for()
            result.get_by_text("只核对了文件", exact=False).wait_for()
            result.get_by_role("button", name="知道了").click()
        else:
            page.locator("#toast").get_by_text("群聊暂时不可用", exact=False).wait_for()
        assert me.run("return !(await host.storeAll('messages')).length && !host.groups().rows().length")
    assert len(site.spent) == spent


def test_a_report_only_contains_the_conversation_when_that_is_ticked(visitor, site):
    me = visitor()
    talk(me, LIFU, "这句话不该出现在反馈里")
    for attach, words in ((False, "只说我写的这句"), (True, "带上刚才的对话")):
        me.run("void host.openFeedback();")
        sheet = me.page.locator("dialog[open]")
        sheet.locator("textarea").fill(words)
        sheet.locator("input[type=checkbox]").set_checked(attach)
        sheet.get_by_role("button", name="提交").click()
        me.page.locator("#toast").get_by_text("收到了").wait_for()
        me.until("return !document.querySelector('dialog[open]')")
        with site.test_database.begin() as rows:
            saved = dict(rows.execute(text("SELECT * FROM public_feedback ORDER BY created_at DESC LIMIT 1")).mappings().one())
        assert words in json.dumps(saved, default=str, ensure_ascii=False)
        assert ("这句话不该出现在反馈里" in json.dumps(saved, default=str, ensure_ascii=False)) == attach
        me.run("document.querySelector('#toast').textContent = ''")
