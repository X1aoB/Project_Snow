"""Same application role and migrations, isolated temporary schema; no real provider."""
import importlib
import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
from sqlalchemy import text

from backend.snow_app.public_store import PublicStore
from backend.snow_app.voice_draw import rounds, routes
from tests.test_accounts_sync_postgres import engine  # noqa: F401
from tests.test_group_postgres import legacy_package  # noqa: F401
from tests.test_postgres_integration import database  # noqa: F401
from tests.test_voice_draw_rounds import COLLECTION, FIRST, SECOND, add, hosted

pytestmark = pytest.mark.skipif(not os.getenv("TEST_POSTGRES_URL"), reason="real TEST_POSTGRES_URL required")


def test_simultaneous_clones_reserve_one_slot_across_workers(engine):
    payload = routes.DrawRequest(credential="synthetic-handle-" + str(uuid4()), character_id=FIRST, round_id=str(uuid4()))
    barrier, subject = Barrier(5), "a" * 64

    def reserve(_):
        store = PublicStore("", engine=engine)
        barrier.wait(timeout=10)
        return rounds.reserve_draw(store, subject, payload)

    with ThreadPoolExecutor(max_workers=5) as pool:
        assert list(pool.map(reserve, range(5))).count(True) == 1
    with engine.connect() as db:
        assert db.execute(text("SELECT count FROM public_rate_limit WHERE scope='voice_draw_hour'")).scalar_one() == 1
        assert db.execute(text("SELECT count(*) FROM public_request_cache")).scalar_one() == 1


@pytest.mark.parametrize("legacy_package", ["b5594fe6cefce690be21fba3f0ece4c8036a2ccf"], indirect=True)
def test_legacy_writer_round_trip_and_concurrent_adoption(engine, legacy_package, tmp_path):
    prefix = legacy_package.__package__
    old_routes = importlib.import_module(prefix + ".voice_draw.routes")
    old_store = importlib.import_module(prefix + ".accounts.store")
    with hosted(tmp_path, engine) as (browser, account, line, fake):
        current = browser.site.accounts
        old = old_store.AccountStore(engine, current.keys, clock=current._clock)
        old.change_voice(account, line, 0, FIRST, old_routes.Selection().model_dump())
        batch = str(uuid4())
        a, b = add(browser, line, batch, FIRST), add(browser, line, batch, SECOND)
        # A rolled-back server can still parse and write its own strict shape, no field stripping.
        old_view = old.voice(account)
        entry = old_routes.Selection.model_validate(old_view["voices"][SECOND])
        entry.hand[0].saved = True
        old.change_voice(account, line, old_view["revision"], SECOND, entry.model_dump())
        view = browser.get(COLLECTION)["collection"]
        assert view["voices"][SECOND]["hand"][0]["round_id"] == batch
        assert view["voices"][SECOND]["hand"][0]["saved"] is True
        body = dict(action="adopt", credential=line, revision=view["revision"], round_id=batch, choices=[a, b])
        barrier = Barrier(2)

        def adopt(_):
            barrier.wait(timeout=10)
            return browser.client.post(COLLECTION, json=body, headers={"Origin": browser.origin}).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            assert sorted(pool.map(adopt, range(2))) == [200, 409]
        rolled_back = old.voice(account)
        assert rolled_back["revision"] == view["revision"] + 1
        for choice in (a, b):
            value = old_routes.Selection.model_validate(rolled_back["voices"][choice["character_id"]])
            assert value.kept == choice["voice_id"] and not value.hand
        assert fake.made == 2 and not fake.runs
