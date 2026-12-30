"""An isolated real schema, the exact account store before 0022 and synthetic accounts only."""
import os
from importlib import import_module
from unittest.mock import patch
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from backend.snow_app.accounts.keys import KeyRing
from backend.snow_app.accounts.store import AccountStore
from backend.snow_app.heim_circle import contracts as api
from backend.snow_app.heim_circle import retention
from backend.snow_app.heim_circle.store import Feed, transact
from tests.test_accounts_store import OLD_KEY, clock, sign_up  # noqa: F401
from tests.test_accounts_sync_postgres import HEIM_TABLES
from tests.test_group_postgres import legacy_package, signature  # noqa: F401
from tests.test_heim_store import ROLE
from tests.test_postgres_integration import database, migrate  # noqa: F401

pytestmark = pytest.mark.skipif(not os.getenv("TEST_POSTGRES_URL"), reason="TEST_POSTGRES_URL required")


@pytest.mark.parametrize("legacy_package", ["bf16f3489da73a2c0a160158ef3cb2c24b7d0511"], indirect=True)
def test_0021_0022_0021_keeps_sessions_and_old_account_purge_erases_circle(database, legacy_package, clock):  # noqa: F811
    migrate(database, "20261226_0021")
    original = signature(database)
    old_keys = import_module(legacy_package.__package__ + ".accounts.keys").KeyRing(OLD_KEY)
    old_store = import_module(legacy_package.__package__ + ".accounts.store").AccountStore
    previous = old_store(database, old_keys, clock=clock)
    first = sign_up(previous)
    second = sign_up(previous, "second@example.test")
    migrate(database, "20261226_0022")
    expanded = signature(database)
    assert {name: expanded[name] for name in original} == original
    assert set(expanded) - set(original) == HEIM_TABLES
    current = AccountStore(database, KeyRing(OLD_KEY), clock=clock)
    a, b = current.resolve(first.token).account_id, current.resolve(second.token).account_id
    root, comment, other = (str(uuid4()) for _ in range(3))
    insert = text("INSERT INTO acct_heim_entry "
                  "(account_id,entry_id,post_id,reply_to,seq,created_ms,key_id,payload_cipher) "
                  "VALUES (:a,:id,:root,:reply,:seq,1,'test','synthetic')")
    with database.begin() as db:
        db.execute(text("INSERT INTO acct_heim_cursor VALUES (:a,3)"), {"a": a})
        db.execute(insert, [
            dict(a=a, id=root, root=root, reply=None, seq=1),
            dict(a=a, id=comment, root=root, reply=None, seq=2),
            dict(a=a, id=other, root=other, reply=None, seq=3),
        ])
        db.execute(text("INSERT INTO acct_heim_request "
                        "VALUES (:a,:id,'generate',1,'pending','test','synthetic')"),
                   dict(a=a, id=str(uuid4())))
        notice = text("INSERT INTO acct_heim_notice VALUES (:a,:id,:entry,4,2,NULL,'test','synthetic')")
        db.execute(notice, dict(a=a, id=str(uuid4()), entry=comment))
        for statement, params in [
            (insert, dict(a=b, id=str(uuid4()), root=root, reply=None, seq=5)),
            (insert, dict(a=a, id=str(uuid4()), root=other, reply=comment, seq=5)),
            (notice, dict(a=b, id=str(uuid4()), entry=comment)),
        ]:
            with pytest.raises(IntegrityError), db.begin_nested():
                db.execute(statement, params)
    rolled_back = old_store(database, old_keys, clock=clock)
    rolled_back.cleanup()
    assert rolled_back.resolve(first.token).account_id == a
    rolled_back.close(a)
    clock.pass_time(days=60)
    assert rolled_back.purge_due() == 1
    assert rolled_back.profile(b)
    with database.connect() as db:
        for table in HEIM_TABLES:
            assert db.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar_one() == 0


@pytest.mark.parametrize("legacy_package", ["8e9ebe8b72ea7079518995d8a0724002f1f53a1a"], indirect=True)
def test_0024_0028_0024_preserves_the_actual_old_ciphertexts_and_late_writers(
        database, legacy_package, clock):  # noqa: F811
    migrate(database, "20261226_0024")
    previous = legacy_package.__package__
    old = import_module(previous+".accounts.store").AccountStore(
        database, import_module(previous+".accounts.keys").KeyRing(OLD_KEY), clock=clock)
    legacy = import_module(previous+".heim_circle.store")
    owner = old.resolve(sign_up(old).token)
    roots = [legacy.transact(old, owner, legacy.Feed.append, actor, "旧版合成动态")
             for actor in (ROLE, ROLE, ROLE, ROLE, "", "")]
    first, known, saved, auto, mine, marked_player = roots
    comment = legacy.transact(old, owner, legacy.Feed.append, "", "测试留言", first)
    clock.pass_time(days=45)
    code = old.start_code("someone@example.test")
    proof = old.sign_in_with_code(code.challenge_id, code.code, platform="web")
    owner = old.resolve(proof.token)
    migrate(database, "20261228_0027")
    original = signature(database)
    with database.begin() as db:
        # Cover both encrypted-only authors and already classified rows.
        retention.mark(db, owner.account_id, known, False)
        retention.mark(db, owner.account_id, marked_player, True)
        db.execute(text("INSERT INTO acct_heim_auto_post(account_id,post_id) VALUES (:a,:p)"),
                   dict(a=owner.account_id, p=auto))
        db.execute(text("INSERT INTO acct_heim_favorite VALUES (:a,:p,:now)"),
                   dict(a=owner.account_id, p=saved, now=old.now_ms()))
        ciphertexts = text("SELECT entry_id,payload_cipher FROM acct_heim_entry ORDER BY entry_id")
        before = db.execute(ciphertexts).all()

    migrate(database, "20261229_0028")
    expanded = signature(database)
    assert {k: expanded[k] for k in original} == original
    assert set(expanded)-set(original) == {"acct_heim_grace", "acct_heim_legacy_post"}
    with database.begin() as db:
        assert retention.grace_deadline(db) is None
        assert db.execute(ciphertexts).all() == before
        marked = set(db.execute(text("SELECT post_id FROM acct_heim_legacy_post")).scalars())
        assert marked == {first, known, auto, mine}
        assert retention.purge(db, old.now_ms(), 100) == 1  # known player only

    # No marker was present when the snapshot ran. This is still an old writer.
    late = legacy.transact(old, owner, legacy.Feed.append, ROLE, "滚动升级期间")
    current = AccountStore(database, KeyRing(OLD_KEY), clock=clock)
    session = current.resolve(proof.token)
    ordinary = transact(current, session, Feed.feed, api.Timeline())
    assert [row["post_id"] for row in ordinary["items"]] == [late]
    assert ordinary["legacy_until_ms"] is None
    page = transact(current, session, Feed.feed, api.Timeline(legacy_only=True))
    assert {row["post_id"] for row in page["items"]} == {first, known, auto, late}
    assert transact(current, session, Feed.tree, first)["comments"][0]["comment_id"] == comment
    with patch("backend.snow_app.heim_circle.store.AUTO_LIMIT", 1), pytest.raises(HTTPException) as full:
        transact(current, session, lambda f: f.capacity(automatic=True))
    assert full.value.detail["code"] == "heim_posts_full"
    transact(current, session, Feed.favorite, api.Favorite(post_id=known, favorite=True))
    with database.begin() as db:
        db.execute(text("INSERT INTO acct_heim_grace VALUES (1,:start)"), {"start": current.now_ms()})
    clock.pass_time(days=7, milliseconds=-1)
    # A new AccountStore process sees the original activation even after a migration replay.
    migrate(database, "20261229_0028")
    restarted = AccountStore(database, KeyRing(OLD_KEY), clock=clock)
    notices = transact(restarted, session, Feed.notifications, api.Page())["items"]
    assert {n["post_id"] for n in notices if n["expires_ms"] == restarted.now_ms()+1} == {first, auto, late}
    assert {n["post_id"] for n in notices if n["expires_ms"] is None} == {known, saved}
    clock.pass_time(milliseconds=1)
    with database.begin() as db:
        assert retention.purge(db, restarted.now_ms(), 100, keys=restarted.keys) == 3
    rolled_back = old.resolve(proof.token)
    historical = legacy.transact(old, rolled_back, legacy.Feed.tree, known)
    assert historical["text"] == "旧版合成动态"
    assert legacy.transact(old, rolled_back, legacy.Feed.tree, first) is None
    old.close(owner.account_id)
    clock.pass_time(days=60)
    assert old.purge_due() == 1
    with database.begin() as db:
        assert not db.execute(text("SELECT 1 FROM acct_heim_legacy_post")).first()
        assert retention.grace_deadline(db) is not None
