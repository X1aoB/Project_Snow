"""Check the actual one-command launcher on its own loopback sockets."""
from urllib.parse import urlsplit

import httpx
import pytest

from scripts.preview_circles import ADMIN, PREVIEW, RESERVED, preview
from tests.browser.site import Visitor
from tests.browser.test_circles import Reader


@pytest.fixture(scope="module")
def demo():
    with preview() as instance:
        yield instance


def test_private_page_and_clock_are_isolated(demo, chrome):
    scene, private = demo
    public = scene.site.origin
    assert urlsplit(public).port != urlsplit(private).port
    assert not {urlsplit(public).port, urlsplit(private).port} & RESERVED
    with httpx.Client(trust_env=False) as web:
        assert web.get(public + ADMIN).status_code == 404
        assert web.post(public + PREVIEW, json={"action": "hour"}).status_code == 403
        assert web.post(private.removesuffix("console") + "cases", json={}).status_code == 403
        assert "set-cookie" not in web.get(public).headers
    context = chrome.new_context()
    try:
        page = context.new_page()
        page.goto(private)
        page.get_by_role("button", name="打开审核队列").click()
        page.locator(".review-case").get_by_text("合成示例，待处理的举报。", exact=False).first.wait_for()
        page.locator(".review-tools select").select_option("appealing")
        page.locator(".review-case").get_by_text("这是一次模拟申诉", exact=False).first.wait_for()
    finally:
        context.close()


def test_preview_has_two_authors_a_clock_and_moderated_players(demo, chrome):
    scene, _ = demo
    me = Visitor(scene.site, chrome)
    try:
        reader = Reader(me).go("world")
        reader.hit("手账的第一页")
        reader.view.get_by_text("1 楼", exact=True).wait_for()
        assert "初霁" in reader.view.inner_text() and "纸船" in reader.view.inner_text()
        reader.go("heim")
        controls = me.page.locator("#preview-clock")

        def switch(name):
            controls.locator("summary").click()
            with me.page.expect_navigation(wait_until="load"):
                controls.locator("select").select_option(name)
            controls.locator("select:enabled").wait_for(state="attached")

        def enable(city=False):
            reader.hit("开启自动互动")
            if city:
                reader.box.get_by_label("天气城市").select_option("北京")
            reader.box.locator(".heim-approval input").check()
            reader.submit("确认并开启")
            reader.view.locator('.heim-auto[data-state="on"]').wait_for()

        def advance():
            controls.locator("summary").click()
            controls.get_by_role("button", name="下一项").click()
            controls.get_by_text("已推进", exact=False).wait_for()
            controls.locator("summary").click()
            reader.view.locator(".circle-post .circle-ai").first.wait_for()

        enable()
        advance()
        reader.hit("写动态")
        reader.box.locator("textarea").fill("今天准备做一点小点心。")
        reader.submit("发布到海姆圈")
        controls.locator("summary").click()
        controls.get_by_role("button", name="看完今天").click()
        controls.get_by_text("今天的排期已看完。").wait_for(timeout=105000)
        controls.locator("summary").click()
        # Wait for the last scheduled post even when the final reload is still in flight.
        authors = reader.view.locator(".circle-post > .byline:has(.circle-ai) b")
        authors.nth(5).wait_for()
        assert len(set(authors.all_text_contents())) == authors.count() == 6
        assert reader.view.locator(".circle-post").count() == 7
        reader.view.locator(".circle-recent").first.wait_for()
        switch("warned")
        reader.hit("处理回执")
        reader.view.get_by_text("这是第 1 次警告", exact=False).wait_for()
        switch("muted")
        reader.view.locator(".world-muted").wait_for()
        assert "禁言" in reader.view.inner_text()
        switch("rain")
        enable()
        advance()
        reader.view.get_by_text("雨滴从伞尖滑下来", exact=False).first.wait_for()
        switch("birthday")
        enable()
        advance()
        reader.view.get_by_text("生日愿望要是能分期许就好了", exact=False).first.wait_for()
        switch("festival")
        enable()
        advance()
        reader.view.get_by_text("星祈节的纸星星", exact=False).first.wait_for()
        assert not me.unexpected()
    finally:
        me.context.close()


def test_reviewer_preview_exchanges_once_and_cannot_rewind_the_account(chrome):
    import secrets

    password = secrets.token_urlsafe(18)
    with preview(reviewer_password=password) as (scene, private):
        public = scene.site.origin
        with httpx.Client(trust_env=False, headers={"Origin": public}) as web:
            assert web.get(public + ADMIN).status_code == 404
            assert web.post(public + PREVIEW, json={"action": "rain"}).status_code == 404
            assert web.post(public + "/public/v2/account/logout", json={}).status_code == 403
            assert web.post(private.removesuffix("console") + "cases", json={}).status_code == 403
            assert password not in web.get(private).text
        me = Visitor(scene.site, chrome, phone=True)
        other = chrome.new_context()
        other.set_default_timeout(10000)
        try:
            me.run("await host.loadAccount(); host.go('page', 'me')")
            main = me.page
            assert not main.locator("#preview-clock").count()
            main.locator(".pbody:visible").get_by_text("审核中心", exact=True).first.click()
            panel = main.get_by_role("dialog", name="审核中心", exact=True)
            panel.get_by_text("验证身份并获取凭证", exact=True).click()
            verify = main.locator("dialog.login[open]")
            verify.get_by_text("邮箱密码", exact=True).click()
            verify.locator("input[type=password]").fill(password)
            verify.locator("button[type=submit]").click()
            code = panel.get_by_label("审核一次性凭证")
            code.wait_for()
            console = other.new_page()
            console.goto(private)
            field = console.get_by_label("审核一次性凭证", exact=True)
            assert field.input_value() == ""
            field.fill(code.input_value())
            console.get_by_text("打开审核队列", exact=True).click()
            cases = console.locator(".review-case")
            cases.get_by_text("合成示例，待处理的举报。", exact=False).first.wait_for()
            assert not main.get_by_text("合成示例，待处理的举报。", exact=False).count()
            assert field.input_value() == ""
            panel.get_by_text("锁定审核台", exact=True).click()
            panel.get_by_text("审核台已锁定", exact=False).wait_for()
            console.get_by_text("刷新", exact=True).click()
            console.get_by_text("凭证失效", exact=False).wait_for()
            assert not cases.count()
            assert not me.unexpected() and not scene.site.spent
        finally:
            other.close()
            me.context.close()
