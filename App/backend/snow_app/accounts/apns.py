"""Opt-in APNs transport for the isolated worker. No credentials means no queueing or sending."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils
from sqlalchemy import text

from .hosted_letters import current, locked
from .keys import KeyRingError, encode
from .notifications import open_registration

LOG = logging.getLogger("snow.letters")
HOSTS = {"sandbox": "api.sandbox.push.apple.com", "production": "api.push.apple.com"}


@dataclass(frozen=True, repr=False)
class Alert:
    event: str
    registration: str
    environment: str
    token: str


class Apple:
    def __init__(self, team, key_id, topic, private_key, transport):
        self.team, self.key_id, self.topic = team, key_id, topic
        self._key, self.transport = private_key, transport
        self._issued, self._jwt = 0, ""

    @classmethod
    def configured(cls):
        team, key, topic, path = (os.getenv("PUBLIC_APNS_" + name, "").strip()
                                  for name in ("TEAM_ID", "KEY_ID", "TOPIC", "PRIVATE_KEY_FILE"))
        if not any((team, key, topic, path)):
            return None
        try:
            if (not re.fullmatch("[A-Z0-9]{10}", team) or not re.fullmatch("[A-Z0-9]{10}", key)
                    or not re.fullmatch(r"[A-Za-z0-9.-]{1,255}", topic) or not path):
                raise ValueError
            secret = serialization.load_pem_private_key(Path(path).read_bytes(), password=None)
            if not isinstance(secret, ec.EllipticCurvePrivateKey) or not isinstance(secret.curve, ec.SECP256R1):
                raise ValueError
            # The low-level transport avoids HTTPX access logs containing
            # /3/device/<private token>. Keep the deployment's CONNECT proxy.
            transport = httpx.AsyncHTTPTransport(http1=False, http2=True, retries=0,
                                                  proxy=os.getenv("HTTPS_PROXY") or None)
            return cls(team, key, topic, secret, transport)
        except Exception:
            LOG.warning("apns_configuration_unavailable")
            return None

    def authorization(self):
        now = int(time.time())
        if not self._jwt or not 0 <= now - self._issued < 45 * 60:
            def part(data):
                return encode(json.dumps(data, separators=(",", ":")).encode())

            header = part({"alg": "ES256", "kid": self.key_id})
            claims = part({"iss": self.team, "iat": now})
            payload = f"{header}.{claims}"
            der = self._key.sign(payload.encode(), ec.ECDSA(hashes.SHA256()))
            r, s = utils.decode_dss_signature(der)
            self._jwt = payload + "." + encode(r.to_bytes(32, "big") + s.to_bytes(32, "big"))
            self._issued = now
        return "bearer " + self._jwt

    async def rejected(self, alert):
        """Return True only if Apple says this registration should be retired."""
        request = httpx.Request("POST", f"https://{HOSTS[alert.environment]}/3/device/{alert.token}",
            headers={"authorization": self.authorization(), "apns-topic": self.topic,
                     "apns-push-type": "alert", "apns-priority": "10", "apns-expiration": "0",
                     "apns-id": alert.event, "apns-collapse-id": alert.event},
            json={"aps": {"alert": {"title": "小吉终端", "body": "你有一条新消息。"}}, "event_id": alert.event})
        async with asyncio.timeout(10):
            response = await self.transport.handle_async_request(request)
            try:
                await response.aread()
                if response.status_code == 410:
                    return True
                if response.status_code == 400:
                    return response.json().get("reason") in ("BadDeviceToken", "DeviceTokenNotForTopic")
                if response.status_code != 200:
                    LOG.warning("apns_request_not_accepted")
                return False
            finally:
                await response.aclose()


class Notifier:
    def __init__(self, settings, accounts, store, apple):
        self.settings, self.accounts, self.store, self.apple = settings, accounts, store, apple

    def claim(self):
        with self.accounts._begin() as db:
            row = db.execute(text("""SELECT q.*, d.account_id FROM acct_apns_dispatch q
                LEFT JOIN acct_apns_device d ON d.registration_id=q.registration_id
                ORDER BY q.expires_ms,q.event_id,q.registration_id LIMIT 1""")).first()
            if not row:
                return False, None
            params = {"r": row.registration_id, "event": row.event_id, "a": row.account_id}
            grant = current(db, self.settings, self.accounts, row.account_id, row.grant_id) if row.account_id else None
            device = db.execute(text("""SELECT d.*,s.expires_ms FROM acct_apns_device d
                JOIN acct_session s ON d.session_id=s.session_id AND d.account_id=s.account_id
                JOIN acct_letter_inbox i ON i.account_id=d.account_id
                WHERE d.account_id=:a AND d.registration_id=:r AND i.event_id=:event""" + locked(db)), params).first()
            # Consume before HTTP. A competing worker, restart, stale binding
            # or uncertain response must never trigger a second system alert.
            taken = db.execute(text("""DELETE FROM acct_apns_dispatch
                WHERE event_id=:event AND registration_id=:r"""), params).rowcount
            now = self.accounts.now_ms()
            if (not taken or not device or not grant or grant.quiet_now() or grant.expires_ms <= now
                    or device.expires_ms <= now or row.expires_ms <= now):
                return True, None
            try:
                payload = open_registration(self.accounts.keys, device)
            except (KeyRingError, ValueError):
                return True, None
            return True, Alert(row.event_id, row.registration_id, device.environment, payload["device_token"])

    def retire(self, registration):
        with self.accounts._begin() as db:
            db.execute(text("DELETE FROM acct_apns_device WHERE registration_id=:r"), {"r": registration})

    async def run_once(self):
        if not self.apple:
            return False
        try:
            busy, alert = await self.store.run(self.claim)
            if alert and await self.apple.rejected(alert):
                await self.store.run(self.retire, alert.registration)
            return busy
        except Exception:
            LOG.warning("apns_delivery_unavailable")
            return False

    async def run(self):
        while True:
            if not await self.run_once():
                await asyncio.sleep(5)
