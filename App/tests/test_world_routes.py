"""The public and private ASGI surfaces, real cookies, no model or external service."""
import re
from functools import partial
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import event, text

from backend.snow_app import admin_main
from backend.snow_app.accounts.store import AccountStore
from backend.snow_app.heim_circle import PREFIX as HEIM
from backend.snow_app.public_main import create_app
from backend.snow_app.world_circle import ADMIN_PREFIX, PREFIX
from backend.snow_app.world_circle.admin import install as install_admin
from tests.test_account_routes import SESSION, Site, settings_for
from tests.test_accounts_store import sign_up, stored_text
from tests.test_world_store import synthetic_words

ORIGIN = {"Origin": "http://testserver"}
HEADER = "X-Snow-Record-Session"


def rid():
    return str(uuid4())


class Browsers:
    def __init__(self, client, site):
        self.client, self.site = client, site
        self.a, self.b, self.c = [
            sign_up(site.accounts, name + "@example.test", "账号私有名称") for name in ("a", "b", "c")
        ]

    def accept(self, *users):
        for user in users:
            self.send(user, "accept", version="world-rules-1", accepted=True)

    def send(self, user, route, status=200, /, *, prefix=PREFIX, headers=None, **body):
        self.client.cookies.clear()
        if user:
            self.client.cookies.set(SESSION, user.token)
        auth = {HEADER: user.session_id} if user else {}
        response = self.client.post(prefix + "/" + route, json=body,
                                    headers=ORIGIN | auth | (headers or {}))
        assert response.status_code == status, (route, response.status_code, response.text[:200])
        assert response.headers["cache-control"] == "no-store"
        for private in (self.a, self.b, self.c):
            for value in (private.account_id, private.token, private.session_id,
                          "@example.test", "账号私有名称"):
                assert value not in response.text
        assert "synthetic-sensitive" not in response.text
        if status == 200:
            if prefix == PREFIX and route == "review-notice":
                assert set(response.json()) == {"reports", "appeals"}
            elif prefix == PREFIX:
                assert {"me", "unread", "server_ms"} <= response.json().keys()
                assert response.json()["server_ms"] == self.site.accounts.now_ms()
            return response.json()
        return response.json()["detail"]["code"]


@pytest.fixture
def web(tmp_path, monkeypatch):
    site = Site(settings_for(tmp_path, world_circle_v1=True, admin_token="synthetic-review-token",
                             world_filter_path=synthetic_words(tmp_path)))
    monkeypatch.setattr("backend.snow_app.world_circle.admin.AccountStore",
                        partial(AccountStore, clock=site.clock))
    provider = AsyncMock(side_effect=AssertionError("world must never call a model"))
    for method in ("get", "post", "client", "stream"):
        monkeypatch.setattr(site.app.state.provider_http, method, provider)
    monkeypatch.setattr(site.app.state.chat_service, "chat", provider)
    monkeypatch.setattr("backend.snow_app.heim_circle.routes.contribute", provider)
    with TestClient(site.app) as client:
        assert client.get("/public/v1/config").json()["world_circle"] == {"enabled": True}
        yield Browsers(client, site)
        assert not site.app.state.chat_jobs and not site.app.state.active_subject_requests
        provider.assert_not_called()


def test_default_off_accounts_required_and_independent_of_private_feed(tmp_path):
    for accounts, enabled in ((False, True), (True, False), (True, True)):
        settings = settings_for(tmp_path, accounts_v1=accounts, cloud_records_v1=False, heim_circle_v1=False)
        assert settings.world_circle_v1 is False
        if enabled:
            settings = settings_for(tmp_path, accounts_v1=accounts, cloud_records_v1=False,
                                    heim_circle_v1=False, world_circle_v1=True)
        with TestClient(create_app(settings)) as client:
            config = client.get("/public/v1/config").json()
            if accounts:
                assert config["world_circle"]["enabled"] is enabled and not config["heim_circle"]["enabled"]
            else:
                assert "world_circle" not in config
            reply = client.post(PREFIX + "/feed", headers=ORIGIN, json={})
            assert reply.status_code in ({401} if accounts and enabled else {404, 405})


def test_guest_session_switch_closing_account_and_strict_player_only_actions(web):
    a, b, send = web.a, web.b, web.send
    for route, body in [
        ("feed", {}), ("profile", {"nickname": "昵称"}), ("post", {"request_id": rid(), "text": "文字"}),
        ("notifications", {}), ("cases", {}), ("blocks", {}),
    ]:
        assert send(None, route, 401, **body) == "sign_in_required"
    # The original feed contract remains intact, with explicit consent and sanction state added.
    first = send(a, "feed")
    assert {key: first[key] for key in ("items", "next_before", "me", "unread")} == {
        "items": [], "next_before": None, "me": None, "unread": 0}
    assert first["rules"]["accepted"] is False and first["mute"] is None and first["violation_count"] == 0
    assert send(a, "post", 409, text="内容", request_id=rid()) == "world_profile_required"
    assert send(a, "feed", 409, headers={HEADER: b.session_id}) == "record_session_changed"
    missing = web.client.post(PREFIX + "/feed", headers=ORIGIN, json={})
    assert missing.status_code == 409
    duplicate = web.client.post(PREFIX + "/feed", headers=[*ORIGIN.items(), (HEADER, a.session_id),
                                                            (HEADER, a.session_id)], json={})
    assert duplicate.status_code == 409
    forbidden = web.client.post(PREFIX + "/feed", headers={HEADER: a.session_id}, json={})
    assert forbidden.status_code == 403
    for extras in ({"author": "character"}, {"character_id": "character_001"}, {"player_id": "wp_123"},
                   {"account_id": a.account_id}, {"group_id": rid()}, {"audience": "friends"},
                   {"model": "synthetic-sensitive"}, {"history_summary": "synthetic-sensitive"},
                   {"attachment_id": rid()}, {"heim_post_id": rid()}, {"provider": "synthetic-sensitive"},
                   {"created_ms": 1}, {"expires_ms": 2**50}, {"server_ms": 1}, {"now_ms": 0}):
        send(a, "post", 422, text="文字", request_id=rid(), **extras)
        send(a, "feed", 422, **extras)
    send(a, "feed?character_id=abc", 422)
    assert send(a, "profile", 409, nickname="独立名字") == "world_rules_required"
    web.accept(a)
    send(a, "profile", 422, nickname="管理 员")
    send(a, "profile", 422, nickname="名" * 21)
    send(a, "profile", 422, nickname="甲", headers={"X-Snow-Recovery-Only": "1"})
    send(a, "profile", nickname="独立名字")
    for prose in ("<script>synthetic-sensitive", "ｈｔｔｐｓ：／／example.test",
                  "synthetic-sensitive@example.test", "普通\u202e文字", "刷 单返 利"):
        assert send(a, "post", 422, request_id=rid(), text=prose) == "world_content_rejected"
    send(a, "post", 422, request_id=rid(), text="超" * 1001)
    assert send(b, "feed")["me"] is None
    send(b, "profile", 409, headers={HEADER: a.session_id}, nickname="前一个账号")
    assert send(b, "feed")["me"] is None
    web.site.accounts.close(a.account_id)
    send(a, "feed", 409)
    send(a, "post", 409, request_id=rid(), text="冷静期")
    web.site.accounts.sign_out(b.account_id, b.session_id)
    send(b, "feed", 401)


def test_three_players_and_private_circle_share_no_ids_content_or_notifications(web):
    a, b, c, send = web.a, web.b, web.c, web.send
    web.accept(a, b, c)
    first = send(a, "profile", nickname="同名")["me"]
    second = send(b, "profile", nickname="同名")["me"]
    third = send(c, "profile", nickname="第三人")["me"]
    assert set(first) == {"nickname", "player_id"} and first != second
    request = rid()
    private = send(a, "post", prefix=HEIM, request_id=request, text="海姆圈合成私帖")["post"]["post_id"]
    send(b, "detail", 404, prefix=HEIM, post_id=private)
    world = send(a, "post", request_id=request, text="世界圈合成公开帖")["post"]["post_id"]
    assert send(c, "feed")["items"][0]["author"] == first
    first_comment = send(b, "comment", request_id=rid(), post_id=world, text="公开评论")
    comment = first_comment["post"]["comments"][0]["comment_id"]
    reply = send(c, "comment", request_id=rid(), post_id=world, reply_to=comment, text="公开回复")
    assert reply["post"]["comments"][-1]["author"] == third
    assert reply["post"]["comments"][-1]["reply_to"] == comment
    assert send(c, "like", post_id=world, liked=True)["post"]["liked"]
    assert not send(c, "like", post_id=world, liked=False)["post"]["liked"]
    send(c, "like", 422, post_id=world, liked=1)
    assert send(c, "detail", post_id=world)["post"]["comment_count"] == 2
    notice = send(a, "notifications")["items"][0]
    assert notice["actor"] == second and notice["kind"] == "comment" and notice["comment_id"] == comment
    assert send(b, "notifications")["items"][0]["kind"] == "reply"
    for player in (a, b, c):
        assert send(player, "notifications", prefix=HEIM)["items"] == []
        assert "世界圈合成公开帖" not in str(send(player, "feed", prefix=HEIM))
        assert "海姆圈合成私帖" not in str(send(player, "feed"))
    for prefix, invalid in [(PREFIX, private), (HEIM, world)]:
        for route, fields in [
            ("detail", {}), ("comment", {"request_id": rid(), "text": "越界"}),
            ("like", {"liked": True}), ("delete", {}),
        ]:
            send(a, route, 422, prefix=prefix, post_id=invalid, **fields)
    send(a, "comment", 422, request_id=rid(), post_id=world, reply_to=private, text="跨圈")
    send(a, "read", 422, notification_ids=[notice["notification_id"]], prefix=HEIM)
    send(a, "read", 422, notification_ids=[rid()])
    send(b, "read", 404, notification_ids=[notice["notification_id"]])
    assert send(a, "read", notification_ids=[notice["notification_id"]])["unread"] == 0
    send(a, "block", player_id=second["player_id"], blocked=True)
    assert send(a, "blocks")["items"] == [second]
    assert send(b, "feed")["items"] == []
    assert not send(a, "detail", post_id=world)["post"]["comments"]
    send(a, "block", player_id=second["player_id"], blocked=False)
    send(b, "delete", 404, post_id=world)
    send(b, "delete", post_id=world, comment_id=comment)
    send(a, "delete", post_id=world)
    assert send(a, "feed", prefix=HEIM)["items"][0]["post_id"] == private
    assert send(a, "notifications")["items"] == []
    for prefix in ("acct_heim_", "sync_", "public_request", "acct_letter_", "acct_apns_"):
        assert "世界圈合成公开帖" not in stored_text(web.site.accounts.engine, prefix)


def test_private_decisions_reports_appeals_and_refusals(web, monkeypatch):
    a, b, c, send = web.a, web.b, web.c, web.send
    web.accept(a, b, c)
    for player in (a, b, c):
        send(player, "profile", nickname="玩家")
    root = send(a, "post", request_id=rid(), text="被举报的合成动态")["post"]["post_id"]
    report = send(b, "report", post_id=root, reason="privacy", text="报告合成内容")
    case = report["case_id"]
    assert send(c, "cases")["items"] == [] and send(a, "cases")["items"] == []
    assert send(b, "cases")["items"][0]["status"] == "pending"
    decision = {"case_id": case, "action": "remove", "text": "独立合成审核"}
    for prefix in (PREFIX, ADMIN_PREFIX):
        response = web.client.post(prefix + "/decide", headers=ORIGIN, json=decision)
        assert response.status_code in (404, 405)
    app = FastAPI()
    state = web.site.app.state
    monkeypatch.setattr(admin_main, "settings", state.public_settings)
    install_admin(app, state.public_settings, state.public_store, admin_main._authorized)
    private = TestClient(app)
    auth = {"Authorization": "Bearer synthetic-review-token"}
    queue = ADMIN_PREFIX + "/cases"
    reports = ADMIN_PREFIX + "/reports"
    decide = ADMIN_PREFIX + "/decide"
    for headers in ({}, {"Authorization": "Bearer bad"}, {"Authorization": "synthetic-review-token"}):
        for path, payload in ((queue, {}), (reports, {"case_id": case}), (decide, decision)):
            denied = private.post(path, json=payload, headers=headers)
            assert denied.status_code == 403 and denied.headers["cache-control"] == "no-store"
    invalid = private.post(decide, json={"unexpected": "synthetic-sensitive"}, headers=auth)
    assert invalid.status_code == 422 and "synthetic-sensitive" not in invalid.text
    response = private.post(queue, json={"status": "pending"}, headers=auth)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    assert response.json()["items"][0]["reports"][0]["text"] == "报告合成内容"
    assert b.account_id not in response.text and a.account_id not in response.text
    page = private.post(reports, json={"case_id": case}, headers=auth).json()
    assert page["items"] == response.json()["items"][0]["reports"] and page["next_offset"] is None
    assert private.post(decide, json=decision, headers=auth).json()["status"] == "removed"
    for player in (a, b, c):
        send(player, "detail", 404, post_id=root)
    receipt = send(a, "cases")["items"][0]
    assert receipt["role"] == "author" and receipt["can_appeal"] and receipt["status"] == "removed"
    assert "报告合成内容" not in str(receipt) and "独立合成审核" not in str(receipt)
    send(c, "appeal", 404, case_id=case, text="冒用")
    send(a, "appeal", case_id=case, text="初次申诉")
    assert send(b, "cases")["items"][0]["status"] == "appealing"
    assert private.post(decide, json=decision, headers=auth).status_code == 409
    decision.update(action="uphold", text="复核维持")
    assert private.post(decide, json=decision, headers=auth).json()["status"] == "upheld"
    assert send(a, "cases")["items"][0]["status"] == "upheld"
    assert not send(a, "feed")["items"]
    assert send(a, "delete", post_id=root)["deleted"]
    assert not send(a, "cases")["items"] and not send(b, "cases")["items"]
    assert not private.post(queue, json={}, headers=auth).json()["items"]
    assert private.post(reports, json={"case_id": case}, headers=auth).status_code == 404
    private.close()


def test_world_operations_access_only_own_tables_and_session_or_rate_metadata(web):
    tables = set()

    def collect(_db, _cursor, sql, _params, _context, _many):
        tables.update(re.findall(r'\b(?:from|join|into|update)\s+"?((?:acct_|public_|sync_|vp_)\w+)',
                                 sql.lower()))

    engine, send = web.site.accounts.engine, web.send
    event.listen(engine, "before_cursor_execute", collect)
    try:
        a, b = web.a, web.b
        web.accept(a, b)
        author = send(a, "profile", nickname="同名")["me"]
        send(b, "profile", nickname="同名")
        post = send(a, "post", request_id=rid(), text="合成独立动态")["post"]["post_id"]
        send(b, "feed")
        send(b, "detail", post_id=post)
        send(b, "comment", post_id=post, request_id=rid(), text="合成独立评论")
        send(b, "like", post_id=post, liked=True)
        send(b, "report", post_id=post, reason="other")
        send(b, "cases")
        notices = send(a, "notifications")["items"]
        send(a, "read", notification_ids=[n["notification_id"] for n in notices])
        send(b, "block", player_id=author["player_id"], blocked=True)
        send(b, "blocks")
        send(a, "delete", post_id=post)
    finally:
        event.remove(engine, "before_cursor_execute", collect)
    assert {"acct_world_entry", "acct_world_notice", "acct_world_case", "acct_world_report"} <= tables
    assert {t for t in tables if not t.startswith("acct_world_")} <= {
        "acct_session", "acct_account", "acct_admin", "public_rate_limit",
    }


def test_rules_filter_rejections_and_support_are_only_visible_to_the_sender(web):
    a, b, send = web.a, web.b, web.send
    assert send(None, "rules", 401) == "sign_in_required"
    rules = send(a, "rules")["rules"]
    assert rules["text"].startswith("世界圈发言规则") and not rules["accepted"]
    assert rules["version"] == "world-rules-1" and rules["filter_ready"]
    assert send(a, "accept", 409, version="old", accepted=True) == "world_rules_required"
    assert send(a, "accept", 409, version=rules["version"], accepted=False) == "world_rules_required"
    send(a, "accept", 422, version=rules["version"], accepted=1)
    send(a, "accept", 422, version=rules["version"], accepted=True, headers={"X-Snow-Recovery-Only": "1"})
    assert not send(a, "rules")["rules"]["accepted"]
    web.accept(a)
    assert not send(b, "rules")["rules"]["accepted"]
    assert send(a, "rules")["rules"]["accepted"]
    assert send(a, "profile", 422, nickname="漾＊本 甲") == "world_content_rejected"
    send(a, "profile", nickname="不重复的昵称")
    for title in ("", "一行\n二行", "一" * 81):
        assert send(a, "post", 422, request_id=rid(), text="测试", title=title) == "invalid_request"
    post = send(a, "post", request_id=rid(), title="标题", text="正文")["post"]
    assert post["title"] == "标题" and post["summary"] == "正文"
    for route, body, label in (
            ("post", {"title": "樣夲·甲", "text": "普通"}, "涉政内容"),
            ("post", {"title": "漾本", "text": "乙"}, "色情低俗"),
            ("post", {"title": "漾本丁", "text": "漾本丙"}, None),
            ("post", {"text": "漾！本 丙"}, "暴力或违法"),
            ("comment", {"text": "样-本．乙", "post_id": post["post_id"]}, "色情低俗"),
            ("comment", {"text": "样.本丁", "post_id": post["post_id"]}, None)):
        response = web.client.post(PREFIX + "/" + route, headers=ORIGIN | {HEADER: a.session_id},
                                   json={"request_id": rid(), **body})
        assert response.status_code == 422
        detail = response.json()["detail"]
        assert "样本" not in response.text and "漾" not in response.text and "樣" not in response.text
        if label:
            assert detail["code"] == "world_content_rejected" and detail["category"] == label
        else:
            assert detail["code"] == "world_support" and "急救中心" in detail["message"]
            assert "违规" not in detail["message"] and "category" not in detail
    assert len(send(b, "feed")["items"]) == 1 and send(b, "feed")["items"][0]["comment_count"] == 0
    assert not send(a, "cases")["items"]
    web.site.app.state.public_settings.world_filter_path.unlink()
    assert send(a, "post", 503, request_id=rid(), text="内容") == "world_filter_unavailable"
    assert send(a, "comment", 503, request_id=rid(), post_id=post["post_id"],
                text="内容") == "world_filter_unavailable"
    assert not send(a, "rules")["rules"]["filter_ready"]
    assert send(a, "detail", post_id=post["post_id"])["post"]["text"] == "正文"


def test_private_console_and_immediate_mute(web, monkeypatch):
    app = FastAPI()
    state = web.site.app.state
    monkeypatch.setattr(admin_main, "settings", state.public_settings)
    install_admin(app, state.public_settings, state.public_store, admin_main._authorized)
    auth = {"Authorization": "Bearer synthetic-review-token"}
    console, queue, decide = (ADMIN_PREFIX + "/" + name for name in ("console", "cases", "decide"))
    a, b, send = web.a, web.b, web.send
    web.accept(a, b)
    send(a, "profile", nickname="作者")
    send(b, "profile", nickname="举报人名字")
    post = send(a, "post", title="合成标题", text="新帖正文", request_id=rid())["post"]["post_id"]
    case = send(b, "report", post_id=post, reason="politics", text="内部说明")["case_id"]
    with TestClient(app, base_url="http://localhost:19100") as private:
        for path in (console, console + ".js", console + ".css"):
            assert web.client.get(path, headers=auth).status_code in {404, 405}
            assert private.get(path + "?token=synthetic").status_code == 403
            assert private.get(path, headers={"Host": "untrusted.example.test"}).status_code == 403
            response = private.get(path)
            assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
            assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
            assert all(secret not in response.text for secret in ("synthetic-review-token", "新帖正文", case))
        assert private.post(queue, json={}).status_code == 403
        assert private.post(queue, json={}, headers=auth | ORIGIN).status_code == 403
        assert private.post(queue, json={}, headers=list(auth.items()) * 2).status_code == 403
        auth["Origin"] = "http://localhost:19100"
        result = private.post(queue, json={"status": "pending"}, headers=auth)
        assert "举报人名字" not in result.text
        item = result.json()["items"][0]
        assert item["title"] == "合成标题" and item["text"] == "新帖正文" and item["violation_count"] == 0
        payload = dict(case_id=case, action="mute_7d", text="仅管理可见", reason="illegal")
        assert private.post(decide, json=payload, headers=auth).status_code == 200
        mute = send(a, "feed")["mute"]
        assert mute["reason"] == "illegal" and mute["until_ms"] and mute["can_appeal"]
        response = web.client.post(PREFIX + "/profile", json={"nickname": "更名"},
                                   headers=ORIGIN | {HEADER: a.session_id})
        assert response.status_code == 403 and response.json()["detail"]["mute"] == mute
        assert "仅管理可见" not in response.text and "内部说明" not in response.text
        assert send(a, "post", 403, request_id=rid(), text="新主题") == "world_muted"
        assert send(a, "comment", 403, request_id=rid(), post_id=post, text="回复") == "world_muted"
        assert send(b, "cases")["items"][0]["reason"] == "politics"
        send(a, "appeal", case_id=case, text="申诉原文")
        assert "申诉原文" not in str(send(b, "cases"))
        pending = private.post(queue, json={"status": "appealing"}, headers=auth)
        assert pending.json()["items"][0]["history"]["appeal"]["text"] == "申诉原文"
        payload = dict(case_id=case, action="restore", text="已纠正")
        assert private.post(decide, json=payload, headers=auth).status_code == 200
        assert send(a, "feed")["mute"] is None and send(a, "feed")["violation_count"] == 0
        assert send(a, "profile", nickname="可以改名")["me"]["nickname"] == "可以改名"


def test_server_deadline_rejects_stale_clients_before_automatic_cleanup(web, monkeypatch):
    site, send = web.site, web.send
    a, b = web.a, web.b
    web.accept(a, b)
    for owner in (a, b):
        send(owner, "profile", nickname="玩家")
    create = {"title": "限时帖子", "text": "合成正文", "request_id": rid()}
    published = send(a, "post", **create)
    post = published["post"]["post_id"]
    deadline = published["server_ms"] + 30 * 86_400_000
    assert published["post"]["expires_ms"] == deadline
    site.clock.pass_time(days=29)
    a, b = (sign_up(site.accounts, name + "@example.test") for name in ("a", "b"))
    site.clock.pass_time(milliseconds=deadline - site.accounts.now_ms() - 1)
    assert send(b, "comment", post_id=post, text="晚到", request_id=rid())["post"]["expires_ms"] == deadline
    assert send(b, "like", post_id=post, liked=True)["post"]["expires_ms"] == deadline
    assert send(a, "detail", post_id=post)["post"]["expires_ms"] == deadline
    assert send(a, "notifications")["items"][0]["expires_ms"] == deadline
    case = send(b, "report", post_id=post, reason="abuse")["case_id"]
    state = site.app.state
    app = FastAPI()
    monkeypatch.setattr(admin_main, "settings", state.public_settings)
    install_admin(app, state.public_settings, state.public_store, admin_main._authorized)
    headers = {"Authorization": "Bearer synthetic-review-token"}
    with TestClient(app) as private:
        queue = ADMIN_PREFIX + "/cases"
        before = private.post(queue, json={}, headers=headers).json()
        assert before["server_ms"] == deadline - 1 and before["items"][0]["expires_ms"] == deadline
        site.clock.pass_time(milliseconds=1)
        assert private.post(queue, json={}, headers=headers).json()["items"] == []
        body = {"case_id": case, "action": "warn", "text": "已失效"}
        assert private.post(ADMIN_PREFIX + "/decide", json=body, headers=headers).status_code == 404
    assert send(a, "feed")["items"] == [] and send(a, "notifications")["unread"] == 0
    assert send(b, "cases")["items"] == []
    assert send(b, "detail", 422, post_id=post, server_ms=deadline - 1) == "invalid_request"
    assert send(b, "detail", 404, post_id=post) == "world_entry_missing"
    assert send(a, "post", 404, **create) == "world_entry_missing"
    with site.accounts.engine.connect() as db:
        assert db.execute(text("SELECT COUNT(*) FROM acct_world_entry")).scalar_one() == 2
    state.account_upkeep()
    with site.accounts.engine.connect() as db:
        assert not db.execute(text("SELECT 1 FROM acct_world_entry")).first()
    assert send(a, "post", 404, **create) == "world_entry_missing"
