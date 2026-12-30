"""A retained local BYOK envelope may accompany a device-initiated letter.

The server never stores the envelope or schedules a request for this permit.
Only an authenticated device holding both can submit a single paid attempt.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID

from fastapi import Request
from pydantic import ConfigDict, Field, StrictBool
from sqlalchemy import text

from .. import hosted_letters as phone
from .. import speech_time
from ..public_contracts import StrictModel
from ..public_providers import ProviderRequestError, provider_spec, relay_provider_spec
from ..public_security import PublicSecurityError, open_byok_credential
from ..public_store import pin_credential_cutoff
from ..public_subscription import PROVIDER as SUBSCRIPTION_PROVIDER
from ..session_context import _sign, _verify
from . import hosted_letters as background

PATH = "/public/v2/letters/device"
NOTICE = "device-letter-cost-1"
_CHALLENGE = b"project-snow-device-letter-confirm-1\x00"
_PERMIT = b"project-snow-device-letter-permit-1\x00"
_LEASE = "device_letter_v1"
_CLOCK = "device_clock_v1"
_UUID = r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"


def config(settings):
    return {"enabled": background.config(settings)["enabled"], "notice_version": NOTICE, "inbox_days": 30}


class Installation(StrictModel):
    model_config = ConfigDict(str_strip_whitespace=False)
    installation_id: str = Field(pattern=_UUID)


class Line(Installation):
    credential: str = Field(min_length=20, max_length=8192, pattern=r"^[A-Za-z0-9_-]+$", repr=False)
    provider: str = Field(min_length=1, max_length=24, pattern=r"^[a-z0-9_-]+$")
    model: str = Field(min_length=1, max_length=200, pattern=r"^[^\x00-\x1f\x7f]+$", repr=False)


class Consent(Line):
    nonce: str = Field(min_length=1, max_length=1024, repr=False)
    notice_version: Literal["device-letter-cost-1"]
    accepted_cost_notice: StrictBool
    accepted_inbox_30d: StrictBool


class Authorized(Line):
    permit: str = Field(min_length=1, max_length=1024, repr=False)


class Receipt(Installation):
    request_id: str = Field(pattern=_UUID)


class Send(Authorized, Receipt):
    pass


def _clock(request):
    clock = speech_time.request_clock.get()
    headers = request.headers
    if (
        not clock
        or len(headers.getlist("X-Snow-Time-Zone")) != 1
        or len(headers.getlist("X-Snow-Quiet")) != 1
        or (not clock.quiet and headers["X-Snow-Quiet"] != "off")
    ):
        phone._fail("invalid_request", 422)
    return clock.zone.key, "-".join(clock.quiet or ())


def _stamp(row):
    return phone._utc(row.verified_at).isoformat()


def _verify_token(settings, token, domain):
    try:
        return _verify(settings, token, domain, 1024)
    except PublicSecurityError:
        phone._fail()


class Device:
    """Request-scoped authority. All decisions serialize on account, then session."""

    notice = NOTICE

    def enabled(self):
        return config(self.settings)["enabled"]

    def __init__(self, settings, accounts, request, payload):
        self.settings, self.accounts, self.payload = settings, accounts, payload
        self.session = phone._session(request, settings)
        if any(
            len(request.headers.getlist(h)) != 1
            for h in ("Origin", "X-Snow-Record-Session", "X-Snow-Phone-Letters")
        ):
            phone._fail("origin_rejected")
        self.subject = request.state.subject_hash
        account, session = self.session.account_id, self.session.session_id
        self.key = phone._hash("device", account, session, payload.installation_id)
        self.background = phone._hash("background", account)
        self.floor = phone._hash("device-revision-floor", account)
        self.keys = (*background._keys(account, session), self.background, self.key)
        if isinstance(payload, Line):
            self.zone, self.quiet = _clock(request)
            self.clock_hash = phone._hash("device-clock", self.zone, self.quiet)

    def _open(self, db):
        # Restrict the opener to ordinary retained envelopes. In particular
        # never resolve an acct1 handle, subscription, tab key or body URL.
        data = self.payload
        if (
            data.provider == SUBSCRIPTION_PROVIDER
            or not data.model.strip()
            or data.model != data.model.strip()
        ):
            phone._fail()
        cutoff = db.execute(
            text("""SELECT revoked_before FROM public_credential_revocation
            WHERE subject_hash=:s AND expires_at>:now""" + background.locked(db)),
            {"s": self.subject, "now": self.accounts.now()},
        ).scalar()
        if isinstance(data, Authorized) and not cutoff:
            phone._fail("line_expired", 409)
        try:
            spec = provider_spec(data.provider, self.settings.enabled_providers)
            claims = open_byok_credential(
                self.settings,
                anonymous_id=self.session.subject_id,
                token=data.credential,
                expected_provider=data.provider,
                revoked_before=phone._utc(cutoff) if cutoff else None,
            )
            if claims.get("ret") not in {"2h", "24h", "3d", "7d", "30d"}:
                phone._fail()
            if type(claims.get("iat_ms")) is not int:
                phone._fail("line_expired", 409)
            if data.provider == "relay":
                spec = relay_provider_spec(claims["relay_base"])
        except (ProviderRequestError, PublicSecurityError):
            phone._fail("line_expired", 409)
        return spec, claims

    def _pin(self, db, line):
        background._pin(db, line, extra=(self.background, self.key, self.floor))

    def _begin_challenge(self, db, line):
        # A 2.0 cleanup can have removed a three-hour revision after revocation.
        # Never recreate the same sentinel tuple when pinning a new scope. The
        # owner sentinel itself must stay compatible with surviving 2h tickets.
        owner, session, *_ = self.keys
        # Two installations can repair a missing marker at the same clock
        # tick. Keep a monotonic floor separately from the signed revisions so
        # adding an installation never retires another valid installation.
        newest = max(self.accounts.now(), *(phone._revision(db, key) for key in self.keys))
        now = phone._advance(db, self.floor, newest + timedelta(microseconds=1))
        if not phone._read(db, session, phone._VERSION):
            phone._advance(db, session, now)
        if not phone._read(db, owner, phone._VERSION) or not phone._read(db, self.background, phone._VERSION):
            phone._advance(db, self.background, now)
        phone._advance(db, self.key, now)
        self._pin(db, replace(line, expires_ms=min(line.expires_ms, self.accounts.now_ms() + 300_000)))

    def _line(self, db, *, challenge=False):
        login_until = background.require_session(db, self.accounts, self.session)
        if not self.enabled():
            phone._fail("proactive_messages_disabled", 403)
        account, session = self.session.account_id, self.session.session_id
        off = phone._read(db, self.subject, "proactive_off_letter")
        if (off and phone._utc(off.expires_at) > self.accounts.now()) or background.current(
            db, self.settings, self.accounts, account
        ):
            phone._fail()
        spec, claims = self._open(db)
        until = min(login_until, claims["exp"] * 1000)
        if until <= self.accounts.now_ms():
            phone._fail("line_expired", 409)
        data = self.payload
        digest = phone._hash("device-envelope", data.credential)
        line = background.Line(account, session, self.subject, digest, data.provider, data.model, until, "")
        if challenge:
            self._begin_challenge(db, line)
        rows = [phone._read(db, key, phone._VERSION) for key in self.keys]
        if not all(row and phone._utc(row.expires_at) > self.accounts.now() for row in rows):
            phone._fail()
        binding = phone._hash(
            self.notice,
            self.subject,
            self.key,
            digest,
            data.provider,
            data.model,
            until,
            *(_stamp(row) for row in rows),
        )
        return replace(line, binding=binding), spec, claims

    def _ticket(self, line, stamp):
        data = {
            "scope": line.binding,
            "clock": self.clock_hash,
            "revision": stamp,
            "expires_ms": line.expires_ms,
        }
        return {"permit": _sign(self.settings, data, _PERMIT, 1024), "expires_ms": line.expires_ms}

    def confirm(self):
        consent = isinstance(self.payload, Consent)
        with self.accounts._begin() as db:
            line, _, claims = self._line(db, challenge=not consent)
            lease = phone._read(db, self.key, _LEASE)
            now = self.accounts.now()
            if lease and phone._utc(lease.expires_at) > now:
                # This includes a committed confirmation with a lost HTTP ACK.
                # Revoke first. A challenge is never a permit recovery endpoint.
                phone._fail(status=409)
            context = phone._hash("confirm", line.binding, self.clock_hash)
            if not consent:
                ttl = min(line.expires_ms, self.accounts.now_ms() + 300_000)
                nonce = _sign(self.settings, {"scope": context, "until": ttl}, _CHALLENGE, 1024)
                return {"nonce": nonce, "expires_ms": line.expires_ms}
            proof = _verify_token(self.settings, self.payload.nonce, _CHALLENGE)
            if (
                not self.payload.accepted_cost_notice
                or not self.payload.accepted_inbox_30d
                or proof.get("scope") != context
                or proof.get("until", 0) <= self.accounts.now_ms()
            ):
                phone._fail()
            expires = datetime.fromtimestamp(line.expires_ms / 1000, UTC)
            cutoff = pin_credential_cutoff(db, self.subject, expires)
            if claims["iat_ms"] <= int(cutoff.timestamp() * 1000):
                phone._fail("line_expired", 409)
            self._pin(db, line)
            phone._put(db, self.key, _LEASE, now, expires)
            return self._ticket(line, now.isoformat())

    def resolve(self, db, *, clock_change=False):
        proof = _verify_token(self.settings, self.payload.permit, _PERMIT)
        line, spec, claims = self._line(db)
        lease = phone._read(db, self.key, _LEASE)
        if (
            not lease
            or proof.get("scope") != line.binding
            or proof.get("expires_ms") != line.expires_ms
            or int(phone._utc(lease.expires_at).timestamp() * 1000) != line.expires_ms
        ):
            phone._fail()
        stamp = _stamp(lease)
        if clock_change:
            if proof["revision"] != stamp:
                # Exactly one successful, identical transition can recover its
                # reply. A -> B -> A never accepts either earlier clock ticket.
                key = phone._hash("device-clock-ack", line.binding, proof["revision"], self.clock_hash)
                ack = phone._read(db, key, _CLOCK)
                if not ack or _stamp(ack) != stamp:
                    phone._fail()
            elif proof["clock"] != self.clock_hash:
                updated = max(self.accounts.now(), phone._utc(lease.verified_at) + timedelta(microseconds=1))
                key = phone._hash("device-clock-ack", line.binding, stamp, self.clock_hash)
                for marker, purpose in ((self.key, _LEASE), (key, _CLOCK)):
                    phone._put(db, marker, purpose, updated, phone._utc(lease.expires_at))
                stamp = updated.isoformat()
            return self._ticket(line, stamp)
        if proof["revision"] != stamp or proof["clock"] != self.clock_hash:
            phone._fail()
        grant_id = str(UUID(hex=phone._hash("device-grant", line.binding, stamp)[:32], version=4))
        return (
            background.Grant(line, grant_id, self.zone, self.quiet, line.expires_ms),
            spec,
            claims["api_key"],
        )

    def clock(self):
        with self.accounts._begin() as db:
            return self.resolve(db, clock_change=True)

    def retire(self, db):
        phone._advance(db, self.key, self.accounts.now())
        db.execute(
            text("DELETE FROM public_verification WHERE subject_hash=:k AND purpose=:p"),
            {"k": self.key, "p": _LEASE},
        )

    def revoke(self):
        with self.accounts._begin() as db:
            background.require_session(db, self.accounts, self.session)
            self.retire(db)
        return {"enabled": False}


def install(app, settings, gate, store):
    from .device_delivery import Delivery

    run = gate.runtime.run

    async def limited(request, payload, *, clock=False):
        device = Device(settings, gate.accounts, request, payload)
        scope, limit = ("device_clock_hour", 60) if clock else ("device_letter_hour", 40)
        await store.call("consume_limits", device.subject, [(scope, "hour", limit)])
        return background.private(await run(device.clock if clock else device.confirm))

    @app.post(PATH + "/challenge")
    async def device_challenge(request: Request, payload: Line):
        return await limited(request, payload)

    @app.post(PATH + "/consent")
    async def device_consent(request: Request, payload: Consent):
        return await limited(request, payload)

    @app.post(PATH + "/clock")
    async def device_clock(request: Request, payload: Authorized):
        return await limited(request, payload, clock=True)

    @app.post(PATH + "/revoke")
    async def device_revoke(request: Request, payload: Installation):
        return background.private(await run(Device(settings, gate.accounts, request, payload).revoke))

    @app.post(PATH + "/receipt")
    async def device_receipt(request: Request, payload: Receipt):
        delivery = Delivery(Device(settings, gate.accounts, request, payload), app.state, store)
        return background.private(await run(delivery.receipt))

    @app.post(PATH + "/send")
    async def device_send(request: Request, payload: Send):
        if "X-Snow-Recovery-Only" in request.headers:
            phone._fail("invalid_request", 422)
        delivery = Delivery(Device(settings, gate.accounts, request, payload), app.state, store)
        return background.private(await delivery.send())
