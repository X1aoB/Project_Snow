"""The private console against the real ASGI admin service without a listening socket."""
from dataclasses import replace
from urllib.parse import urlsplit

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.snow_app import admin_main
from backend.snow_app.public_store import PublicStore
from backend.snow_app.world_circle import ADMIN_PREFIX, moderation
from backend.snow_app.world_circle import contracts as api
from backend.snow_app.world_circle.admin import install
from backend.snow_app.world_circle.store import Square
from tests.test_accounts_store import OLD_KEY, accounts, clock, engine  # noqa: F401
from tests.test_public_api import _settings
from tests.test_world_store import players, world_terms  # noqa: F401


def test_console_requires_a_token_renders_text_and_handles_an_appeal(
        chrome, accounts, engine, clock, monkeypatch):  # noqa: F811
    author, reporter, _ = players(accounts)
    root = author.post("合成帖子")
    comment = author.comment(root)
    note = "<b>合成举报说明</b>"
    target = api.Report(post_id=root, comment_id=comment, reason="illegal", text=note)
    case = reporter(moderation.report, target)["case_id"]
    settings = replace(_settings(), accounts_v1=True, world_circle_v1=True,
                       admin_token="synthetic-review", account_keys=OLD_KEY)
    monkeypatch.setattr(admin_main, "settings", settings)
    monkeypatch.setattr("backend.snow_app.world_circle.admin.AccountStore", lambda *_: accounts)
    app = FastAPI()
    install(app, settings, PublicStore("", engine=engine), admin_main._authorized)
    origin = "http://localhost:19100"
    context = chrome.new_context()
    context.set_default_timeout(6000)
    errors = []
    try:
        with TestClient(app, base_url=origin) as client:
            def private_only(route):
                request = route.request
                address = urlsplit(request.url)
                if address.netloc != "localhost:19100" or not address.path.startswith(ADMIN_PREFIX + "/"):
                    errors.append("unexpected route")
                    return route.abort()
                selected = {k: v for k, v in request.headers.items()
                            if k.lower() in ("content-type", "authorization", "origin")}
                reply = client.request(request.method, address.path, content=request.post_data,
                                       headers=selected)
                route.fulfill(status=reply.status_code, headers=dict(reply.headers), body=reply.content)

            context.route("**/*", private_only)
            page = context.new_page()
            if hasattr(page, "clock"):
                page.clock.install()
            page.on("pageerror", lambda _: errors.append("script error"))
            page.on("dialog", lambda dialog: dialog.accept())
            page.goto(origin + ADMIN_PREFIX + "/console")
            assert not page.locator(".review-case").count()
            page.locator("#token").fill("wrong")
            page.get_by_text("打开审核队列").click()
            page.get_by_text("管理令牌无效", exact=False).wait_for()
            page.locator("#token").fill(settings.admin_token)
            page.get_by_text("打开审核队列").click()
            page.get_by_text(note, exact=False).wait_for()
            assert not page.locator(".review-reports b").count()
            assert "合成帖子" in page.locator(".review-context").inner_text()
            assert page.locator("#token").input_value() == ""
            page.locator(".review-decision textarea").fill("合成处置")
            page.get_by_text("下架并禁言 7 天", exact=True).click()
            page.get_by_text("此队列暂无案件。").wait_for()
            assert author(Square.feed)["mute"]["case_id"] == case
            author(moderation.appeal, api.Appeal(case_id=case, text="合成复核意见"))
            page.locator("#state").select_option("appealing")
            page.get_by_text("合成复核意见").wait_for()
            page.locator(".review-decision textarea").fill("合成撤销")
            page.get_by_text("申诉通过并撤销处理").click()
            page.get_by_text("此队列暂无案件。").wait_for()
            assert not author(Square.feed)["mute"]
            # Simulate leaving the review tab open over the root's 30-day
            # boundary. Report material must disappear even without a reload.
            clock.pass_time(days=29)
            page.locator("#state").select_option("restored")
            page.locator(".review-original").wait_for()
            page.get_by_text(note, exact=False).wait_for()
            clock.pass_time(days=1)
            if hasattr(page, "clock"):
                page.clock.fast_forward(86_400_100)
            else:
                # A resumed sleeping tab on the legacy driver must evict
                # expired content before any interaction, even without timers.
                page.evaluate("""() => {
                    const now = Date.now;
                    Date.now = () => now() + 86400100;
                    document.dispatchEvent(new Event("visibilitychange"));
                }""")
            page.get_by_text("原帖已到期", exact=False).wait_for()
            assert not page.locator(".review-original,.review-context,.review-reports").count()
            page.locator("#refresh").click()
            page.get_by_text("内容已删除或到期").wait_for()
            assert not page.locator(".review-original,.review-context,.review-reports").count()
            page.get_by_role("button", name="退出审核").click()
            assert not page.locator(".review-case").count()
            assert context.storage_state() == {"cookies": [], "origins": []}
            assert not errors
    finally:
        context.close()
