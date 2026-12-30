"""Short, explicit phone permission to use an existing account line for letters only.

All markers use dedicated hashes and purposes. A session version change invalidates
both its old lease and every outstanding confirmation challenge. An account version
change invalidates all sessions (including an A -> B -> A model change). These
markers outlive every dependent lease, even with the old verification cleanup job.
"""
from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import HTTPException, Request
from pydantic import Field, StrictBool
from sqlalchemy import text

from . import speech_time
from .public_contracts import StrictModel
from .public_security import PublicSecurityError
from .public_subscription import PROVIDER as SUBSCRIPTION_PROVIDER
from .session_context import _sign, _verify

PATH = "/public/v2/letters/hosted"
PREFIX = "phl1."
NOTICE = "phone-letter-cost-1"
_CHALLENGE = b"project-snow-phone-letter-confirm-1\x00"
_TICKET = b"project-snow-phone-letter-permit-1\x00"
_VERSION = "phone_revision_v1"
_LEASE = "phone_letter_v1"
# A missing revision historically signs as datetime.min. Store an ordinary
# UTC date for that sentinel: PostgreSQL sessions west of UTC would render
# the minimum timestamp as 1 BC, which Python cannot read.
_EMPTY_REVISION = datetime(1970, 1, 1, tzinfo=UTC)


def config(settings):
    return {"enabled": bool(settings.accounts_v1 and settings.proactive_messages_enabled and settings.scene_actions_v2),
            "notice_version": NOTICE, "duration": "2h"}


class Consent(StrictModel):
    provider: str = Field(min_length=1, max_length=24)
    model: str = Field(min_length=1, max_length=200)
    reasoning_effort: None = None
    credential: str = Field(min_length=42, max_length=42)
    nonce: str = Field(min_length=1, max_length=1024)
    notice_version: Literal["phone-letter-cost-1"]
    accepted_cost_notice: StrictBool
    duration: Literal["2h"]


class Revoke(StrictModel):
    pass


def _fail(code="invalid_proactive_authorization", status=403):
    raise HTTPException(status, detail={"code": code, "retryable": False})


def _hash(*parts):
    encoded = json.dumps(["phone-letter-v1", *parts], separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def _utc(value):
    date = value if isinstance(value, datetime) else datetime.fromisoformat(value)
    return date.astimezone(UTC) if date.tzinfo else date.replace(tzinfo=UTC)


def _read(db, key, purpose):
    return db.execute(text("""SELECT verified_at,expires_at FROM public_verification
        WHERE subject_hash=:key AND purpose=:purpose"""), {"key": key, "purpose": purpose}).first()


def _put(db, key, purpose, issued, expires):
    db.execute(text("""INSERT INTO public_verification(subject_hash,purpose,verified_at,expires_at)
        VALUES(:key,:purpose,:issued,:expires) ON CONFLICT(subject_hash,purpose)
        DO UPDATE SET verified_at=EXCLUDED.verified_at,expires_at=EXCLUDED.expires_at"""),
        {"key": key, "purpose": purpose, "issued": issued, "expires": expires})


def _revision(db, key):
    row = _read(db, key, _VERSION)
    if row and (stamp := _utc(row.verified_at)) != _EMPTY_REVISION:
        return stamp
    return datetime.min.replace(tzinfo=UTC)


def _advance(db, key, now):
    # Caller holds the account/line lock. A revoke and grant at the same clock
    # tick must never produce the same binding.
    previous = _read(db, key, _VERSION)
    stamp = max(now, _utc(previous.verified_at) + timedelta(microseconds=1)) if previous else now
    until = stamp + timedelta(hours=3)
    _put(db, key, _VERSION, stamp, max(until, _utc(previous.expires_at)) if previous else until)
    return stamp


def invalidate_account(db, account_id):
    """Called in the transaction changing the model, account or letter opt-out."""
    _advance(db, _hash("owner", account_id), datetime.now(UTC))


def disable_letters(db, account_id, subject, purpose):
    lock = " FOR UPDATE" if db.dialect.name == "postgresql" else ""
    db.execute(text("SELECT account_id FROM acct_account WHERE account_id=:id" + lock), {"id": account_id})
    invalidate_account(db, account_id)
    now = datetime.now(UTC)
    _put(db, subject, purpose, now, now + timedelta(days=38))


def _account(db, session):
    lock = " FOR UPDATE" if db.dialect.name == "postgresql" else ""
    return db.execute(text("""SELECT a.status, s.expires_ms FROM acct_account a
        JOIN acct_session s ON a.account_id=s.account_id
        WHERE a.account_id=:a AND s.session_id=:s""" + lock),
        {"a": session.account_id, "s": session.session_id}).first()


def revoke(accounts, session):
    with accounts._begin() as db:
        if not _account(db, session):
            _fail("session_expired", 401)
        _advance(db, _hash("session", session.account_id, session.session_id), accounts.now())


def _session(request, settings, *, phone=True):
    session = getattr(request.state, "account", None)
    if not session:
        _fail("sign_in_required", 401)
    origin = request.headers.get("origin")
    # Same-origin GET often omits Origin. Cross-origin browsers cannot send the
    # dedicated header without preflight; it is deliberately not in the CORS list.
    if ((phone and request.headers.get("X-Snow-Phone-Letters") != "1")
            or request.headers.get("sec-fetch-site", "same-origin") != "same-origin"
            or (origin is not None and (origin not in settings.allowed_origins
                or urlsplit(origin).netloc.casefold() != request.headers.get("host", "").casefold()))):
        _fail("origin_rejected")
    if request.headers.get("X-Snow-Record-Session") != session.session_id:
        _fail("record_session_changed", 409)
    return session


@dataclass(frozen=True)
class Permit:
    context: str
    expires_ms: int
    model: str
    provider: str
    line_id: str

    @property
    def model_session(self):
        return UUID(hex=self.context[:32], version=4)


class HostedLetters:
    def __init__(self, settings, gate, request):
        self.session = _session(request, settings)
        self.settings, self.gate = settings, gate
        self.subject = request.state.subject_hash
        self.clock = speech_time.request_clock.get()
        if not self.clock or ("x-snow-quiet" in request.headers and not self.clock.quiet):
            _fail("invalid_request", 422)
        self.key = _hash("session", self.session.account_id, self.session.session_id)

    def _scope(self, db, version):
        # Only metadata is read here. The original account gate opens the sealed
        # line when (and only when) a letter is really requested.
        from .accounts.routes import DOCUMENTS

        if not config(self.settings)["enabled"]:
            return None
        account = _account(db, self.session)
        lock = " FOR UPDATE" if db.dialect.name == "postgresql" else ""
        line = db.execute(text("""SELECT line_id,provider,model,expires_ms FROM acct_line
            WHERE account_id=:id AND EXISTS (SELECT 1 FROM acct_consent
                WHERE account_id=:id AND document='key_hosting' AND version=:version AND withdrawn_ms IS NULL)"""
            + lock), {"id": self.session.account_id, "version": DOCUMENTS["key_hosting"]}).first()
        if (not account or account.status != "active" or not line or not line.model.strip()
                or line.provider not in self.settings.enabled_providers or line.provider == SUBSCRIPTION_PROVIDER):
            return None
        now = self.gate.accounts.now()
        until = min(line.expires_ms, account.expires_ms)
        off = _read(db, self.subject, "proactive_off_letter")
        if until <= int(now.timestamp() * 1000) or (off and _utc(off.expires_at) > now):
            return None
        epoch = _revision(db, _hash("owner", self.session.account_id))
        revision = version or _revision(db, self.key)
        binding = _hash(NOTICE, self.subject, self.key, epoch.isoformat(), revision.isoformat(),
                        line.line_id, line.provider, line.model, self.clock.zone.key, self.clock.quiet)
        return Permit(binding, until, line.model, line.provider, line.line_id)

    def _active(self, db, permit):
        lease = _read(db, permit.context, _LEASE)
        if not lease:
            return None
        expires = int(_utc(lease.expires_at).timestamp() * 1000)
        if self.gate.accounts.now_ms() < expires <= permit.expires_ms:
            return expires
        return None

    def state(self, consent=None):
        accounts = self.gate.accounts
        with accounts._begin() as db:
            permit = self._scope(db, None)
            if not permit:
                if consent:
                    _fail("line_expired", 409)
                return {"enabled": False, "nonce": None}
            now = accounts.now()
            expires = self._active(db, permit)
            if consent:
                try:
                    challenge = _verify(self.settings, consent.nonce, _CHALLENGE, 1024)
                except PublicSecurityError:
                    _fail()
                if (expires or not consent.accepted_cost_notice or challenge.get("context") != permit.context
                        or challenge.get("until", 0) <= int(now.timestamp() * 1000)
                        or consent.provider != permit.provider or consent.model != permit.model
                        or consent.credential != "acct1." + permit.line_id):
                    _fail()
                stamp = _advance(db, self.key, now)
                permit = self._scope(db, stamp)
                if not permit:
                    _fail()
                expires = min(permit.expires_ms, int(now.timestamp() * 1000) + 7_200_000)
                _put(db, permit.context, _LEASE, now, datetime.fromtimestamp(expires / 1000, UTC))
            if not expires:
                challenge = {"context": permit.context, "until": int(now.timestamp() * 1000) + 300_000}
                return {"enabled": False, "nonce": _sign(self.settings, challenge, _CHALLENGE, 1024)}
            token = _sign(self.settings, {"binding": permit.context, "expires_ms": expires}, _TICKET, 1024)
            return {"enabled": True, "binding": permit.context, "expires_ms": expires,
                    "model_session_id": str(permit.model_session), "consent_token": PREFIX + token,
                    "provider": permit.provider, "model": permit.model, "reasoning_effort": None}

    async def open(self, payload):
        if payload.credential or payload.reasoning_effort is not None:
            _fail()
        ticket = _verify(self.settings, payload.consent_token.removeprefix(PREFIX), _TICKET, 1024)

        def resolve(db):
            permit = self._scope(db, None)
            if (permit and hmac.compare_digest(permit.context, ticket.get("binding", ""))
                    and permit.model_session == payload.model_session_id
                    and permit.provider == payload.provider and permit.model == payload.model
                    and self._active(db, permit) == ticket["expires_ms"]):
                return permit
            return None

        def current():
            with self.gate.accounts._begin() as db:
                return resolve(db)

        permit = await self.gate.runtime.run(current)
        if not permit:
            _fail()
        self.check = resolve
        self.current = current
        return payload.model_copy(update={"credential": "acct1." + permit.line_id})

    async def valid(self):
        return bool(await self.gate.runtime.run(self.current))


def install(app, settings, async_store):
    gate = app.state.account_gate
    if gate is None:
        return
    from .accounts import device_letters
    from .accounts import hosted_letters as background

    background.install(app, settings, gate, async_store)
    device_letters.install(app, settings, gate, async_store)

    @app.get(PATH)
    async def hosted_status(request: Request):
        return await gate.runtime.run(HostedLetters(settings, gate, request).state)

    @app.post(PATH)
    async def hosted_consent(request: Request, payload: Consent):
        hosted = HostedLetters(settings, gate, request)
        await async_store.call("consume_limits", request.state.subject_hash, [("phone_letter_hour", "hour", 20)])
        return await gate.runtime.run(hosted.state, payload)

    @app.post(PATH + "/revoke")
    async def hosted_revoke(request: Request, payload: Revoke):
        await gate.runtime.run(revoke, gate.accounts, _session(request, settings))
        return {"enabled": False}
