"""Use the account code at 0022 on either side of an isolated PostgreSQL upgrade."""
import os
from importlib import import_module
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from backend.snow_app.accounts.keys import KeyRing
from backend.snow_app.accounts.store import AccountStore
from backend.snow_app.world_circle import contracts as api
from backend.snow_app.world_circle import moderation
from backend.snow_app.world_circle.admin import review
from backend.snow_app.world_circle.retention import purge
from backend.snow_app.world_circle.store import Square, transact
from tests.test_accounts_store import OLD_KEY, clock, sign_up  # noqa: F401
from tests.test_accounts_sync_postgres import HEIM_AUTO_TABLES, WORLD_FORUM_TABLES, WORLD_TABLES
from tests.test_group_postgres import legacy_package, signature  # noqa: F401
from tests.test_postgres_integration import database, migrate  # noqa: F401
from tests.test_world_store import refused, synthetic_words

pytestmark = pytest.mark.skipif(not os.getenv("TEST_POSTGRES_URL"), reason="TEST_POSTGRES_URL required")


@pytest.mark.parametrize("legacy_package", ["9dc89f5572f6972f6294d62b57eed74d25339586"], indirect=True)
def test_0022_0023_0022_rollback_purge_and_tree_constraints(database, legacy_package, clock):  # noqa: F811
    migrate(database, "20261226_0022")
    original = signature(database)
    package = legacy_package.__package__
    old_keys = import_module(package + ".accounts.keys").KeyRing(OLD_KEY)
    old_type = import_module(package + ".accounts.store").AccountStore
    previous = old_type(database, old_keys, clock=clock)
    first = sign_up(previous)
    second = sign_up(previous, "second@example.test")
    migrate(database, "20261226_0023")
    expanded = signature(database)
    assert {name: expanded[name] for name in original} == original
    assert set(expanded) - set(original) == WORLD_TABLES

    current = AccountStore(database, KeyRing(OLD_KEY), clock=clock)
    a, b = current.resolve(first.token).account_id, current.resolve(second.token).account_id
    insert = text("INSERT INTO acct_world_entry VALUES (:item,:root,:parent,:player,:n,1,'key','synthetic')")
    with database.begin() as db:
        db.execute(text("INSERT INTO acct_world_player VALUES (:player,:a,'key','synthetic')"),
                   [dict(player="wp_a", a=a), dict(player="wp_b", a=b)])
        db.execute(insert, [
            dict(item="wo_a", root="wo_a", parent=None, player="wp_a", n=1),
            dict(item="wc_b", root="wo_a", parent=None, player="wp_b", n=2),
            dict(item="wo_b", root="wo_b", parent=None, player="wp_b", n=3),
        ])
        for item, root, parent, player in (
            ("wc_x", "wo_b", "wc_b", "wp_a"), ("wc_x", "wc_b", None, "wp_b"),
            ("wo_x", "wo_a", None, "wp_b"), ("wc_x", "wo_b", None, "character"),
        ):
            with pytest.raises(IntegrityError), db.begin_nested():
                db.execute(insert, dict(item=item, root=root, parent=parent, player=player, n=4))
        db.execute(text("INSERT INTO acct_world_like VALUES ('wc_b','wp_a')"))
        db.execute(text("INSERT INTO acct_world_block VALUES ('wp_b','wp_a',4)"))
        db.execute(text("INSERT INTO acct_world_notice VALUES "
                        "('wn_c','wp_a','wp_b','wc_b',2,'comment',1,NULL)"))
        db.execute(text("INSERT INTO acct_world_case VALUES "
                        "('wr_c','wo_a',5,1,'pending','other','key','synthetic')"))
        db.execute(text("INSERT INTO acct_world_report VALUES ('wr_c','wp_b','other',1,'key','synthetic')"))
        db.execute(text("INSERT INTO acct_world_path VALUES ('wc_b','wo_a')"))
        db.execute(text("INSERT INTO acct_world_action VALUES ('wp_a','event','like',1,NULL,NULL)"))

    old = old_type(database, old_keys, clock=clock)
    old.cleanup()
    assert old.resolve(first.token).account_id == a and old.resolve(second.token).account_id == b
    old.close(a)
    clock.pass_time(days=8)
    assert old.purge_due() == 1 and old.resolve(second.token).account_id == b
    with database.connect() as db:
        assert db.execute(text("SELECT player_id FROM acct_world_player")).scalar_one() == "wp_b"
        assert db.execute(text("SELECT entry_id FROM acct_world_entry")).scalar_one() == "wo_b"
        for table in WORLD_TABLES - {"acct_world_entry", "acct_world_player"}:
            assert db.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar_one() == 0


@pytest.mark.parametrize("legacy_package", ["8e9ebe8b"], indirect=True)
def test_0024_0026_0024_legacy_posts_and_new_side_tables(
        database, legacy_package, clock, tmp_path):  # noqa: F811
    """Run the actual 2.1.0 candidate before expansion and again on the expanded schema."""
    migrate(database, "20261226_0024")
    original = signature(database)
    package = legacy_package.__package__
    old_api = import_module(package + ".world_circle.contracts")
    old_store = import_module(package + ".world_circle.store")
    old_mod = import_module(package + ".world_circle.moderation")
    old_keys = import_module(package + ".accounts.keys").KeyRing(OLD_KEY)
    old_type = import_module(package + ".accounts.store").AccountStore
    previous = old_type(database, old_keys, clock=clock)
    a, b = sign_up(previous), sign_up(previous, "second@example.test")

    def old(user, op, payload):
        return old_store.transact(previous, previous.resolve(user.token), op, payload)

    for user in (a, b):
        old(user, old_store.Square.profile, old_api.Profile(nickname="升级前"))
    legacy = old_api.Post(request_id=str(uuid4()), text="旧标题第一行\n旧正文")
    root = old(a, old_store.Square.publish, legacy)["post"]["post_id"]
    comment = old_api.Comment(request_id=str(uuid4()), post_id=root, text="旧评论")
    old(b, old_store.Square.publish, comment)
    migrate(database, "20261228_0025")
    before = signature(database)
    assert set(before) - set(original) == HEIM_AUTO_TABLES
    migrate(database, "20261228_0026")
    expanded = signature(database)
    assert set(expanded) - set(before) == WORLD_FORUM_TABLES
    assert {name: expanded[name] for name in original} == original
    # Write a receipt before retention and the owner mode table exist. Exercise
    # today's service only on its own schema, then open it again with 0024.
    pre_expansion = old_api.Post(request_id=str(uuid4()), text="旧版重放")
    legacy_id = old(b, old_store.Square.publish, pre_expansion)["post"]["post_id"]
    migrate(database, "20261228_0027")
    migrate(database, "20261229_0029")
    original_review = signature(database)
    migrate(database, "20261230_0030")
    latest = signature(database)
    assert set(latest) - set(original_review) == {"acct_world_mode"}
    assert {name: latest[name] for name in original_review} == original_review
    current = AccountStore(database, KeyRing(OLD_KEY), clock=clock)
    path = synthetic_words(tmp_path)

    def new(user, op, payload):
        return transact(current, current.resolve(user.token), op, payload, path)

    feed = new(a, Square.feed, api.Page())
    assert feed["items"][1]["title"] == "旧标题第一行" and not feed["rules"]["accepted"]
    assert feed["items"][0]["post_id"] == legacy_id and not feed["read_only"]
    assert new(a, Square.publish, api.Post(**legacy.model_dump()))["idempotent_replay"]
    assert new(b, Square.publish, api.Comment(**comment.model_dump()))["idempotent_replay"]
    for user in (a, b):
        new(user, Square.accept, api.Accept(version="world-rules-1", accepted=True))
    created = api.Post(request_id=str(uuid4()), text="新正文", title="新标题")
    post = new(a, Square.publish, created)["post"]["post_id"]
    report = api.Report(post_id=post, reason="politics", text="合成说明")
    case = new(b, moderation.report, report)["case_id"]
    assert new(b, moderation.cases, api.Page())["items"][0]["reason"] == "politics"
    review(current, moderation.decide, api.Decision(case_id=case, action="warn", text="合成初审"))
    new(a, moderation.appeal, api.Appeal(case_id=case, text="复核"))
    review(current, moderation.decide, api.Decision(case_id=case, action="restore", text="通过"))

    previous = old_type(database, old_keys, clock=clock)
    assert old(a, old_store.Square.publish, legacy)["idempotent_replay"]
    assert old(b, old_store.Square.publish, comment)["idempotent_replay"]
    assert old(b, old_store.Square.detail, old_api.Detail(post_id=post))["post"]["text"] == created.text
    for user in (a, b):
        receipt = old(user, old_mod.cases, old_api.Page())["items"][0]
        assert receipt["reason"] == "other" and receipt["status"] == "restored"
    previous.close(a.account_id)
    clock.pass_time(days=8)
    assert previous.purge_due() == 1
    with database.connect() as db:
        for table in WORLD_FORUM_TABLES - {"acct_world_acceptance", "acct_world_email_outbox"}:
            assert db.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar_one() == 0
        assert db.execute(text("SELECT account_id FROM acct_world_acceptance")).scalar_one() == b.account_id

    # A real legacy request and its receipt survive expansion, the 30-day
    # boundary and rollback. Neither client can inadvertently republish it.
    replay = api.Post(**pre_expansion.model_dump())
    assert new(b, Square.publish, replay)["post"]["post_id"] == legacy_id
    clock.pass_time(days=30)
    b = sign_up(current, "second@example.test")
    refused(404, "world_entry_missing", new, b, Square.publish, replay)
    with database.begin() as db:
        assert purge(db, current.now_ms(), 1) == 1
    refused(404, "world_entry_missing", new, b, Square.publish, replay)
    refused(404, "world_entry_missing", old, b, old_store.Square.publish, pre_expansion)


def test_world_mail_worker_can_only_consume_the_opaque_queue(database):  # noqa: F811
    from concurrent.futures import ThreadPoolExecutor

    from sqlalchemy import create_engine
    from sqlalchemy.exc import DBAPIError

    from backend.snow_app.world_circle.mailer import WorldMailer

    migrate(database)
    with database.begin() as db:
        schema = db.execute(text("SELECT current_schema()")).scalar_one()
        db.execute(text("""INSERT INTO acct_world_email_outbox (mail_id,kind,next_ms)
            VALUES (:id,'report',1)"""), {"id": uuid4().hex})
    engine = create_engine(database.url, connect_args={"options":
        f"-c search_path={schema},public -c role=project_snow_feedback_mailer -c statement_timeout=5000"})
    sent = []
    worker = WorldMailer(engine, "no-reply@example.test", "owner@example.test", sent.append)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            assert sorted(pool.map(lambda _: worker.run_once(now_ms=2), range(2))) == [False, True]
        assert len(sent) == 1
        for table in WORLD_TABLES | (WORLD_FORUM_TABLES - {"acct_world_email_outbox"}):
            with engine.connect() as db, pytest.raises(DBAPIError):
                db.execute(text(f"SELECT * FROM {table}"))
        with engine.connect() as db, pytest.raises(DBAPIError):
            db.execute(text("UPDATE acct_world_email_outbox SET kind='appeal'"))
    finally:
        engine.dispose()
