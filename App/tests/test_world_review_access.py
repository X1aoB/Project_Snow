"""Temporary identities, a public account service and a separate private ASGI application."""
from dataclasses import replace
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.snow_app.accounts.routes import PREFIX
from backend.snow_app.accounts.store import AccountError
from backend.snow_app.world_circle import ADMIN_PREFIX, admin, reviewer
from tests.test_account_routes import SESSION, Site, settings_for
from tests.test_world_routes import HEADER, ORIGIN, Browsers, rid
from tests.test_world_store import synthetic_words

OWNER = "c@example.test"
UNLOCK = PREFIX + "/review-unlock"
LOCK = PREFIX + "/review-lock"
PRIVATE = "http://localhost:19100"
PROOF = {"method": "password", "password": "synthetic password 1", "email": OWNER, "confirm": True}


@pytest.fixture
def trial(tmp_path, monkeypatch):
    configured = settings_for(tmp_path, world_circle_v1=True, world_review_v1=True,
                              world_filter_path=synthetic_words(tmp_path))
    site = Site(configured)
    accounts = site.accounts
    monkeypatch.setattr(admin, "AccountStore", lambda *_: accounts)
    service = FastAPI()
    admin.install(service, replace(configured, allow_insecure_dev=False), site.app.state.public_store,
                  lambda _: pytest.fail("feedback authentication never authorizes scoped review"))
    with TestClient(site.app) as public, TestClient(service, base_url=PRIVATE) as private:
        people = Browsers(public, site)

        def select(user):
            public.cookies.clear()
            public.cookies.set(SESSION, user.token)

        def issue(status=200, *, player=None, path=UNLOCK, body=None, extra=None):
            user = player or people.c
            select(user)
            result = public.post(path, headers=ORIGIN | {HEADER: user.session_id} | (extra or {}),
                                 json=body if body is not None else PROOF)
            assert result.status_code == status
            assert result.headers["cache-control"] == "no-store"
            return result.json().get("ticket")

        def call(name, secret, status=200, *, data=None, more=None):
            scheme = "SnowPair " if name == "exchange" else "SnowReview "
            response = private.post(
                ADMIN_PREFIX + "/" + name,
                json=data or {},
                headers={"Origin": PRIVATE, "Authorization": scheme + secret} | (more or {}),
            )
            assert response.status_code == status
            assert response.headers["cache-control"] == "no-store"
            assert all(
                v not in response.text for v in (secret, OWNER, people.c.session_id, people.c.account_id)
            )
            return response.json()

        def grant():
            accounts.appoint(OWNER)
            assert reviewer.owner_grant(accounts, OWNER, action="grant") == "granted"

        def unlock():
            return call("exchange", issue())["key"]

        yield SimpleNamespace(
            accounts=accounts,
            clock=site.clock,
            users=people,
            public=public,
            private=private,
            select=select,
            issue=issue,
            call=call,
            grant=grant,
            unlock=unlock,
            site=site,
            settings=configured,
        )


def test_assignment_absent_by_default_and_no_way_to_appoint_through_http(trial):
    t = trial
    before = t.public.get("/public/v1/config").json()["world_circle"]
    assert before == {"enabled": True, "review_enabled": True}
    with pytest.raises(AccountError, match="review_identity"):
        reviewer.owner_grant(t.accounts, OWNER, action="grant")
    t.accounts.appoint(OWNER)
    assert reviewer.owner_grant(t.accounts, OWNER) == "unassigned"
    assert t.issue(403) is None
    assert "world_review" not in t.public.get(PREFIX).json()
    assert t.public.post(PREFIX + "/review-grant", json={}, headers=ORIGIN).status_code in (404, 405)
    with pytest.raises(AccountError, match="review_identity"):
        reviewer.owner_grant(t.accounts, "a@example.test", action="grant")
    assert reviewer.owner_grant(t.accounts, OWNER, action="grant") == "granted"
    assert t.public.get(PREFIX).json()["world_review"] == {"available": True}
    assert t.public.get("/public/v1/config").json()["world_circle"] == before
    t.issue(403, player=t.users.a)
    assert "world_review" not in t.public.get(PREFIX).json()
    t.select(t.users.c)
    assert t.public.post(ADMIN_PREFIX + "/cases", json={}, headers=ORIGIN).status_code in (404, 405)
    disabled = FastAPI()
    admin.install(disabled, replace(t.settings, world_review_v1=False, allow_insecure_dev=False),
                  t.site.app.state.public_store, lambda _: None)
    with TestClient(disabled, base_url=PRIVATE) as client:
        assert client.get(ADMIN_PREFIX + "/console").status_code == 404


def test_proof_rechecked_for_each_code_and_wrong_login_leaves_no_extra_session(trial):
    t = trial
    t.grant()
    t.issue(409, extra={HEADER: t.users.b.session_id})
    t.issue(422, extra={"X-Snow-Recovery-Only": "1"})
    t.issue(422, path=UNLOCK + "?code=test")
    t.issue(403, extra={"Origin": "https://other.example.test"})
    t.issue(403, body=PROOF | {"confirm": False})
    t.issue(403, body={"confirm": True, "method": "recovery"})
    t.issue(403, body=PROOF | {"email": "b@example.test"})
    assert len(t.accounts.sessions(t.users.b.account_id)) == 1
    assert len(t.accounts.sessions(t.users.c.account_id)) == 1
    first = t.issue()
    second = t.issue()
    assert first != second and reviewer.PAIR.fullmatch(second)
    assert len(t.accounts.sessions(t.users.c.account_id)) == 1
    t.call("exchange", first, 403)
    t.call("cases", second, 403)
    t.call("cases", second, 403, more={"Authorization": "Bearer synthetic-feedback"})
    t.call("exchange", second, 403, more={"Origin": "https://other.example.test"})
    t.call("exchange", second, 403, more={"Host": "untrusted.example.test"})
    response = t.private.post(ADMIN_PREFIX + "/exchange", json={},
                              headers=[("Authorization", "SnowPair " + second)] * 2)
    assert response.status_code == 403
    private_key = t.call("exchange", second)["key"]
    t.call("exchange", second, 403)
    t.call("status", private_key)
    with t.accounts._begin() as db:
        item = db.execute(text("SELECT * FROM acct_world_review_access")).one()
        assert all(value not in str(item) for value in (first, second, private_key, OWNER))


@pytest.mark.parametrize(
    "change", ["sign_out", "seat", "same_tick", "revoke", "new_ticket", "timeout", "lock", "leave"]
)
def test_invalidate_across_both_surfaces(trial, change):
    t = trial
    t.grant()
    key = t.unlock()
    assert t.call("status", key)["valid_ms"] == reviewer.REVIEW_MS
    if change == "sign_out":
        t.accounts.sign_out(t.users.c.account_id, t.users.c.session_id)
    elif change in ("seat", "same_tick"):
        t.accounts.appoint("b@example.test")
        if change == "seat":
            t.clock.pass_time(seconds=1)
        t.accounts.appoint(OWNER)
        assert reviewer.owner_grant(t.accounts, OWNER) == "unassigned"
    elif change == "revoke":
        assert reviewer.owner_grant(t.accounts, OWNER, action="revoke") == "revoked"
        assert t.public.get(PREFIX).json()["account"]["role"] == "admin"
        t.issue(403)
        t.grant()
    elif change == "new_ticket":
        t.issue()
    elif change == "timeout":
        t.clock.pass_time(minutes=10)
    elif change == "lock":
        t.issue(path=LOCK, body={})
    else:
        assert t.call("leave", key) == {"closed": True}
    t.call("cases", key, 403)
    t.call("status", key, 403)


def test_revoking_an_unused_ticket_cannot_be_undone_by_regrant(trial):
    t = trial
    t.grant()
    pending = t.issue()
    assert reviewer.owner_grant(t.accounts, OWNER, action="revoke") == "revoked"
    t.call("exchange", pending, 403)
    # Restore the same administrator in the same clock tick.
    # Starting a fresh approval must not make the old ticket exchangeable.
    assert reviewer.owner_grant(t.accounts, OWNER, action="grant") == "granted"
    t.call("exchange", pending, 403)
    fresh = t.issue()
    t.call("exchange", pending, 403)
    active = t.call("exchange", fresh)["key"]
    t.call("status", active)


def test_deadline_is_measured_from_proof_not_exchange(trial):
    t = trial
    t.grant()
    first = t.issue()
    t.clock.pass_time(minutes=2)
    t.call("exchange", first, 403)
    second = t.issue()
    t.clock.pass_time(seconds=119)
    access = t.call("exchange", second)
    assert access["valid_ms"] == reviewer.REVIEW_MS - 119000
    t.clock.pass_time(seconds=481)
    t.call("status", access["key"], 403)


def test_attributed_decision_and_appeal_remain_private_and_idempotent(trial):
    t = trial
    t.grant()
    a, b, c, submit = t.users.a, t.users.b, t.users.c, t.users.send
    t.users.accept(a, b, c)
    for player in (a, b):
        submit(player, "profile", nickname="测试玩家")
    post = submit(a, "post", request_id=rid(), text="合成动态")["post"]["post_id"]
    case = submit(b, "report", post_id=post, reason="spam", text="合成举报")["case_id"]
    assert submit(c, "cases")["items"] == []
    key = t.unlock()
    assert t.call("cases", key)["items"][0]["case_id"] == case
    action = dict(case_id=case, action="mute_7d", text="合成处理说明")
    t.call("decide", key, 422, data=action | {"operator": "forged"})
    original = t.call("decide", key, data=action)
    assert original == t.call("decide", key, data=action)
    assert original["status"] == "removed"
    submit(a, "appeal", case_id=case, text="合成申诉")
    event = t.call("cases", key, data={"status": "appealing"})["items"][0]["history"]["decision"]
    assert len(event["operator"]) == 24
    assert event["created_ms"] and event["text"] == action["text"]
    t.call("decide", key, data=dict(case_id=case, action="restore", text="合成复核"))
    history = t.call("cases", key, data={"status": "restored"})["items"][0]["history"]
    assert history["resolution"]["operator"] == event["operator"]
    for player in (a, b, c):
        result = submit(player, "cases")
        assert "operator" not in str(result) and "合成处理说明" not in str(result)
    assert submit(a, "feed")["mute"] is None
