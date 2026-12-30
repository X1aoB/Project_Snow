"""Only synthetic keys, in-process ASGI and a recording HTTP transport are used here."""
import asyncio
import hashlib
import json
import os
import secrets
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils

from backend.snow_app.accounts.apns import Alert, Apple, Notifier
from backend.snow_app.accounts.keys import KeyRing, decode
from backend.snow_app.accounts.notifications import PATH
from backend.snow_app.accounts.store import AccountStore
from tests.test_accounts_store import NEW_KEY, OLD_KEY, sign_up, stored_text
from tests.test_letter_worker import WorkerFixture


class NotificationTests(WorkerFixture):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.device = {"installation_id": str(uuid4()), "environment": "sandbox", "device_token": secrets.token_hex(32)}
        self.apple = AsyncMock()
        self.apple.rejected.return_value = False
        self.sender = Notifier(self.settings, self.accounts, self.app.state.async_store, self.apple)

    async def register(self, **changes):
        result = await self.client.post(PATH + "/register", json={**self.device, **changes},
                                        headers={"Origin": self.headers["Origin"], **self.record_headers})
        self.assertEqual(result.status_code, 204)
        self.assertFalse(result.content)

    async def unbind(self):
        result = await self.client.post(PATH + "/revoke", json={"installation_id": self.device["installation_id"]},
                                        headers={"Origin": self.headers["Origin"], **self.record_headers})
        self.assertEqual(result.status_code, 204)
        self.assertFalse(result.content)

    async def test_permit_is_private_and_a_new_login_can_only_revoke_the_exact_old_grant(self):
        digest = hashlib.sha256(bytes.fromhex(self.device["device_token"])).hexdigest()
        consent = str(uuid4())
        ask = {"installation_id": self.device["installation_id"], "consent_id": consent, "token_digest": digest}

        async def post(action, payload, **headers):
            return await self.client.post(PATH + "/" + action, json=payload, headers={**self.headers, **headers})

        for extra, code in (({"Origin": "https://invalid.example"}, 403), ({"X-Snow-Record-Session": "stale"}, 409)):
            self.assertEqual((await post("permit", ask, **extra)).status_code, code)
        for bad in ({**ask, "token_digest": "a"}, {**ask, "consent_id": "x"}, {**ask, "unexpected": "data"}):
            self.assertEqual((await post("permit", bad)).status_code, 422)
        issued = await post("permit", ask)
        self.assertEqual(issued.status_code, 200)
        self.assertEqual(issued.headers["cache-control"], "no-store")
        self.assertEqual(set(issued.json()), {"permit_id"})
        registration = {**self.device, "consent_id": consent, **issued.json()}
        self.assertEqual((await post("register", {**self.device, "consent_id": consent})).status_code, 422)
        for _ in range(2):
            self.assertEqual((await post("register", registration)).status_code, 204)
        self.assertEqual(len(self.query("SELECT registration_id FROM acct_apns_device")), 1)
        self.assertFalse(self.query("SELECT * FROM acct_apns_permit"))
        current = sign_up(self.accounts)
        self.assertEqual(current.account_id, self.owner.account_id)
        self.switch(current)
        target = {"installation_id": self.device["installation_id"], "target_session_id": self.owner.session_id}
        self.assertEqual((await post("revoke", target)).status_code, 422)
        for _ in range(2):
            self.assertEqual((await post("revoke", {**target, "consent_id": consent})).status_code, 204)
        self.assertFalse(self.query("SELECT registration_id FROM acct_apns_device"))
        self.switch(self.owner)
        self.assertEqual((await post("register", registration)).status_code, 409)
        self.assertFalse((await self.status_v2())["enabled"])
        self.model.assert_not_awaited()
        self.apple.rejected.assert_not_awaited()

    async def test_register_is_independent_private_serialized_and_bound_to_one_device_owner(self):
        await asyncio.gather(self.register(), self.register())
        self.assertEqual(len(self.query("SELECT registration_id FROM acct_apns_device")), 1)
        rows = stored_text(self.accounts.engine)
        self.assertNotIn(self.device["device_token"], rows)
        self.assertNotIn(self.device["installation_id"], rows)
        self.assertFalse((await self.status_v2())["enabled"])
        replacement = sign_up(self.accounts, "separate@example.test")
        self.switch(replacement)
        await self.register()
        self.switch(self.owner)
        await self.unbind()
        row, = self.query("SELECT account_id FROM acct_apns_device")
        self.assertEqual(row.account_id, replacement.account_id)
        self.switch(replacement)
        await self.register(installation_id=str(uuid4()))
        self.assertEqual(len(self.query("SELECT registration_id FROM acct_apns_device")), 1)
        self.accounts.sign_out(replacement.account_id, replacement.session_id)
        self.assertEqual(self.query("SELECT account_id FROM acct_apns_device"), [])
        self.model.assert_not_awaited()

    async def test_only_canonical_uuid_session_origin_and_even_lowercase_hex_are_accepted(self):
        url = PATH + "/register"
        for change in ({"installation_id": str(uuid4()).upper()}, {"installation_id": "a"},
                       {"installation_id": "00000000-0000-0000-0000-000000000000"}, {"environment": "test"},
                       {"device_token": "AA"}, {"device_token": "a"}, {"device_token": "aaa"},
                       {"device_token": " 00"}, {"device_token": "ff" * 257}, {"unexpected": True}):
            result = await self.client.post(url, json={**self.device, **change}, headers=self.headers)
            self.assertEqual(result.status_code, 422)
            self.assertNotIn(self.device["device_token"], result.text)
        for extra, status in (({"Origin": "https://foreign.invalid"}, 403), ({"X-Snow-Record-Session": "stale"}, 409)):
            result = await self.client.post(url, json=self.device, headers={**self.headers, **extra})
            self.assertEqual(result.status_code, status)
        await self.register(device_token="00")
        await self.register(device_token="ff" * 256, environment="production")
        await self.unbind()
        await self.unbind()
        self.assertEqual(self.query("SELECT account_id FROM acct_apns_device"), [])
        self.client.cookies.clear()
        result = await self.client.post(url, json=self.device, headers=self.headers)
        self.assertEqual(result.status_code, 401)

    async def test_distinct_system_permission_one_alert_per_device_and_rotated_encryption(self):
        await self.register()
        await self.enable()
        await self.worker.run_once()  # no push configuration
        self.assertFalse(await self.sender.run_once())
        self.clock.pass_time(minutes=30)
        await self.new_worker(notify=True).run_once()
        await self.register()  # a duplicate registration preserves a queued alert
        rotated = AccountStore(self.accounts.engine, KeyRing({**NEW_KEY, **OLD_KEY}), clock=self.clock)
        self.assertGreater(rotated.reseal(), 0)
        self.accounts.keys = KeyRing(NEW_KEY)
        await asyncio.gather(*(self.sender.run_once() for _ in range(3)))
        self.apple.rejected.assert_awaited_once()
        sent = self.apple.rejected.await_args.args[0]
        self.assertEqual(sent.event, (await self.inbox())["items"][-1]["event_id"])
        self.assertEqual(sent.token, self.device["device_token"])
        self.assertFalse(await self.sender.run_once())
        await self.unbind()
        self.assertTrue((await self.status_v2())["enabled"])
        self.assertEqual(self.model.await_count, 2)

    async def test_quiet_rebind_revoke_and_closure_retire_queued_alerts(self):
        await self.register()
        await self.enable()
        for change in ("quiet", "rebind", "revoke", "close"):
            self.clock.pass_time(hours=2)
            await self.new_worker(notify=True).run_once()
            self.assertEqual(len(self.query("SELECT event_id FROM acct_apns_dispatch")), 1)
            if change == "quiet":
                hour = self.accounts.now().hour
                headers = {**self.headers, "X-Snow-Quiet": f"{hour:02}:00-{(hour + 1) % 24:02}:00"}
                result = await self.client.post("/public/v2/letters/background/clock", headers=headers, json={})
                self.assertEqual(result.status_code, 200)
            elif change == "rebind":
                await self.register(device_token=secrets.token_hex(32))
            elif change == "revoke":
                await self.stop()
                await self.enable()
            else:
                self.accounts.close(self.owner.account_id)
                self.accounts.reopen(self.owner.account_id)
            await self.sender.run_once()
            self.apple.rejected.assert_not_awaited()
        self.assertEqual(self.query("SELECT registration_id FROM acct_apns_device"), [])

    async def test_invalid_device_response_only_removes_that_registration_and_uncertain_never_replays(self):
        await self.register()
        await self.enable()
        await self.new_worker(notify=True).run_once()

        async def rebind(_alert):
            await self.register(device_token=secrets.token_hex(32))
            return True

        self.apple.rejected.side_effect = rebind
        await self.sender.run_once()
        self.assertEqual(len(self.query("SELECT registration_id FROM acct_apns_device")), 1)
        self.clock.pass_time(minutes=30)
        await self.new_worker(notify=True).run_once()
        self.apple.rejected.side_effect = TimeoutError("synthetic")
        await self.sender.run_once()
        self.assertFalse(await self.sender.run_once())
        self.assertEqual(self.apple.rejected.await_count, 2)


class AppleTransportTests(IsolatedAsyncioTestCase):
    async def test_missing_or_invalid_configuration_stays_off(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(Apple.configured())
            os.environ["PUBLIC_APNS_TOPIC"] = "synthetic"
            self.assertIsNone(Apple.configured())

    async def test_recording_transport_sees_generic_payload_and_scoped_jwt_only(self):
        key = ec.generate_private_key(ec.SECP256R1())
        requests = []

        def capture(request):
            requests.append(request)
            return httpx.Response(200 if len(requests) == 1 else 410)

        transport = httpx.MockTransport(capture)
        with TemporaryDirectory() as root:
            path = Path(root) / "synthetic.p8"
            path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                               serialization.NoEncryption()))
            options = {"PUBLIC_APNS_TEAM_ID": "T" * 10, "PUBLIC_APNS_KEY_ID": "K" * 10,
                       "PUBLIC_APNS_TOPIC": "dev.synthetic.app", "PUBLIC_APNS_PRIVATE_KEY_FILE": str(path)}
            with (patch.dict(os.environ, options, clear=True),
                  patch("httpx.AsyncHTTPTransport", return_value=transport) as constructor):
                apple = Apple.configured()
                self.assertEqual(constructor.call_args.kwargs, {"http1": False, "http2": True, "retries": 0, "proxy": None})
        event = str(uuid4())
        alert = Alert(event, str(uuid4()), "sandbox", secrets.token_hex(32))
        self.assertFalse(await apple.rejected(alert))
        self.assertTrue(await apple.rejected(Alert(event, alert.registration, "production", alert.token)))
        first, second = requests
        self.assertEqual(first.url.host, "api.sandbox.push.apple.com")
        self.assertEqual(second.url.host, "api.push.apple.com")
        self.assertEqual(first.headers["apns-expiration"], "0")
        self.assertEqual(first.headers["apns-push-type"], "alert")
        self.assertEqual(first.headers["apns-id"], event)
        self.assertEqual(first.headers["authorization"], second.headers["authorization"])
        self.assertEqual(json.loads(first.content), {"aps": {"alert": {"title": "小吉终端", "body": "你有一条新消息。"}},
                                                     "event_id": event})
        header, claims, signature = first.headers["authorization"].removeprefix("bearer ").split(".")
        self.assertEqual(json.loads(decode(header))["alg"], "ES256")
        self.assertEqual(set(json.loads(decode(claims))), {"iss", "iat"})
        raw = decode(signature)
        der = utils.encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big"))
        key.public_key().verify(der, f"{header}.{claims}".encode(), ec.ECDSA(hashes.SHA256()))
        await transport.aclose()
