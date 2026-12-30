"""Current Chromium, temporary fake accounts only. No provider, weather or SMTP access."""
from unittest.mock import AsyncMock

import pytest

from backend.snow_app.heim_circle import auto, plan, weather
from backend.snow_app.mvp_policy import MVP_CHARACTER_BY_ID
from tests.browser.site import Site
from tests.browser.test_account import register
from tests.browser.test_account_spaces import sign_out
from tests.browser.test_circles import Reader
from tests.test_heim_auto import generated, schedule
from tests.test_world_store import synthetic_words


@pytest.fixture(scope="module")
def running_site(tmp_path_factory):
    root = tmp_path_factory.mktemp("circle-foreground")
    with Site(root, world_circle_v1=True, world_filter_path=synthetic_words(root), heim_auto_v1=True,
              weather_v1=True).running() as instance:
        yield instance


@pytest.fixture(autouse=True)
def isolate_models(site, monkeypatch):
    paid = AsyncMock(return_value=generated("走廊里多了一把橘色的伞。"))
    monkeypatch.setattr(auto, "simple_completion", paid)
    monkeypatch.setattr(weather, "current", AsyncMock(return_value="小雨，18℃"))
    monkeypatch.setattr(site.app.state.chat_service.repository, "graph_edges", lambda: [])
    return paid


def test_heim_tier_is_account_scoped_even_when_opening_chat_settings_in_another_tab(visitor, isolate_models):
    me = visitor(phone=True)
    register(me)
    me.run("host.go('page','chat')")
    group = me.page.get_by_role("radiogroup", name="自动互动消耗档位")
    group.get_by_role("radio", name="标准", checked=True).wait_for()
    group.get_by_role("radio", name="活跃").click()
    group.get_by_role("radio", name="活跃", checked=True).wait_for()
    second = me.open("#page/chat")
    other = second.get_by_role("radiogroup", name="自动互动消耗档位")
    other.get_by_role("radio", name="活跃", checked=True).wait_for()
    # WebKit can suspend animation frames in a background tab. Switch back as
    # a player would before clicking Sign out. Keep observing the other tab.
    me.page.bring_to_front()
    with second.expect_event("domcontentloaded"):
        sign_out(me)
    me.started(second)
    assert other.count() == 0 and not second.locator(".heim-budget").count()
    second.close()
    register(me)
    me.run("host.go('page','chat')")
    group.get_by_role("radio", name="标准", checked=True).wait_for()
    assert not me.page.get_by_text("紧急只读", exact=True).count()
    isolate_models.assert_not_awaited()


def test_first_speech_rules_title_rejection_recovery_and_floors(visitor, isolate_models):
    me = visitor(phone=True, expected=["422 /public/v2/world/post"])
    register(me)
    reader = Reader(me).go("world")
    reader.profile("窗边的风铃")
    assert reader.view.locator(".world-policy").get_attribute("data-state") == "accepted"
    reader.hit("写帖子")
    assert reader.box.locator(".world-guidance").count() == 2
    heading = reader.box.get_by_label("帖子标题", exact=True)
    heading.fill("樣 · 本 乙")
    reader.box.locator("textarea").fill("这周的材料准备好了吗？")
    reader.hit("发布到世界圈", reader.box)
    reader.box.get_by_text("这段内容可能涉及「色情低俗」，不能发布。请修改后再发。", exact=True).wait_for()
    heading.fill("样本丁")
    reader.hit("发布到世界圈", reader.box)
    reader.box.get_by_text("当地急救中心", exact=False).wait_for()
    assert "不能发布" not in reader.box.locator(".circle-warning").inner_text()
    heading.fill("本周材料清单")
    reader.submit("发布到世界圈")
    reader.hit("本周材料清单")
    reader.hit("写评论")
    reader.box.locator("textarea").fill("先看看仓库。")
    reader.submit("发送评论")
    reader.view.get_by_text("1 楼", exact=True).wait_for()
    assert not reader.view.locator('input[type=file],.circle-ai').count()
    reader.hit("回到全部帖子")
    reader.hit("发言规则")
    reader.box.get_by_text("世界圈发言规则", exact=False).wait_for()
    assert not reader.box.get_by_role("checkbox").count()
    reader.submit("关闭规则")
    isolate_models.assert_not_awaited()


@pytest.mark.parametrize("topic", ["weather", "schedule"])
def test_consent_is_separate_city_optional_one_call_and_account_receipts(
        site, visitor, isolate_models, monkeypatch, topic):
    me = visitor()
    register(me)
    me.connect()
    clock = site.app.state.account_gate.accounts.now_ms
    actor = next(iter(MVP_CHARACTER_BY_ID))
    monkeypatch.setattr(plan, "daily", lambda *a, **k: [schedule(actor, clock()+300) | {"topic": topic}])
    reader = Reader(me).go("heim")
    reader.hit("开启自动互动")
    assert reader.box.get_by_label("天气城市").input_value() == ""
    assert reader.box.locator(".heim-approval input").is_checked() is False
    assert reader.box.get_by_role("button", name="确认并开启").is_disabled()
    assert not reader.box.locator(".heim-background").count()
    reader.submit("取消")
    isolate_models.assert_not_awaited()
    reader.hit("开启自动互动")
    reader.box.get_by_label("天气城市").select_option("北京")
    reader.box.locator(".heim-approval input").check()
    reader.submit("确认并开启")
    reader.view.get_by_text("走廊里多了一把橘色的伞。", exact=True).wait_for()
    reader.view.get_by_text("AI 生成", exact=True).first.wait_for()
    assert isolate_models.await_count == 1
    assert weather.current.await_count == int(topic == "weather")
    reader.view.get_by_text("真实天气 · 北京", exact=True).wait_for()
    assert not reader.view.locator(".heim-attribution").count()  # The source is named under 「隐私与关于」 only.
    reader.hit("自动互动设置")
    reader.box.get_by_label("天气城市").select_option("")
    reader.submit("保存设置")
    reader.view.get_by_text("海姆天气 · 按季节模拟", exact=True).wait_for()
    reader.hit("关闭自动互动")
    reader.view.locator('.heim-auto[data-state="off"]').wait_for()
    reader.hit("查看用量")
    receipt = reader.page.locator(".heim-usage .heim-receipt td")
    receipt.first.wait_for()
    assert receipt.nth(2).inner_text() == "已完成" and receipt.nth(3).inner_text() == "1"
    assert isolate_models.await_count == 1
    me.run("host.go('home')")
    me.page.locator(".circle-home .circle-excerpt").first.wait_for()
    assert not me.page.locator(".circle-home .heim-attribution").count()
    me.run("host.go('page', 'chat')")
    city = me.page.locator(".sr").get_by_label("天气城市")
    city.select_option("北京")  # It is off now, so the choice waits on this device.
    me.run("host.go('page', 'about')")
    assert me.page.locator(".heim-attribution a").first.get_attribute("rel") == "noopener noreferrer"
    me.run("host.go('page', 'chat')")
    city.wait_for()
    assert city.input_value() == "北京"
    me.run("host.go('home')")
    # Returning from settings mounts a new, initially empty summary. Wait for
    # the account's own excerpt instead of reading the loading placeholder.
    summary = me.page.locator('.circle-summary[data-circle="heim"]')
    summary.locator(".circle-excerpt .circle-ai").first.wait_for()
    assert "AI 生成" in summary.inner_text()


def test_the_panel_beside_her_is_readable_and_ends_where_the_window_does(visitor):
    """Its words grow with the window. As many posts are asked for as fit, so the page neither grows nor scrolls."""
    me = visitor()
    register(me)
    reader = Reader(me).go("world")
    reader.profile("合成看客")
    reader.publish("第一次去见她，都约在哪儿", world=True)
    reader.go("heim").publish("积压的报告终于写完了")
    for width, height, words in ((1100, 786, 15), (1280, 800, 15), (1440, 886, 15), (1440, 1001, 15), (1536, 864, 15),
                                 (1920, 911, 16), (1920, 1031, 16), (1920, 1153, 16), (2560, 1300, 16)):
        me.page.set_viewport_size({"width": width, "height": height})
        me.run("host.go('circles', 'heim')")
        with me.page.expect_request("**/world/feed") as asked:
            me.run("host.go('home')")
        for name in ("heim", "world"):
            me.page.locator(f".circle-home .circle-summary[data-circle={name}] .circle-excerpt").first.wait_for()
        found = me.run("""const root = document.querySelector('#home-surface'), node = q => root.querySelector(q);
            for (const list of root.querySelectorAll('.circle-excerpts'))  // One post stands for as many as there is room for.
              while (list.childElementCount < value) list.append(list.firstElementChild.cloneNode(true));
            const size = q => parseFloat(getComputedStyle(node(q)).fontSize), scene = node('.spotlight').getBoundingClientRect();
            return { words: Math.min(size('.circle-excerpt > b'), size('.circle-excerpt > span:not(.portrait)'), size('.quick b')),
              small: Math.min(size('.circle-excerpt > small'), size('.map-key small')) >= 13,
              grown: Math.round(scene.height - Math.min(1040, Math.max(544, innerHeight - 240))),
              scrolls: root.scrollHeight - root.clientHeight }""", asked.value.post_data_json["limit"])
        assert found == {"words": words, "small": True, "grown": 0, "scrolls": 0}, (width, height)


def test_opening_a_discussion_disables_old_inline_actions_until_the_detail_arrives(visitor, isolate_models):
    me = visitor(phone=True)
    register(me)
    reader = Reader(me).go("heim")
    reader.publish("临时测试动态")
    me.run("""const { circleClient } = await import("/modules/circles.mjs"), api = circleClient(host, "heim");
        const { items: [{ post_id }] } = await api.request("feed", { limit: 1 });
        for (const text of value) await api.request("comment", { request_id: host.newId(), post_id, text });
        api.destroy();""", ["第一句", "第二句", "第三句", "第四句"])
    reader.hit("刷新")
    reader.view.get_by_text("第四句", exact=True).wait_for()
    assert reader.view.locator(".circle-comment").count() == 3
    pending = []
    path = "**/public/v2/heim/detail"
    reader.page.route(path, lambda route: pending.append(route), times=1)
    with reader.page.expect_request(path):
        reader.hit("查看全部 4 条评论")
    field = reader.view.get_by_role("button", name="写评论", exact=True)
    try:
        assert reader.view.get_attribute("aria-busy") == "true"
        assert field.is_disabled()
        assert not reader.box.count()
    finally:
        for route in pending:
            route.fallback()
    reader.view.get_by_text("回到动态", exact=True).wait_for()
    reader.page.set_viewport_size({"width": 390, "height": 600})
    field.click()
    reader.box.locator("textarea").fill("这里可以直接回复")
    reader.submit("发送评论")
    reader.view.get_by_text("这里可以直接回复", exact=True).wait_for()
    assert reader.view.locator(".circle-comment").count() == 5
    # The heading and the bar at the bottom always stay in view. Neither may cover a new reply or a focused button.
    clear = """const edge = name => document.querySelector(name).getBoundingClientRect(), it = edge(value);
        return it.top >= edge(".circle-heading").bottom && it.bottom <= edge(".circle-answer").top"""
    me.until(clear, ".circle-comment.highlight")
    for button in (".circle-post button", ".circle-comment.highlight button"):
        me.run("document.querySelector(value).focus()", button)
        me.until(clear, button)
    # Half a line used to show below that bar. Its base has to reach the end of the page at every width.
    # The posts also keep their room: the second column waits until there is enough for both.
    for width in (390, 1024, 1240):
        reader.page.set_viewport_size({"width": width, "height": 600})
        me.until("""const page = document.querySelector(".circle-page"), box = name => document.querySelector(name).getBoundingClientRect();
            page.scrollTop = 40;
            return innerWidth === value && page.scrollHeight - page.clientHeight > 100 && page.scrollWidth === page.clientWidth
                && Math.abs(box(".circle-dock").bottom - page.getBoundingClientRect().bottom) < 1.5
                && box(".circle-answer").bottom < box(".circle-dock").bottom && box(".circle-feed").width > Math.min(490, value - 40)""", width)
    isolate_models.assert_not_awaited()


def test_home_summary_is_bounded_and_inline_replies_do_not_navigate(visitor, isolate_models):
    me = visitor(phone=True)
    register(me)
    me.run("host.go('page','heim')")
    me.page.wait_for_url("**/#circles/heim")
    reader = Reader(me)
    for label in ("书签甲", "书签乙", "书签丙", "书签丁"):
        reader.publish(label)
    reader.hit("写评论", reader.post("书签丁"))
    reader.box.locator("textarea").fill("合成回复的开头")
    reader.submit("发送评论")
    reader.post("书签丁").locator(".circle-say").click()
    reader.box.locator("textarea").fill("同一条动态下的下一句")
    reader.submit("发送回复")
    assert reader.view.locator(".circle-post").count() == 4
    reader.hit("刷新")
    reader.view.locator(".circle-recent").get_by_text("同一条动态下的下一句").wait_for()
    me.run("host.go('home')")
    summary = me.page.locator('.circle-summary[data-circle="heim"]')
    summary.locator(".circle-excerpt").first.wait_for()
    assert summary.locator(".circle-excerpt").count() == 3
    assert "书签甲" not in summary.inner_text() and "书签丁" in summary.inner_text()
    assert "书签丁" not in me.page.locator('.circle-summary[data-circle="world"]').text_content()
    assert me.run("""host.emit('account-changed',{signedIn:false});
        return !document.querySelector('.circle-home .circle-excerpt')""")
    isolate_models.assert_not_awaited()


def test_lost_disable_stops_local_calls_until_the_server_confirms(site, visitor, isolate_models, monkeypatch):
    me = visitor(expected=["503 /public/v2/heim/auto/disable"])
    register(me)
    me.connect()
    seen = []
    clock = site.app.state.account_gate.accounts.now_ms
    actor = next(iter(MVP_CHARACTER_BY_ID))
    monkeypatch.setattr(plan, "daily", lambda *a, **k: [schedule(actor, clock() + 1800)])
    reader = Reader(me).go("heim")

    def track(req):
        if "/heim/auto/" in req.url:
            seen.append(req.url.rsplit("/", 1)[1])

    me.page.on("request", track)
    me.page.route("**/heim/auto/disable", lambda route: route.fulfill(
        status=503, json={"detail": {"code": "unavailable"}}), times=1)
    reader.hit("开启自动互动")
    reader.box.locator(".heim-approval input").check()
    reader.submit("确认并开启")
    reader.hit("关闭自动互动")
    reader.view.get_by_text("尚未确认关闭", exact=False).wait_for()
    with me.page.expect_request("**/heim/auto/status"):
        reader.hit("刷新状态")
    reader.view.locator('.heim-auto[data-state="failed"]').wait_for()
    # Even a manual tick (like the local demo clock) is refused until stop is reconciled.
    assert me.run("""const {startAuto} = await import("/ui/heim-auto.js");
        const {currentLine} = await import("/modules/heim-auto.mjs");
        return await startAuto(host).act("tick",currentLine(host))""") is False
    me.page.reload()
    me.started()
    reader.view.get_by_text("尚未确认关闭", exact=False).wait_for()
    reader.hit("关闭自动互动")
    reader.view.locator('.heim-auto[data-state="off"]').wait_for()
    assert seen.count("disable") == 2 and "tick" not in seen
    isolate_models.assert_not_awaited()


def test_simulation_and_retention_distinguish_saved_posts_from_likes(
        site, visitor, isolate_models, monkeypatch):
    from datetime import timedelta

    me = visitor(phone=True)
    register(me)
    me.connect()
    accounts = site.app.state.account_gate.accounts
    actor = next(iter(MVP_CHARACTER_BY_ID))
    monkeypatch.setattr(plan, "daily", lambda *a, **k: [schedule(actor, accounts.now_ms() + 300)])
    reader = Reader(me).go("heim")
    reader.hit("开启自动互动")
    reader.box.locator(".heim-approval input").check()
    reader.submit("确认并开启")
    role = reader.post("走廊里多了一把橘色的伞。")
    role.wait_for()
    reader.hit("关闭自动互动")
    reader.view.locator('.heim-auto[data-state="off"]').wait_for()
    weather.current.assert_not_awaited()
    reader.publish("我自己的便签。")
    own = reader.post("我自己的便签。")
    assert not own.locator(".circle-favorite").count()
    reader.hit("点赞", own)
    own.get_by_role("button", name="已赞 1", exact=True).wait_for()
    reader.hit("写评论", own)
    reader.box.locator("textarea").fill("明天再来看看。")
    reader.submit("发送评论")
    reader.hit("收藏", role)
    role.locator(".circle-saved").wait_for()
    reader.hit("我的收藏")
    reader.view.locator('.circle-favorite[aria-pressed=true]').wait_for()
    assert not own.count()
    reader.hit("写评论", role)
    reader.box.locator("textarea").fill("原来是落在这里了。")
    reader.submit("发送评论")
    role.get_by_text("原来是落在这里了。", exact=True).wait_for()
    after = accounts.now() + timedelta(days=8)
    monkeypatch.setattr(accounts, "_clock", lambda: after)
    with reader.page.expect_response("**/heim/feed"):
        reader.hit("刷新")
    reader.page.locator(".circle[aria-busy=false] .circle-saved").wait_for()
    reader.hit("取消收藏", role)
    reader.box.get_by_text("这条动态已满 7 天", exact=False).wait_for()
    reader.submit("确认取消收藏")
    reader.view.get_by_text("还没有收藏。", exact=False).wait_for()
    reader.hit("动态")
    own.get_by_text("明天再来看看。", exact=True).wait_for()
    assert not role.count()
    assert isolate_models.await_count == 1


def test_status_picks_up_a_post_created_elsewhere_without_paying_twice(
        site, visitor, isolate_models, monkeypatch):
    from datetime import timedelta

    me = visitor()
    register(me)
    me.connect()
    accounts = site.app.state.account_gate.accounts
    actor = next(iter(MVP_CHARACTER_BY_ID))
    monkeypatch.setattr(plan, "daily", lambda *a, **k: [schedule(actor, accounts.now_ms() + 90_000)])
    reader = Reader(me).go("heim")
    reader.hit("开启自动互动")
    reader.box.locator(".heim-approval input").check()
    reader.submit("确认并开启")
    reader.view.locator('.heim-auto[data-state="on"]').wait_for()
    after = accounts.now() + timedelta(seconds=94)
    monkeypatch.setattr(accounts, "_clock", lambda: after)
    # Win the claim independently of the clock on the visible page. The
    # winning client never emits event notifications to that page.
    assert me.run("""const {autoClient, currentLine} = await import("/modules/heim-auto.mjs");
        const other = autoClient(host);
        try { return (await other.request("tick", currentLine(host))).changed; }
        finally { other.destroy(); }""")
    assert not reader.post("走廊里多了一把橘色的伞。").count()
    assert me.run("""const {startAuto} = await import("/ui/heim-auto.js");
        return await startAuto(host).act("status");""")
    reader.post("走廊里多了一把橘色的伞。").wait_for()
    assert me.run("""const {startAuto} = await import("/ui/heim-auto.js");
        return await startAuto(host).act("status");""")
    assert reader.view.locator(".circle-post").count() == 1
    assert isolate_models.await_count == 1
    weather.current.assert_not_awaited()


def test_pre_favorite_posts_have_a_separate_list_and_an_explicit_delete_warning(
        site, visitor, isolate_models, monkeypatch):
    from datetime import timedelta
    from types import SimpleNamespace

    from sqlalchemy import text

    from backend.snow_app.accounts.store import DAY_MS
    from backend.snow_app.heim_circle import retention
    from backend.snow_app.heim_circle.store import Feed

    me = visitor(phone=True)
    register(me)
    reader = Reader(me).go("heim")
    assert not reader.view.get_by_role("button", name="旧动态", exact=True).count()
    accounts = site.app.state.account_gate.accounts
    session = me.run("return host.state.account.session_id")

    def insert_old(prose):
        with site.test_database.begin() as db:
            account_id = db.execute(text("SELECT account_id FROM acct_session WHERE session_id=:id"),
                                    {"id": session}).scalar_one()
            feed = Feed(db, accounts, SimpleNamespace(account_id=account_id))
            uid = feed.append(next(iter(MVP_CHARACTER_BY_ID)), prose, created_ms=feed.now-45*DAY_MS)
            feed.query("DELETE FROM acct_heim_player_post WHERE account_id=:a AND post_id=:id", id=uid)

    insert_old("旧版的合成留言")
    reader.hit("刷新")
    reader.view.locator(".circle-legacy-note").filter(has_text="收藏期限尚未开始").wait_for()
    old = reader.post("旧版的合成留言")
    assert not old.count()
    reader.hit("旧动态")
    old.locator(".circle-legacy").filter(has_text="收藏期限尚未开始").wait_for()
    deadline = accounts.now_ms()+7*DAY_MS
    monkeypatch.setattr(retention, "grace_deadline", lambda db: deadline)
    with reader.page.expect_response("**/heim/feed"):
        me.run("document.dispatchEvent(new Event('visibilitychange'))")
    old.locator(".circle-legacy").filter(has_text="前收藏").wait_for()
    reader.hit("收藏", old)
    reader.view.get_by_text("没有待收藏的旧动态", exact=False).wait_for()
    reader.hit("我的收藏")
    old.locator(".circle-saved").wait_for()
    reader.hit("取消收藏", old)
    reader.box.get_by_text("取消收藏会立即删除", exact=False).wait_for()
    reader.submit("取消")
    old.locator(".circle-saved").wait_for()
    reader.hit("动态")
    reader.view.locator(".circle-legacy-note").wait_for()
    assert not old.count()
    reader.hit("我的收藏")
    old.locator(".circle-saved").wait_for()
    reader.hit("取消收藏", old)
    reader.submit("确认取消收藏")
    reader.view.get_by_text("还没有收藏。", exact=False).wait_for()
    insert_old("尚未收藏的历史动态")
    reader.hit("旧动态")
    reader.post("尚未收藏的历史动态").wait_for()
    after = accounts.now() + timedelta(days=7)
    monkeypatch.setattr(accounts, "_clock", lambda: after)
    reader.hit("刷新")
    reader.view.get_by_role("button", name="动态", exact=True, pressed=True).wait_for()
    reader.view.get_by_role("button", name="旧动态", exact=True).wait_for(state="detached")
    assert not reader.post("尚未收藏的历史动态").count()
    isolate_models.assert_not_awaited()
