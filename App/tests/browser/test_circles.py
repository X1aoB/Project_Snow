"""Exercise both circles through the real login and public UI, with synthetic text and a fake model."""

import re
from unittest.mock import AsyncMock

import pytest

from backend.snow_app.heim_circle import generation
from tests.browser.site import Site
from tests.browser.test_account import SYNC, fill_in, register
from tests.browser.test_account_spaces import sign_out
from tests.browser.test_conversation import lose_answer
from tests.test_heim_routes import generated
from tests.test_world_store import synthetic_words


@pytest.fixture(scope="module")
def running_site(tmp_path_factory):
    root = tmp_path_factory.mktemp("circles")
    with Site(
        root, world_circle_v1=True, heim_circle_v1=True, world_filter_path=synthetic_words(root)
    ).running() as instance:
        yield instance


@pytest.fixture
def model(monkeypatch):
    fake = AsyncMock(return_value=generated("也带上我吧。", True))
    monkeypatch.setattr(generation, "simple_completion", fake)
    return fake


class Reader:
    def __init__(self, me):
        self.me = me
        self.page = me.page
        self.view = self.page.locator(".circle")
        self.box = self.page.locator("dialog.circle-sheet[open]")

    def go(self, name):
        self.me.run("host.go('circles',value)", name)
        self.page.locator(
            f".circle[data-circle={name}][aria-busy=false] .circle-feed > :first-child"
        ).wait_for()
        return self

    def hit(self, name, scope=None):
        (scope or self.view).get_by_role("button", name=name, exact=True).first.click()

    def more(self, name, scope=None):
        """What is needed less often stands behind one button."""
        self.hit("更多", scope)
        self.page.locator(".menu").get_by_role("menuitem", name=name, exact=True).click()

    def choices(self, scope):
        self.hit("更多", scope)
        names = self.page.locator(".menu").get_by_role("menuitem").all_inner_texts()
        self.page.keyboard.press("Escape")
        self.page.locator(".menu").wait_for(state="detached")
        return [name.strip() for name in names]

    def submit(self, name):
        self.hit(name, self.box)
        self.box.wait_for(state="detached")
        self.page.locator(".circle[aria-busy=false]").wait_for()

    def profile(self, name):
        self.hit("设置公开昵称")
        consent = self.box.get_by_role("checkbox", name="我已阅读，会遵守")
        consent.wait_for()
        assert not consent.is_checked()
        assert self.box.get_by_role("button", name="确认并继续").is_disabled()
        consent.check()
        self.hit("确认并继续", self.box)
        self.box.get_by_label("世界圈公开昵称", exact=True).fill(name)
        self.submit("保存公开昵称")
        return re.search(r"wp_[0-9a-f]{12}", self.view.locator(".circle-profile").inner_text()).group()

    def publish(self, text, *, world=False):
        self.hit("写帖子" if world else "写动态")
        self.box.locator("textarea").fill(text)
        self.submit("发布到世界圈" if world else "发布到海姆圈")
        self.view.get_by_text(text, exact=True).first.wait_for()

    def invite(self):
        self.more("邀请回应")
        self.box.locator(".circle-people button").first.click()
        self.box.get_by_text("确认费用并邀请", exact=True).wait_for()

    def post(self, text):
        return self.view.locator(".circle-post").filter(has_text=text).first


def test_paid_invitation_only_resumes_by_receipt_and_never_borrows_public_context(visitor, model):
    me = visitor(phone=True)
    register(me)
    me.connect()
    r = Reader(me).go("world")
    r.profile("合成看客")
    r.publish("只有广场知道的纸飞机", world=True)
    r.go("heim")
    r.publish("去看晚霞吧")
    assert "纸飞机" not in r.view.inner_text()
    r.invite()
    r.submit("取消")
    model.assert_not_awaited()

    ids = []
    r.page.on(
        "request",
        lambda req: (
            ids.append((req.url.split("/")[-1], req.post_data_json["request_id"]))
            if req.url.endswith(("/heim/generate", "/heim/receipt"))
            else None
        ),
    )
    lose_answer(r.page, "**/heim/generate")
    lose_answer(r.page, "**/heim/receipt")
    r.invite()
    r.submit("确认费用并邀请")
    r.view.get_by_text("仅查询结果", exact=True).wait_for()
    assert model.await_count == 1
    assert "纸飞机" not in str(model.await_args)
    assert "去看晚霞吧" in str(model.await_args)
    r.go("world")
    assert "晚霞" not in r.view.inner_text() and not r.view.locator(".circle-ai").count()
    r.go("heim")
    r.view.get_by_text("她已回应。").wait_for()
    assert "调用 1 次" in r.view.inner_text()
    assert [path for path, uid in ids] == ["generate", "receipt", "receipt"]
    assert len({uid for path, uid in ids}) == 1
    answer = r.view.locator(".circle-comment")
    answer.get_by_text("AI 生成", exact=True).wait_for()
    assert "也带上我吧" in answer.inner_text()
    assert r.view.get_by_role("button", name="点赞 1", exact=True).count() == 1
    assert me.run("return host.state.characters.some(item => item.display_name === value)",
                  r.view.locator(".circle-likes").inner_text().split("：")[-1].strip())
    answer.locator(".circle-say").click()
    r.box.locator("textarea").fill("好呀")
    r.submit("发送回复")
    assert r.view.locator(".circle-comment").count() == 2
    r.hit("互动 2")
    r.view.locator(".circle-notice").first.wait_for()
    r.hit("将当前列表标为已读")
    r.view.get_by_role("button", name="互动", exact=True).wait_for()
    r.view.locator(".circle-notice").first.click()
    r.hit("回到互动")
    r.hit("动态")
    r.view.locator(".circle-comment").first.wait_for()
    assert model.await_count == 1
    assert me.run("""const receipts=(await host.storeAll("app_state")).filter(x=>x.source==="heim");
        const day = (await import('/ui/dom.js')).dayKey(Date.now());
        const stats = await (await host.logic()).usage.byOwner(day);
        return receipts.length===1 && receipts[0].usage.total_tokens===30 &&
          stats.some(row=>row.calls===1 && row.hers===0 && row.tokens===30)""")
    assert not me.run("return !!host.localPreferences.getItem('project-snow-public:heim-pending:1')")


def test_guest_home_entry_and_private_drafts_removed_when_switching_space_or_account(visitor, model):
    me = visitor(phone=True)
    r = Reader(me)
    me.run("host.go('page','me')")
    r.page.get_by_role("heading", name="我的", exact=True).wait_for()
    assert "海姆圈" not in r.page.locator(".pbody").inner_text()
    assert "世界圈" not in r.page.locator(".pbody").inner_text()
    me.run("host.go('home')")
    r.page.locator(".circle-home .circle-summary[data-circle=world]").wait_for()
    attempts = []
    r.page.on("request", lambda req: attempts.append(req.url) if "/public/v2/" in req.url else None)
    r.page.locator(".circle-home .circle-summary[data-circle=heim]").click()
    r.page.locator(".circle-guest").wait_for()
    assert not [url for url in attempts if any(path in url for path in ("/account", "/world/", "/heim/"))]
    r.page.go_back()
    r.page.locator(".circle-home").wait_for()
    # Both stored legacy routes still resolve outside settings without another history entry.
    me.run("host.go('page','world')")
    r.page.wait_for_url("**/#circles/world")
    r.page.locator(".circle-guest").wait_for()
    assert not r.view.count()
    register(me)
    r.go("heim")
    r.publish("合成小雨伞")
    r.hit("写动态")
    r.box.locator("textarea").fill("未发出的草稿")
    r.go("world")
    assert not r.box.count()
    assert "合成小雨伞" not in r.page.locator("body").text_content()
    r.go("heim")
    r.hit("写动态")
    assert r.box.locator("textarea").input_value() == ""
    r.submit("取消")
    sign_out(me)
    register(me)
    r.go("heim")
    assert "合成小雨伞" not in r.view.inner_text()
    assert not r.view.locator(".circle-post").count()
    model.assert_not_awaited()


@pytest.mark.parametrize("name", ["heim", "world"])
def test_account_cooling_period_closes_open_circles_on_another_device(visitor, model, name):
    me = visitor(phone=True)
    other = visitor()
    username = register(me)
    me.run(SYNC)
    fill_in(other, username)
    other.until("return host.state.account?.signed_in && !host.state.cloud?.working")
    reader = Reader(me).go(name)
    if name == "world":
        reader.profile("合成小窗")
    post = "隔日再看这场合成雪"
    reader.publish(post, world=name == "world")
    reader.hit("写帖子" if name == "world" else "写动态")
    reader.box.locator("textarea").fill("尚未发送的合成文字")
    other.run("""await host.v2('/account/close',{method:'POST',body:'{}'})""")
    assert me.run("""const session=host.state.account.session_id;
        const refreshed=await host.loadAccount({verifyOnly:true});
        return refreshed?.session_id===session && !!refreshed.account.purge_after_ms""")
    reader.box.wait_for(state="detached")
    reader.view.wait_for(state="detached")
    assert post not in me.page.locator("body").text_content()
    me.run("host.go('page','me')")
    me.page.get_by_role("heading", name="我的", exact=True).wait_for()
    assert "海姆圈" not in me.page.locator(".pbody").inner_text()
    assert "世界圈" not in me.page.locator(".pbody").inner_text()
    other.run("""await host.v2('/account/reopen',{method:'POST',body:'{}'})""")
    assert me.run("return !(await host.loadAccount({verifyOnly:true})).account.purge_after_ms")
    reader.go(name)
    reader.view.get_by_text(post, exact=True).first.wait_for()
    reader.hit("写帖子" if name == "world" else "写动态")
    assert reader.box.locator("textarea").input_value() == ""
    reader.submit("取消")
    model.assert_not_awaited()


def test_post_retry_uses_one_id_and_expired_reads_cannot_repaint(visitor, model):
    me = visitor()
    register(me)
    r = Reader(me).go("heim")
    sent = []
    r.page.on(
        "request",
        lambda req: sent.append(req.post_data_json["request_id"]) if req.url.endswith("/heim/post") else None,
    )
    lose_answer(r.page, "**/heim/post")
    r.hit("写动态")
    text = "只是文字 <i>合成样本</i>"
    r.box.locator("textarea").fill(text)
    r.hit("发布到海姆圈", r.box)
    r.box.get_by_text("还没有确认结果", exact=False).wait_for()
    r.submit("发布到海姆圈")
    assert len(sent) == 2 and sent[0] == sent[1]
    assert r.view.locator(".circle-post").count() == 1
    assert r.view.locator(".circle-text").text_content() == text
    assert not r.view.locator(".circle-text i").count()

    me.run("""const save=host.v2; host.v2=async(...args)=>{
        const data=await save(...args);
        if(args[0]==='/heim/feed') await new Promise(ok=>window.releasePrivate=()=>{host.v2=save; ok()});
        return data;
    }""")
    r.hit("刷新")
    me.until("return typeof window.releasePrivate==='function'")
    r.go("world")
    me.run("window.releasePrivate(); await wait(80)")
    assert "合成样本" not in r.page.locator("body").text_content()
    r.go("heim")
    r.hit("写动态")
    r.box.locator("textarea").fill("切换账号前的草稿")
    me.run("host.emit('account-changed',{signedIn:false})")
    r.box.wait_for(state="detached")
    assert not r.view.locator(".circle-post").count()
    model.assert_not_awaited()


def test_public_plaza_same_nickname_three_players_replies_block_report_and_delete(visitor, model, site):
    players = [visitor(phone=i == 0) for i in range(3)]
    for player in players:
        register(player)
    a, b, c = [Reader(person).go("world") for person in players]
    public_a, public_b, public_c = (reader.profile("合成朋友") for reader in (a, b, c))
    assert len({public_a, public_b, public_c}) == 3
    text = "谁来分享窗外的风景"
    a.publish(text, world=True)
    b.go("heim")
    assert text not in b.view.inner_text()
    b.go("world")
    assert "#" + public_a[-6:] in b.post(text).inner_text()
    b.hit("点赞", b.post(text))
    b.post(text).get_by_role("button", name="已赞 1", exact=True).wait_for()
    b.hit("评论 0", b.post(text))
    b.view.get_by_role("button", name="回到全部帖子", exact=True).wait_for()
    assert public_a in b.post(text).inner_text()
    b.hit("写评论")
    b.box.locator("textarea").fill("看见了一朵云")
    b.submit("发送评论")
    assert public_b in b.view.locator(".circle-comment").inner_text()
    a.hit("刷新")
    a.hit("互动 2")
    a.view.locator(".circle-notice").first.wait_for()
    assert all(public_b in it.inner_text() for it in a.view.locator(".circle-notice").all())
    a.view.locator(".circle-notice").first.click()
    a.view.get_by_text("看见了一朵云").wait_for()
    a.hit("回复")
    a.box.locator("textarea").fill("是什么颜色的")
    a.submit("发送回复")
    b.hit("回到全部帖子")
    b.hit("刷新")
    b.hit("互动 1")
    b.view.locator(".circle-notice").first.click()
    b.view.get_by_text("是什么颜色的").wait_for()
    b.more("举报", b.view.locator(".circle-post"))
    b.box.locator("select").select_option("other")
    b.box.locator("textarea").fill("只供审核的合成说明")
    b.submit("提交举报")
    b.hit("回到互动")
    b.hit("处理回执")
    b.view.get_by_text("我的举报 · 等待处理").wait_for()
    b.hit("全部帖子")
    b.more("屏蔽", b.post(text))
    b.submit("屏蔽")
    assert not b.post(text).count()
    c.hit("刷新")
    c.hit("评论 2", c.post(text))
    c.view.get_by_text("是什么颜色的").wait_for()
    assert not c.view.get_by_text("只供审核的合成说明").count()
    for scope in [c.view.locator(".circle-post"), *c.view.locator(".circle-comment").all()]:
        assert c.choices(scope) == ["举报", "屏蔽"]
    b.hit("已屏蔽")
    b.hit("解除屏蔽")
    b.submit("解除屏蔽")
    b.hit("全部帖子")
    b.post(text).wait_for()
    assert a.choices(a.view.locator(".circle-post")) == ["删除"]
    a.more("删除", a.view.locator(".circle-post"))
    a.submit("删除")
    b.hit("刷新")
    b.page.locator(".circle[aria-busy=false]").wait_for()
    assert not b.post(text).count()
    model.assert_not_awaited()
    assert not site.spent


def test_manual_private_post_like_reply_and_cleanup_without_model(visitor, model):
    me = visitor(phone=True)
    register(me)
    r = Reader(me).go("heim")
    r.page.set_viewport_size({"width": 320, "height": 640})
    r.publish("一条很长的动态" * 50)
    r.hit("点赞")
    r.view.get_by_role("button", name="已赞 1", exact=True).wait_for()
    r.hit("写评论")
    r.box.locator("textarea").fill("合成标记甲")
    r.submit("发送评论")
    r.view.locator(".circle-say").click()
    r.box.locator("textarea").fill("合成标记乙")
    r.submit("发送回复")
    assert r.view.locator(".circle-comment").count() == 2
    assert me.run("const root = document.querySelector('.pbody');return root.scrollWidth<=root.clientWidth+1")
    # The look after the deletion fails. The comment and the reply below it are gone all the same.
    r.page.route("**/public/v2/heim/detail", lambda route: route.abort(), times=1)
    r.more("删除", r.view.locator(".circle-comment").first)
    r.submit("删除")
    r.view.locator(".circle-status").get_by_text("还没有确认结果", exact=False).wait_for()
    assert not r.view.locator(".circle-comment").count()
    assert r.view.get_attribute("data-view") == "list"
    r.hit("刷新")
    r.view.locator(".circle-post").wait_for()
    assert not r.view.locator(".circle-comment").count()
    r.more("删除", r.view.locator(".circle-post"))
    r.submit("删除")
    assert not r.view.locator(".circle-post").count()
    model.assert_not_awaited()


def test_when_private_timeline_is_closed_only_the_pending_fee_can_be_queried(visitor, model):
    me = visitor()
    register(me)
    request_id = me.run("""await host.state.accountReady;
        const id = host.newId();
        host.state.config.heim_circle.enabled = false;
        host.localPreferences.setItem("project-snow-public:heim-pending:1",id);
        return id;""")
    visited = []
    speaker, started = me.run("return [host.state.characters[0].character_id, Date.now()]")

    def cost(route):
        req = route.request
        visited.append(req.url.split("/")[-1])
        assert req.post_data_json == {"request_id": request_id}
        assert req.headers.get("x-snow-record-session")
        route.fulfill(
            json={
                "request_id": request_id,
                "status": "completed",
                "character_id": speaker,
                "started_ms": started,
                "usage": {
                    "kind": "heim",
                    "provider_calls": 1,
                    "input_tokens": 31,
                    "output_tokens": 11,
                    "total_tokens": 42,
                },
            }
        )

    me.page.route("**/heim/*", cost)
    me.run("host.go('page','usage')")
    body = me.page.locator(".page .pbody")
    button = body.get_by_role("button", name="仅查询上次邀请")
    button.wait_for()
    assert visited == []
    assert not me.page.locator(".circle").count()
    assert not me.page.locator(".pnav").get_by_role("button", name="海姆圈").count()
    me.run("""await host.v2('/account/close',{method:'POST',body:'{}'});
        await host.loadAccount({verifyOnly:true})""")
    button.wait_for(state="detached")
    assert visited == []
    assert me.run("return host.localPreferences.getItem('project-snow-public:heim-pending:1')") == request_id
    me.run("""await host.v2('/account/reopen',{method:'POST',body:'{}'});
        await host.loadAccount({verifyOnly:true})""")
    button.click()
    body.get_by_text("总词元 42", exact=False).wait_for()
    button.wait_for(state="hidden")
    assert visited == ["receipt"]
    assert not me.run("return host.localPreferences.getItem('project-snow-public:heim-pending:1')")
    model.assert_not_awaited()
