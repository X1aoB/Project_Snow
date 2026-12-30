"""Revocable local Android letters. A plan, a preference or an old phone ticket is never consent."""

from datetime import UTC, datetime

from fastapi import HTTPException, Request
from pydantic import ValidationError

from .. import hosted_letters as phone
from ..public_store import pin_credential_cutoff
from ..session_context import _sign
from . import device_letters as device
from . import hosted_letters as background

PATH = "/public/v2/letters/device/android"
NOTICE = "phone-local-cost-1"
_CHALLENGE = b"project-snow-android-local-letter-challenge-1\x00"
_PERMIT = b"project-snow-android-local-letter-permit-1\x00"


class Android(device.Device):
    """Use the account/session and retained-line fences shared by phones.

    The Android protocol saves to the existing local chat, without a new
    inbox grant. Its model session UUID is unique to this opt-in. It cannot
    name an iOS installation, even if both devices choose the same UUID.
    """

    notice = NOTICE

    def __init__(self, settings, gate, request, payload):
        if not gate or any(len(request.headers.getlist(h)) != 1 for h in ("Origin", "X-Snow-Record-Session")):
            phone._fail("invalid_proactive_authorization")
        self.settings, self.accounts, self.payload = settings, gate.accounts, payload
        self.run = gate.runtime.run
        self.session = phone._session(request, settings, phone=False)
        self.subject = request.state.subject_hash
        account, session = self.session.account_id, self.session.session_id
        self.background = phone._hash("background", account)
        self.key = phone._hash("android-local", account, session, payload.installation_id)
        self.floor = phone._hash("android-revision-floor", account)
        self.keys = (*background._keys(account, session), self.background, self.key)

    def enabled(self):
        return (
            self.settings.accounts_v1
            and self.settings.scene_actions_v2
            and self.settings.proactive_messages_enabled
        )

    @classmethod
    def for_request(cls, settings, gate, request, payload, *, sending=False):
        if payload.reasoning_effort is not None:
            phone._fail("invalid_proactive_authorization")
        fields = dict(
            installation_id=str(payload.model_session_id),
            provider=payload.provider,
            model=payload.model,
            credential=payload.credential,
        )
        try:
            line = (
                device.Authorized(**fields, permit=payload.consent_token)
                if sending
                else device.Line(**fields)
            )
        except ValidationError:
            phone._fail("invalid_proactive_authorization")
        return cls(settings, gate, request, line)

    def challenge(self):
        with self.accounts._begin() as db:
            line, _, _ = self._line(db, challenge=True)
            lease = phone._read(db, self.key, device._LEASE)
            if lease and phone._utc(lease.expires_at) > self.accounts.now():
                phone._fail(status=409)
            ttl = min(line.expires_ms, self.accounts.now_ms() + 300_000)
            return {"nonce": _sign(self.settings, {"scope": line.binding, "until": ttl}, _CHALLENGE, 1024)}

    def issue(self, consent):
        proof = device._verify_token(self.settings, consent.local_nonce, _CHALLENGE)
        with self.accounts._begin() as db:
            line, _, claims = self._line(db)
            if (
                not consent.accepted_cost_notice
                or claims["ret"] != consent.duration
                or proof.get("scope") != line.binding
                or proof.get("until", 0) <= self.accounts.now_ms()
                or phone._read(db, self.key, device._LEASE)
            ):
                phone._fail("invalid_proactive_authorization")
            expires = datetime.fromtimestamp(line.expires_ms / 1000, UTC)
            cutoff = pin_credential_cutoff(db, self.subject, expires)
            if claims["iat_ms"] <= int(cutoff.timestamp() * 1000):
                phone._fail("line_expired", 409)
            self._pin(db, line)
            now = self.accounts.now()
            phone._put(db, self.key, device._LEASE, now, expires)
            permit = _sign(self.settings, {"scope": line.binding, "issued": now.isoformat()}, _PERMIT, 1024)
            return {
                "consent_token": permit,
                "notice_version": NOTICE,
                "expires_at": expires.isoformat(),
                "model_session_id": self.payload.installation_id,
                "duration": consent.duration,
            }

    def check(self, db):
        try:
            proof = device._verify_token(self.settings, self.payload.permit, _PERMIT)
            line, _, _ = self._line(db)
            lease = phone._read(db, self.key, device._LEASE)
            return bool(
                lease
                and proof.get("scope") == line.binding
                and proof.get("issued") == device._stamp(lease)
                and int(phone._utc(lease.expires_at).timestamp() * 1000) == line.expires_ms
            )
        except HTTPException:
            return False

    async def valid(self):
        def check():
            with self.accounts._begin() as db:
                return self.check(db)

        return await self.run(check)


def install(app, settings, gate, store):
    @app.post(PATH + "/challenge")
    async def local_challenge(request: Request, payload: device.Line):
        android = Android(settings, gate, request, payload)
        await store.call("consume_limits", android.subject, [("android_letter_hour", "hour", 40)])
        return background.private(await android.run(android.challenge))

    @app.post(PATH + "/revoke")
    async def local_revoke(request: Request, payload: device.Installation):
        android = Android(settings, gate, request, payload)
        return background.private(await android.run(android.revoke))
