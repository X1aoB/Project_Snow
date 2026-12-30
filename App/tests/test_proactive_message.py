"""Paid proactive reminder contracts. All model boundaries are synthetic."""
from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

import httpx

from fastapi import HTTPException, Request
from sqlalchemy import text

from backend.snow_app.config import Settings
from backend.snow_app.dialogue_core import GenerationGate
from backend.snow_app.mvp_policy import MVP_CHARACTERS
from backend.snow_app.mvp_service import MVPService
from backend.snow_app.proactive_message import authority_change, proactive_config, request_hash
from backend.snow_app.public_knowledge import PublicKnowledge
from backend.snow_app.dialogue_core import GenerationBusy
from backend.snow_app.public_contracts import (LetterRequest, PresenceTransitionRequest, ProactiveConsentRequest,
                                             ProactiveMessageRequest, ProactivePreferenceRequest, SceneActionRequest)
from backend.snow_app.public_main import create_app
from backend.snow_app.public_security import sign_state, verify_state
from backend.snow_app.public_store import PublicStore, PublicStoreUnavailable
from backend.snow_app.public_subscription import SubscriptionError
from backend.snow_app.session_context import sign_session_context
from tests import test_dialogue_v2_service as fixtures


class ProactiveMessageTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.scene = fixtures.DialogueV2ServiceTests(methodName="runTest")
        self.scene.setUp()
        self.settings = replace(self.scene.settings, proactive_messages_enabled=True)
        self.scene.settings = self.settings
        self.scene.service.settings = self.settings
        self.scene.legacy.public_settings = self.settings
        from backend.snow_app.proactive_message import _day
        self.scene.day = _day()
        # The signed fixture and its authorization share one site day. The
        # rollover tests explicitly change the clock at the queue boundary.
        self.site_day = patch("backend.snow_app.proactive_message._day", return_value=self.scene.day)
        self.site_day.start()
        self.scene.daily.update(schedule_date=self.scene.day,
            expires_at=(datetime.now(UTC) + timedelta(hours=24)).isoformat())
        self.legacy = self.scene.legacy
        self.legacy.gate = GenerationGate()
        self.legacy.repository = Mock()
        self.legacy.repository.get_persona.return_value = {"review_status": "verified", "summary": "合成角色资料"}
        self.legacy.mvp.public_knowledge = PublicKnowledge()
        self.legacy.mvp._dialogue_profiles.return_value = {}
        self.legacy.mvp._dialogue_profile_prompt_context = MVPService._dialogue_profile_prompt_context
        self.legacy.media, self.legacy.stickers = Mock(), Mock()
        self.legacy.media.verify.return_value = self.legacy.stickers.verify.return_value = {"status": "unavailable"}
        engine = getattr(self, "store_engine", None)
        self.store = PublicStore("sqlite+pysqlite:///:memory:" if engine is None else "", engine=engine)
        if engine is None:
            self.store.create_schema()
        self.app = create_app(self.settings, Settings(Path('unused'),
            Path('unused'), False, "", []), self.store, self.legacy, self.scene.service)
        self.routes = {route.path: route.endpoint for route in self.app.routes if hasattr(route, "endpoint")}
        self.request = self.make_request()
        self.endpoint = self.routes["/public/v2/rendezvous/message"]
        self.open_credential = patch("backend.snow_app.public_main.open_byok_credential",
            return_value={"api_key": "synthetic", "exp": int((datetime.now(UTC) + timedelta(hours=2)).timestamp())})
        self.open_credential.start()
        self.completion = patch("backend.snow_app.proactive_message.simple_completion",
            new=AsyncMock(return_value=("我在约好的地方等你，有空时再来就好。", {"total_tokens": 12})))
        self.provider = self.completion.start()
        self.model_session = uuid4()
        self.consent_payload = ProactiveConsentRequest(provider="openai", model="synthetic",
            credential="synthetic-credential-value", model_session_id=self.model_session,
            notice_version="proactive-cost-2", accepted_cost_notice=True, duration="24h")
        self.consent = await self.routes["/public/v2/rendezvous/consent"](self.request, self.consent_payload)
        self.accepted, self.before = await self.new_rendezvous()
        self.payload = self.message_payload(self.accepted)

    async def asyncTearDown(self):
        self.site_day.stop()
        self.completion.stop()
        self.open_credential.stop()
        await self.app.state.async_store.close()
        await self.app.state.provider_http.close()
        if not hasattr(self, "store_engine"):
            self.store.engine.dispose()

    def make_request(self, recovery=False, **state):
        return Request({"type": "http", "headers": [(b"x-snow-recovery-only", b"1")] if recovery else [],
            "state": {"anonymous_id": "synthetic", "subject_hash": self.scene.subject, **state}})

    async def new_rendezvous(self):
        envelope = self.scene.request("一起去公园吧。")
        accepted = await self.scene.service.chat(envelope, self.scene.subject, None, "synthetic", gate_reserved=True)
        change = authority_change(self.settings, self.scene.subject, accepted, envelope.chat.state_package,
                                  self.scene.character.character_id)
        cache_id = "synthetic-accept:" + str(envelope.chat.request_id)
        await self.app.state.async_store.call("claim_request", cache_id, self.scene.subject, "synthetic-hash")
        await self.app.state.async_store.call("complete_request", cache_id, accepted, rendezvous_change=change)
        return accepted, envelope

    def message_payload(self, accepted):
        pending = verify_state(self.settings, accepted["state_package"])["pending_rendezvous"][self.scene.character.character_id]
        return ProactiveMessageRequest(request_id=uuid4(), character_id=self.scene.character.character_id,
            rendezvous_id=pending["rendezvous_id"], segment_id=self.scene.segment,
            state_package=accepted["state_package"], session_context_package=accepted["session_context_package"],
            provider="openai", model="synthetic", model_session_id=self.model_session,
            notice_version="proactive-cost-2", credential="synthetic-credential-value",
            consent_token=self.consent["consent_token"])

    def quota(self):
        with self.store.engine.connect() as connection:
            return connection.execute(text("SELECT coalesce(sum(reserved),0) FROM public_proactive_day")).scalar_one()

    async def letter(self, character=None, **changes):
        """Ask for one letter, with a consent that describes letters."""
        consent = await self.routes["/public/v2/rendezvous/consent"](self.request,
            self.consent_payload.model_copy(update={"notice_version": "proactive-cost-3"}))
        values = {"request_id": uuid4(), "character_id": (character or self.scene.other).character_id,
            "state_package": self.accepted["state_package"], "provider": "openai", "model": "synthetic",
            "model_session_id": self.model_session, "notice_version": "proactive-cost-3",
            "credential": "synthetic-credential-value", "consent_token": consent["consent_token"], **changes}
        payload = LetterRequest.model_validate(values)
        return payload, self.routes["/public/v2/letters"](self.request, payload)

    async def refuse_letter(self, code, character=None, **changes):
        _payload, sending = await self.letter(character, **changes)
        with self.assertRaises(HTTPException) as error:
            await sending
        self.assertEqual(error.exception.detail["code"], code)
        return error.exception.status_code

    async def test_queued_invitation_uses_fresh_local_hour_and_respects_quiet(self):
        from backend.snow_app import speech_time

        token = speech_time.request_clock.set(speech_time.from_headers(
            {"X-Snow-Time-Zone": "America/New_York", "X-Snow-Quiet": "23:00-08:00"}))
        try:
            with patch.object(speech_time, "utc_now", return_value=datetime.fromisoformat("2026-12-16T12:59:59Z")):
                self.assertEqual(await self.refuse_letter("proactive_quiet", local_hour=18), 409)
                self.provider.assert_not_called()
            self.provider.return_value = ("早上好！", {"total_tokens": 8})
            with patch.object(speech_time, "utc_now", return_value=datetime.fromisoformat("2026-12-16T13:00:00Z")):
                _, letter = await self.letter(local_hour=18)
                self.assertEqual((await letter)["status"], "completed")
            call = self.provider.call_args.kwargs
            self.assertIn("现在是上午", call["user_prompt"])
            self.assertIn("2026-12-16 星期三 08:00 UTC-0500", call["system_prompt"])
            self.assertNotIn("黄昏", call["user_prompt"])
        finally:
            speech_time.request_clock.reset(token)

    async def test_a_letter_is_one_call_about_this_moment_and_replays_exactly(self):
        from backend.snow_app.conversation_style import NATURAL_REPLY
        self.provider.return_value = ("观景区的雪刚停，你要不要过来看看？", {"total_tokens": 30})
        payload, sending = await self.letter(
            local_hour=12,
            recent_history=[{"role": "user", "content": "昨天那本书看完了吗？"},
                            {"role": "assistant", "content": "还差最后一章。"}],
        )
        first = await sending
        self.assertEqual((first["status"], first["source"], first["usage"]["kind"]), ("completed", "letter", "proactive"))
        self.assertEqual(first["content_blocks"], [{"type": "message", "text": "观景区的雪刚停，你要不要过来看看？"}])
        self.assertFalse({"state_package", "session_context_package"} & set(first))
        call = self.provider.call_args.kwargs
        for words in ("观景区", "正在休息", "他：昨天那本书看完了吗？", "你：还差最后一章。"):
            self.assertIn(words, call["user_prompt"])
        self.assertIn("现在是中午", call["user_prompt"])
        self.assertIn("主动找他聊天", call["system_prompt"])
        self.assertIn(NATURAL_REPLY, call["system_prompt"])
        self.assertNotIn("当天约定", call["system_prompt"])
        self.assertEqual(call["max_provider_http_calls"], 1)
        bare = payload.model_copy(update={"credential": "", "consent_token": ""})
        for recovery in (False, True):
            replay = await self.routes["/public/v2/letters"](self.make_request(recovery), bare)
            self.assertTrue(replay["idempotent_replay"])
            self.assertEqual(replay["content_blocks"], first["content_blocks"])
        self.assertEqual(self.provider.await_count, 1)
        self.assertEqual((await self.endpoint(self.request, self.payload))["status"], "completed")  # reminders are separate

    async def test_letter_history_selects_a_cue_after_the_fixed_prompt_without_rewriting_the_letter(self):
        raw = "我不催你。那本书我还停在最后一页。"
        self.provider.return_value = (raw, {"total_tokens": 15})
        _, sending = await self.letter(recent_history=[
            {"role": "assistant", "content": "合成前情甲，看到哪一页了？"},
            {"role": "user", "content": "感谢你的提问。你呢？"},
            {"role": "assistant", "content": "合成前情乙。你觉得呢？"},
        ])
        result = await sending
        self.assertEqual(result["content_blocks"], [{"type": "message", "text": raw}])
        call = self.provider.await_args.kwargs
        self.assertIn("不催回复", call["system_prompt"])
        self.assertIn("刚连问", call["user_prompt"])
        self.assertNotIn("客套话", call["user_prompt"])
        self.assertNotIn("刚连问", call["system_prompt"])
        self.assertNotIn("合成前情", call["system_prompt"])
        self.assertEqual((self.provider.await_count, call["max_provider_http_calls"]), (1, 1))

    async def test_devices_share_a_rolling_two_hour_window_and_do_not_use_a_call_for_collisions(self):
        from backend.snow_app import proactive_store
        writers = MVP_CHARACTERS[1:6]
        start = proactive_store._now()
        schedule = self.routes["/public/v2/proactive/schedule"]

        async def check(remaining, wait):
            response = await schedule(self.make_request(False))
            self.assertIn("no-store", response.headers["cache-control"])
            data = json.loads(response.body)
            self.assertEqual((data["remaining"], data["wait_seconds"]), (remaining, wait))
            return data["recent"]

        with patch.object(proactive_store, "_now") as clock:
            clock.return_value = start
            self.assertEqual(await check(3, 0), [])
            for i, character in enumerate(writers[:3]):
                clock.return_value = start + timedelta(minutes=30 * i)
                self.assertEqual((await (await self.letter(character))[1])["status"], "completed")
                recent = await check(2 - i, 1800 if i < 2 else 3600)
                self.assertEqual(recent[0], character.character_id)
                if i < 2:
                    clock.return_value += timedelta(minutes=29, seconds=59)
                    await check(2 - i, 1)
                    self.assertEqual(await self.refuse_letter("letter_already_sent", character), 409)
                    self.assertEqual(await self.refuse_letter("letter_cooldown", writers[i + 1]), 429)
            clock.return_value = start + timedelta(hours=2, seconds=-1)
            await check(0, 1)
            self.assertEqual(await self.refuse_letter("letter_visit_limit", writers[3]), 429)
            self.assertEqual(self.provider.await_count, 3)
            self.assertEqual(self.store.letter_schedule("another-subject")["remaining"], 3)
            clock.return_value += timedelta(seconds=1)
            self.assertNotIn(writers[0].character_id, await check(1, 0))
            await self.refuse_letter("letter_already_sent", writers[1])
            self.assertEqual((await (await self.letter(writers[0]))[1])["status"], "completed")
            await check(0, 1800)
            self.assertEqual(self.provider.await_count, 4)

    async def test_letters_give_way_to_conversations(self):
        gate = self.legacy.gate
        await gate.acquire()
        await gate.acquire()
        _payload, sending = await self.letter()
        with self.assertRaises(GenerationBusy):
            await sending
        self.assertEqual(self.quota(), 0)
        gate.release()
        started, finish = asyncio.Event(), asyncio.Event()

        async def slow(*_args, **_kwargs):
            if not started.is_set():
                started.set()
                await finish.wait()
            return "雪停了，要不要聊聊？", {"total_tokens": 9}

        self.provider.side_effect = slow
        _payload, sending = await self.letter()
        writing = asyncio.create_task(sending)
        await started.wait()
        self.assertNotIn(self.scene.subject, self.app.state.active_subject_requests)  # the visitor can talk meanwhile
        gate.release()
        await self.refuse_letter("letter_in_progress", MVP_CHARACTERS[2])
        finish.set()
        self.assertEqual((await writing)["status"], "completed")
        self.assertEqual(gate.snapshot()["active"], 0)
        self.assertEqual(self.provider.await_count, 1)

    async def test_letters_need_their_own_notice_and_can_be_turned_off(self):
        await self.refuse_letter("invalid_proactive_authorization", consent_token=self.consent["consent_token"])
        prefer = self.routes["/public/v2/proactive/preference"]
        await prefer(self.request, ProactivePreferenceRequest(channel="letter", enabled=False))
        self.assertEqual(await self.refuse_letter("proactive_messages_disabled"), 403)
        self.assertEqual((await self.endpoint(self.request, self.payload))["status"], "completed")
        await prefer(self.request, ProactivePreferenceRequest(channel="single", enabled=False))
        with self.assertRaises(HTTPException):  # nothing left to agree to
            await self.letter()
        await prefer(self.request, ProactivePreferenceRequest(channel="letter", enabled=True))
        self.assertEqual((await (await self.letter())[1])["status"], "completed")
        self.assertEqual(proactive_config(self.settings)["letters"], {"enabled": True, "notice_version": "proactive-cost-3",
                                                                      "max_per_visit": 3, "hours_between_visits": 2, "minimum_gap_minutes": 30})
        self.assertFalse(proactive_config(replace(self.settings, proactive_messages_enabled=False))["letters"]["enabled"])

    async def test_a_letter_fits_the_hour_of_the_visitor_not_of_the_server(self):
        for character, hour, word in zip(MVP_CHARACTERS[1:4], (6, 15, 0), ("清晨", "午后", "深夜")):
            offset = (6, 15, 0).index(hour) * 30
            with patch("backend.snow_app.proactive_store._now", return_value=datetime.now(UTC) + timedelta(minutes=offset)):
                await (await self.letter(character, local_hour=hour))[1]
            self.assertIn(f"现在是{word}", self.provider.await_args.kwargs["user_prompt"])
        for wrong in (24, -1, "8", True):
            with self.assertRaises(ValueError):
                await self.letter(local_hour=wrong)

    async def test_nobody_writes_at_the_wrong_moment_or_for_someone_else(self):
        world = verify_state(self.settings, self.accepted["state_package"])
        other = self.scene.other.character_id
        together = {**world, "analyst_location": world["presence"][other]["location"]}
        yesterday = {**world, "schedule_date": "2026-01-01"}
        stranger = {**world, "subject_binding": "somebody-else"}
        absent = {**world, "presence": {key: value for key, value in world["presence"].items() if key != other}}
        for state in (together, yesterday, stranger, absent):
            await self.refuse_letter("invalid_proactive_authorization", state_package=sign_state(self.settings, state))
        await self.refuse_letter("invalid_proactive_authorization", state_package="forged." + self.accepted["state_package"])
        await self.refuse_letter("invalid_proactive_authorization", self.scene.character)  # she is already waiting at the park
        self.provider.assert_not_awaited()
        self.assertEqual(self.quota(), 0)

    async def assert_code(self, code, payload=None, request=None):
        with self.assertRaises(HTTPException) as error:
            await self.endpoint(request or self.request, payload or self.payload)
        self.assertEqual(error.exception.detail["code"], code)

    async def test_success_is_one_call_only_character_text_real_usage_and_exact_replay(self):
        before = (self.payload.state_package, self.payload.session_context_package)
        first = await self.endpoint(self.request, self.payload)
        self.assertEqual(first["status"], "completed")
        self.assertEqual(first["source"], "proactive_reminder")
        self.assertEqual(first["usage"], {"provider_calls": 1, "prompt_tokens": None,
                                         "completion_tokens": None, "total_tokens": 12, "input_tokens": None, "output_tokens": None,
                                         "provider": self.payload.provider, "model": self.payload.model, "kind": "proactive"})
        self.assertTrue(all(block["type"] == "message" for block in first["content_blocks"]))
        self.assertNotIn("state_package", first)
        self.assertNotIn("session_context_package", first)
        self.assertEqual(before, (self.payload.state_package, self.payload.session_context_package))
        for recovery in (False, True):
            replay = await self.endpoint(self.make_request(recovery),
                self.payload.model_copy(update={"credential": "", "consent_token": ""}))
            self.assertTrue(replay["idempotent_replay"])
            self.assertEqual(replay["content_blocks"], first["content_blocks"])
        self.assertEqual(self.provider.await_count, 1)
        self.assertEqual(self.quota(), 1)
        call = self.provider.call_args
        self.assertEqual(call.kwargs["max_tokens"], 400)
        self.assertIn("系统提醒事件", call.kwargs["user_prompt"])

    async def test_foreground_look_binds_to_each_approved_character_and_recovery(self):
        from backend.snow_app.wardrobe_release import UnknownLook
        from tests.worn_look_fixtures import selections
        self.assertNotIn("look_id", self.payload.model_dump())
        self.app.state.wardrobe = selections(self.payload.character_id, self.scene.other.character_id)
        with self.assertRaises(UnknownLook):
            await self.endpoint(self.request, self.payload.model_copy(update={"look_id": "look-test-1"}))
        self.assertEqual(self.quota(), 0)
        reminder = self.payload.model_copy(update={"look_id": "look-test-0"})
        self.assertNotEqual(request_hash(reminder), request_hash(self.payload))
        await self.endpoint(self.request, reminder)
        self.assertIn("合成时装0", self.provider.call_args.kwargs["system_prompt"])
        self.assertNotIn("合成时装1", self.provider.call_args.kwargs["system_prompt"])
        letter, sending = await self.letter(look_id="look-test-1")
        await sending
        self.assertIn("合成时装1", self.provider.call_args.kwargs["system_prompt"])
        self.assertNotIn("合成时装0", self.provider.call_args.kwargs["system_prompt"])
        self.app.state.wardrobe = None
        for route, body in [(self.endpoint, reminder), (self.routes["/public/v2/letters"], letter)]:
            replay = await route(self.make_request(True), body)
            self.assertTrue(replay["idempotent_replay"])
            with self.assertRaises(HTTPException) as caught:
                await route(self.make_request(True), body.model_copy(update={"look_id": None}))
            self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual(self.provider.await_count, 2)

    async def test_phone_letters_cannot_use_the_foreground_look(self):
        from tests.worn_look_fixtures import selections
        self.app.state.wardrobe = selections(self.scene.other.character_id)
        payload, sending = await self.letter(look_id="look-test-0", consent_token=f"phl1.{uuid4()}")
        with self.assertRaises(HTTPException) as caught:
            await sending
        self.assertEqual(caught.exception.detail["code"], "invalid_look")
        phone = self.make_request()
        phone.scope["headers"] = [(b"x-snow-phone-letters", b"1")]
        with self.assertRaises(HTTPException) as caught:
            await self.routes["/public/v2/letters"](phone, payload.model_copy(update={"consent_token": "synthetic"}))
        self.assertEqual(caught.exception.detail["code"], "invalid_look")
        self.provider.assert_not_awaited()
        self.assertEqual(self.quota(), 0)

    async def test_prompt_carries_her_own_facts_and_the_date(self):
        service = self.app.state.proactive_message_service
        pending = service.prepare(self.payload, self.scene.subject)
        await service.generate(self.payload, service.reminder_brief(self.payload, pending), Mock(), "synthetic",
            on_publication=Mock())
        prompt = self.provider.call_args.kwargs["system_prompt"]
        self.assertIn("生日：", prompt)
        from backend.snow_app.public_knowledge import CharacterIdentityCatalog
        own = CharacterIdentityCatalog().card(self.payload.character_id)
        self.assertIn(own["self_description"].rstrip("。"), prompt)
        self.assertRegex(prompt, r"\d{4}年\d{1,2}月\d{1,2}日星期")

    async def test_prompt_shares_main_dialogue_addresses_for_every_formal_character(self):
        expected = self.legacy.mvp.public_knowledge.preferred_addresses()
        self.assertEqual(expected["ca0144ccd81b"], "亲爱的")
        self.assertGreater(len(set(expected.values())), 1)
        self.legacy.mvp._dialogue_profiles.return_value = {
            cid: {"address_terms": [{"term": "分析员", "support_level": "observed"}]}
            for cid in expected
        }
        # A long persona must not truncate the higher-priority address.
        self.legacy.repository.get_persona.return_value = {"review_status": "verified", "summary": "合成资料" * 1200}
        service = self.app.state.proactive_message_service
        pending = service.prepare(self.payload, self.scene.subject)
        for character in MVP_CHARACTERS:
            if character.character_id not in expected:
                continue
            with self.subTest(character_id=character.character_id):
                self.provider.reset_mock()
                publication = Mock()
                await service.generate(self.payload.model_copy(update={"character_id": character.character_id}),
                    service.reminder_brief(self.payload, pending), Mock(), "synthetic", on_publication=publication)
                prompt = self.provider.call_args.kwargs["system_prompt"]
                reference = json.loads(prompt.split("以下已审阅资料仅供语气参考：", 1)[1].split("\n", 1)[0])
                main_address = MVPService._relationship_address_memory({
                    "character": character, "relationship_background": {"status": "explicit"},
                })["preferred_address"]
                self.assertEqual(reference["preferred_address"], main_address)
                self.assertEqual(reference["preferred_address"], expected[character.character_id])
                self.assertEqual(reference["address_terms"][0]["term"], "分析员")
                self.assertIn("称呼他时用你平时的称呼", prompt)
                self.assertIn("直接称呼只用该称呼", prompt)
                self.assertIn("第三人称身份说明", prompt)
                self.assertNotIn("发给分析员", prompt)
                self.assertNotIn("代写分析员台词", prompt)
                self.assertNotIn("分析员已到场", prompt)
                self.assertEqual(self.provider.await_count, 1)
                publication.assert_called_once_with()
        self.assertEqual(self.quota(), 0)
        self.legacy.repository.documents.assert_not_called()

    async def test_reviewed_address_survives_unverified_persona(self):
        self.legacy.repository.get_persona.return_value = {
            "review_status": "pending", "speaking_style": "synthetic-unreviewed-address",
        }
        result = await self.endpoint(self.request, self.payload)
        self.assertEqual(result["status"], "completed")
        prompt = self.provider.call_args.kwargs["system_prompt"]
        reference = json.loads(prompt.split("以下已审阅资料仅供语气参考：", 1)[1].split("\n", 1)[0])
        expected = self.legacy.mvp.public_knowledge.preferred_addresses().get(self.payload.character_id)
        self.assertEqual(reference["preferred_address"], expected)
        self.assertNotIn("synthetic-unreviewed-address", prompt)
        self.assertEqual(self.provider.await_count, 1)
        self.assertEqual(self.quota(), 1)

    async def test_other_character_uses_main_profile_terms_without_inventing_intimacy(self):
        known = self.legacy.mvp.public_knowledge.preferred_addresses()
        character = next(item for item in MVP_CHARACTERS if item.character_id not in known)
        terms = [{"term": "队长", "support_level": "observed", "evidence_document_ids": ["synthetic-address-source"]}]
        self.legacy.mvp._dialogue_profiles.return_value = {character.character_id: {"address_terms": terms}}
        service = self.app.state.proactive_message_service
        pending = service.prepare(self.payload, self.scene.subject)
        await service.generate(self.payload.model_copy(update={"character_id": character.character_id}),
            service.reminder_brief(self.payload, pending), Mock(), "synthetic", on_publication=Mock())
        prompt = self.provider.call_args.kwargs["system_prompt"]
        reference = json.loads(prompt.split("以下已审阅资料仅供语气参考：", 1)[1].split("\n", 1)[0])
        self.assertIsNone(reference["preferred_address"])
        main_profile = MVPService._dialogue_profile_prompt_context({"address_terms": terms})
        self.assertEqual(reference["address_terms"], main_profile["address_terms"])
        self.assertNotIn("亲爱的", prompt)
        self.assertNotIn("发给分析员", prompt)
        self.assertEqual(self.provider.await_count, 1)

    async def test_missing_recovery_is_read_only_and_default_is_off(self):
        self.assertFalse(proactive_config(replace(self.settings, proactive_messages_enabled=False))["enabled"])
        with patch.object(self.store, "claim_proactive", wraps=self.store.claim_proactive) as claim:
            await self.assert_code("request_result_unavailable", request=self.make_request(True))
            claim.assert_not_called()
        self.provider.assert_not_awaited()
        self.assertEqual(self.quota(), 0)

    async def advanced_other_character_world(self):
        envelope = self.scene.request("我们继续聊。", character_id=self.scene.other.character_id,
            state_package=self.accepted["state_package"])
        with patch("backend.snow_app.public_main.open_byok_credential", return_value={"api_key": "synthetic"}):
            stream = await self.routes["/public/v2/chat/stream"](self.request, envelope)
            async for _chunk in stream.body_iterator:
                pass
        saved = await self.app.state.async_store.call("request_result", str(envelope.chat.request_id), self.scene.subject)
        self.assertTrue(saved)
        before = verify_state(self.settings, self.payload.state_package)
        after = verify_state(self.settings, saved["state_package"])
        self.assertGreater(after["revision"], before["revision"])
        self.assertEqual(after["pending_rendezvous"][self.payload.character_id],
                         before["pending_rendezvous"][self.payload.character_id])
        return self.payload.model_copy(update={"state_package": saved["state_package"]})

    async def test_other_character_world_progress_preserves_original_waiting_context(self):
        payload = await self.advanced_other_character_world()
        self.assertEqual(payload.session_context_package, self.payload.session_context_package)
        result = await self.endpoint(self.request, payload)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(self.provider.await_count, 1)
        self.assertEqual(self.quota(), 1)

    async def test_future_context_world_revision_is_rejected_before_payment(self):
        context = self.scene.context(self.accepted)
        context.scene_overlay.world_revision += 1
        payload = self.payload.model_copy(update={"session_context_package": sign_session_context(self.settings, context)})
        await self.assert_code("invalid_proactive_authorization", payload)
        self.provider.assert_not_awaited()
        self.assertEqual(self.quota(), 0)

    async def test_cancelled_authority_still_rejects_older_context_with_newer_world(self):
        payload = await self.advanced_other_character_world()
        cancel = SceneActionRequest(request_id=uuid4(), character_id=payload.character_id,
            segment_id=payload.segment_id, action="cancel_rendezvous", rendezvous_id=payload.rendezvous_id,
            state_package=payload.state_package, session_context_package=payload.session_context_package)
        await self.routes["/public/v2/scene/action"](self.request, cancel)
        await self.assert_code("rendezvous_not_active", payload)
        self.provider.assert_not_awaited()
        self.assertEqual(self.quota(), 0)

    async def test_switch_off_blocks_new_admission_but_exact_recovery_survives(self):
        disabled = {"enabled": False}
        with patch("backend.snow_app.proactive_message.proactive_config", return_value=disabled):
            await self.assert_code("proactive_messages_disabled")
            with self.assertRaises(HTTPException) as error:
                await self.routes["/public/v2/rendezvous/consent"](self.request, self.consent_payload)
            self.assertEqual(error.exception.detail["code"], "proactive_messages_disabled")
        self.provider.assert_not_awaited()
        first = await self.endpoint(self.request, self.payload)
        with patch("backend.snow_app.proactive_message.proactive_config", return_value=disabled):
            replay = await self.endpoint(self.make_request(True), self.payload.model_copy(update={"credential": "", "consent_token": ""}))
        self.assertEqual(replay["content_blocks"], first["content_blocks"])
        self.assertEqual(self.provider.await_count, 1)

    async def test_old_signed_consent_cannot_generate_after_settings_opt_out(self):
        set_preference = self.routes["/public/v2/proactive/preference"]
        self.assertTrue(proactive_config(self.settings)["default_enabled"])
        await set_preference(self.request, ProactivePreferenceRequest(channel="single", enabled=False))
        await self.assert_code("proactive_messages_disabled")
        self.assertEqual(self.quota(), 0)
        self.provider.assert_not_awaited()
        self.assertTrue(self.store.proactive_allowed(self.scene.subject, "group"))
        await set_preference(self.request, ProactivePreferenceRequest(channel="single", enabled=True))
        self.assertEqual((await self.endpoint(self.request, self.payload))["status"], "completed")

    async def test_consent_duration_maps_to_hours_capped_by_credential_and_matches_byok(self):
        from backend.snow_app import proactive_message as proactive
        from backend.snow_app.public_security import BYOK_RETENTION_HOURS
        # Keeping a credential for a month must not extend consent to automatic calls.
        self.assertEqual(proactive.DURATION_HOURS, {k: h for k, h in BYOK_RETENTION_HOURS.items() if h <= 168})
        self.assertEqual(BYOK_RETENTION_HOURS["30d"], 720)
        route = self.routes["/public/v2/rendezvous/consent"]
        far = int((datetime.now(UTC) + timedelta(days=30)).timestamp())
        with patch("backend.snow_app.public_main.open_byok_credential",
                   return_value={"api_key": "synthetic", "exp": far}):
            for duration, hours in proactive.DURATION_HOURS.items():
                payload = self.consent_payload.model_copy(update={"duration": duration})
                issued = await route(self.request, payload)
                self.assertEqual(issued["notice_version"], "proactive-cost-2")
                self.assertEqual(issued["duration"], duration)
                raw = proactive._verify(self.settings, issued["consent_token"], proactive._CONSENT_DOMAIN, 2048)
                remaining = raw["expires_at"] - raw["issued_at"]
                self.assertEqual(remaining, hours * 3600)
        # A short credential life clamps every duration down to the credential exp.
        soon = int((datetime.now(UTC) + timedelta(hours=1)).timestamp())
        with patch("backend.snow_app.public_main.open_byok_credential",
                   return_value={"api_key": "synthetic", "exp": soon}):
            issued = await route(self.request, self.consent_payload.model_copy(update={"duration": "7d"}))
            raw = proactive._verify(self.settings, issued["consent_token"], proactive._CONSENT_DOMAIN, 2048)
            self.assertEqual(raw["expires_at"], soon)
        self.provider.assert_not_awaited()

    async def test_old_notice_version_consent_request_is_rejected(self):
        with self.assertRaises(Exception):
            ProactiveConsentRequest(provider="openai", model="synthetic",
                credential="synthetic-credential-value", model_session_id=self.model_session,
                notice_version="proactive-cost-1", accepted_cost_notice=True)

    async def test_local_consent_requires_a_challenge_and_a_real_account_gate(self):
        # The full flow runs with a real sign-in and ASGI routes in test_android_letters.
        local = {**self.consent_payload.model_dump(), "notice_version": "phone-local-cost-1",
                 "duration": "30d", "local_nonce": "synthetic-nonce"}
        for invalid in ({"notice_version": "proactive-cost-2"}, {"notice_version": "proactive-cost-3"},
                        {"duration": "tab"}, {"local_nonce": None}, {"local_nonce": ""},
                        {"notice_version": "proactive-cost-3", "duration": "7d"}):
            with self.assertRaises(ValueError):
                ProactiveConsentRequest.model_validate({**local, **invalid})
        issue = self.routes["/public/v2/rendezvous/consent"]
        for request in (self.request, self.make_request(account=Mock(session_id=uuid4()))):
            with self.assertRaises(HTTPException):
                await issue(request, ProactiveConsentRequest.model_validate(local))
        self.provider.assert_not_awaited()

    async def test_expired_consent_and_yesterday_package_are_not_paid(self):
        from backend.snow_app import proactive_message as proactive
        raw = proactive._verify(self.settings, self.payload.consent_token, proactive._CONSENT_DOMAIN, 2048)
        raw["expires_at"] = int(datetime.now(UTC).timestamp()) - 1
        expired = proactive._sign(self.settings, raw, proactive._CONSENT_DOMAIN, 2048)
        await self.assert_code("invalid_proactive_authorization", self.payload.model_copy(update={"consent_token": expired}))
        with patch("backend.snow_app.proactive_message._day", return_value="1900-01-01"):
            await self.assert_code("invalid_proactive_authorization")
        with self.assertRaises(HTTPException) as error:
            await self.routes["/public/v2/rendezvous/consent"](self.request,
                self.consent_payload.model_copy(update={"accepted_cost_notice": False}))
        self.assertEqual(error.exception.detail["code"], "proactive_cost_notice_required")
        self.provider.assert_not_awaited()
        self.assertEqual(self.quota(), 0)

    async def test_queue_crossing_midnight_revalidates_before_occupying_allowance(self):
        with patch("backend.snow_app.proactive_message._day", side_effect=[self.scene.day, "1900-01-01"]):
            await self.assert_code("invalid_proactive_authorization")
        self.provider.assert_not_awaited()
        self.assertEqual(self.quota(), 0)
        self.assertEqual(self.legacy.gate.semaphore._value, 4)

    async def test_local_preparation_failure_does_not_invent_a_provider_call(self):
        self.legacy.repository.get_persona.side_effect = RuntimeError("synthetic local preparation error")
        first = await self.endpoint(self.request, self.payload)
        self.assertEqual(first["status"], "failed")
        self.assertFalse(first["model_called"])
        self.assertEqual(first["usage"]["provider_calls"], 0)
        self.assertEqual(first["usage"]["total_tokens"], None)
        self.provider.assert_not_awaited()

    async def test_signed_but_unregistered_legacy_pending_does_not_become_authority(self):
        envelope = self.scene.request("一起去公园吧。")
        accepted = await self.scene.service.chat(envelope, self.scene.subject, None, "synthetic", gate_reserved=True)
        await self.assert_code("rendezvous_not_active", self.message_payload(accepted))
        self.provider.assert_not_awaited()

    async def test_replacement_rendezvous_closes_prior_even_from_an_older_signed_branch(self):
        accepted, _ = await self.new_rendezvous()
        self.assertNotEqual(self.message_payload(accepted).rendezvous_id, self.payload.rendezvous_id)
        await self.assert_code("rendezvous_not_active")
        self.provider.assert_not_awaited()

    async def test_legacy_join_also_closes_authority_for_v2_proactive_requests(self):
        transition = PresenceTransitionRequest(request_id=uuid4(), character_id=self.payload.character_id,
            target_channel="in_person", action="join_character", state_package=self.payload.state_package)
        await self.routes["/public/v1/presence/transition"](self.request, transition)
        await self.assert_code("rendezvous_not_active")
        self.provider.assert_not_awaited()

    async def test_real_chat_commit_registers_then_replay_cannot_reopen_cancelled_authority(self):
        envelope = self.scene.request("一起去公园吧。")
        with patch("backend.snow_app.public_main.open_byok_credential", return_value={"api_key": "synthetic"}):
            stream = await self.routes["/public/v2/chat/stream"](self.request, envelope)
            chunks = [chunk async for chunk in stream.body_iterator]
            saved = await self.app.state.async_store.call("request_result", str(envelope.chat.request_id), self.scene.subject)
            self.assertTrue(saved)
            payload = self.message_payload(saved)
            with self.store.engine.connect() as connection:
                row = connection.execute(text("SELECT closed FROM public_rendezvous_authority WHERE rendezvous_id=:rid"),
                    {"rid": payload.rendezvous_id}).scalar_one()
                self.assertEqual(row, 0)
            cancel = SceneActionRequest(request_id=uuid4(), character_id=payload.character_id,
                segment_id=payload.segment_id, action="cancel_rendezvous", rendezvous_id=payload.rendezvous_id,
                state_package=payload.state_package, session_context_package=payload.session_context_package)
            await self.routes["/public/v2/scene/action"](self.request, cancel)
            replay = await self.routes["/public/v2/chat/stream"](self.request, envelope)
            chunks.extend([chunk async for chunk in replay.body_iterator])
        self.assertNotIn("_proactive_authority_change", "".join(chunks))
        await self.assert_code("rendezvous_not_active", payload)
        self.provider.assert_not_awaited()

    async def test_http_contract_origin_cookie_consent_message_and_read_only_recovery(self):
        from backend.snow_app.public_main import _anonymous_cookie_name
        from backend.snow_app.public_security import new_anonymous_id, subject_hash
        anonymous = new_anonymous_id()
        self.scene.subject = subject_hash(anonymous)
        self.scene.daily["subject_binding"] = self.scene.subject
        self.request = self.make_request()
        accepted, _ = await self.new_rendezvous()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://testserver") as client:
            client.cookies.set(_anonymous_cookie_name(self.settings), anonymous)
            headers = {"Origin": "http://testserver"}
            consent = await client.post("/public/v2/rendezvous/consent", headers=headers,
                json=self.consent_payload.model_dump(mode="json"))
            self.assertEqual(consent.status_code, 200)
            payload = self.message_payload(accepted).model_dump(mode="json")
            payload["consent_token"] = consent.json()["consent_token"]
            denied = await client.post("/public/v2/rendezvous/message", headers={"Origin": "https://synthetic-invalid.example"}, json=payload)
            self.assertEqual(denied.status_code, 403)
            self.provider.assert_not_awaited()
            generated = await client.post("/public/v2/rendezvous/message", headers=headers, json=payload)
            self.assertEqual(generated.status_code, 200)
            self.assertEqual(generated.json()["status"], "completed")
            payload.update(credential="", consent_token="")
            recovered = await client.post("/public/v2/rendezvous/message",
                headers={**headers, "X-Snow-Recovery-Only": "1"}, json=payload)
            self.assertEqual(recovered.status_code, 200)
            self.assertTrue(recovered.json()["idempotent_replay"])
            self.assertEqual(recovered.json()["content_blocks"], generated.json()["content_blocks"])
        self.assertEqual(self.provider.await_count, 1)

    async def test_consent_bound_to_model_session_credential_subject_and_packages(self):
        for changes in ({"model": "other"}, {"model_session_id": uuid4()},
                        {"credential": "different-credential-value"}, {"consent_token": self.consent["consent_token"] + "x"},
                        {"segment_id": uuid4()}, {"rendezvous_id": "not-the-rendezvous"}):
            with self.subTest(changes=list(changes)):
                await self.assert_code("invalid_proactive_authorization", self.payload.model_copy(update=changes))
        await self.assert_code("invalid_proactive_authorization", request=self.make_request(subject_hash="other-subject"))
        self.provider.assert_not_awaited()
        self.assertEqual(self.quota(), 0)

    async def test_same_request_changed_body_conflicts_even_in_recovery(self):
        await self.endpoint(self.request, self.payload)
        await self.assert_code("request_id_conflict", self.payload.model_copy(update={"model": "other"}), self.make_request(True))
        self.assertEqual(self.provider.await_count, 1)

    async def test_every_rendezvous_one_and_day_three(self):
        await self.endpoint(self.request, self.payload)
        await self.assert_code("rendezvous_already_used", self.payload.model_copy(update={"request_id": uuid4()}))
        for index in range(3):
            accepted, _ = await self.new_rendezvous()
            payload = self.message_payload(accepted)
            if index < 2:
                self.assertEqual((await self.endpoint(self.request, payload))["status"], "completed")
            else:
                await self.assert_code("proactive_daily_limit", payload)
        self.assertEqual(self.quota(), 3)
        self.assertEqual(self.provider.await_count, 3)

    async def test_cancel_and_join_tombstones_reject_old_signed_package(self):
        for action in ("cancel_rendezvous", "join_rendezvous"):
            accepted, _ = await self.new_rendezvous()
            payload = self.message_payload(accepted)
            envelope = SceneActionRequest(request_id=uuid4(), character_id=payload.character_id,
                segment_id=payload.segment_id, action=action, rendezvous_id=payload.rendezvous_id,
                state_package=payload.state_package, session_context_package=payload.session_context_package)
            await self.routes["/public/v2/scene/action"](self.request, envelope)
            await self.assert_code("rendezvous_not_active", payload)
        self.provider.assert_not_awaited()

    async def test_unknown_provider_outcome_keeps_quota_never_retries(self):
        self.provider.side_effect = TimeoutError("synthetic timeout after publication")
        first = await self.endpoint(self.request, self.payload)
        self.assertEqual(first["status"], "unknown")
        self.assertEqual(first["content_blocks"], [])
        replay = await self.endpoint(self.make_request(True), self.payload)
        self.assertEqual(replay["status"], "unknown")
        await self.assert_code("rendezvous_already_used", self.payload.model_copy(update={"request_id": uuid4()}))
        self.assertEqual(self.quota(), 1)
        self.assertEqual(self.provider.await_count, 1)

    async def test_subscription_result_unknown_is_terminal_and_preserves_allowance(self):
        self.provider.side_effect = SubscriptionError("subscription_result_unknown", submitted=True)
        first = await self.endpoint(self.request, self.payload)
        self.assertEqual(first["terminal_error"], "subscription_result_unknown")
        self.assertEqual(first["status"], "unknown")
        await self.endpoint(self.make_request(True), self.payload)
        self.assertEqual(self.quota(), 1)
        self.assertEqual(self.provider.await_count, 1)

    async def test_expired_short_result_never_resurrects_paid_attempt(self):
        await self.endpoint(self.request, self.payload)
        with self.store.begin() as connection:
            connection.execute(text("UPDATE public_request_cache SET expires_at=:past WHERE request_id=:id"),
                {"past": datetime.now(UTC) - timedelta(seconds=1), "id": "proactive:" + str(self.payload.request_id)})
        self.store.cleanup()
        recovered = await self.endpoint(self.make_request(True), self.payload)
        self.assertEqual(recovered["status"], "unknown")
        self.assertEqual(recovered["terminal_error"], "proactive_result_unavailable")
        self.assertIsNone(recovered["usage"]["provider_calls"])
        self.assertIsNone(recovered["model_called"])
        await self.endpoint(self.request, self.payload)
        self.assertEqual(self.provider.await_count, 1)
        self.assertEqual(self.quota(), 1)

    async def test_expired_zero_call_result_never_invents_a_paid_call(self):
        self.provider.side_effect = SubscriptionError("subscription_preflight_failed", submitted=False)
        first = await self.endpoint(self.request, self.payload)
        self.assertEqual(first["status"], "failed")
        self.assertEqual(first["usage"]["provider_calls"], 0)
        self.assertFalse(first["model_called"])
        with self.store.begin() as connection:
            connection.execute(text("UPDATE public_request_cache SET expires_at=:past WHERE request_id=:id"),
                {"past": datetime.now(UTC) - timedelta(seconds=1), "id": "proactive:" + str(self.payload.request_id)})
        self.store.cleanup()
        recovered = await self.endpoint(self.make_request(True), self.payload)
        self.assertEqual(recovered["status"], "unknown")
        self.assertIsNone(recovered["usage"]["provider_calls"])
        self.assertIsNone(recovered["model_called"])
        self.assertTrue(all(recovered["usage"][key] is None for key in (
            "provider_calls", "input_tokens", "output_tokens", "total_tokens", "prompt_tokens", "completion_tokens")))
        self.assertEqual(self.provider.await_count, 1)
        self.assertEqual(self.quota(), 1)

    async def test_lost_worker_without_dispatch_does_not_invent_usage(self):
        await self.app.state.async_store.call("claim_proactive", "proactive:" + str(self.payload.request_id),
            self.scene.subject, request_hash(self.payload), day=self.scene.day,
            rendezvous_id=self.payload.rendezvous_id, character_id=self.payload.character_id,
            expires=datetime.now(UTC) + timedelta(days=3))
        with self.store.begin() as connection:
            connection.execute(text("UPDATE public_request_leases SET lease_expires_at=:past"),
                {"past": datetime.now(UTC) - timedelta(seconds=1)})
        recovered = await self.endpoint(self.make_request(True), self.payload)
        self.assertEqual(recovered["status"], "unknown")
        self.assertIsNone(recovered["usage"]["provider_calls"])
        self.assertIsNone(recovered["model_called"])
        self.provider.assert_not_awaited()
        self.assertEqual(self.quota(), 1)

    async def test_lost_commit_ack_recovers_original_result_without_overwrite(self):
        original = self.store.complete_proactive
        def lost_ack(*args, **kwargs):
            original(*args, **kwargs)
            raise PublicStoreUnavailable("synthetic lost commit acknowledgment")
        with patch.object(self.store, "complete_proactive", side_effect=lost_ack):
            first = await self.endpoint(self.request, self.payload)
        self.assertEqual(first["status"], "completed")
        self.assertTrue(first["content_blocks"])
        self.assertEqual(self.provider.await_count, 1)
        self.assertEqual(self.quota(), 1)

    async def test_write_outage_after_provider_keeps_ledger_for_lease_recovery(self):
        with patch.object(self.store, "complete_proactive", side_effect=PublicStoreUnavailable("synthetic outage")):
            first = await self.endpoint(self.request, self.payload)
        self.assertEqual(first["status"], "unknown")
        with self.store.begin() as connection:
            connection.execute(text("UPDATE public_request_leases SET lease_expires_at=:past"),
                {"past": datetime.now(UTC) - timedelta(seconds=1)})
        replay = await self.endpoint(self.make_request(True), self.payload)
        self.assertEqual(replay["status"], "unknown")
        self.assertEqual(self.quota(), 1)
        self.assertEqual(self.provider.await_count, 1)

    async def test_concurrent_duplicate_never_starts_second_provider(self):
        started, finish = asyncio.Event(), asyncio.Event()
        async def hold(*args, **kwargs):
            started.set()
            await finish.wait()
            return "合成提醒。", {}
        self.provider.side_effect = hold
        first = asyncio.create_task(self.endpoint(self.request, self.payload))
        await asyncio.wait_for(started.wait(), 2)
        try:
            await self.assert_code("request_in_progress")
        finally:
            finish.set()
        await first
        self.assertEqual(self.provider.await_count, 1)
        self.assertEqual(self.quota(), 1)

    async def test_holiday_theme_uses_local_quiet_hours_and_only_the_existing_letter(self):
        from backend.snow_app import speech_time
        from backend.snow_app.public_knowledge import CharacterIdentityCatalog

        service = self.app.state.proactive_message_service
        payload, pending = await self.letter()
        pending.close()
        token = speech_time.request_clock.set(speech_time.from_headers(
            {"X-Snow-Time-Zone": "America/New_York", "X-Snow-Quiet": "23:00-08:00"}))
        try:
            self.provider.return_value = ("想挑一对儿红纸灯笼。", {"total_tokens": 10})
            brief = ("主动来信", "一到两句", "合成场景")
            async def send(utc, day):
                with patch.object(speech_time, "utc_now", return_value=datetime.fromisoformat(utc)):
                    return await service.generate(payload, brief, Mock(), "synthetic", on_publication=Mock(),
                                                  first_letter_day=day)
            quiet = await send("2027-02-06T12:59:59Z", "2027-02-06")
            self.assertEqual(quiet["terminal_error"], "proactive_quiet")
            self.provider.assert_not_called()
            active = await send("2027-02-06T13:00:00Z", "2027-02-06")
            self.assertEqual(active["usage"]["provider_calls"], 1)
            self.assertEqual(self.provider.await_count, 1)
            self.assertIn("春节", self.provider.call_args.kwargs["system_prompt"])
            self.assertIn(CharacterIdentityCatalog().facts_text(payload.character_id),
                          self.provider.call_args.kwargs["system_prompt"])
            await send("2027-02-06T15:45:00Z", None)
            self.assertNotIn("春节", self.provider.call_args.kwargs["system_prompt"])
        finally:
            speech_time.request_clock.reset(token)
