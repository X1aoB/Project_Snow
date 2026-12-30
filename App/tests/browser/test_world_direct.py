"""The two candidate previews use different throwaway databases and no private console."""
import re
from unittest.mock import patch

import httpx
import pytest

from backend.snow_app.heim_circle import auto
from backend.snow_app.world_circle import reviewer
from scripts.preview_circles import ADMIN, PREVIEW, preview
from tests.browser.site import Visitor
from tests.browser.test_circles import Reader


def test_direct_disclosures_follow_the_enabled_services(chrome):
    with preview(direct=True) as (scene, _):
        me = Visitor(scene.site, chrome, phone=True)
        try:
            page = me.page
            me.run("host.go('page','about')")
            note = page.locator(".pbody .release-note[open]")
            note.get_by_text("世界圈 · 登录玩家", exact=False).wait_for()
            assert "海姆圈 · " in note.inner_text() and "互动与天气 · " in note.inner_text()
            page.goto(scene.site.origin + "/privacy/")
            page.locator('a[href="#circles"]').wait_for()
            for text in ("海姆圈 · ", "世界圈 · ", "天气 · ", "选档不会开启自动互动", "举报与申诉只在站内提醒"):
                page.locator("#circles").get_by_text(text, exact=False).first.wait_for()
            assert not scene.calls and not scene.site.spent
        finally:
            me.context.close()


def test_home_opens_both_circles_no_filter_no_unapproved_generation(chrome):
    with preview(direct=True) as (scene, private):
        assert private is None
        me = Visitor(scene.site, chrome, phone=True)
        try:
            page = me.page
            home = page.locator(".circle-home")
            home.locator('[data-circle="world"] .circle-excerpt').first.wait_for()
            assert home.locator("button.circle-summary").count() == 2
            home.locator('button[data-circle="world"]').click()
            reader = Reader(me)
            # On phones the sidebar summary is intentionally hidden. Read the
            # same full policy a first-time writer actually sees on screen.
            reader.hit("设置公开昵称")
            reader.box.get_by_text("帖子和评论直接发布", exact=False).wait_for()
            assert not reader.box.get_by_text("发布前会自动检查", exact=False).count()
            reader.box.get_by_role("checkbox", name="我已阅读，会遵守").check()
            reader.hit("确认并继续", reader.box)
            reader.box.get_by_label("世界圈公开昵称", exact=True).fill("样本甲")
            reader.submit("保存公开昵称")
            reader.hit("写帖子")
            reader.box.get_by_label("帖子标题", exact=True).fill("样本乙")
            literal = "样本丙 <b>仅文字</b> example.com"
            reader.box.locator("textarea").fill(literal)
            reader.submit("发布到世界圈")
            reader.hit("样本乙")
            reader.view.get_by_text(literal, exact=True).first.wait_for()
            assert not reader.view.locator("b").get_by_text("仅文字", exact=True).count()
            reader.hit("写评论")
            reader.box.locator("textarea").fill("样本丁")
            reader.submit("发送评论")
            reader.view.get_by_text("样本丁", exact=True).first.wait_for()
            me.run("host.go('home')")
            home.locator('button[data-circle="heim"]').click()
            reader.hit("开启自动互动")
            assert not reader.box.locator(".heim-approval input").is_checked()
            assert reader.box.get_by_role("button", name="确认并开启").is_disabled()
            reader.submit("取消")
            assert not scene.calls and not scene.site.spent
            assert literal not in reader.view.inner_text()
            # The very same login now opts into Heim. World text must not
            # accompany a scheduled generation, even with both circles live.
            isolated = []

            async def model(*args, **kwargs):
                prompts = kwargs["system_prompt"] + kwargs["user_prompt"]
                public = ("样本甲", "样本乙", literal, "样本丁")
                isolated.append(all(value not in prompts for value in public))
                return await scene.model(*args, **kwargs)

            with patch.object(auto, "simple_completion", model):
                reader.hit("开启自动互动")
                reader.box.locator(".heim-approval input").check()
                reader.submit("确认并开启")
                reader.view.locator('.heim-auto[data-state="on"]').wait_for()
                controls = page.locator("#preview-clock")
                controls.locator("summary").click()
                controls.get_by_role("button", name="下一项").click()
                controls.get_by_text("已推进", exact=False).wait_for()
                controls.locator("summary").click()
                reader.view.locator(".circle-post .circle-ai").first.wait_for()
                assert scene.calls == 1 and isolated == [True] and not scene.site.spent
                reader.hit("关闭自动互动")
                reader.view.locator('.heim-auto[data-state="off"]').wait_for()
            me.run("host.go('page','me')")
            page.locator(".pbody:visible").get_by_role("heading", name="我的", exact=True).wait_for()
            assert not page.get_by_text("世界圈管理", exact=True).count()
            assert not me.unexpected()
        finally:
            me.context.close()


def test_heim_cost_sheet_stays_operable_while_feed_is_slow(chrome):
    with preview(direct=True) as (scene, _):
        me = Visitor(scene.site, chrome, phone=True)
        page, reader, held = me.page, Reader(me), []
        path = "**/public/v2/heim/feed"
        try:
            home = page.locator('button.circle-summary[data-circle="heim"]')
            home.get_by_text("还没有动态", exact=False).wait_for()
            page.route(path, lambda route: held.append(route), times=1)
            with page.expect_request(path):
                home.click()
            try:
                reader.hit("开启自动互动")
                assert held and reader.view.get_attribute("aria-busy") == "true"
                assert reader.box.count() == 1
            finally:
                for route in held:
                    route.fallback()
            page.locator(".circle[aria-busy=false]").wait_for()
            assert not reader.box.locator(".heim-approval input").is_checked()
            assert reader.box.get_by_role("button", name="确认并开启").is_disabled()
            reader.submit("取消")
            assert not scene.calls and not scene.site.spent and not me.unexpected()
        finally:
            me.context.close()


def _verify_owner(me, phone, via_settings=False):
    page = me.page
    route = "chat" if via_settings else "me" if phone else "account"
    me.run("await host.loadAccount(); host.go('page', value)", route)
    label = "验证并设置" if via_settings else "世界圈管理" if phone else "打开世界圈管理"
    page.locator(".pbody:visible").get_by_text(label, exact=True).first.click()
    login = page.locator("dialog.login[open]")
    login.get_by_role("button", name="获取验证码").click()
    hint = login.get_by_text("本机预览不发邮件", exact=False)
    hint.wait_for()
    code = re.search(r"\d{6}", hint.inner_text()).group()
    login.get_by_role("textbox", name="6 位验证码").fill(code)
    login.locator("button[type=submit]").click()
    panel = page.get_by_role("dialog", name="世界圈管理", exact=True)
    if via_settings:
        panel.get_by_role("button", name=re.compile(r"^(开启只读|恢复发言)$")).wait_for()
        assert not panel.get_by_label("管理范围").count()
    else:
        panel.get_by_text("手账的第一页", exact=True).wait_for()
    return panel


def test_inflight_status_cannot_swallow_a_budget_choice_or_restore_the_old_setting(chrome):
    with preview(direct=True) as (scene, _):
        me = Visitor(scene.site, chrome, phone=False, viewport={"width": 1280, "height": 760})
        held = []
        try:
            page = me.page
            me.run("host.go('page','chat')")
            choices = page.get_by_role("radiogroup", name="自动互动消耗档位")
            choices.get_by_role("radio", name="标准", checked=True).wait_for()
            # Hold a real response from this isolated site across an explicit write.
            status = scene.site.origin + "/public/v2/heim/auto/status"

            def hold(route):
                reply = route.fetch(max_redirects=0)
                assert reply.status == 200
                held.append((route, reply))
                page.evaluate("() => { document.documentElement.dataset.budgetReplyHeld = 'yes' }")

            page.route(status, hold, times=1)
            me.run("document.dispatchEvent(new Event('visibilitychange'))")
            page.locator("html[data-budget-reply-held=yes]").wait_for(state="attached")
            assert len(held) == 1
            choices.get_by_role("radio", name="节省").click()
            choices.get_by_role("radio", name="节省", checked=True).wait_for(timeout=5000)
            route, reply = held.pop()
            with page.expect_response(status):
                route.fulfill(response=reply)
            me.run("await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")
            assert choices.get_by_role("radio", name="节省", checked=True).is_visible()
            assert not scene.calls and not scene.site.spent and not me.unexpected()
        finally:
            for route, reply in held:
                route.fulfill(response=reply)
            me.context.close()


@pytest.mark.parametrize("width", [320, 360, 1280])
def test_heim_budget_adjustment_before_and_after_paid_consent(chrome, width):
    with preview(direct=True) as (scene, _):
        me = Visitor(scene.site, chrome, phone=width < 800, viewport={"width": width, "height": 760})
        try:
            page = me.page
            me.run("host.go('page','chat')")
            choices = page.get_by_role("radiogroup", name="自动互动消耗档位")
            choices.get_by_role("radio", name="标准", checked=True).wait_for()
            assert not page.get_by_text("验证并设置", exact=True).count()
            assert choices.evaluate("""n => [n, n.parentElement].every(el =>
                el.scrollWidth <= el.clientWidth + 1)""")
            choices.get_by_role("radio", name="节省").click()
            choices.get_by_role("radio", name="节省", checked=True).wait_for()
            page.locator(".sr").get_by_text("每天最多 10 次", exact=False).first.wait_for()
            reader = Reader(me).go("heim")
            reader.hit("开启自动互动")
            reader.box.get_by_text("节省档 · 每天最多 10 次", exact=False).first.wait_for()
            reader.box.get_by_text("只浏览约 6 次", exact=False).first.wait_for()
            assert not reader.box.locator(".heim-approval input").is_checked()
            reader.box.locator(".heim-approval input").check()
            reader.submit("确认并开启")
            reader.view.locator('.heim-auto[data-state="on"]').wait_for()
            me.run("host.go('page','chat')")
            choices.get_by_role("radio", name="节省", checked=True).wait_for()
            choices.get_by_role("radio", name="活跃").click()
            prompt = page.get_by_role("dialog", name="提高自动互动上限？")
            prompt.get_by_text("普通日最多 46 次", exact=False).wait_for()
            prompt.get_by_role("button", name="取消").click()
            choices.get_by_role("radio", name="节省", checked=True).wait_for()
            choices.get_by_role("radio", name="标准").click()
            prompt.get_by_role("button", name="确认提高").click()
            choices.get_by_role("radio", name="标准", checked=True).wait_for()
            assert page.get_by_label("天气城市").input_value() == ""
            reader.go("heim")
            reader.view.get_by_text("标准档 · 线路", exact=False).first.wait_for()
            reader.hit("关闭自动互动")
            reader.view.locator('.heim-auto[data-state="off"]').wait_for()
            assert not scene.calls and not scene.site.spent and not me.unexpected()
        finally:
            me.context.close()


@pytest.mark.parametrize("width", [320, 360, 1280])
def test_read_only_settings_stop_a_stale_draft_keep_reporting_and_reopen(chrome, width):
    with preview(owner=True) as (scene, _):
        phone = width < 800
        shape = {"width": width, "height": 760}
        me = Visitor(scene.site, chrome, phone=phone, viewport=shape)
        viewer = Visitor(scene.site, chrome, phone=phone, viewport=shape)
        try:
            reader = Reader(viewer).go("world")
            reader.profile("测试访客")
            reader.hit("写帖子")
            reader.box.locator("textarea").fill("只读前写的未发布草稿")
            panel = _verify_owner(me, phone, via_settings=True)
            switch = panel.get_by_role("button", name="开启只读", exact=True)
            switch.click()
            modal = me.page.get_by_role("dialog", name="开启世界圈紧急只读？")
            modal.get_by_role("button", name="取消").click()
            switch.click()
            modal.get_by_role("button", name="确认开启只读").click()
            resume = panel.get_by_role("button", name="恢复发言", exact=True)
            resume.wait_for()
            assert panel.evaluate("n => n.scrollWidth <= n.clientWidth + 1")
            reader.hit("发布到世界圈", reader.box)
            reader.box.get_by_text("世界圈暂时只读", exact=False).wait_for()
            assert reader.box.locator("textarea").input_value() == "只读前写的未发布草稿"
            reader.submit("取消")
            reader.view.locator('.world-policy[data-state="paused"]').wait_for()
            assert not reader.view.get_by_role("button", name="写帖子").count()
            reader.hit("手账的第一页")
            reader.view.get_by_text("世界圈暂时只读", exact=False).wait_for()
            assert not reader.view.get_by_role("button", name="写评论").count()
            assert reader.view.get_by_role("button", name="点赞", exact=False).first.is_disabled()
            assert "举报" in reader.choices(reader.view.locator(".circle-post").first)
            resume.click()
            me.page.get_by_role("button", name="确认恢复发言", exact=True).click()
            switch.wait_for()
            reader.hit("刷新")
            reader.view.get_by_role("button", name="写评论").wait_for()
            reader.hit("回到全部帖子")
            reader.view.get_by_role("button", name="写帖子").wait_for()
            assert not scene.site.spent and not scene.calls and not me.unexpected()
            assert not viewer.unexpected("409 /public/v2/world/post")
        finally:
            viewer.context.close()
            me.context.close()


@pytest.mark.parametrize("width", [360, 1280])
def test_owner_verifies_in_app_can_clean_and_leaves_no_management_data(chrome, width):
    with preview(owner=True) as (scene, private):
        assert private is None
        with httpx.Client(trust_env=False, headers={"Origin": scene.site.origin}) as web:
            assert web.get(scene.site.origin + ADMIN).status_code == 404
            assert web.post(scene.site.origin + PREVIEW, json={"action": "rain"}).status_code == 404
        phone = width < 800
        me = Visitor(scene.site, chrome, phone=phone, viewport={"width": width, "height": 760})
        try:
            page = me.page
            panel = _verify_owner(me, phone)
            badge = page.locator(".pbody .world-notice")
            page.wait_for_function("""() =>
                document.querySelector('.pbody .world-notice')?.textContent === '举报 1 · 申诉 1'""")
            assert badge.count() == 1
            assert not panel.locator('input[type=password], [aria-label="审核一次性凭证"]').count()
            assert panel.evaluate("d => d.scrollWidth <= d.clientWidth + 1")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            select = panel.get_by_label("管理范围")
            select.select_option("comment")
            panel.get_by_text("移除评论", exact=True).click()
            confirmation = page.get_by_role("dialog", name="确认移除？", exact=True)
            confirmation.get_by_text("取消", exact=True).click()
            panel.get_by_text("移除评论", exact=True).click()
            confirmation.get_by_label("处理原因").select_option("spam")
            confirmation.get_by_text("确认移除", exact=True).click()
            panel.get_by_text("已处理。", exact=True).wait_for()
            assert not panel.get_by_text("移除评论", exact=True).count()
            select.select_option("pending")
            panel.get_by_text("合成举报说明", exact=False).first.wait_for()
            panel.get_by_text("忽略举报", exact=True).first.click()
            page.get_by_role("button", name="确认忽略举报", exact=True).click()
            panel.get_by_text("已处理。", exact=True).wait_for()
            page.wait_for_function("""() =>
                document.querySelector('.pbody .world-notice')?.textContent === '申诉 1'""")
            select.select_option("appealing")
            panel.get_by_text("这是一次模拟申诉", exact=False).first.wait_for()
            panel.get_by_text("恢复内容", exact=True).first.click()
            page.get_by_role("button", name="确认恢复内容", exact=True).click()
            panel.get_by_text("已处理。", exact=True).wait_for()
            page.wait_for_function("""() =>
                document.querySelector('.pbody .world-notice')?.textContent === '暂无待处理'""")
            select.select_option("post")
            panel.get_by_text("手账的第一页", exact=True).wait_for()
            assert not page.evaluate("""() => /wm_[a-zA-Z0-9_-]{43}|合成举报说明|模拟申诉/.test(
                JSON.stringify([localStorage,sessionStorage,location.href]))""")
            assert not page.evaluate("""() => /wm_[a-zA-Z0-9_-]{43}/.test(document.body.innerHTML)""")
            with page.expect_response("**/world/owner/leave") as left:
                if phone:
                    page.evaluate("window.dispatchEvent(new Event('pagehide'))")
                else:
                    panel.get_by_text("锁定并退出", exact=True).click()
            assert left.value.ok
            panel.wait_for(state="detached")
            assert not page.locator("dialog.world-owner").count()
            assert not scene.site.spent and not scene.calls and not me.unexpected()
        finally:
            me.context.close()


def test_lost_settings_replies_reconcile_without_resending_or_loading_owner_content(chrome):
    with preview(owner=True) as (scene, _):
        me = Visitor(scene.site, chrome, phone=True)
        page = me.page
        writes, reads = [], []

        def lose(route):
            answer = route.fetch()
            writes.append(answer.status)
            answer.dispose()
            route.abort()

        def observe(request):
            if any(request.url.endswith("/world/owner/" + k) for k in ("entries", "cases", "reports")):
                reads.append(True)

        try:
            page.on("request", observe)
            me.run("host.go('page','chat')")
            page.route("**/public/v2/heim/auto/budget", lose)
            choices = page.get_by_role("radiogroup", name="自动互动消耗档位")
            choices.get_by_role("radio", name="标准", checked=True).wait_for()
            choices.get_by_role("radio", name="节省").click()
            choices.get_by_role("radio", name="节省", checked=True).wait_for()
            assert writes == [200]
            panel = _verify_owner(me, True, via_settings=True)
            page.route("**/public/v2/world/owner/mode", lose)
            panel.get_by_role("button", name="开启只读", exact=True).click()
            page.get_by_role("button", name="确认开启只读").click()
            panel.get_by_text("没有收到切换回执", exact=False).wait_for()
            panel.get_by_role("button", name="恢复发言", exact=True).wait_for()
            assert writes == [200, 200] and not reads
            assert not scene.site.spent and not scene.calls and not me.unexpected()
        finally:
            me.context.close()


def test_lost_owner_response_requires_refresh_and_revocation_closes_the_sheet(chrome):
    with preview(owner=True) as (scene, _):
        me = Visitor(scene.site, chrome, phone=True)
        page = me.page
        writes = []

        def lose_response(route):
            # The real loopback service commits the operation. Only the reply is lost.
            answer = route.fetch()
            writes.append(answer.status)
            answer.dispose()
            route.abort()

        try:
            panel = _verify_owner(me, True)
            page.route("**/public/v2/world/owner/cleanup", lose_response)
            panel.get_by_label("管理范围").select_option("comment")
            panel.get_by_text("移除评论", exact=True).click()
            page.get_by_role("button", name="确认移除", exact=True).click()
            panel.get_by_text("处理结果未确认，请刷新核对后再操作。", exact=True).wait_for()
            panel.get_by_text("刷新", exact=True).click()
            panel.get_by_text("这里暂时没有内容。", exact=True).wait_for()
            assert writes == [200]
            panel.get_by_label("管理范围").select_option("pending")
            panel.get_by_text("合成举报说明", exact=False).first.wait_for()
            reviewer.owner_grant(scene.gate.accounts, "day@example.test", action="revoke")
            with page.expect_response("**/world/owner/cases") as denied:
                panel.get_by_text("刷新", exact=True).click()
            assert denied.value.status == 403
            panel.wait_for(state="detached")
            assert not page.get_by_text("合成举报说明", exact=False).count()
            assert not me.unexpected("403 /public/v2/world/owner/")
            assert not scene.site.spent and not scene.calls
        finally:
            me.context.close()
