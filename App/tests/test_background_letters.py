"""Account-wide opt-in, legacy coexistence and revocation. No real provider requests."""
import asyncio
from dataclasses import replace
from unittest.mock import patch

from sqlalchemy import text

from backend.snow_app.accounts.hosted_letters import BackgroundLetters, NOTICE, PATH, heartbeat
from backend.snow_app.proactive_message import proactive_config
from tests.test_accounts_store import sign_up
from tests.test_hosted_letters import HostedFixture


class BackgroundFixture(HostedFixture):
    background = True
    running = True

    async def asyncSetUp(self):
        await super().asyncSetUp()
        advance = self.clock.pass_time

        def tick(**changes):
            advance(**changes)
            if self.running:
                heartbeat(self.settings, self.accounts)

        self.clock.pass_time = tick
        tick()

    async def status_v2(self, **headers):
        response = await self.client.get(PATH, headers={**self.headers, **headers})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        return response.json()

    async def consent(self):
        status = await self.status_v2()
        self.assertFalse(status["enabled"])
        self.assertTrue(status["nonce"])
        return dict(provider="openai", model="synthetic", credential=self.line, reasoning_effort=None,
                    notice_version=NOTICE, nonce=status["nonce"], accepted_cost_notice=True)

    async def enable(self):
        response = await self.client.post(PATH, headers=self.headers, json=await self.consent())
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["enabled"])
        self.assertTrue(response.json()["worker_available"])
        self.assertNotIn("consent_token", response.json())
        self.assertNotIn("acct1.", str(response.json()))
        return response.json()

    async def stop(self):
        result = await self.client.post(PATH + "/revoke", headers=self.headers, json={})
        self.assertEqual(result.status_code, 200)
        self.assertFalse(result.json()["enabled"])

    def switch(self, proof):
        self.login(proof)
        self.headers["X-Snow-Record-Session"] = proof.session_id


class BackgroundTests(BackgroundFixture):
    async def test_phone_replacement_requires_a_current_cost_confirmation_and_commits_together(self):
        old = await self.approve()
        consent = dict(await self.consent(), replace_phone_ticket=True)
        denied = await self.client.post(PATH, headers=self.headers, json={**consent, "accepted_cost_notice": False})
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(await self.status(), old)
        self.assertFalse((await self.status_v2())["enabled"])
        issued = await self.client.post(PATH, headers=self.headers, json=consent)
        self.assertEqual(issued.status_code, 200)
        self.assertFalse((await self.status())["enabled"])
        self.assertTrue((await self.status_v2())["enabled"])
        self.assertEqual((await self.send(self.body(old))).status_code, 403)
        self.model.assert_not_awaited()

    async def test_disabled_or_missing_worker_blocks_confirmation_but_preserves_stop(self):
        pending = await self.consent()
        self.running = False
        self.clock.pass_time(seconds=45)
        self.assertEqual(await self.status_v2(), {"enabled": False, "nonce": None, "worker_available": False})
        result = await self.client.post(PATH, headers=self.headers, json=pending)
        self.assertEqual(result.status_code, 503)
        self.assertEqual(result.json()["detail"]["code"], "background_worker_unavailable")
        heartbeat(replace(self.settings, data_version="other"), self.accounts)
        self.assertFalse((await self.status_v2())["worker_available"])
        heartbeat(self.settings, self.accounts)
        issued = await self.enable()
        disabled = replace(self.settings, background_letters_enabled=False)
        self.assertEqual(proactive_config(disabled)["letters"]["background"],
                         {"enabled": False, "inbox": True, "notice_version": NOTICE})
        service = BackgroundLetters(disabled, self.accounts)
        self.assertEqual(service.state(self.owner, ("UTC", "")), {**issued, "worker_available": False})
        self.assertEqual(service.revoke(self.owner), {"enabled": False, "worker_available": False})
        self.assertFalse((await self.status_v2())["enabled"])
        self.model.assert_not_awaited()

    async def test_two_hour_phone_consent_never_creates_or_renews_a_server_grant(self):
        flags = proactive_config(self.settings)["letters"]
        self.assertEqual(flags["background"], {"enabled": True, "notice_version": NOTICE, "inbox": True})
        self.assertEqual(flags["hosted"]["duration"], "2h")
        old_consent = await self.confirmation()
        self.assertEqual((await self.client.post(PATH, headers=self.headers, json=old_consent)).status_code, 422)
        old = await self.approve()
        self.assertFalse((await self.status_v2())["enabled"])
        with self.store.begin() as db:
            self.assertEqual(db.execute(text("SELECT count(*) FROM acct_letter_grant")).scalar(), 0)
        new = await self.enable()
        self.assertEqual(old, await self.status())
        self.clock.pass_time(minutes=120)
        self.assertFalse((await self.status())["enabled"])
        self.assertEqual((await self.send(self.body(old))).status_code, 403)
        self.assertEqual(new, await self.status_v2())
        self.clock.pass_time(minutes=30)
        self.assertEqual(new, await self.status_v2())
        self.clock.pass_time(minutes=30)
        self.assertEqual(await self.status_v2(), {"enabled": False, "nonce": None, "worker_available": True})
        self.model.assert_not_awaited()

    async def test_confirmation_is_one_time_same_origin_line_bound_and_closed_to_extra_data(self):
        data = await self.consent()
        for change in ({"accepted_cost_notice": False}, {"accepted_cost_notice": 1},
                       {"duration": "2h"}, {"model": "else"}, {"credential": "device-only"},
                       {"reasoning_effort": "low"}, {"api_key": "synthetic"}, {"notice_version": "phone-letter-cost-1"}):
            response = await self.client.post(PATH, headers=self.headers, json={**data, **change})
            self.assertIn(response.status_code, (403, 422))
        for extra, code in (({"Origin": "https://other.invalid"}, 403), ({"Sec-Fetch-Site": "cross-site"}, 403),
                            ({"X-Snow-Record-Session": "stale"}, 409), ({"X-Snow-Phone-Letters": "0"}, 403),
                            ({"X-Snow-Time-Zone": ""}, 422), ({"X-Snow-Quiet": "22:00-22:00"}, 422),
                            ({"X-Snow-Quiet": "22:00-07:00"}, 403)):
            result = await self.client.post(PATH, headers={**self.headers, **extra}, json=data)
            self.assertEqual(result.status_code, code)
        responses = await asyncio.gather(*(self.client.post(PATH, headers=self.headers, json=data) for _ in range(2)))
        self.assertEqual(sorted(r.status_code for r in responses), [200, 403])
        await self.stop()
        self.assertEqual((await self.client.post(PATH, headers=self.headers, json=data)).status_code, 403)
        expired = await self.consent()
        self.clock.pass_time(minutes=5)
        self.assertEqual((await self.client.post(PATH, headers=self.headers, json=expired)).status_code, 403)
        self.model.assert_not_awaited()

    async def test_server_opt_in_does_not_shorten_a_phone_ticket_after_marker_cleanup(self):
        with self.store.begin() as db:
            db.execute(text("DELETE FROM public_verification WHERE purpose='phone_revision_v1'"))
        old = await self.approve()
        await self.enable()
        self.assertEqual(old, await self.status())
        self.clock.pass_time(minutes=120)
        self.assertFalse((await self.status())["enabled"])
        self.assertTrue((await self.status_v2())["enabled"])

    async def test_account_wide_stop_stale_sheet_and_bound_session_revocation(self):
        other = sign_up(self.accounts)
        pending = await self.consent()
        self.switch(other)
        await self.stop()
        self.switch(self.owner)
        self.assertEqual((await self.client.post(PATH, headers=self.headers, json=pending)).status_code, 403)
        issued = await self.enable()
        self.switch(other)
        self.assertEqual(await self.status_v2(), issued)
        await self.stop()
        self.switch(self.owner)
        self.assertFalse((await self.status_v2())["enabled"])
        await self.enable()
        self.switch(other)
        self.accounts.sign_out(self.owner.account_id, self.owner.session_id)
        self.assertFalse((await self.status_v2())["enabled"])
        await self.enable()
        self.switch(sign_up(self.accounts, "separate@example.test"))
        self.assertEqual(await self.status_v2(), {"enabled": False, "nonce": None, "worker_available": True})
        self.switch(other)
        self.assertTrue((await self.status_v2())["enabled"])

    async def test_switching_back_and_legacy_cleanup_never_restore_permission(self):
        self.line = self.connect(86_400_000)
        first = await self.enable()
        self.clock.pass_time(hours=4)
        with patch("backend.snow_app.public_store._utcnow", self.accounts.now):
            self.store.cleanup()
        self.assertEqual(await self.status_v2(), first)
        for change in ("model", "closing", "preference", "device", "replace", "withdraw"):
            if change == "model":
                self.accounts.choose_model(self.owner.account_id, "else")
                self.accounts.choose_model(self.owner.account_id, "synthetic")
            elif change == "closing":
                self.accounts.close(self.owner.account_id)
                self.accounts.reopen(self.owner.account_id)
            elif change == "preference":
                for enabled in (False, True):
                    response = await self.client.post("/public/v2/proactive/preference", headers=self.headers,
                                                      json={"channel": "letter", "enabled": enabled})
                    self.assertEqual(response.status_code, 200)
            elif change == "device":
                await self.revoke()
            elif change == "replace":
                self.line = self.connect()
            else:
                self.accounts.drop_line(self.owner.account_id, withdraw_consent=True)
            self.assertFalse((await self.status_v2())["enabled"], change)
            if change != "withdraw":
                await self.enable()
        self.model.assert_not_awaited()

    async def test_clock_updates_preserve_expiry_and_never_enable(self):
        headers = {**self.headers, "X-Snow-Quiet": "21:00-06:00", "X-Snow-Time-Zone": "Asia/Hong_Kong"}
        self.assertEqual((await self.client.post(PATH + "/clock", headers=headers, json={})).status_code, 409)
        issued = await self.enable()
        self.clock.pass_time(minutes=30)
        result = await self.client.post(PATH + "/clock", headers=headers, json={})
        self.assertEqual(result.json(), {**issued, "quiet": "21:00-06:00", "zone": "Asia/Hong_Kong"})
        self.assertEqual(result.json(), await self.status_v2())
        await self.stop()
        self.assertEqual((await self.client.post(PATH + "/clock", headers=headers, json={})).status_code, 409)
        self.model.assert_not_awaited()
