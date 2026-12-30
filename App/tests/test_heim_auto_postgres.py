"""Synthetic PostgreSQL only. Real API role, row locks and the 0024 application."""
import os
from concurrent.futures import ThreadPoolExecutor
from importlib import import_module
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

import pytest
from sqlalchemy import text

from backend.snow_app.accounts.keys import KeyRing
from backend.snow_app.accounts.store import AccountStore
from backend.snow_app.heim_circle import auto_grants as grants
from backend.snow_app.heim_circle import auto_queue as queue
from backend.snow_app.heim_circle import contracts as api
from backend.snow_app.heim_circle.store import transact
from tests import test_heim_auto as cases
from tests.test_accounts_store import OLD_KEY, clock, sign_up  # noqa: F401
from tests.test_accounts_sync_postgres import HEIM_AUTO_TABLES, database, engine  # noqa: F401
from tests.test_group_postgres import legacy_package, signature  # noqa: F401
from tests.test_heim_store import ROLE
from tests.test_hosted_letters_postgres import exercise
from tests.test_postgres_integration import migrate

pytestmark = pytest.mark.skipif(not os.getenv("TEST_POSTGRES_URL"), reason="TEST_POSTGRES_URL required")
BASE = "8e9ebe8b72ea7079518995d8a0724002f1f53a1a"


@pytest.mark.parametrize("case", [name for name in vars(cases.AutoTests) if name.startswith("test_")])
def test_auto_routes_as_api_role(engine, case):  # noqa: F811
    exercise(engine, cases.AutoTests, case)


def test_two_workers_can_reserve_the_same_task_only_once(engine):  # noqa: F811
    async def race(site):
        with patch.object(queue.plan, "daily", return_value=[]):
            await site.enable()
        site.insert(cases.schedule(site.actor, site.now()))
        payload = api.Line(**site.route)
        sessions = (site.session, site.accounts.resolve(sign_up(site.accounts).token))
        jobs = [transact(site.accounts, s, site.auto.select, payload)[0] for s in sessions]
        assert jobs[0].uid == jobs[1].uid
        start = Barrier(2)

        def claim(i):
            start.wait(timeout=10)
            return transact(site.accounts, sessions[i], site.auto.reserve, jobs[i], payload)

        with ThreadPoolExecutor(max_workers=2) as pool:
            won = list(pool.map(claim, (0, 1)))
        assert won.count(True) == 1
        assert site.buckets() == {"chat_hour": 1, "chat_day": 1}
        site.clock.pass_time(minutes=4)
        await site.tick()
        items = (await site.send("auto/usage"))["items"]
        assert len(items) == 1 and items[0]["status"] == "uncertain"
        site.paid.assert_not_awaited()

    exercise(engine, cases.AutoTests, method=race)


@pytest.mark.parametrize("legacy_package", [BASE], indirect=True)
def test_0024_0025_0024_old_feed_and_receipt_still_work(database, legacy_package, clock):  # noqa: F811
    migrate(database, "20261226_0024")
    original = signature(database)
    previous = legacy_package.__package__
    keys = import_module(previous+".accounts.keys").KeyRing(OLD_KEY)
    old = import_module(previous+".accounts.store").AccountStore(database, keys, clock=clock)
    legacy = import_module(previous+".heim_circle.store")
    api_old = import_module(previous+".heim_circle.contracts")
    lookup = import_module(previous+".heim_circle.receipts").lookup
    proof = sign_up(old)
    owner = old.resolve(proof.token)
    payload = api_old.Post(request_id=str(uuid4()), text="旧版合成发言")
    legacy.transact(old, owner, legacy.Feed.publish, payload)
    migrate(database, "20261228_0025")
    updated = signature(database)
    assert {name: updated[name] for name in original} == original
    assert set(updated)-set(original) == HEIM_AUTO_TABLES
    migrate(database, "20261228_0027")
    migrate(database, "20261229_0028")
    current = AccountStore(database, KeyRing(OLD_KEY), clock=clock)
    uid = str(uuid4())

    def expand(feed):
        assert feed.feed(api.Page())["items"][0]["text"] == payload.text
        post = feed.append(ROLE, "合成近况", automatic=True)
        feed.favorite(api.Favorite(post_id=post, favorite=True))
        grants.save(feed, grants.default() | {"grant_id": str(uuid4())})
        queue._queue(feed, cases.schedule(ROLE, feed.now+360_000, post_id=post))
        feed._insert("request", dict(automatic=True, usage={"kind": "heim", "automatic": True},
                     fingerprint="auto:"+uid, post_id=post, character_id=ROLE), request_id=uid,
                     operation="generate", status="completed", started_ms=feed.now)
        feed.query("INSERT INTO acct_heim_auto_call VALUES (:a,:id,:seq,0)", id=uid, seq=feed._sequence())
        feed.feed(api.Page(limit=1))

    transact(current, current.resolve(proof.token), expand)
    old.cleanup()
    owner = old.resolve(proof.token)
    receipt = legacy.transact(old, owner, lookup, api_old.Receipt(request_id=uid))
    assert receipt["status"] == "completed" and receipt["post"]["text"] == "合成近况"
    assert len(legacy.transact(old, owner, legacy.Feed.feed, api_old.Page())["items"]) == 2
    old.close(owner.account_id)
    clock.pass_time(days=60)
    assert old.purge_due() == 1
    with database.connect() as db:
        extra = {"acct_heim_favorite", "acct_heim_player_post", "acct_heim_legacy_post"}
        for name in HEIM_AUTO_TABLES | extra:
            assert db.execute(text(f"SELECT count(*) FROM {name}")).scalar_one() == 0
