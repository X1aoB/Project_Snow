"""Direct publication is explicit, independent of shared filters, mail and paid providers."""
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.snow_app.accounts.routes import PREFIX as ACCOUNT
from backend.snow_app.heim_circle import PREFIX as HEIM
from backend.snow_app.world_circle import reviewer, rules
from backend.snow_app.world_circle.owner import HEADER as OWNER_KEY
from backend.snow_app.world_circle.owner import OWNER
from tests.test_account_routes import SESSION, Site, settings_for
from tests.test_accounts_store import sign_up
from tests.test_world_review_access import PROOF
from tests.test_world_routes import HEADER, ORIGIN, PREFIX, Browsers, rid


@pytest.fixture
def direct(tmp_path, monkeypatch):
    site = Site(settings_for(tmp_path, world_circle_v1=True, world_direct_v1=True,
                             heim_circle_v1=True, heim_auto_v1=True, weather_v1=True))
    for module in ("world_circle.store", "heim_circle.topics"):
        monkeypatch.setattr("backend.snow_app." + module + ".load_filter",
                            lambda *_a, **_k: pytest.fail("unexpected filter"))
    provider = AsyncMock(side_effect=AssertionError("posting without automation never calls a provider"))
    for method in ("get", "post", "client", "stream"):
        monkeypatch.setattr(site.app.state.provider_http, method, provider)
    monkeypatch.setattr(site.app.state.chat_service, "chat", provider)
    monkeypatch.setattr("backend.snow_app.heim_circle.auto.simple_completion", provider)
    with TestClient(site.app) as client:
        config = client.get("/public/v1/config").json()
        assert config["world_circle"] == {"enabled": True, "direct_publish": True}
        heim = config["heim_circle"]
        assert heim["enabled"] and heim["weather_enabled"] and heim["auto_enabled"]
        assert not heim["worker_enabled"]
        yield Browsers(client, site)
        provider.assert_not_called()


def join(web, *users):
    for user in users:
        web.send(user, "accept", version=rules.DIRECT_VERSION, accepted=True)
        web.send(user, "profile", nickname="样本甲")


def test_direct_post_is_immediately_readable_no_filter_or_external_side_effects(direct):
    a, b, c, send = direct.a, direct.b, direct.c, direct.send
    policy = send(a, "feed")["rules"]
    assert policy["filter_ready"] and not policy["accepted"] and "直接发布" in policy["text"]
    assert policy["version"] != rules.VERSION and "自动检查" not in policy["text"]
    assert send(a, "accept", 409, version=rules.VERSION, accepted=True) == "world_rules_required"
    assert send(a, "profile", 409, nickname="普通玩家") == "world_rules_required"
    join(direct, a, b, c)
    data = dict(request_id=rid(), title="样本乙", text="样本丙 <b>仅作为文字</b> example.com")
    result = send(a, "post", **data)
    post = result["post"]["post_id"]
    assert send(b, "feed")["items"][0]["text"] == data["text"]
    assert send(a, "post", **data)["idempotent_replay"]
    assert send(a, "post", 409, **(data | {"text": "冲突"})) == "request_id_conflict"
    message = send(b, "comment", request_id=rid(), post_id=post, text="样本丁")
    assert message["post"]["comments"][0]["text"] == "样本丁"
    assert send(c, "like", post_id=post, liked=True)["post"]["like_count"] == 1
    with direct.site.accounts._begin() as db:
        assert not db.execute(text("SELECT 1 FROM acct_world_case")).first()
    for who in (b, c):
        send(who, "report", post_id=post, reason="other")
    assert send(c, "detail", post_id=post)["post"]["text"] == data["text"]
    assert send(a, "feed")["mute"] is None
    with direct.site.accounts._begin() as db:
        assert not db.execute(text("SELECT 1 FROM acct_world_email_outbox")).first()
        assert db.execute(text("SELECT status FROM acct_world_case")).scalar_one() == "pending"
    private = send(a, "post", prefix=HEIM, request_id=rid(), text="合成海姆内容")["post"]
    assert send(b, "feed", prefix=HEIM)["items"] == []
    assert data["text"] not in str(send(a, "feed", prefix=HEIM))
    assert private["text"] not in str(send(a, "feed"))


def test_direct_keeps_player_identity_session_plain_text_and_rate_limits(direct):
    a, b, send = direct.a, direct.b, direct.send
    join(direct, a, b)
    assert send(None, "feed", 401) == "sign_in_required"
    assert send(a, "feed", 409, headers={HEADER: b.session_id}) == "record_session_changed"
    send(b, "profile", 422, nickname="管理员")
    for value in ("   ", "\u202e昵称"):
        send(a, "post", 422, text=value, request_id=rid())
    for key in ("character_id", "account_id", "role", "direct", "owner", "approved"):
        send(b, "post", 422, request_id=rid(), text="合成内容", **{key: "synthetic"})
    for _ in range(3):
        post = send(a, "post", request_id=rid(), text="普通帖子")["post"]["post_id"]
    assert send(a, "post", 429, request_id=rid(), text="第四条") == "world_rate_limit"
    assert send(b, "delete", 404, post_id=post) == "world_entry_missing"
    send(a, "delete", post_id=post)
    assert send(b, "detail", 404, post_id=post) == "world_entry_missing"


def test_production_policy_needs_no_word_file_and_publishing_is_not_an_owner_grant(tmp_path):
    origin = "https://snow.example.test"
    site = Site(settings_for(tmp_path, allow_insecure_dev=False, public_origin=origin,
                             world_circle_v1=True, world_direct_v1=True))
    with TestClient(site.app):
        user = sign_up(site.accounts)
        browser = site.browser(origin)
        browser.client.cookies.set(site.app.state.account_gate.cookie, user.token)
        headers = {HEADER: user.session_id}
        result = browser.post(PREFIX + "/accept", headers=headers,
                              accepted=True, version=rules.DIRECT_VERSION)
        assert result["rules"]["filter_ready"]
        browser.post(PREFIX + "/profile", headers=headers, nickname="测试者")
        browser.post(PREFIX + "/post", headers=headers, request_id=rid(), text="直发")
        assert "world_review" not in browser.get()


def test_owner_and_private_review_modes_are_mutually_exclusive(tmp_path):
    with pytest.raises(RuntimeError, match="either direct world publishing or private filtered review"):
        Site(settings_for(tmp_path, world_circle_v1=True, world_direct_v1=True, world_review_v1=True))


def test_disabled_world_does_not_expose_online_management(tmp_path):
    site = Site(settings_for(tmp_path, world_circle_v1=False, world_direct_v1=True))
    paths = {route.path for route in site.app.routes}
    assert ACCOUNT + "/review-unlock" not in paths
    assert not any(path.startswith(OWNER + "/") for path in paths)
    assert PREFIX + "/post" not in paths
    with TestClient(site.app) as client:
        assert not client.get("/public/v1/config").json().get("world_circle", {}).get("enabled")


def grant(web):
    accounts = web.site.accounts
    accounts.appoint(PROOF["email"])
    assert reviewer.owner_grant(accounts, PROOF["email"], action="grant") == "granted"


def unlock(web):
    proof = web.send(web.c, "review-unlock", prefix=ACCOUNT, **PROOF)
    assert proof["valid_ms"] == reviewer.REVIEW_MS and reviewer.ONLINE.fullmatch(proof["ticket"])
    return proof["ticket"]


def owner(web, key, name, expected=200, *, actor=None, **body):
    return web.send(actor or web.c, name, expected, headers={OWNER_KEY: key}, prefix=OWNER, **body)


def test_read_only_stops_publication_but_preserves_safety_replay_and_heim(direct):
    web, a, b, send = direct, direct.a, direct.b, direct.send
    join(web, a)
    grant(web)
    key = unlock(web)
    first = owner(web, key, "status")["mode"]
    assert first == dict(revision=0, read_only=False, changed_ms=None)
    payload = dict(request_id=rid(), text="切换前已发布")
    post = send(a, "post", **payload)["post"]["post_id"]
    other = send(a, "post", request_id=rid(), text="待删除")["post"]["post_id"]
    turn_on = dict(revision=0, read_only=True)
    assert owner(web, key, "mode", 403, actor=a, **turn_on) == "review_unavailable"
    assert send(web.c, "mode", 403, prefix=OWNER, **turn_on) == "review_unavailable"
    for invalid in ({"read_only": "false"}, {"revision": False}, {"operator": "伪造"}):
        owner(web, key, "mode", 422, **(turn_on | invalid))
    mode = owner(web, key, "mode", **turn_on)["mode"]
    assert mode == dict(revision=1, read_only=True, changed_ms=web.site.accounts.now_ms())
    assert owner(web, key, "entries", kind="post")["mode"] == mode
    assert owner(web, key, "mode", 409, revision=0, read_only=False) == "world_mode_changed"
    assert owner(web, key, "mode", revision=1, read_only=True)["mode"] == mode
    feed = send(a, "feed")
    assert feed["read_only"] and not feed["rules"]["filter_ready"] and "operator" not in str(feed)
    assert send(b, "detail", post_id=post)["read_only"]
    assert send(a, "post", **payload)["idempotent_replay"]
    for route, body in (
        ("post", dict(request_id=rid(), text="未发布")),
        ("comment", dict(post_id=post, request_id=rid(), text="未评论")),
        ("like", dict(post_id=post, liked=True)), ("like", dict(post_id=post, liked=False)),
        ("profile", dict(nickname="改名")),
    ):
        assert send(a, route, 409, **body) == "world_read_only"
    assert send(a, "post", prefix=HEIM, request_id=rid(), text="个人海姆圈")["post"]
    send(a, "delete", post_id=other)
    # A first-time reporter may identify themselves without publishing.
    join(web, b)
    case = send(b, "report", post_id=post, reason="spam")["case_id"]
    assert send(b, "detail", post_id=post)["post"]["like_count"] == 0
    owner(web, key, "cleanup", post_id=post, reason="spam", text="手动移除")
    send(a, "appeal", case_id=case, text="请核对")
    owner(web, key, "decide", action="restore", text="已核对", case_id=case)
    assert len(send(b, "feed")["items"]) == 1
    owner(web, key, "leave")
    assert send(a, "rules")["read_only"]
    assert owner(web, key, "mode", 403, revision=1, read_only=False) == "review_unavailable"
    restored = owner(web, unlock(web), "mode", revision=1, read_only=False)["mode"]
    assert restored["revision"] == 2 and not restored["read_only"]
    assert send(b, "like", post_id=post, liked=True)["post"]["like_count"] == 1
    assert not send(b, "comment", post_id=post, request_id=rid(), text="正常发言")["read_only"]
    with web.site.accounts._begin() as db:
        audit = db.execute(text("""SELECT revision, read_only, operator
            FROM acct_world_mode ORDER BY revision""")).all()
        assert [(r.revision, r.read_only) for r in audit] == [(1, 1), (2, 0)]
        assert len({r.operator for r in audit}) == 1 and len(audit[0].operator) == 24
        assert not db.execute(text("SELECT 1 FROM acct_world_email_outbox")).first()


def test_owner_alone_manages_unreported_content_and_appeals_without_entering_world(direct):
    web, a, b, send = direct, direct.a, direct.b, direct.send
    join(web, a, b)
    grant(web)
    key = unlock(web)
    assert web.client.get(ACCOUNT).json()["world_review"] == {"available": True, "online": True}
    assert send(web.c, "feed")["me"] is None
    posts = [send(a, "post", request_id=rid(), title=f"标题 {i}", text="测试帖子")["post"]["post_id"]
             for i in range(2)]
    post = posts[-1]
    message = send(b, "comment", request_id=rid(), text="评论", post_id=post)
    comment = message["post"]["comments"][0]["comment_id"]
    send(a, "comment", request_id=rid(), text="跟帖", post_id=post, reply_to=comment)
    page = owner(web, key, "entries", kind="post", limit=1)
    assert [item["post_id"] for item in page["items"]] == [post]
    earlier = owner(web, key, "entries", kind="post", before=page["next_before"])
    assert earlier["items"][0]["post_id"] == posts[0]
    replies = owner(web, key, "entries", kind="comment")["items"]
    assert len(replies) == 2 and replies[1]["comment_id"] == comment and replies[1]["title"] == "标题 1"
    assert owner(web, key, "cases")["items"] == []
    target = dict(post_id=post, comment_id=comment, reason="other", text="仅站长可见的备注")
    assert owner(web, key, "cleanup", 404, **(target | {"post_id": posts[0]})) == "world_entry_missing"
    result = owner(web, key, "cleanup", **target)
    assert result["status"] == "removed"
    assert owner(web, key, "cleanup", 404, **target) == "world_entry_missing"
    assert send(a, "detail", post_id=post)["post"]["comments"] == []
    assert owner(web, key, "entries", kind="comment")["items"] == []
    case = owner(web, key, "cases")["items"][0]
    assert case["report_count"] == 0 and case["history"]["decision"]["operator"]
    receipt = send(b, "cases")
    assert target["text"] not in str(receipt) and "operator" not in str(receipt)
    assert receipt["items"][0]["can_appeal"] and not receipt["items"][0]["penalty"]
    send(b, "appeal", case_id=result["case_id"], text="请核实")
    owner(web, key, "decide", action="restore", text="核实通过", case_id=result["case_id"])
    assert send(b, "detail", post_id=post)["post"]["comment_count"] == 2
    owner(web, key, "cleanup", post_id=post, reason="privacy", text="移除帖子")
    assert send(a, "detail", 404, post_id=post) == "world_entry_missing"
    assert not owner(web, key, "entries", kind="comment")["items"]
    assert len(owner(web, key, "entries", kind="post")["items"]) == 1
    with web.site.accounts._begin() as db:
        assert db.execute(text("SELECT COUNT(*) FROM acct_world_email_outbox")).scalar_one() == 0


def test_only_granted_owner_sees_live_case_counts_without_a_review_ticket(direct):
    web, a, b, send = direct, direct.a, direct.b, direct.send
    join(web, a, b)
    assert send(web.c, "review-notice", 403) == "review_unavailable"
    grant(web)
    assert send(b, "review-notice", 403) == "review_unavailable"
    assert send(web.c, "review-notice") == {"reports": 0, "appeals": 0}
    post = send(a, "post", request_id=rid(), text="样本")["post"]["post_id"]
    for _ in range(2):
        send(b, "report", post_id=post, reason="spam", text="模拟举报")
    assert send(web.c, "review-notice") == {"reports": 1, "appeals": 0}
    key = unlock(web)
    decision = owner(web, key, "cleanup", post_id=post, reason="abuse", text="模拟处理")
    assert send(web.c, "review-notice") == {"reports": 0, "appeals": 0}
    send(a, "appeal", case_id=decision["case_id"], text="模拟申诉")
    assert send(web.c, "review-notice") == {"reports": 0, "appeals": 1}
    reviewer.owner_grant(web.site.accounts, PROOF["email"], action="revoke")
    assert send(web.c, "review-notice", 403) == "review_unavailable"
    with web.site.accounts._begin() as db:
        assert not db.execute(text("SELECT 1 FROM acct_world_email_outbox")).first()


def test_owner_cleanup_joins_real_reports_and_keeps_reporter_anonymous(direct):
    web, a, b, send = direct, direct.a, direct.b, direct.send
    grant(web)
    key = unlock(web)
    join(web, a, b)
    post = send(a, "post", request_id=rid(), text="待处理")["post"]["post_id"]
    send(b, "comment", request_id=rid(), post_id=post, text="这是一条评论")
    assert owner(web, key, "entries", kind="comment")["items"][0]["title"] == "待处理"
    case = send(b, "report", post_id=post, reason="spam", text="模拟举报")["case_id"]
    assert send(b, "detail", post_id=post)["post"]["text"] == "待处理"
    record = owner(web, key, "cases", status="pending")["items"][0]
    assert record["case_id"] == case and record["report_count"] == 1
    assert "player_id" not in owner(web, key, "reports", case_id=case)["items"][0]
    decision = owner(web, key, "cleanup", post_id=post, reason="abuse", text="实际违规")
    assert decision["case_id"] == case
    assert send(a, "cases")["items"][0]["reason"] == "abuse"
    assert send(b, "cases")["items"][0]["reason"] == "spam"
    assert len(owner(web, key, "cases")["items"]) == 1


def test_online_session_is_not_a_private_console_or_a_bearer_capability(direct):
    web, a, c, send = direct, direct.a, direct.c, direct.send
    accounts = web.site.accounts
    accounts.appoint(PROOF["email"])
    assert send(c, "review-unlock", 403, prefix=ACCOUNT, **PROOF) == "review_unavailable"
    assert "world_review" not in web.client.get(ACCOUNT).json()
    grant(web)
    without_confirm = PROOF | {"confirm": False}
    mismatch = PROOF | {"email": "b@example.test"}
    assert send(c, "review-unlock", 403, prefix=ACCOUNT, **without_confirm) == "confirmation_required"
    assert send(c, "review-unlock", 403, prefix=ACCOUNT, **mismatch) == "confirmation_mismatch"
    key = unlock(web)
    with pytest.raises(HTTPException):
        reviewer.operate(accounts, key, reviewer.status, None)
    assert send(c, "status", 403, prefix=OWNER) == "review_unavailable"
    assert owner(web, key, "status", 403, actor=a) == "review_unavailable"
    other = sign_up(accounts, PROOF["email"])
    assert owner(web, key, "status", 403, actor=other) == "review_unavailable"
    web.client.cookies.clear()
    web.client.cookies.set(SESSION, c.token)
    auth = [(HEADER, c.session_id), (OWNER_KEY, key)]
    for headers in (auth, auth + [(OWNER_KEY, key), *ORIGIN.items()],
                    auth + [("Origin", "https://foreign.example.test")]):
        reply = web.client.post(OWNER + "/status", headers=headers, json={})
        assert reply.status_code == 403 and reply.headers["cache-control"] == "no-store"
        assert key not in reply.text
    assert owner(web, key, "status?x=1", 422) == "invalid_request"
    assert owner(web, key, "status", 422, role="owner") == "invalid_request"
    assert owner(web, key, "entries", 422, kind="heim") == "invalid_request"
    assert owner(web, key, "status")["valid_ms"] > 0
    assert key not in str(web.client.get(ACCOUNT).json())
    assert web.client.post(OWNER + "/grant", json={}, headers=ORIGIN).status_code in (404, 405)


def test_old_tab_cannot_close_new_management_or_act_on_a_user_deleted_post(direct):
    grant(direct)
    join(direct, direct.a)
    post = direct.send(direct.a, "post", request_id=rid(), text="示例")["post"]["post_id"]
    old = unlock(direct)
    current = unlock(direct)
    assert owner(direct, old, "leave", 403) == "review_unavailable"
    assert owner(direct, current, "entries", kind="post")["items"][0]["post_id"] == post
    direct.send(direct.a, "delete", post_id=post)
    assert owner(direct, current, "cleanup", 404, post_id=post, reason="other",
                 text="已删除") == "world_entry_missing"
    assert owner(direct, current, "entries", kind="post")["items"] == []
    assert owner(direct, current, "cases")["items"] == []


@pytest.mark.parametrize("change", ["revoke", "seat", "timeout", "lock", "reauth", "leave", "sign_out"])
def test_new_or_revoked_owner_access_never_reuses_a_proof(direct, change):
    grant(direct)
    key = unlock(direct)
    accounts = direct.site.accounts
    if change == "revoke":
        reviewer.owner_grant(accounts, PROOF["email"], action="revoke")
        assert owner(direct, key, "status", 403) == "review_unavailable"
        grant(direct)
    elif change == "seat":
        accounts.appoint("b@example.test")
        grant(direct)
    elif change == "timeout":
        direct.site.clock.pass_time(minutes=10)
    elif change == "lock":
        assert direct.send(direct.c, "review-lock", prefix=ACCOUNT) == {"closed": True}
    elif change == "reauth":
        assert unlock(direct) != key
    elif change == "sign_out":
        accounts.sign_out(direct.c.account_id, direct.c.session_id)
        assert owner(direct, key, "entries", 401, kind="post") == "session_expired"
        return
    else:
        assert owner(direct, key, "leave") == {"closed": True}
    assert owner(direct, key, "entries", 403, kind="post") == "review_unavailable"
