"""Production migration and APNs races, in a disposable local PostgreSQL schema only."""
import os
from concurrent.futures import ThreadPoolExecutor
from importlib import import_module
from threading import Barrier

import pytest
from fastapi import HTTPException

from backend.snow_app.accounts import notifications as apns
from backend.snow_app.accounts.keys import KeyRing
from backend.snow_app.accounts.store import AccountStore
from tests.test_accounts_store import OLD_KEY, accounts, clock, sign_up  # noqa: F401
from tests.test_accounts_sync_postgres import engine  # noqa: F401
from tests.test_apns_permits import (  # noqa: F401
    device, devices, permits, revoke, ticket,
    test_new_receipt_blocks_late_old_register_revoke_and_unversioned_replacement,
    test_only_an_exact_target_can_be_withdrawn_from_a_second_session,
    test_permit_scope_storage_expiry_cleanup_and_key_rotation,
)
from tests.test_group_postgres import legacy_package, signature  # noqa: F401
from tests.test_postgres_integration import database, migrate  # noqa: F401

pytestmark = pytest.mark.skipif(not os.getenv("TEST_POSTGRES_URL"), reason="TEST_POSTGRES_URL required")


def test_confirm_and_withdraw_concurrently_cannot_restore_a_device(accounts):  # noqa: F811
    earlier, later = sign_up(accounts), sign_up(accounts)
    values = device()
    for _ in range(6):
        pending = ticket(accounts, earlier, values)
        gate = Barrier(2)

        def commit():
            gate.wait(timeout=10)
            try:
                apns.register(accounts, earlier, pending)
            except HTTPException as error:
                assert error.status_code == 409

        with ThreadPoolExecutor(max_workers=1) as pool:
            result = pool.submit(commit)
            gate.wait(timeout=10)
            revoke(accounts, later, earlier, pending)
            result.result(timeout=15)
        assert not permits(accounts) and not devices(accounts)


@pytest.mark.parametrize("legacy_package", ["bc7f48baccdf169dbee9a5040331f075cef6a61a"], indirect=True)
def test_0023_0024_0023_same_device_old_new_old(database, legacy_package, clock):  # noqa: F811
    migrate(database, "20261226_0023")
    before = signature(database)
    package = legacy_package.__package__
    old_apns = import_module(package + ".accounts.notifications")
    old_keys = import_module(package + ".accounts.keys").KeyRing(OLD_KEY)
    old_type = import_module(package + ".accounts.store").AccountStore
    prior = old_type(database, old_keys, clock=clock)
    login = sign_up(prior)
    values = device()
    old_apns.register(prior, login, old_apns.Register(**values))
    original = devices(prior)
    migrate(database, "20261226_0024")
    expanded = signature(database)
    assert {name: expanded[name] for name in before} == before
    assert set(expanded) - set(before) == {"acct_apns_permit"}
    current = AccountStore(database, KeyRing(OLD_KEY), clock=clock)
    apns.register(current, login, apns.Register(**values))
    assert devices(current) == original
    apns.register(current, login, ticket(current, login, values))
    assert len(devices(current)) == 1
    rolled_back = old_type(database, old_keys, clock=clock)
    rolled_back.cleanup()
    old_apns.register(rolled_back, login, old_apns.Register(**values))
    old_apns.revoke(rolled_back, login, old_apns.Installation(installation_id=values["installation_id"]))
    assert not devices(rolled_back)
    old_apns.register(rolled_back, login, old_apns.Register(**values))
    rolled_back.sign_out(login.account_id, login.session_id)
    assert not devices(current) and not permits(current)
