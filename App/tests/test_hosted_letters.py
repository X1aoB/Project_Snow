"""In-process requests, synthetic sign-in and line, no model or external service."""
import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

import httpx
from sqlalchemy import text

from backend.snow_app.accounts.routes import DOCUMENTS
from backend.snow_app.accounts.runtime import create_local_schema
from backend.snow_app.config import Settings
from backend.snow_app.dialogue_core import GenerationGate
from backend.snow_app.hosted_letters import PATH
from backend.snow_app.proactive_message import _day
from backend.snow_app.public_main import create_app
from backend.snow_app.public_security import sign_state, subject_hash
from backend.snow_app.public_store import PublicStore
from tests import test_dialogue_v2_service as fixtures
from tests.test_accounts_store import Clock, OLD_KEY, sign_up

LETTERS = "/public/v2/letters"


class HostedFixture(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        scene = fixtures.DialogueV2ServiceTests(methodName="runTest")
        scene.setUp()
        self.settings = replace(scene.settings, accounts_v1=True, account_keys=OLD_KEY, proactive_messages_enabled=True,
                                background_letters_enabled=getattr(self, "background", False))
        if root := getattr(self, "cloud_root", None):
            self.settings = replace(self.settings, cloud_records_v1=True, cloud_object_root=root)
        scene.legacy.public_settings = self.settings
        scene.legacy.gate = GenerationGate()
        scene.legacy.repository = Mock()
        scene.legacy.media, scene.legacy.stickers = Mock(), Mock()
        scene.legacy.stickers.verify.return_value = {"status": "unavailable"}
        scene.legacy.media.analyst_avatar.return_value = None
        engine = getattr(self, "store_engine", None)
        if engine is not None:
            self.settings = replace(self.settings, database_url="")
        self.store = PublicStore("sqlite+pysqlite:///:memory:" if engine is None else "", engine=engine)
        if engine is None:
            self.store.create_schema()
            create_local_schema(self.store.engine)
        self.app = create_app(self.settings, Settings(Path("unused"), Path("unused"), False, "", []),
                              self.store, scene.legacy, scene.service)
        self.gate = self.app.state.account_gate
        self.accounts = self.gate.accounts
        self.clock = self.accounts._clock = Clock()
        self.clock.now = datetime.now(UTC)
        self.owner = sign_up(self.accounts)
        self.accounts.accept(self.owner.account_id, DOCUMENTS)
        self.line = self.connect()
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://testserver")
        self.login(self.owner)
        self.headers = {"Origin": "http://testserver", "X-Snow-Record-Session": self.owner.session_id,
                        "X-Snow-Phone-Letters": "1", "X-Snow-Time-Zone": "UTC"}
        self.subject = subject_hash(self.accounts.resolve(self.owner.token).subject_id)
        scene.daily.update(subject_binding=self.subject, schedule_date=_day(),
                           expires_at=(datetime.now(UTC) + timedelta(days=1)).isoformat())
        self.state = sign_state(self.settings, scene.daily)
        self.actor, self.other = scene.character.character_id, scene.other.character_id
        self.service = self.app.state.proactive_message_service
        self.service._tone_reference = lambda _: ""
        self.model = AsyncMock(return_value=("今天有空吗？", {"total_tokens": 12}))
        self.enterContext(patch("backend.snow_app.proactive_message.simple_completion", self.model))

    def login(self, proof):
        self.client.cookies.clear()
        self.client.cookies.set(self.gate.cookie, proof.token)

    def connect(self, lifetime=10_800_000):
        line = self.accounts.save_line(self.owner.account_id, provider="openai", secret={"api_key": "synthetic"},
                                       retention="tab", lifetime_ms=lifetime)
        self.accounts.choose_model(self.owner.account_id, "synthetic")
        return "acct1." + line["line_id"]

    async def asyncTearDown(self):
        await self.client.aclose()
        await self.gate.runtime.close()
        await self.app.state.async_store.close()
        await self.app.state.provider_http.close()
        if not hasattr(self, "store_engine"):
            self.store.engine.dispose()

    async def status(self, **headers):
        response = await self.client.get(PATH, headers={**self.headers, **headers})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        return response.json()

    async def confirmation(self):
        status = await self.status()
        self.assertFalse(status["enabled"])
        self.assertTrue(status["nonce"])
        return dict(provider="openai", model="synthetic", reasoning_effort=None, credential=self.line,
                    nonce=status["nonce"], notice_version="phone-letter-cost-1", accepted_cost_notice=True, duration="2h")

    async def approve(self):
        issued = await self.client.post(PATH, headers=self.headers, json=await self.confirmation())
        self.assertEqual(issued.status_code, 200)
        self.assertTrue(issued.json()["enabled"])
        return issued.json()

    async def revoke(self):
        result = await self.client.post(PATH + "/revoke", headers=self.headers, json={})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json(), {"enabled": False})

    def body(self, grant):
        return dict(request_id=str(uuid4()), character_id=self.actor, state_package=self.state, provider="openai",
                    model="synthetic", credential="", model_session_id=grant["model_session_id"],
                    consent_token=grant["consent_token"], notice_version="proactive-cost-3", reasoning_effort=None)

    async def send(self, body, **headers):
        return await self.client.post(LETTERS, headers={**self.headers, **headers}, json=body)


class HostedLettersTests(HostedFixture):
    async def test_one_attempt_and_original_recovery_even_after_revocation(self):
        grant = await self.approve()
        self.assertEqual(grant, await self.status())
        self.assertNotIn("acct1.", str(grant))
        self.assertEqual(grant["expires_ms"], self.accounts.now_ms() + 7_200_000)
        first = self.body(grant)
        sent = await self.send(first)
        self.assertEqual(sent.status_code, 200)
        self.assertEqual(sent.json()["status"], "completed")
        self.assertEqual(self.model.await_count, 1)
        self.assertEqual(self.model.call_args.kwargs["max_provider_http_calls"], 1)
        self.assertTrue((await self.send(first)).json()["idempotent_replay"])
        await self.revoke()
        self.assertFalse((await self.status())["enabled"])
        replay = await self.send({**first, "consent_token": ""}, **{"X-Snow-Recovery-Only": "1"})
        self.assertEqual(replay.json()["message_id"], sent.json()["message_id"])
        self.assertTrue(replay.json()["idempotent_replay"])
        self.assertEqual((await self.send(self.body(grant))).status_code, 403)
        self.assertEqual(self.model.await_count, 1)

    async def test_explicit_same_origin_challenge_bound_to_login_and_line(self):
        config = (await self.client.get("/public/v1/config")).json()["proactive_messages"]["letters"]["hosted"]
        self.assertEqual(config, {"enabled": True, "notice_version": "phone-letter-cost-1", "duration": "2h"})
        confirmation = await self.confirmation()
        for missing in ("X-Snow-Phone-Letters", "X-Snow-Time-Zone", "X-Snow-Record-Session"):
            headers = dict(self.headers)
            del headers[missing]
            self.assertIn((await self.client.get(PATH, headers=headers)).status_code, (403, 409, 422))
        self.assertEqual((await self.client.get(PATH, headers={**self.headers, "Sec-Fetch-Site": "cross-site"})).status_code, 403)
        self.assertEqual((await self.client.post(PATH, headers={**self.headers, "Origin": "https://other.invalid"},
                                                 json=confirmation)).status_code, 403)
        for changes in ({"accepted_cost_notice": False}, {"accepted_cost_notice": 1}, {"notice_version": "proactive-cost-3"},
                        {"duration": "tab"}, {"model": "other"}, {"provider": "another"}, {"reasoning_effort": "low"},
                        {"credential": "acct1." + str(uuid4())}, {"nonce": confirmation["nonce"][:-5]}):
            response = await self.client.post(PATH, headers=self.headers, json={**confirmation, **changes})
            self.assertIn(response.status_code, (403, 422))
        self.clock.pass_time(minutes=5)
        self.assertEqual((await self.client.post(PATH, headers=self.headers, json=confirmation)).status_code, 403)
        before = await self.confirmation()
        await self.revoke()
        self.assertEqual((await self.client.post(PATH, headers=self.headers, json=before)).status_code, 403)
        self.assertFalse((await self.status())["enabled"])
        self.client.cookies.clear()
        self.assertEqual((await self.client.get(PATH, headers=self.headers)).status_code, 401)
        self.model.assert_not_awaited()

    async def test_same_tick_reissue_cannot_resurrect_a_ticket_or_authorize_another_device(self):
        consent = await self.confirmation()
        first = await self.client.post(PATH, headers=self.headers, json=consent)
        self.assertEqual(first.status_code, 200)
        await self.revoke()
        self.assertEqual((await self.client.post(PATH, headers=self.headers, json=consent)).status_code, 403)
        grant = await self.approve()
        self.assertNotEqual(first.json()["binding"], grant["binding"])
        self.assertEqual((await self.send(self.body(first.json()))).status_code, 403)
        for proof in (sign_up(self.accounts), sign_up(self.accounts, "second@example.test")):
            self.login(proof)
            self.assertEqual((await self.client.get(PATH, headers=self.headers)).status_code, 409)
            headers = {"X-Snow-Record-Session": proof.session_id}
            self.assertFalse((await self.status(**headers))["enabled"])
            self.assertEqual((await self.send(self.body(grant), **headers)).status_code, 403)
        self.login(self.owner)
        self.assertEqual(grant, await self.status())
        self.accounts.sign_out(self.owner.account_id, self.owner.session_id)
        self.assertEqual((await self.send(self.body(grant))).status_code, 401)
        self.model.assert_not_awaited()

    async def test_older_cost_consent_stays_separate_and_no_other_use_accepts_the_ticket(self):
        consent = dict(provider="openai", model="synthetic", credential=self.line, model_session_id=str(uuid4()),
                       accepted_cost_notice=True, duration="tab", notice_version="proactive-cost-3")
        old = await self.client.post("/public/v2/rendezvous/consent", headers=self.headers, json=consent)
        self.assertEqual(old.status_code, 200)
        self.assertFalse((await self.status())["enabled"])
        grant = await self.approve()
        body = self.body(grant)
        for changes in ({"credential": self.line}, {"model_session_id": str(uuid4())}, {"provider": "other"},
                        {"model": "other"}, {"reasoning_effort": "low"}, {"consent_token": grant["consent_token"][:-3]}):
            response = await self.send({**body, **changes})
            self.assertIn(response.status_code, (403, 422))
        reminder = {**body, "rendezvous_id": str(uuid4()), "segment_id": str(uuid4()), "session_context_package": "unused"}
        denied = await self.client.post("/public/v2/rendezvous/message", headers=self.headers, json=reminder)
        self.assertEqual(denied.status_code, 422)
        bad = await self.client.post("/public/v1/byok/models", headers=self.headers,
                                     json={"provider": "openai", "credential": grant["consent_token"]})
        self.assertIn(bad.status_code, (401, 422))
        self.model.assert_not_awaited()
        await self.revoke()
        old_body = {**body, "credential": self.line, "model_session_id": consent["model_session_id"],
                    "consent_token": old.json()["consent_token"]}
        legacy = await self.client.post(LETTERS, headers={"Origin": self.headers["Origin"]}, json=old_body)
        self.assertEqual(legacy.json()["status"], "completed")
        self.assertEqual(self.model.await_count, 1)

    async def test_revocation_and_disabling_survive_switching_back_and_verification_markers_are_distinct(self):
        self.store.mark_verified(self.subject, "byok")
        self.store.set_proactive_preference(self.subject, "group", False)
        for change in ("model", "letters", "closing", "new_line", "withdraw"):
            grant = await self.approve()
            if change == "model":
                self.accounts.choose_model(self.owner.account_id, "synthetic")
                self.assertEqual(grant, await self.status())
                self.accounts.choose_model(self.owner.account_id, "other")
                self.accounts.choose_model(self.owner.account_id, "synthetic")
            elif change == "letters":
                for enabled in (False, True):
                    result = await self.client.post("/public/v2/proactive/preference", headers=self.headers,
                                                    json={"channel": "letter", "enabled": enabled})
                    self.assertEqual(result.status_code, 200)
                    if not enabled:
                        self.assertIsNone((await self.status())["nonce"])
            elif change == "closing":
                self.accounts.close(self.owner.account_id)
                self.accounts.reopen(self.owner.account_id)
            elif change == "new_line":
                self.line = self.connect()
            else:
                self.accounts.drop_line(self.owner.account_id, withdraw_consent=True)
            self.assertFalse((await self.status())["enabled"])
            self.assertEqual((await self.send(self.body(grant))).status_code, 403)
        self.assertFalse(self.store.verification_required(self.subject, "byok"))
        self.assertTrue(self.store.verification_required(self.subject, "feedback"))
        self.assertFalse(self.store.proactive_allowed(self.subject, "group"))
        self.assertTrue(self.store.proactive_allowed(self.subject, "single"))
        self.assertTrue(self.store.proactive_allowed(self.subject, "letter"))
        with self.store.begin() as db:
            rows = db.execute(text("""SELECT subject_hash,purpose FROM public_verification
                WHERE purpose IN ('phone_letter_v1','phone_revision_v1')""")).all()
        self.assertTrue(rows and all(len(key) == 64 and key != self.subject for key, _ in rows))
        self.model.assert_not_awaited()

    async def test_quiet_hours_are_bound_to_the_permit_and_limits_are_shared(self):
        self.headers["X-Snow-Quiet"] = "22:00-07:00"
        grant = await self.approve()
        first = self.body(grant)
        self.assertEqual((await self.send(first, **{"X-Snow-Time-Zone": "Asia/Hong_Kong"})).status_code, 403)
        self.assertEqual((await self.send(first, **{"X-Snow-Quiet": "01:00-03:00"})).status_code, 403)
        with patch("backend.snow_app.speech_time.utc_now", return_value=datetime(2026, 5, 1, 23, tzinfo=UTC)):
            quiet = await self.send(first)
            self.assertEqual(quiet.json()["detail"]["code"], "proactive_quiet")
            self.model.assert_not_awaited()
        with patch("backend.snow_app.speech_time.utc_now", return_value=datetime(2026, 5, 2, 9, tzinfo=UTC)):
            self.assertEqual((await self.send(first)).json()["status"], "completed")
            blocked = await self.send({**self.body(grant), "character_id": self.other})
            self.assertEqual(blocked.json()["detail"]["code"], "letter_cooldown")
        self.assertEqual(self.model.await_count, 1)

    async def test_shorter_line_and_fixed_two_hours_do_not_slide_on_read(self):
        grant = await self.approve()
        self.clock.pass_time(minutes=119)
        self.assertEqual(grant, await self.status())
        self.clock.pass_time(minutes=1)
        self.assertFalse((await self.status())["enabled"])
        self.assertEqual((await self.send(self.body(grant))).status_code, 403)
        self.line = self.connect(lifetime=60_000)
        brief = await self.approve()
        self.assertEqual(brief["expires_ms"], self.accounts.now_ms() + 60_000)
        self.clock.pass_time(minutes=1)
        self.assertFalse((await self.status())["enabled"])
        self.assertEqual((await self.send(self.body(brief))).status_code, 403)
        self.model.assert_not_awaited()

    async def test_parallel_confirmation_and_concurrent_delivery_do_not_duplicate_or_renew(self):
        consent = await self.confirmation()
        one, two = await asyncio.gather(*(self.client.post(PATH, headers=self.headers, json=consent) for _ in range(2)))
        self.assertEqual(sorted([one.status_code, two.status_code]), [200, 403])
        grant = await self.status()
        first = self.body(grant)
        started, release = asyncio.Event(), asyncio.Event()

        async def slow(*_args, **_kwargs):
            started.set()
            await release.wait()
            raise TimeoutError("synthetic unknown")

        self.model.side_effect = slow
        task = asyncio.create_task(self.send(first))
        try:
            await asyncio.wait_for(started.wait(), timeout=5)
            duplicated = await self.send(first)
            self.assertEqual(duplicated.json()["detail"]["code"], "request_in_progress")
            await self.revoke()
        finally:
            release.set()
        self.assertEqual((await task).json()["status"], "unknown")
        replay = await self.send(first)
        self.assertEqual(replay.json()["status"], "unknown")
        self.assertTrue(replay.json()["idempotent_replay"])
        recovered = await self.send({**first, "consent_token": ""}, **{"X-Snow-Recovery-Only": "1"})
        self.assertEqual(recovered.json()["status"], "unknown")
        missing = await self.send(self.body(grant), **{"X-Snow-Recovery-Only": "1"})
        self.assertEqual(missing.status_code, 410)
        self.assertEqual(self.model.await_count, 1)

    async def test_queue_revocation_and_revocation_after_admission_prevent_publication(self):
        grant = await self.approve()
        gate = self.service.chat.gate
        original = gate.acquire_spare

        async def revoke_at_gate():
            await self.revoke()
            await original()

        with patch.object(gate, "acquire_spare", revoke_at_gate):
            self.assertEqual((await self.send(self.body(grant))).status_code, 422)
        self.assertEqual(self.store.letter_schedule(self.subject)["remaining"], 3)
        grant = await self.approve()
        publish = self.service.generate

        async def revoke_before_model(*args, **kwargs):
            await self.revoke()
            return await publish(*args, **kwargs)

        with patch.object(self.service, "generate", revoke_before_model):
            response = await self.send(self.body(grant))
        self.assertEqual(response.json()["terminal_error"], "invalid_proactive_authorization")
        self.assertFalse(response.json()["model_called"])
        self.model.assert_not_awaited()

    async def test_revocation_between_queue_and_claim_does_not_reserve(self):
        grant = await self.approve()
        store = self.app.state.async_store
        real = store.call

        async def intercept(method, *args, **kwargs):
            if method == "claim_letter":
                await self.revoke()
            return await real(method, *args, **kwargs)

        with patch.object(store, "call", intercept):
            response = await self.send(self.body(grant))
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["detail"]["code"], "invalid_proactive_authorization")
        self.assertEqual(self.store.letter_schedule(self.subject)["remaining"], 3)
        self.model.assert_not_awaited()

    async def test_device_only_switch_revokes_just_this_login_and_a_shorter_session_caps_expiry(self):
        one = await self.approve()
        other = sign_up(self.accounts)
        self.login(other)
        self.headers["X-Snow-Record-Session"] = other.session_id
        with self.store.begin() as db:
            until = self.accounts.now_ms() + 600_000
            db.execute(text("UPDATE acct_session SET expires_ms=:until WHERE session_id=:id"),
                       {"until": until, "id": other.session_id})
        self.assertFalse((await self.status())["enabled"])
        two = await self.approve()
        self.assertEqual(two["expires_ms"], until)
        self.assertNotEqual(one["binding"], two["binding"])
        self.login(self.owner)
        self.headers["X-Snow-Record-Session"] = self.owner.session_id
        self.assertEqual(one, await self.status())
        self.store.mark_verified(self.subject, "byok")
        response = await self.client.post("/public/v1/byok/session", headers=self.headers, json={
            "provider": "openai", "api_key": "synthetic-only", "accepted_transit_notice": True,
            "accepted_cost_notice": True, "accepted_local_history_notice": True, "store": "browser",
        })
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["stored"])
        self.assertFalse((await self.status())["enabled"])
        self.assertEqual((await self.send(self.body(one))).status_code, 403)
        self.login(other)
        self.headers["X-Snow-Record-Session"] = other.session_id
        self.assertEqual(two, await self.status())
        self.clock.pass_time(minutes=10)
        self.assertEqual((await self.send(self.body(two))).status_code, 401)
        self.model.assert_not_awaited()

    async def test_parallel_renewal_cannot_reverse_a_revoke_or_extend_the_time(self):
        pending = await self.confirmation()
        issued, revoked = await asyncio.gather(
            self.client.post(PATH, headers=self.headers, json=pending),
            self.client.post(PATH + "/revoke", headers=self.headers, json={}),
        )
        # The request either committed first and was revoked, or lost its nonce.
        self.assertIn(issued.status_code, (200, 403))
        self.assertEqual(revoked.status_code, 200)
        self.assertFalse((await self.status())["enabled"])
        self.assertEqual((await self.client.post(PATH, headers=self.headers, json=pending)).status_code, 403)
        if issued.status_code == 200:
            self.assertEqual((await self.send(self.body(issued.json()))).status_code, 403)
        self.model.assert_not_awaited()
