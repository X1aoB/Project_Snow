"""Actual owner / API separation, a single-exchange race and 0028 -> 0029 -> old reader."""
import os
from concurrent.futures import ThreadPoolExecutor
from importlib import import_module
from threading import Barrier

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from backend.snow_app.accounts.keys import KeyRing
from backend.snow_app.accounts.store import AccountStore
from backend.snow_app.public_store import PublicStoreUnavailable
from backend.snow_app.world_circle import mode, private, reviewer
from backend.snow_app.world_circle.contracts import Mode
from tests.test_accounts_store import OLD_KEY, accounts, clock, sign_up  # noqa: F401
from tests.test_accounts_sync_postgres import database, engine  # noqa: F401
from tests.test_group_postgres import legacy_package, signature  # noqa: F401
from tests.test_postgres_integration import migrate
from tests.test_world_review_access import OWNER

pytestmark = pytest.mark.skipif(not os.getenv("TEST_POSTGRES_URL"), reason="real TEST_POSTGRES_URL required")


def test_private_role_verifies_grants_and_refuses_owner(database, engine):  # noqa: F811
    private._verify_role(engine)
    with pytest.raises(RuntimeError, match="Private moderation"):
        private._verify_role(database)
    with database.begin() as db:
        db.execute(text("GRANT UPDATE ON acct_world_reviewer TO project_snow_api"))
    try:
        with pytest.raises(RuntimeError, match="Private moderation"):
            private._verify_role(engine)
    finally:
        with database.begin() as db:
            db.execute(text("REVOKE UPDATE ON acct_world_reviewer FROM project_snow_api"))


def test_only_owner_can_grant_and_exchange_has_one_winner(database, engine, accounts, clock):  # noqa: F811
    owner = AccountStore(database, KeyRing(OLD_KEY), clock=clock)
    login = sign_up(accounts, OWNER)
    owner.appoint(OWNER)
    with pytest.raises(PublicStoreUnavailable):
        reviewer.owner_grant(accounts, OWNER, action="grant")
    assert reviewer.owner_grant(owner, OWNER, action="grant") == "granted"
    for operation in ("INSERT INTO acct_world_reviewer SELECT * FROM acct_world_reviewer",
                      "UPDATE acct_world_reviewer SET granted_ms=0", "DELETE FROM acct_world_reviewer"):
        with pytest.raises(DBAPIError, match="permission denied"), engine.begin() as db:
            db.execute(text(operation))
    session = accounts.resolve(login.token)
    grant = reviewer.grant_for(accounts, session)
    confirmation = sign_up(accounts, OWNER)
    ticket = reviewer.issue(accounts, session, grant, confirmation)["ticket"]
    ready = Barrier(2)

    def attempt(_):
        ready.wait(timeout=10)
        try:
            return reviewer.exchange(accounts, ticket)["key"]
        except HTTPException as exc:
            assert exc.status_code == 403
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(attempt, range(2)))
    key, = [value for value in results if value]
    assert reviewer.operate(accounts, key, reviewer.status, None)["valid_ms"] > 0
    with pytest.raises(HTTPException) as rejected:
        reviewer.operate(accounts, key, mode.change, Mode(revision=0, read_only=True))
    assert rejected.value.status_code == 403
    reviewer.owner_grant(owner, OWNER, action="revoke")
    with pytest.raises(HTTPException) as rejected:
        reviewer.operate(accounts, key, reviewer.status, None)
    assert rejected.value.status_code == 403
    with engine.connect() as db:
        assert db.scalar(text("SELECT COUNT(*) FROM acct_world_review_access")) == 0


def test_mode_race_grant_revocation_and_append_only_history(database, accounts, engine, clock):  # noqa: F811
    owner = AccountStore(database, KeyRing(OLD_KEY), clock=clock)
    login = sign_up(accounts, OWNER)
    owner.appoint(OWNER)
    reviewer.owner_grant(owner, OWNER, action="grant")
    session = accounts.resolve(login.token)
    grant = reviewer.grant_for(accounts, session)
    key = reviewer.issue(accounts, session, grant, sign_up(accounts, OWNER), online=True)["ticket"]
    ready = Barrier(2)

    def change(_):
        ready.wait(timeout=10)
        try:
            result = reviewer.operate(accounts, key, mode.change,
                                      Mode(revision=0, read_only=True), session=session)
            return result["mode"]["revision"]
        except HTTPException as exc:
            assert exc.status_code == 409 and exc.detail["code"] == "world_mode_changed"
            return 0

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(change, range(2))) == [0, 1]
    assert reviewer.operate(accounts, key, reviewer.status, None, session=session)["mode"]["read_only"]
    for statement in ("UPDATE acct_world_mode SET read_only=0", "DELETE FROM acct_world_mode",
                      "TRUNCATE acct_world_mode"):
        with pytest.raises(DBAPIError), engine.begin() as db:
            db.execute(text(statement))
    reviewer.owner_grant(owner, OWNER, action="revoke")
    with pytest.raises(HTTPException) as denied:
        reviewer.operate(accounts, key, mode.change, Mode(revision=1, read_only=False), session=session)
    assert denied.value.status_code == 403
    with database.connect() as db:
        assert db.execute(text("SELECT read_only FROM acct_world_mode")).scalar_one() == 1


@pytest.mark.parametrize("kind", ["post", "comment"])
def test_online_owner_can_clean_once_with_restricted_api_role(database, accounts, clock, kind):  # noqa: F811
    from uuid import uuid4

    from backend.snow_app.world_circle import contracts as api
    from backend.snow_app.world_circle import moderation, rules
    from backend.snow_app.world_circle.store import Square, transact

    owner = AccountStore(database, KeyRing(OLD_KEY), clock=clock)
    login = sign_up(accounts, OWNER)
    account = accounts.resolve(sign_up(accounts, "author@example.test").token)
    owner.appoint(OWNER)
    reviewer.owner_grant(owner, OWNER, action="grant")
    session = accounts.resolve(login.token)
    grant = reviewer.grant_for(accounts, session)
    assert reviewer.notices(accounts, session) == {"reports": 0, "appeals": 0}
    key = reviewer.issue(accounts, session, grant, sign_up(accounts, OWNER), online=True)["ticket"]

    def publish(op, request):
        return transact(accounts, account, op, request, direct=True)

    publish(Square.accept, api.Accept(version=rules.DIRECT_VERSION, accepted=True))
    publish(Square.profile, api.Profile(nickname="测试玩家"))
    item = publish(Square.publish, api.Post(request_id=str(uuid4()), text="合成公开帖"))["post"]
    comment_id = None
    if kind == "comment":
        payload = api.Comment(request_id=str(uuid4()), post_id=item["post_id"], text="合成评论")
        comment_id = publish(Square.publish, payload)["post"]["comments"][0]["comment_id"]
        rows = reviewer.operate(accounts, key, moderation.entries, api.OwnerPage(kind=kind), session=session)
        assert [(r["comment_id"], r["title"]) for r in rows["items"]] == [(comment_id, "合成公开帖")]
    target = api.Cleanup(post_id=item["post_id"], comment_id=comment_id, reason="other", text="合成移除")
    ready = Barrier(2)

    def cleanup(_):
        ready.wait(timeout=10)
        try:
            return reviewer.operate(accounts, key, moderation.cleanup, target, session=session)["status"]
        except HTTPException as exc:
            assert exc.status_code == 404
            return exc.detail["code"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(cleanup, range(2))) == ["removed", "world_entry_missing"]
    feed = publish(Square.feed, api.Page())["items"]
    if kind == "comment":
        assert [(p["post_id"], p["comment_count"]) for p in feed] == [(item["post_id"], 0)]
    else:
        assert feed == []
    assert reviewer.operate(accounts, key, moderation.entries, api.OwnerPage(kind=kind),
                            session=session)["items"] == []
    assert len(reviewer.operate(accounts, key, moderation.queue, api.Queue(), session=session)["items"]) == 1
    reviewer.owner_grant(owner, OWNER, action="revoke")
    with pytest.raises(HTTPException) as rejected:
        reviewer.operate(accounts, key, reviewer.status, None, session=session)
    assert rejected.value.status_code == 403


@pytest.mark.parametrize("legacy_package", ["8e9ebe8b72ea7079518995d8a0724002f1f53a1a"], indirect=True)
def test_previous_account_can_still_sign_out_and_close_private_access(
    database, legacy_package, clock,  # noqa: F811
):
    migrate(database, "20261229_0028")
    before = signature(database)
    package = legacy_package.__package__ + ".accounts."
    old = import_module(package + "store").AccountStore(
        database, import_module(package + "keys").KeyRing(OLD_KEY), clock=clock)
    login = sign_up(old, OWNER)
    old.appoint(OWNER)
    migrate(database, "20261229_0029")
    after = signature(database)
    assert set(after) - set(before) == {"acct_world_reviewer", "acct_world_review_access"}
    assert all(after[k] == v for k, v in before.items())
    current = AccountStore(database, KeyRing(OLD_KEY), clock=clock)
    session = current.resolve(login.token)
    assert session.admin and reviewer.grant_for(current, session) is None
    reviewer.owner_grant(current, OWNER, action="grant")
    ticket = reviewer.issue(current, session, reviewer.grant_for(current, session), sign_up(current, OWNER))
    key = reviewer.exchange(current, ticket["ticket"])["key"]
    assert old.resolve(login.token).admin
    assert old.sign_out(login.account_id, login.session_id) == 1
    with pytest.raises(HTTPException) as rejected:
        reviewer.operate(current, key, reviewer.status, None)
    assert rejected.value.status_code == 403
