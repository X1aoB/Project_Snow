"""Synthetic real-PostgreSQL paid fences, API-role access and 2.0/2.1/2.0."""

import asyncio
import os
from datetime import UTC, datetime
from importlib import import_module
from unittest.mock import patch
from uuid import uuid4

import pytest
from sqlalchemy import text

from backend.snow_app.accounts.routes import DOCUMENTS
from tests import test_device_letters as device
from tests.test_accounts_store import OLD_KEY, Clock, sign_up
from tests.test_accounts_sync_postgres import database, engine  # noqa: F401
from tests.test_group_postgres import legacy_package, signature  # noqa: F401
from tests.test_hosted_letters_postgres import exercise
from tests.test_postgres_integration import migrate

pytestmark = pytest.mark.skipif(not os.getenv("TEST_POSTGRES_URL"), reason="TEST_POSTGRES_URL required")


@pytest.mark.parametrize(
    "suite,case",
    [
        (suite, name)
        for suite in (device.DevicePermissionTests, device.DeviceDeliveryTests)
        for name in vars(suite)
        if name.startswith("test_")
    ],
)
def test_real_device_letters(engine, suite, case):  # noqa: F811
    exercise(engine, suite, case)


def test_racing_devices_share_the_account_limit(engine):  # noqa: F811
    async def race(scene):
        one = await scene.start()
        two = await scene.start({**scene.local, "installation_id": str(uuid4())})
        # Force both to finish planning and reach the real PostgreSQL claim.
        original = scene.app.state.async_store.call
        barrier = asyncio.Barrier(2)

        async def together(operation, *args, **kwargs):
            if operation == "claim_letter":
                await asyncio.wait_for(barrier.wait(), 5)
            return await original(operation, *args, **kwargs)

        with patch.object(scene.app.state.async_store, "call", together):
            receipts = await asyncio.gather(*(scene.post("send", scene.request(t)) for t in (one, two)))
        assert sorted(item["status"] for item in receipts) == ["completed", "skipped"]
        assert len((await scene.inbox())["items"]) == scene.model.await_count == 1
        assert scene.store.letter_schedule(scene.subject)["remaining"] == 2

    exercise(engine, device.DeviceFixture, method=race)


@pytest.mark.parametrize("legacy_package", ["c2276ec11d6d4090334790d0a4ebdbdd8c7feb0c"], indirect=True)
def test_old_revoke_and_cleanup_still_block_a_long_permit(engine, legacy_package):  # noqa: F811
    async def revoke(scene):
        scene.accounts.drop_line(scene.owner.account_id)
        ticket = await scene.start()
        old_store = legacy_package.PublicStore("", engine=engine)
        with patch.object(legacy_package, "_utcnow", scene.accounts.now):
            cutoff = old_store.revoke_credentials(scene.subject)
            scene.clock.pass_time(days=9)
            old_store.cleanup()
            assert old_store.credential_revoked_before(scene.subject) == cutoff
            await scene.post("send", scene.request(ticket), code=409)
            scene.model.assert_not_awaited()

    exercise(engine, device.DeviceFixture, method=revoke)


@pytest.mark.parametrize("legacy_package", ["c2276ec11d6d4090334790d0a4ebdbdd8c7feb0c"], indirect=True)
def test_old_new_old_line_and_paid_attempt_survive_cleanup(database, legacy_package):  # noqa: F811
    package = legacy_package.__package__
    old_keys = import_module(package + ".accounts.keys").KeyRing(OLD_KEY)
    old_type = import_module(package + ".accounts.store").AccountStore
    old_invalidate = import_module(package + ".hosted_letters").invalidate_account
    clock = Clock()
    clock.now = datetime.now(UTC)
    migrate(database, "20261216_0020")
    before = signature(database)
    old = old_type(database, old_keys, clock=clock, invalidate_letters=old_invalidate)
    visitor = sign_up(old, "preserved@example.test")
    account = visitor.account_id
    old.accept(account, DOCUMENTS)
    line = old.save_line(
        account,
        provider="openai",
        secret={"api_key": "synthetic-hosted"},
        retention="7d",
        lifetime_ms=604_800_000,
    )
    old.choose_model(account, "synthetic")
    migrate(database)
    after = signature(database)
    assert {name: after[name] for name in before} == before

    async def alternate(scene):
        scene.owner = visitor
        scene.switch(visitor)
        scene.letters.update(scene.record_headers)
        scene.local["credential"] = scene.envelope()
        ticket = await scene.start()
        body = scene.request(ticket)
        assert (await scene.post("send", body))["delivered"]
        old = old_type(database, old_keys, clock=scene.clock, invalidate_letters=old_invalidate)
        old_store = legacy_package.PublicStore("", engine=database)
        with patch.object(legacy_package, "_utcnow", scene.accounts.now):
            scene.clock.pass_time(days=4)
            old.cleanup()
            old_store.cleanup()
            assert old.resolve(visitor.token) and old.line(account)["line_id"] == line["line_id"]
            assert (await scene.post("clock", ticket))["permit"] == ticket["permit"]
            assert (await scene.post("send", body))["delivered"]
            old.choose_model(account, "different")
            old.choose_model(account, "synthetic")
            scene.clock.pass_time(hours=4)
            old_store.cleanup()
            await scene.post("send", scene.request(ticket), code=403)
            assert (await scene.lookup(body))["delivered"]
            assert scene.model.await_count == 1
            assert old.sign_out(account, visitor.session_id) == 1
            await scene.post("send", scene.request(ticket), code=401)

    exercise(database, device.DeviceFixture, method=alternate)
    assert signature(database) == after
    with database.begin() as db:
        assert not db.execute(text("SELECT 1 FROM acct_letter_grant")).first()
        assert db.execute(text("SELECT count(*) FROM public_proactive_attempt")).scalar_one() == 1
