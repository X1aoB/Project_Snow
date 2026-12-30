"""Account-bound Apple installations. An installation and a token each have one live owner."""
from __future__ import annotations

import hashlib
import json
from typing import Literal
from uuid import uuid4

from fastapi import Request, Response
from fastapi.responses import JSONResponse
from pydantic import ConfigDict, Field
from sqlalchemy import bindparam, text

from .. import hosted_letters as phone
from ..public_contracts import StrictModel
from .hosted_letters import locked, require_session

PATH = "/public/v2/notifications/apns"
PURPOSE = "apns-device"
INSTALLATION = "apns-installation"
TOKEN = "apns-token"
PERMIT = "apns-permit"
PROOF = "apns-device-proof"
CONSENT = "apns-consent"
PERMIT_MS = 90_000
UUID4 = r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"


class Installation(StrictModel):
    model_config = ConfigDict(str_strip_whitespace=False)
    installation_id: str = Field(pattern=UUID4)


class Register(Installation):
    environment: Literal["sandbox", "production"]
    device_token: str = Field(min_length=2, max_length=512, pattern=r"^(?:[0-9a-f]{2}){1,256}$")


class Prepare(Installation):
    consent_id: str = Field(pattern=UUID4)
    token_digest: str = Field(pattern=r"^[a-f0-9]{64}$")


class Confirm(Register):
    consent_id: str = Field(pattern=UUID4)
    permit_id: str = Field(pattern=UUID4)


class Withdraw(Installation):
    consent_id: str = Field(pattern=UUID4)
    target_session_id: str = Field(pattern=UUID4)


def _owner(account, session, registration, environment):
    return f"{account}:{session}:{registration}:{environment}"


def open_registration(keys, row):
    owner = _owner(row.account_id, row.session_id, row.registration_id, row.environment)
    return json.loads(keys.open(PURPOSE, owner, row.key_id, row.token_cipher))


def _serialize(db, digests):
    # Rows may not exist yet, and two accounts may be binding the same
    # installation or token. Lock these keys in stable order across workers.
    if db.dialect.name == "postgresql":
        for key in sorted({int(value[:15], 16) for value in digests}):
            db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": key})


def prepare(accounts, session, payload: Prepare):
    """Issuance alone never changes a device or invalidates other pending choices."""
    keys = accounts.keys
    ids = keys.digests(INSTALLATION, payload.installation_id)
    proofs = keys.digests(PROOF, payload.token_digest)
    permit = str(uuid4())
    with accounts._begin() as db:
        require_session(db, accounts, session)
        _serialize(db, ids + proofs)
        db.execute(text("""INSERT INTO acct_apns_permit
            (permit_hash,account_id,session_id,installation_hash,proof_hash,consent_hash,key_id,expires_ms)
            VALUES (:p,:a,:s,:i,:d,:c,:key,:until)"""),
            {"p": keys.digest(PERMIT, permit), "a": session.account_id, "s": session.session_id,
             "i": ids[0], "d": proofs[0], "c": keys.digest(CONSENT, payload.consent_id),
             "key": keys.current, "until": accounts.now_ms() + PERMIT_MS})
    return permit


def register(accounts, session, payload):
    keys = accounts.keys
    ids = keys.digests(INSTALLATION, payload.installation_id)
    tokens = keys.digests(TOKEN, payload.device_token)
    proofs = keys.digests(PROOF, hashlib.sha256(bytes.fromhex(payload.device_token)).hexdigest())
    with accounts._begin() as db:
        require_session(db, accounts, session)
        _serialize(db, ids + tokens + proofs)
        found = db.execute(text("""SELECT *
            FROM acct_apns_device WHERE installation_hash IN :ids OR token_hash IN :tokens""" + locked(db))
            .bindparams(bindparam("ids", expanding=True), bindparam("tokens", expanding=True)),
            {"ids": ids, "tokens": tokens}).all()
        unchanged = False
        if len(found) == 1:
            row = found[0]
            unchanged = (row.account_id == session.account_id and row.session_id == session.session_id
                         and row.environment == payload.environment and row.installation_hash in ids
                         and row.token_hash in tokens)
        if isinstance(payload, Confirm):
            unchanged = unchanged and open_registration(keys, found[0]).get("consent_id") == payload.consent_id
            accepted = db.execute(text("""SELECT permit_hash FROM acct_apns_permit
                WHERE permit_hash=:p AND account_id=:a AND session_id=:s AND key_id=:key
                  AND installation_hash=:i AND proof_hash=:d AND consent_hash=:c
                  AND expires_ms>:now""" + locked(db)),
                {"p": keys.digest(PERMIT, payload.permit_id), "a": session.account_id, "s": session.session_id,
                 "key": keys.current, "i": ids[0], "d": proofs[0], "c": keys.digest(CONSENT, payload.consent_id),
                 "now": accounts.now_ms()}).first()
            if not accepted:
                if unchanged:
                    return  # Receipt retry only. Never invalidate a newer pending permit.
                phone._fail("apns_permit_invalid", 409)
        elif unchanged:
            return
        elif any(open_registration(keys, row).get("consent_id") for row in found):
            # A delayed unversioned registration cannot displace a newer
            # installation. The legacy client can still revoke its own binding.
            phone._fail("apns_permit_required", 409)
        # A newer completed registration fences every earlier in-flight
        # confirmation, including a reinstall with the same APNs token.
        db.execute(text("""DELETE FROM acct_apns_permit
            WHERE installation_hash IN :ids OR proof_hash IN :proofs""")
            .bindparams(bindparam("ids", expanding=True), bindparam("proofs", expanding=True)),
            {"ids": ids, "proofs": proofs})
        if unchanged:
            return
        for row in found:
            db.execute(text("DELETE FROM acct_apns_device WHERE registration_id=:r"), {"r": row.registration_id})
        registration = str(uuid4())
        owner = _owner(session.account_id, session.session_id, registration, payload.environment)
        ciphertext = keys.seal(PURPOSE, owner, payload.model_dump_json(exclude={"permit_id"}).encode())
        db.execute(text("""INSERT INTO acct_apns_device
            (registration_id,account_id,session_id,installation_hash,token_hash,environment,key_id,token_cipher)
            VALUES (:r,:a,:s,:i,:t,:e,:key,:c)"""),
            {"r": registration, "a": session.account_id, "s": session.session_id, "i": ids[0], "t": tokens[0],
             "e": payload.environment, "key": keys.current, "c": ciphertext})


def revoke(accounts, session, payload):
    ids = accounts.keys.digests(INSTALLATION, payload.installation_id)
    with accounts._begin() as db:
        require_session(db, accounts, session)
        _serialize(db, ids)
        exact = isinstance(payload, Withdraw)
        scope = {"ids": ids, "a": session.account_id, "s": payload.target_session_id if exact else session.session_id}
        where = "installation_hash IN :ids AND account_id=:a AND session_id=:s"
        query = text("DELETE FROM acct_apns_permit WHERE " + where +
                     (" AND consent_hash IN :choices" if exact else "")).bindparams(bindparam("ids", expanding=True))
        if exact:
            query = query.bindparams(bindparam("choices", expanding=True))
        params = dict(scope)
        if exact:
            params["choices"] = accounts.keys.digests(CONSENT, payload.consent_id)
        db.execute(query, params)
        found = db.execute(text("SELECT * FROM acct_apns_device WHERE " + where + locked(db))
                           .bindparams(bindparam("ids", expanding=True)), scope).all()
        for row in found:
            if not exact or open_registration(accounts.keys, row).get("consent_id") == payload.consent_id:
                db.execute(text("DELETE FROM acct_apns_device WHERE registration_id=:r"), {"r": row.registration_id})


def reseal(db, keys, limit):
    rows = db.execute(text("SELECT * FROM acct_apns_device WHERE key_id<>:key ORDER BY registration_id LIMIT :n"),
                      {"key": keys.current, "n": limit}).all()
    # An outstanding permit is not an authorization. Invalidate it on key
    # rotation instead of retaining the raw input required for a new digest.
    moved = db.execute(text("DELETE FROM acct_apns_permit WHERE key_id<>:key"), {"key": keys.current}).rowcount
    for row in rows:
        device = open_registration(keys, row)
        owner = _owner(row.account_id, row.session_id, row.registration_id, row.environment)
        moved += db.execute(text("""UPDATE acct_apns_device SET token_cipher=:c,key_id=:key,
            installation_hash=:i,token_hash=:t WHERE registration_id=:r AND key_id=:old"""),
            {"c": keys.seal(PURPOSE, owner, json.dumps(device).encode()), "key": keys.current, "old": row.key_id,
             "i": keys.digest(INSTALLATION, device["installation_id"]), "t": keys.digest(TOKEN, device["device_token"]),
             "r": row.registration_id}).rowcount
    return moved


def install(app, settings, gate, async_store):
    @app.post(PATH + "/permit")
    async def apns_permit(request: Request, payload: Prepare):
        session = phone._session(request, settings, phone=False)
        await async_store.call("consume_limits", request.state.subject_hash, [("apns_permit_hour", "hour", 120)])
        value = await gate.runtime.run(prepare, gate.accounts, session, payload)
        return JSONResponse({"permit_id": value}, headers={"Cache-Control": "no-store"})

    @app.post(PATH + "/register", status_code=204)
    async def apns_register(request: Request, payload: Confirm | Register):
        session = phone._session(request, settings, phone=False)
        await async_store.call("consume_limits", request.state.subject_hash, [("apns_register_hour", "hour", 120)])
        await gate.runtime.run(register, gate.accounts, session, payload)
        return Response(status_code=204, headers={"Cache-Control": "no-store"})

    @app.post(PATH + "/revoke", status_code=204)
    async def apns_revoke(request: Request, payload: Withdraw | Installation):
        session = phone._session(request, settings, phone=False)
        await gate.runtime.run(revoke, gate.accounts, session, payload)
        return Response(status_code=204, headers={"Cache-Control": "no-store"})
