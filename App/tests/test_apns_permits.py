"""Only synthetic installations and sessions. Repeated with the API role on PostgreSQL."""
import hashlib
import secrets
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from backend.snow_app.accounts import notifications as apns
from backend.snow_app.accounts.keys import KeyRing
from tests.test_accounts_store import NEW_KEY, OLD_KEY, accounts, clock, engine, sign_up, stored_text  # noqa: F401


def device():
    return dict(installation_id=str(uuid4()), environment="sandbox", device_token=secrets.token_hex(32))


def ticket(store, login, values, consent=None):
    request = apns.Prepare(installation_id=values["installation_id"], consent_id=consent or str(uuid4()),
                           token_digest=hashlib.sha256(bytes.fromhex(values["device_token"])).hexdigest())
    return apns.Confirm(**values, consent_id=request.consent_id, permit_id=apns.prepare(store, login, request))


def revoke(store, login, target, registration):
    apns.revoke(store, login, apns.Withdraw(installation_id=registration.installation_id,
                                          target_session_id=target.session_id, consent_id=registration.consent_id))


def devices(store):
    with store.engine.connect() as db:
        return db.execute(text("SELECT account_id,session_id,registration_id FROM acct_apns_device")).all()


def permits(store):
    with store.engine.connect() as db:
        return db.execute(text("SELECT COUNT(*) FROM acct_apns_permit")).scalar_one()


def rejected(store, login, registration):
    with pytest.raises(HTTPException) as error:
        apns.register(store, login, registration)
    assert error.value.status_code == 409


def test_only_an_exact_target_can_be_withdrawn_from_a_second_session(accounts):  # noqa: F811
    first, current, stranger = sign_up(accounts), sign_up(accounts), sign_up(accounts, "other@example.test")
    values = device()
    grant = ticket(accounts, first, values)
    apns.register(accounts, first, grant)
    original = devices(accounts)
    assert len(original) == 1
    revoke(accounts, stranger, first, grant)
    revoke(accounts, current, current, grant)
    revoke(accounts, current, first, grant.model_copy(update={"installation_id": str(uuid4())}))
    revoke(accounts, current, first, grant.model_copy(update={"consent_id": str(uuid4())}))
    apns.revoke(accounts, current, apns.Installation(installation_id=grant.installation_id))
    assert devices(accounts) == original
    pending = ticket(accounts, first, values, grant.consent_id)
    revoke(accounts, current, first, grant)
    revoke(accounts, current, first, grant)
    assert not devices(accounts) and not permits(accounts)
    rejected(accounts, first, pending)
    rejected(accounts, first, grant)


def test_new_receipt_blocks_late_old_register_revoke_and_unversioned_replacement(accounts):  # noqa: F811
    old, current = sign_up(accounts), sign_up(accounts)
    values = device()
    stale = ticket(accounts, old, values)
    same_token = ticket(accounts, old, {**values, "installation_id": str(uuid4())})
    same_install = ticket(accounts, old, {**values, "device_token": secrets.token_hex(32)})
    fresh = ticket(accounts, current, values)
    apns.register(accounts, current, fresh)
    original = devices(accounts)
    assert original[0].session_id == current.session_id and not permits(accounts)
    # Issuance alone cannot overwrite a grant. Duplicate confirmation is read-only.
    later = ticket(accounts, current, values)
    ticket(accounts, old, values)
    apns.register(accounts, current, fresh)
    for past in (stale, same_token, same_install, apns.Register(**values)):
        rejected(accounts, old, past)
    revoke(accounts, current, old, stale)
    assert devices(accounts) == original
    apns.register(accounts, current, later)
    assert not permits(accounts)
    revoke(accounts, current, current, fresh)
    assert devices(accounts)[0].session_id == current.session_id
    assert devices(accounts)[0].registration_id != original[0].registration_id
    revoke(accounts, current, current, later)
    assert not devices(accounts)


def test_permit_scope_storage_expiry_cleanup_and_key_rotation(accounts, clock):  # noqa: F811
    first, current = sign_up(accounts), sign_up(accounts)
    values = device()
    fresh = ticket(accounts, first, values)
    raw = stored_text(accounts.engine, "acct_apns")
    for field in (fresh.permit_id, fresh.device_token, fresh.installation_id, fresh.consent_id,
                  hashlib.sha256(bytes.fromhex(fresh.device_token)).hexdigest()):
        assert field not in raw
    rejected(accounts, current, fresh)
    for name in ("installation_id", "device_token", "consent_id", "permit_id"):
        changed = secrets.token_hex(32) if name == "device_token" else str(uuid4())
        rejected(accounts, first, fresh.model_copy(update={name: changed}))
    assert permits(accounts) == 1 and not devices(accounts)
    clock.pass_time(milliseconds=apns.PERMIT_MS)
    rejected(accounts, first, fresh)
    accounts.cleanup()
    assert not permits(accounts)
    granted = ticket(accounts, first, values)
    apns.register(accounts, first, granted)
    stale = ticket(accounts, current, values)
    accounts.keys = KeyRing({**NEW_KEY, **OLD_KEY})
    assert accounts.reseal() > 0 and accounts.reseal() == 0
    accounts.keys = KeyRing(NEW_KEY)
    assert not permits(accounts) and len(devices(accounts)) == 1
    rejected(accounts, current, stale)
    revoke(accounts, current, first, granted)
    assert not devices(accounts)
    ticket(accounts, first, values)
    accounts.sign_out(first.account_id, first.session_id)
    assert not permits(accounts)
    with pytest.raises(HTTPException) as error:
        ticket(accounts, first, values)
    assert error.value.status_code == 401
    ticket(accounts, current, values)
    accounts.close(current.account_id)
    accounts.reopen(current.account_id)
    assert not permits(accounts)
