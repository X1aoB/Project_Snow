"""Shared account admission and mixed 2.0/2.1 workers against an isolated PostgreSQL schema."""
import asyncio
import os
from dataclasses import replace
from importlib import import_module
from unittest.mock import patch

import pytest
from sqlalchemy import text

from backend.snow_app.accounts.hosted_letters import BackgroundLetters, Consent, NOTICE, heartbeat
from backend.snow_app.accounts import letter_worker
from backend.snow_app.async_store import AsyncPublicStore
from backend.snow_app.accounts.keys import KeyRing
from backend.snow_app.accounts.routes import DOCUMENTS
from backend.snow_app.accounts.store import AccountStore
from backend.snow_app.hosted_letters import invalidate_account
from tests import test_background_letters as background
from tests import test_letter_worker as workers
from tests import test_letter_inbox_cleanup as cleanup
from tests import test_notifications_apns as notifications
from tests.test_account_routes import settings_for
from tests.test_accounts_store import OLD_KEY, clock, sign_up  # noqa: F401
from tests.test_accounts_sync_postgres import database, engine  # noqa: F401
from tests.test_group_postgres import legacy_package, signature  # noqa: F401
from tests.test_hosted_letters_postgres import exercise
from tests.test_postgres_integration import migrate

pytestmark = pytest.mark.skipif(not os.getenv("TEST_POSTGRES_URL"), reason="TEST_POSTGRES_URL required")


@pytest.mark.parametrize("suite,case", [(suite, name) for suite in (
                                         background.BackgroundTests, workers.WorkerTests,
                                         notifications.NotificationTests, cleanup.InboxCleanupTests)
                                         for name in vars(suite) if name.startswith("test_")])
def test_background_contract(engine, suite, case):
    exercise(engine, suite, case)


def test_separate_worker_entry_and_other_process_owners_share_one_slot(engine):
    async def independent_owners(scene):
        stores = [AsyncPublicStore(scene.store, workers=1) for _ in range(3)]
        try:
            await scene.enable()
            settings = replace(scene.settings, database_url="postgresql+psycopg://synthetic")
            with (patch.object(letter_worker.PublicSettings, "from_environment", return_value=settings),
                  patch.object(letter_worker.Settings, "from_environment", return_value=None),
                  patch.object(letter_worker, "create_engine", return_value=engine),
                  patch.object(letter_worker.Apple, "configured", return_value=None),
                  patch.object(letter_worker, "AccountStore",
                               side_effect=lambda db, keys: AccountStore(db, keys, clock=scene.clock)),
                  patch.object(letter_worker, "PublicChatService", return_value=scene.service.chat),
                  patch.object(letter_worker.proactive_message, "ProactiveMessageService", return_value=scene.service)):
                await letter_worker.serve(check=True)
                scene.model.assert_not_awaited()
                await letter_worker.serve(once=True)
                assert scene.model.await_count == 1
            scene.clock.pass_time(minutes=30)
            jobs = [letter_worker.LetterWorker(settings, scene.accounts, store, scene.service) for store in stores]
            assert sum(await asyncio.gather(*(job.run_once() for job in jobs))) == 1
            assert scene.model.await_count == 2
            assert len((await scene.inbox())["items"]) == 2
        finally:
            await asyncio.gather(*(store.close() for store in stores))
    exercise(engine, workers.WorkerFixture, method=independent_owners)


@pytest.mark.parametrize("legacy_package", ["c2276ec11d6d4090334790d0a4ebdbdd8c7feb0c"], indirect=True)
def test_200_210_200_with_a_live_account_line(database, legacy_package, clock, tmp_path):  # noqa: F811
    package = legacy_package.__package__
    old_keys = import_module(package + ".accounts.keys").KeyRing(OLD_KEY)
    old_type = import_module(package + ".accounts.store").AccountStore
    old_invalidate = import_module(package + ".hosted_letters").invalidate_account
    migrate(database, "20261216_0020")
    before = signature(database)
    old = old_type(database, old_keys, clock=clock, invalidate_letters=old_invalidate)
    visitor = sign_up(old)
    account = visitor.account_id
    old.accept(account, DOCUMENTS)
    line = old.save_line(account, provider="openai", secret={"api_key": "synthetic"},
                         retention="7d", lifetime_ms=604_800_000)
    old.choose_model(account, "synthetic")
    migrate(database, "20261226_0021")
    after = signature(database)
    assert {name: after[name] for name in before} == before
    with database.connect() as db:
        assert not db.execute(text("SELECT grant_id FROM acct_letter_grant")).first()
    accounts = AccountStore(database, KeyRing(OLD_KEY), clock=clock, invalidate_letters=invalidate_account)
    settings = settings_for(tmp_path, scene_actions_v2=True, proactive_messages_enabled=True, background_letters_enabled=True,
                            enabled_providers=("openai",), database_url="")
    service = BackgroundLetters(settings, accounts)
    heartbeat(settings, accounts)
    session = accounts.resolve(visitor.token)

    def enable():
        status = service.state(session, ("UTC", ""))
        consent = Consent(provider="openai", model="synthetic", accepted_cost_notice=True, nonce=status["nonce"],
                          credential="acct1." + line["line_id"], notice_version=NOTICE)
        assert service.state(session, ("UTC", ""), consent)["enabled"]

    enable()
    old = old_type(database, old_keys, clock=clock, invalidate_letters=old_invalidate)
    old.cleanup()
    assert old.resolve(visitor.token) and old.line(account)["line_id"] == line["line_id"]
    old.choose_model(account, "changed")
    old.choose_model(account, "synthetic")
    assert not service.state(session, ("UTC", ""))["enabled"]
    enable()
    replacement = old.save_line(account, provider="openai", secret={"api_key": "synthetic"},
                                retention="7d", lifetime_ms=604_800_000)
    old.choose_model(account, "synthetic")
    assert replacement["line_id"] != line["line_id"] and not service.state(session, ("UTC", ""))["enabled"]
    assert old.sign_out(account, visitor.session_id) == 1
    with database.connect() as db:
        assert not db.execute(text("SELECT grant_id FROM acct_letter_grant")).first()
