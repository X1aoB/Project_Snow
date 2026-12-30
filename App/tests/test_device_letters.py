"""Synthetic local-envelope phone letters. Never contact a provider or load user data."""

import asyncio
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import text

from backend.snow_app import hosted_letters as phone
from backend.snow_app import proactive_message
from backend.snow_app.accounts import device_letters as device
from backend.snow_app.accounts import hosted_letters as background
from backend.snow_app.accounts.keys import KeyRing
from backend.snow_app.accounts.letter_inbox import INBOX
from backend.snow_app.accounts.store import AccountStore
from backend.snow_app.dialogue_core import GenerationBusy
from backend.snow_app.proactive_message import proactive_config
from backend.snow_app.public_providers import ProviderRequestError
from backend.snow_app.public_security import issue_byok_credential, sign_state, verify_state
from backend.snow_app.public_store import PublicStoreUnavailable
from tests.test_accounts_store import NEW_KEY, OLD_KEY, sign_up, stored_text
from tests.test_letter_worker import WorkerFixture


class DeviceFixture(WorkerFixture):
    running = False  # no scheduler heartbeat in this fixture

    async def asyncSetUp(self):
        await super().asyncSetUp()
        # create_app normalizes providers into a per-application settings copy.
        self.settings = self.app.state.public_settings
        self.letters = {**self.headers, "X-Snow-Quiet": "off"}
        self.installation = {"installation_id": str(uuid4())}
        self.local = {
            **self.installation,
            "credential": self.envelope(),
            "provider": "openai",
            "model": "local-test",
        }
        self.example = {
            "notice_version": device.NOTICE,
            "accepted_cost_notice": True,
            "accepted_inbox_30d": True,
        }

    def envelope(self, retention="30d", **changes):
        options = dict(
            anonymous_id=self.accounts.resolve(self.owner.token).subject_id,
            provider="openai",
            api_key="synthetic-device-only",
            retention=retention,
        )
        return issue_byok_credential(self.settings, **{**options, **changes})[0]

    async def post(self, action, body, *, headers=None, code=200):
        response = await self.client.post(
            device.PATH + "/" + action, headers=self.letters if headers is None else headers, json=body
        )
        self.assertEqual(
            response.status_code, code, (action, response.status_code, response.json().get("detail"))
        )
        self.assertEqual(response.headers["cache-control"], "no-store")
        return response.json()

    async def sheet(self, line=None):
        line = line or self.local
        reply = await self.post("challenge", line)
        self.assertEqual(set(reply), {"nonce", "expires_ms"})
        return {**line, **self.example, "nonce": reply["nonce"]}, reply["expires_ms"]

    async def start(self, line=None):
        line = line or self.local
        consent, expires = await self.sheet(line)
        approved = await self.post("consent", consent)
        self.assertEqual(set(approved), {"permit", "expires_ms"})
        self.assertEqual(approved["expires_ms"], expires)
        return {**line, "permit": approved["permit"]}

    @staticmethod
    def request(ticket):
        return {**ticket, "request_id": str(uuid4())}

    async def lookup(self, body, *, headers=None):
        fields = {key: body[key] for key in ("request_id", "installation_id")}
        return await self.post(
            "receipt",
            fields,
            headers=headers
            or {**self.record_headers, "X-Snow-Phone-Letters": "1", "Origin": self.headers["Origin"]},
        )

    async def disable(self):
        result = await self.post("revoke", self.installation, headers=self.headers)
        self.assertEqual(result, {"enabled": False})


class DevicePermissionTests(DeviceFixture):
    async def test_explicit_retained_envelope_no_online_scheduler_or_hosted_secret(self):
        expected = {"enabled": True, "notice_version": "device-letter-cost-1", "inbox_days": 30}
        flags = (await self.client.get("/public/v1/config")).json()["proactive_messages"]["letters"]
        self.assertEqual(flags["device"], expected)
        for switch in ("scene_actions_v2", "proactive_messages_enabled", "background_letters_enabled"):
            self.assertFalse(
                proactive_config(replace(self.settings, **{switch: False}))["letters"]["device"]["enabled"]
            )
        self.assertFalse(device.config(replace(self.settings, accounts_v1=False))["enabled"])
        self.assertFalse((await self.status_v2())["worker_available"])
        # A hosted key without an active worker grant must never supply the key.
        original = self.accounts.line(self.owner.account_id)
        ticket = await self.start()
        self.assertEqual(original, self.accounts.line(self.owner.account_id))
        self.assertFalse(self.query("SELECT 1 FROM acct_letter_grant"))
        await self.disable()
        self.accounts.drop_line(self.owner.account_id, withdraw_consent=True)
        for retention in ("2h", "24h", "3d", "7d", "30d"):
            await self.start({**self.local, "credential": self.envelope(retention)})
            await self.disable()
        self.assertFalse(self.query("SELECT 1 FROM acct_line"))
        self.assertFalse(self.query("SELECT 1 FROM acct_letter_grant"))
        self.assertFalse(self.query("SELECT 1 FROM public_proactive_attempt"))
        for value in (
            ticket["permit"],
            self.local["credential"],
            self.local["model"],
            self.local["installation_id"],
            "synthetic-device-only",
        ):
            self.assertNotIn(value, stored_text(self.store.engine, ""))
        self.model.assert_not_awaited()

    async def test_no_pre_confirmed_cutoff_and_a_lost_marker_denies_delivery(self):
        sheet, _ = await self.sheet()
        await self.post("consent", {**sheet, "accepted_cost_notice": False}, code=403)
        self.assertIsNone(self.store.credential_revoked_before(self.subject))
        reply = await self.post("consent", sheet)
        self.assertIsNotNone(self.store.credential_revoked_before(self.subject))
        with self.store.begin() as db:
            db.execute(text("DELETE FROM public_credential_revocation"))
        ticket = {**self.local, "permit": reply["permit"]}
        await self.post("send", self.request(ticket), code=409)
        self.model.assert_not_awaited()

    async def test_only_the_exact_installation_line_session_clock_and_two_notices(self):
        bad_headers = (
            ("X-Snow-Time-Zone", None, 422),
            ("X-Snow-Time-Zone", "not_a_zone", 422),
            ("X-Snow-Quiet", None, 422),
            ("X-Snow-Quiet", "00:00-00:00", 422),
            ("X-Snow-Quiet", "", 422),
            ("X-Snow-Quiet", "OFF", 422),
            ("Origin", None, 403),
            ("Origin", "https://other.invalid", 403),
            ("Origin", self.settings.public_origin, 403),
            ("X-Snow-Phone-Letters", None, 403),
            ("Sec-Fetch-Site", "cross-site", 403),
            ("X-Snow-Record-Session", "stale", 409),
        )
        for name, value, code in bad_headers:
            headers = {**self.letters, name: value}
            if value is None:
                del headers[name]
            await self.post("challenge", self.local, headers=headers, code=code)
        for change in (
            {"credential": self.line},
            {"api_key": "synthetic"},
            {"recent_history": []},
            {"character_id": self.actor},
            {"base_url": "https://invalid.test"},
            {"state_package": "x"},
            {"reasoning_effort": None},
            {"provider": "OpenAI"},
            {"model": "bad\nmodel"},
            {"installation_id": str(uuid4()).upper()},
            {"installation_id": " " + str(uuid4())},
            {"installation_id": "00000000-0000-0000-0000-000000000000"},
        ):
            await self.post("challenge", {**self.local, **change}, code=422)
        await self.post("challenge", {**self.local, "credential": self.envelope("tab")}, code=403)
        for envelope in (self.envelope(anonymous_id="another-user"), "a" * 120):
            await self.post("challenge", {**self.local, "credential": envelope}, code=409)
        self.client.cookies.clear()
        await self.post("challenge", self.local, code=401)
        self.login(self.owner)
        consent, _ = await self.sheet()
        for field in ("accepted_cost_notice", "accepted_inbox_30d"):
            await self.post("consent", {**consent, field: False}, code=403)
            await self.post("consent", {**consent, field: 1}, code=422)
            await self.post("consent", {k: v for k, v in consent.items() if k != field}, code=422)
        for change in (
            {"model": "other"},
            {"credential": self.envelope()},
            {"installation_id": str(uuid4())},
            {"nonce": consent["nonce"][:-1]},
        ):
            await self.post("consent", {**consent, **change}, code=403)
        await self.post("consent", {**consent, "notice_version": "background-letter-cost-1"}, code=422)
        await self.post("consent", consent, headers={**self.letters, "X-Snow-Quiet": "22:00-06:00"}, code=403)
        self.clock.pass_time(minutes=5)
        await self.post("consent", consent, code=403)
        self.model.assert_not_awaited()

    async def test_lost_ack_requires_revoke_one_winner_no_cross_grant_or_clock_renewal(self):
        consent, expires = await self.sheet()
        pair = await asyncio.gather(
            *(
                self.client.post(device.PATH + "/consent", headers=self.letters, json=consent)
                for _ in range(2)
            )
        )
        self.assertEqual(sorted(r.status_code for r in pair), [200, 409])
        old = {**self.local, "permit": next(r.json()["permit"] for r in pair if r.status_code == 200)}
        await self.post("challenge", self.local, code=409)
        await self.post("consent", consent, code=409)
        changed = {**self.letters, "X-Snow-Time-Zone": "Asia/Hong_Kong", "X-Snow-Quiet": "22:00-07:00"}
        await self.post("send", self.request(old), headers=changed, code=403)
        self.clock.pass_time(hours=4)
        self.store.cleanup()
        approved = await self.post("clock", old, headers=changed)
        self.assertEqual(approved["expires_ms"], expires)
        self.assertEqual(approved, await self.post("clock", old, headers=changed))
        await self.post("clock", old, headers={**changed, "X-Snow-Quiet": "off"}, code=403)
        await self.post("send", self.request(old), code=403)
        second = {**old, "permit": approved["permit"]}
        self.assertEqual(approved, await self.post("clock", second, headers=changed))
        restored = await self.post("clock", second)
        self.assertNotEqual(restored["permit"], old["permit"])
        self.assertEqual(restored["expires_ms"], expires)
        await self.post("send", self.request(old), code=403)
        await self.post("clock", old, headers=changed, code=403)
        await self.disable()
        await self.post("clock", second, code=403)
        await self.post("consent", consent, code=403)
        new = await self.start()
        self.assertNotEqual(new["permit"], restored["permit"])
        await self.post("send", self.request({**old, "permit": restored["permit"]}), code=403)
        self.model.assert_not_awaited()

    async def test_credentials_and_login_bound_both_expiries_no_revoked_key_on_day_nine(self):
        short = {**self.local, "credential": self.envelope("2h")}
        sheet, expiry = await self.sheet(short)
        self.assertTrue(self.accounts.now_ms() < expiry <= self.accounts.now_ms() + 7_200_000)
        ticket = {**short, "permit": (await self.post("consent", sheet))["permit"]}
        self.clock.pass_time(hours=2)
        await self.post("send", self.request(ticket), code=409)
        long = await self.start()
        self.store.revoke_credentials(self.subject)
        await self.post("send", self.request(long), code=409)
        self.clock.pass_time(days=9)
        self.store.cleanup()
        await self.post("send", self.request(long), code=409)
        await self.disable()
        await self.post("challenge", self.local, code=409)
        self.model.assert_not_awaited()

    async def test_hosted_grant_blocks_device_and_new_approval_retires_previous_installations(self):
        first = await self.start()
        background.heartbeat(self.settings, self.accounts)
        await self.enable()
        await self.post("send", self.request(first), code=403)
        await self.post("challenge", {**self.local, "installation_id": str(uuid4())}, code=403)
        await self.disable()
        self.assertTrue((await self.status_v2())["enabled"])
        await self.stop()
        other = await self.start()
        await self.stop()
        await self.post("send", self.request(other), code=403)
        self.model.assert_not_awaited()

    async def test_explicit_revoke_is_local_global_stops_and_line_switches_are_durable(self):
        first = await self.start()
        other = await self.start({**self.local, "installation_id": str(uuid4())})
        await self.disable()
        await self.post("send", self.request(first), code=403)
        self.assertEqual((await self.post("clock", other))["permit"], other["permit"])
        await self.stop()
        await self.post("send", self.request(other), code=403)
        for event in ("model", "line", "preference", "device", "remove", "close"):
            ticket = await self.start()
            if event == "model":
                self.accounts.choose_model(self.owner.account_id, "other")
                self.accounts.choose_model(self.owner.account_id, "synthetic")
            elif event == "line":
                self.accounts.save_line(
                    self.owner.account_id,
                    provider="openai",
                    secret={"api_key": "another"},
                    retention="24h",
                    lifetime_ms=86_400_000,
                )
            elif event == "preference":
                for enabled in (False, True):
                    result = await self.client.post(
                        "/public/v2/proactive/preference",
                        headers=self.headers,
                        json={"channel": "letter", "enabled": enabled},
                    )
                    self.assertEqual(result.status_code, 200)
            elif event == "device":
                await self.revoke()
            elif event == "remove":
                self.accounts.drop_line(self.owner.account_id)
            else:
                self.accounts.close(self.owner.account_id)
                await self.post("send", self.request(ticket), code=401)
                self.accounts.reopen(self.owner.account_id)
            self.clock.pass_time(hours=4)
            self.store.cleanup()
            await self.post("send", self.request(ticket), code=403)
            await self.disable()
        self.accounts.sign_out(self.owner.account_id, self.owner.session_id)
        await self.post("challenge", self.local, code=401)
        self.model.assert_not_awaited()

    async def test_missing_pinned_revision_stops_both_clock_and_reactivation(self):
        self.accounts.drop_line(self.owner.account_id)
        # An older binary may start with no global revision row. Preserve the
        # old sentinel when seeding it, but a fresh pin must not resurrect it.
        with self.store.begin() as db:
            db.execute(text("DELETE FROM public_verification WHERE purpose='phone_revision_v1'"))
        original = await self.start()
        self.clock.pass_time(days=4)
        self.store.cleanup()
        self.assertEqual((await self.post("clock", original))["permit"], original["permit"])
        keys = (
            *background._keys(self.owner.account_id, self.owner.session_id),
            phone._hash("background", self.owner.account_id),
        )
        for index, key in enumerate(keys):
            with self.store.begin() as db:
                db.execute(
                    text("DELETE FROM public_verification WHERE purpose=:p AND subject_hash=:s"),
                    {"p": phone._VERSION, "s": key},
                )
            await self.post("send", self.request(original), code=403)
            another = await self.start({**self.local, "installation_id": str(uuid4())})
            with self.subTest(index=index):
                await self.post("clock", original, code=403)
            original = another
        self.model.assert_not_awaited()

    async def test_session_expiry_precedes_key_and_revoked_session_cannot_recover(self):
        expiry = self.accounts.now_ms() + 600_000
        with self.store.begin() as db:
            db.execute(
                text("UPDATE acct_session SET expires_ms=:ms WHERE session_id=:s"),
                {"ms": expiry, "s": self.owner.session_id},
            )
        consent, expires = await self.sheet()
        self.assertEqual(expires, expiry)
        reply = await self.post("consent", consent)
        self.assertEqual(reply["expires_ms"], expiry)
        body = self.request({**self.local, "permit": reply["permit"]})
        self.clock.pass_time(minutes=10)
        await self.post("send", body, code=401)
        await self.post("receipt", {**self.installation, "request_id": body["request_id"]}, code=401)
        self.model.assert_not_awaited()

    async def test_persisted_byok_issue_retires_old_grant_without_ever_hosting_the_new_key(self):
        self.accounts.drop_line(self.owner.account_id)
        ticket = await self.start()
        self.store.mark_verified(self.subject, "byok")
        object.__setattr__(self.settings, "byok_retention_enabled", True)
        byok = dict(
            provider="openai",
            api_key="synthetic-new-only",
            accepted_transit_notice=True,
            accepted_cost_notice=True,
            accepted_local_history_notice=True,
            retention="7d",
            retention_notice_version="credential-retention-1",
            accepted_retention_notice=True,
            purpose="chat",
            store="browser",
        )
        response = await self.client.post("/public/v1/byok/session", headers=self.headers, json=byok)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["stored"])
        await self.post("send", self.request(ticket), code=403)
        await self.disable()
        updated = await self.start({**self.local, "credential": response.json()["credential"]})
        self.assertFalse(self.query("SELECT 1 FROM acct_line"))
        self.assertFalse(self.query("SELECT 1 FROM acct_letter_grant"))
        revoked = await self.client.post("/public/v1/byok/revoke", headers=self.headers, json={})
        self.assertEqual(revoked.status_code, 200)
        await self.post("send", self.request(updated), code=409)
        self.model.assert_not_awaited()


class DeviceDeliveryTests(DeviceFixture):
    async def test_only_the_sealed_relay_route_and_clock_changes_can_suppress_delivery(self):
        object.__setattr__(self.settings, "enabled_providers", ("openai", "relay"))
        address = "https://synthetic.invalid/v1"
        line = {
            **self.local,
            "provider": "relay",
            "credential": self.envelope(provider="relay", relay_base=address),
        }
        ticket = await self.start(line)
        body = self.request(ticket)
        await self.post("send", {**body, "base_url": "https://other.invalid"}, code=422)

        async def change_clock(*_args, **_kwargs):
            changed = {**self.letters, "X-Snow-Time-Zone": "Asia/Tokyo"}
            await self.post("clock", ticket, headers=changed)
            return self.model.return_value

        self.model.side_effect = change_clock
        response = await self.post("send", body)
        self.assertTrue(response["model_called"])
        self.assertFalse(response["delivered"])
        self.assertEqual(self.model.call_args.args[0].base_url, address)
        self.assertNotIn(address, stored_text(self.store.engine, ""))
        self.assertFalse((await self.inbox())["items"])

    async def test_feature_stop_allows_only_existing_receipt_and_local_revocation(self):
        ticket = await self.start()
        body = self.request(ticket)
        sent = await self.post("send", body)
        for flag in ("background_letters_enabled", "scene_actions_v2", "proactive_messages_enabled"):
            object.__setattr__(self.settings, flag, False)
            self.assertEqual(await self.lookup(body), sent)
            await self.post("send", self.request(ticket), code=403)
            await self.post("clock", ticket, code=403)
            await self.post("challenge", {**self.local, "installation_id": str(uuid4())}, code=403)
            object.__setattr__(self.settings, flag, True)
        object.__setattr__(self.settings, "background_letters_enabled", False)
        await self.disable()
        self.assertEqual(await self.lookup(body), sent)
        self.assertEqual(self.model.await_count, 1)

    async def test_account_purge_removes_the_only_deliverable_copy(self):
        ticket = await self.start()
        body = self.request(ticket)
        self.assertTrue((await self.post("send", body))["delivered"])
        self.accounts.close(self.owner.account_id)
        await self.post("receipt", {**self.installation, "request_id": body["request_id"]}, code=401)
        self.clock.pass_time(days=8)
        self.assertEqual(self.accounts.purge_due(), 1)
        self.assertFalse(self.query("SELECT 1 FROM acct_letter_inbox"))
        self.assertFalse(self.query("SELECT 1 FROM acct_letter_cursor"))
        self.assertNotIn(self.model.return_value[0], stored_text(self.store.engine, ""))
        self.model.assert_awaited_once()

    async def test_one_attempt_empty_history_fenced_encrypted_inbox_receipt_and_rotation(self):
        ticket = await self.start()
        body = self.request(ticket)
        generated = self.service.generate
        seen = []

        async def inspect(payload, brief, spec, key, **options):
            seen.append(
                (
                    payload.recent_history,
                    payload.credential,
                    key == "synthetic-device-only",
                    options.get("first_letter_day"),
                )
            )
            return await generated(payload, brief, spec, key, **options)

        self.assertEqual((await self.lookup(body))["status"], "missing")
        with patch.object(self.service, "generate", inspect):
            response = await self.post(
                "send", body, headers={**self.letters, "X-Snow-Last-At": "1850000000000"}
            )
        self.assertEqual(
            response,
            {
                "request_id": body["request_id"],
                "status": "completed",
                "delivered": True,
                "model_called": True,
                "usage": {"provider_calls": 1},
                "wait_seconds": 1800,
            },
        )
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0][:3], ([], "", True))
        self.assertTrue(seen[0][3])
        self.assertEqual(self.model.call_args.kwargs["max_provider_http_calls"], 1)
        self.assertNotIn("距本轮前最后的回复", self.model.call_args.kwargs["system_prompt"])
        self.assertEqual(response, await self.lookup(body))
        self.assertEqual(response, await self.post("send", body))
        (item,) = (await self.inbox())["items"]
        self.assertNotEqual(item["request_id"], body["request_id"])
        self.assertTrue(item["content_blocks"])
        self.assertFalse(self.query("SELECT 1 FROM acct_apns_dispatch"))
        self.assertFalse(self.query("SELECT 1 FROM acct_letter_grant"))
        self.assertFalse(self.app.state.active_request_leases)
        public = stored_text(self.accounts.engine, "public_")
        for value in (
            self.model.return_value[0],
            self.local["model"],
            self.local["credential"],
            ticket["permit"],
            self.local["installation_id"],
            body["request_id"],
            "synthetic-device-only",
            "openai",
        ):
            self.assertNotIn(value, public)
        rotated = AccountStore(self.accounts.engine, KeyRing({**NEW_KEY, **OLD_KEY}), clock=self.clock)
        self.assertGreater(rotated.reseal(), 0)
        self.accounts.keys = KeyRing(NEW_KEY)
        self.assertEqual((await self.inbox())["items"], [item])
        self.clock.pass_time(days=4)
        self.store.cleanup()
        with patch.object(
            self.service.chat, "_default_state", side_effect=AssertionError("must not re-plan")
        ):
            self.assertEqual(await self.post("send", body), {**response, "wait_seconds": 0})
            await self.disable()
            self.assertEqual(await self.lookup(body), {**response, "wait_seconds": 0})
        result = await self.client.post(INBOX + "/clear", headers=self.headers, json={"scope": "all"})
        self.assertEqual(result.json()["removed"], 1)
        self.assertEqual(await self.lookup(body), {**response, "delivered": False, "wait_seconds": 0})
        self.assertEqual(self.model.await_count, 1)

    async def test_different_installations_login_and_legacy_routes_cannot_observe_or_replay(self):
        ticket = await self.start()
        body = self.request(ticket)
        for altered in (
            {"model": "different"},
            {"credential": self.envelope()},
            {"installation_id": str(uuid4())},
            {"permit": ticket["permit"] + "x"},
        ):
            await self.post("send", {**body, **altered}, code=403)
        for extra in (
            {"recent_history": []},
            {"state_package": "x"},
            {"character_id": self.actor},
            {"request_id": body["request_id"].upper()},
            {"credential": self.line},
        ):
            await self.post("send", {**body, **extra}, code=422)
        await self.post("send", body, headers={**self.letters, "X-Snow-Recovery-Only": "1"}, code=422)
        other = await self.start({**self.local, "installation_id": str(uuid4())})
        different = {**other, "request_id": body["request_id"]}
        await self.post("send", body)
        self.assertEqual((await self.lookup(different))["status"], "missing")
        self.assertEqual((await self.post("send", different))["status"], "skipped")
        other_login = sign_up(self.accounts)
        self.switch(other_login)
        self.assertEqual((await self.lookup(body))["status"], "missing")
        await self.post("send", body, headers={**self.letters, **self.record_headers}, code=403)
        self.switch(sign_up(self.accounts, "other@example.test"))
        self.assertEqual((await self.lookup(body))["status"], "missing")
        self.switch(self.owner)
        self.clock.pass_time(minutes=30)
        self.assertTrue((await self.post("send", different))["delivered"])
        one, two = (await self.inbox())["items"]
        self.assertNotEqual(one["request_id"], two["request_id"])
        self.assertNotEqual(one["character_id"], two["character_id"])
        self.assertEqual(self.model.await_count, 2)

    async def test_parallel_one_paid_attempt_and_stopped_while_in_flight_never_delivers(self):
        ticket = await self.start()
        body = self.request(ticket)
        sent, release = asyncio.Event(), asyncio.Event()

        async def delayed(*_args, **_kwargs):
            sent.set()
            await release.wait()
            return self.model.return_value

        self.model.side_effect = delayed
        task = asyncio.create_task(self.post("send", body))
        try:
            await asyncio.wait_for(sent.wait(), timeout=5)
            observed = await self.post("send", body)
            self.assertEqual(observed["status"], "processing")
            self.assertIsNone(observed["model_called"])
            self.assertIsNone(observed["usage"]["provider_calls"])
            self.assertEqual(await self.lookup(body), observed)
            self.assertEqual((await self.post("send", self.request(ticket)))["status"], "skipped")
            await self.disable()
        finally:
            release.set()
        result = await task
        self.assertTrue(result["model_called"])
        self.assertFalse(result["delivered"])
        self.assertEqual(await self.lookup(body), result)
        self.assertFalse((await self.inbox())["items"])
        self.assertEqual(self.model.await_count, 1)

    async def test_quiet_busy_then_revoked_before_claim_and_before_model(self):
        hour = self.clock.now.hour
        quiet = {**self.letters, "X-Snow-Quiet": f"{hour:02}:00-{(hour + 1) % 24:02}:00"}
        ticket = await self.start()
        updated = await self.post("clock", ticket, headers=quiet)
        current = {**ticket, "permit": updated["permit"]}
        skipped = await self.post("send", self.request(current), headers=quiet)
        self.assertEqual((skipped["status"], skipped["model_called"]), ("skipped", False))
        self.clock.pass_time(hours=1)
        gate = self.service.chat.gate
        with patch.object(gate, "acquire_spare", side_effect=GenerationBusy("generation_queue_full")):
            self.assertEqual(
                (await self.post("send", self.request(current), headers=quiet))["status"], "skipped"
            )
        acquire = gate.acquire_spare

        async def revoke_first():
            await self.disable()
            await acquire()

        with patch.object(gate, "acquire_spare", revoke_first):
            await self.post("send", self.request(current), headers=quiet, code=403)
        self.assertFalse(self.query("SELECT 1 FROM public_proactive_attempt"))
        second = await self.start()
        original = self.service.generate

        async def revoke_late(*args, **kwargs):
            await self.disable()
            return await original(*args, **kwargs)

        with patch.object(self.service, "generate", revoke_late):
            result = await self.post("send", self.request(second))
        self.assertEqual(
            (result["status"], result["model_called"], result["wait_seconds"]), ("failed", False, 1800)
        )
        self.assertEqual(self.store.letter_schedule(self.subject)["remaining"], 2)
        self.model.assert_not_awaited()

    async def test_error_unknown_lost_commit_and_rolling_limits_share_quota_with_normal_letters(self):
        ordinary = await self.approve()
        ticket = await self.start()
        body = self.request(ticket)
        self.model.side_effect = TimeoutError("synthetic")
        result = await self.post("send", body)
        self.assertEqual(
            (result["status"], result["model_called"], result["delivered"]), ("unknown", True, False)
        )
        self.assertEqual(await self.lookup(body), result)
        self.assertEqual(await self.post("send", body), result)
        self.clock.pass_time(minutes=29)
        blocked = await self.post("send", self.request(ticket))
        self.assertEqual((blocked["status"], blocked["wait_seconds"]), ("skipped", 60))
        self.clock.pass_time(minutes=1)
        self.model.side_effect = None
        self.model.return_value = ("", {})
        failed = await self.post("send", self.request(ticket))
        self.assertEqual((failed["status"], failed["model_called"]), ("failed", True))
        self.clock.pass_time(minutes=30)
        self.model.return_value = ("今天有空吗？", {"total_tokens": 12})
        commit = self.store.complete_proactive

        def lost_ack(*args, **kwargs):
            commit(*args, **kwargs)
            raise PublicStoreUnavailable("synthetic ACK loss")

        third = self.request(ticket)
        with patch.object(self.store, "complete_proactive", lost_ack):
            delivered = await self.post("send", third)
        self.assertTrue(delivered["delivered"])
        self.assertEqual(delivered, await self.lookup(third))
        self.assertEqual(len((await self.inbox())["items"]), 1)
        self.clock.pass_time(minutes=30)
        self.assertEqual((await self.post("send", self.request(ticket)))["wait_seconds"], 1800)
        current = sign_state(
            self.settings,
            {**verify_state(self.settings, self.state), "schedule_date": proactive_message._day()},
        )
        ordinary_request = {**self.body(ordinary), "state_package": current}
        self.assertEqual((await self.send(ordinary_request)).json()["detail"]["code"], "letter_visit_limit")
        self.assertEqual(self.model.await_count, 3)
        self.assertEqual(len(set(self.query("SELECT character_id FROM public_proactive_attempt"))), 3)
        self.clock.pass_time(minutes=30)
        self.assertTrue((await self.post("send", self.request(ticket)))["delivered"])
        self.assertEqual(self.model.await_count, 4)

    async def test_fenced_crash_or_failed_inbox_transaction_stays_unknown_after_cleanup(self):
        ticket = await self.start()
        body = self.request(ticket)
        with patch(
            "backend.snow_app.accounts.letter_inbox.save", side_effect=RuntimeError("synthetic rollback")
        ):
            pending = await self.post("send", body)
        self.assertEqual(pending["status"], "processing")
        self.assertFalse(self.app.state.active_request_leases)
        self.clock.pass_time(seconds=46)
        self.store.recover_expired_requests()
        self.assertEqual((await self.lookup(body))["status"], "unknown")
        self.clock.pass_time(days=28)
        self.store.cleanup()
        result = await self.post("send", body)
        self.assertEqual(
            (result["status"], result["model_called"], result["delivered"]), ("unknown", None, False)
        )
        self.assertFalse((await self.inbox())["items"])
        self.assertEqual(self.model.await_count, 1)

    async def test_provider_refusal_stops_future_calls_and_never_falls_back_to_hosted(self):
        ticket = await self.start()
        body = self.request(ticket)
        self.model.side_effect = ProviderRequestError("provider_credential_rejected", 401)
        result = await self.post("send", body)
        self.assertEqual((result["status"], result["model_called"]), ("failed", True))
        self.clock.pass_time(minutes=30)
        await self.post("send", self.request(ticket), code=403)
        self.assertEqual((await self.lookup(body))["status"], "failed")
        self.assertFalse(self.query("SELECT 1 FROM acct_letter_grant"))
        self.assertTrue(self.accounts.line(self.owner.account_id))
        self.assertEqual(self.model.await_count, 1)
