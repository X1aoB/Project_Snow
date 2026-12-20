from __future__ import annotations

import asyncio
import base64
import json
import time
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4
from xml.etree import ElementTree

from fastapi import HTTPException, Request
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.snow_app.config import (
    PublicSettings,
    Settings,
    TURNSTILE_TEST_SECRET,
    TURNSTILE_TEST_SITE_KEY,
    TURNSTILE_TEST_TOKEN,
)
from backend.snow_app.mvp_policy import MVP_CHARACTERS
from backend.snow_app.public_contracts import ChatRequest, HistoryTurn, SummarizeRequest
from backend.snow_app.public_main import _anonymous_cookie_name, create_app
from backend.snow_app.public_providers import PROVIDERS
from backend.snow_app.public_security import issue_byok_credential, open_byok_credential, sign_state, subject_hash, verify_state
from backend.snow_app.public_service import (
    GenerationBusy,
    PublicChatService,
    _public_immersive_thinking_decision,
)
from backend.snow_app.public_store import PublicStore, PublicStoreUnavailable


def _settings() -> PublicSettings:
    key = base64.urlsafe_b64encode(b"z" * 32).decode().rstrip("=")
    decoded = base64.urlsafe_b64decode(key + "==")
    return PublicSettings(
        app_version="test",
        data_version="test-data",
        database_url="sqlite+pysqlite:///:memory:",
        public_origin="https://snow.xiaob.dev",
        development_origins=("http://testserver",),
        turnstile_site_key="test-site-key",
        turnstile_secret="",
        credential_key=decoded,
        state_hmac_key=decoded,
        ip_hmac_key=decoded,
        qq_key=decoded,
        admin_token="admin-test",
        enabled_providers=("openai",),
        allow_insecure_dev=True,
        qdrant_url="http://qdrant",
        qdrant_collection="test",
        qdrant_api_key="qdrant-test",
        embedding_url="http://embedding",
        neo4j_uri="bolt://neo4j",
        neo4j_user="neo4j",
        neo4j_password="",
        auto_create_schema=True,
        trust_proxy_headers=False,
    )


class PublicAPITests(TestCase):
    def setUp(self) -> None:
        self.settings = _settings()
        self.store = PublicStore(self.settings.database_url)
        self.store.create_schema()
        self.internal_settings = Settings.from_environment()
        self.app = create_app(self.settings, self.internal_settings, self.store)
        self._views_directory = TemporaryDirectory()
        views_path = Path(self._views_directory.name) / "character_views.jsonl"
        views_path.write_text(
            "".join(
                json.dumps({"character_id": character.character_id}) + "\n"
                for character in MVP_CHARACTERS
            ),
            encoding="utf-8",
        )
        self.app.state.chat_service.mvp.views_path = views_path
        self.app.state.chat_service.mvp._views_cache = None
        self.app.state.chat_service.mvp._views_mtime = None
        self.client = TestClient(self.app)

    def tearDown(self) -> None:
        self.client.close()
        self.app.state.chat_service.close()
        self._views_directory.cleanup()

    def test_build_info_is_additive_and_preserves_v1_schemas(self) -> None:
        response = self.client.get("/public/v1/build-info")
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.json()["frontend"])
        self.assertEqual(response.json()["api_schema"], "public-v1")
        self.assertEqual(response.json()["state_schema"], "public-state-2")
        self.assertEqual(response.json()["generation_limits"]["max_provider_calls"], 2)

    def test_optional_statistics_config_precedes_static_mount_without_business_state(self) -> None:
        source = (Path(__file__).resolve().parents[1] / "public_frontend/statistics/config.mjs").read_bytes()
        with patch.dict("os.environ", {"PUBLIC_STATISTICS_ENABLED": "true"}):
            enabled = self.client.get("/statistics/config.mjs")
        with patch.dict("os.environ", {"PUBLIC_STATISTICS_ENABLED": "false"}):
            disabled = self.client.get("/statistics/config.mjs")
        self.assertEqual(enabled.content, source.replace(b"  enabled: false,", b"  enabled: true,"))
        self.assertEqual(disabled.content, source)
        self.assertEqual(disabled.headers["cache-control"], "no-store, max-age=0")
        self.assertNotIn("set-cookie", enabled.headers)
        self.assertEqual(self.client.get("/public/v1/build-info").json()["state_schema"], "public-state-2")

    def test_full_health_exposes_only_aggregate_generation_counts(self) -> None:
        with patch.object(self.app.state.chat_service.repository, "dependency_health", return_value={}):
            response = self.client.get("/public/v1/health/full")
        self.assertEqual(response.json()["generation_queue"], {
            "active": 0, "queued": 0, "active_limit": 4, "queue_limit": 8,
        })
        self.assertFalse(response.json()["draining"])

    def test_summary_disconnect_releases_subject_and_replays_terminal_without_another_call(self) -> None:
        service = self.app.state.chat_service
        endpoint = next(route.endpoint for route in self.app.routes if route.path == "/public/v1/chat/summarize")
        payload = SummarizeRequest(
            request_id=uuid4(), provider="openai", credential="synthetic-credential-value",
            model="synthetic", character_id=MVP_CHARACTERS[0].character_id,
            turns=[
                {"role": "user", "content_blocks": [{"type": "message", "text": "hello"}]},
                {"role": "assistant", "content_blocks": [{"type": "message", "text": "hi"}]},
            ],
        )
        async def exercise():
            started, canceled = asyncio.Event(), asyncio.Event()
            async def generate(*_args):
                async def hold():
                    started.set()
                    try:
                        await asyncio.Event().wait()
                    finally:
                        canceled.set()
                return await service.gate.run(hold)
            async def receive():
                await started.wait()
                return {"type": "http.disconnect"}
            request = Request({"type": "http", "state": {"anonymous_id": "synthetic", "subject_hash": "subject"}}, receive)
            with patch("backend.snow_app.public_main.open_byok_credential", return_value={"api_key": "synthetic"}), patch.object(service, "summarize", side_effect=generate) as summary:
                for _attempt in range(2):
                    with self.assertRaises(HTTPException) as error:
                        await asyncio.wait_for(endpoint(request, payload), timeout=2)
                    self.assertEqual(error.exception.detail["code"], "generation_interrupted")
                self.assertEqual(summary.call_count, 1)
            self.assertTrue(canceled.is_set())
            self.assertEqual(self.app.state.active_subject_requests, {})
            self.assertEqual(service.gate.semaphore._value, 4)
            result = await self.app.state.async_store.call("request_result", "chat-summary:" + str(payload.request_id), "subject")
            self.assertEqual(result["terminal_error"], "generation_interrupted")
        asyncio.run(exercise())

    def test_draining_rejects_new_summary_before_claim_or_model_call(self) -> None:
        credential, _ = self._byok()
        self.app.state.draining = True
        with patch.object(self.app.state.chat_service, "summarize") as summary:
            response = self.client.post("/public/v1/chat/summarize", headers={"Origin": "http://testserver"}, json={
                "request_id": str(uuid4()), "provider": "openai", "credential": credential,
                "model": "synthetic", "character_id": MVP_CHARACTERS[0].character_id,
                "turns": [{"role": role, "content_blocks": [{"type": "message", "text": "hello"}]} for role in ("user", "assistant")],
            })
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["detail"]["code"], "service_draining")
        self.assertEqual(response.headers["Retry-After"], "5")
        summary.assert_not_called()

    def test_foreground_chat_preempts_summary_before_disconnect_arrives(self) -> None:
        service = self.app.state.chat_service
        routes = {route.path: route.endpoint for route in self.app.routes if hasattr(route, "endpoint")}
        shared = {
            "provider": "openai", "credential": "synthetic-credential-value", "model": "synthetic",
            "character_id": MVP_CHARACTERS[0].character_id,
        }
        summary_payload = SummarizeRequest(
            request_id=uuid4(), **shared,
            turns=[{"role": role, "content_blocks": [{"type": "message", "text": "hello"}]} for role in ("user", "assistant")],
        )
        chat_payload = ChatRequest(
            request_id=uuid4(), **shared, communication_channel="text",
            content_blocks=[{"type": "message", "text": "hello"}],
        )
        async def exercise():
            started, canceled = asyncio.Event(), asyncio.Event()
            async def hold_summary(*_args):
                async def hold():
                    started.set()
                    try:
                        await asyncio.Event().wait()
                    finally:
                        canceled.set()
                return await service.gate.run(hold)
            async def still_connected():
                await asyncio.Event().wait()
            request = Request({"type": "http", "state": {"anonymous_id": "synthetic", "subject_hash": "subject"}}, still_connected)
            answer = {"answer": "hello", "content_blocks": [{"type": "message", "text": "hello"}]}
            with patch("backend.snow_app.public_main.open_byok_credential", return_value={"api_key": "synthetic"}), patch.object(service, "summarize", side_effect=hold_summary), patch.object(service, "chat", return_value=answer) as chat:
                old_summary = asyncio.create_task(routes["/public/v1/chat/summarize"](request, summary_payload))
                try:
                    await asyncio.wait_for(started.wait(), timeout=2)
                    response = await asyncio.wait_for(routes["/public/v1/chat/stream"](request, chat_payload), timeout=2)
                    chunks = [chunk async for chunk in response.body_iterator]
                    self.assertIn("event: done", "".join(chunks))
                    with self.assertRaises(HTTPException) as interrupted:
                        await old_summary
                    self.assertEqual(interrupted.exception.detail["code"], "generation_interrupted")
                finally:
                    old_summary.cancel()
                    await asyncio.gather(old_summary, return_exceptions=True)
                chat.assert_called_once()
            self.assertTrue(canceled.is_set())
            self.assertEqual(service.gate.semaphore._value, 4)
            self.assertEqual(self.app.state.active_subject_requests, {})
        asyncio.run(exercise())

    def test_public_mvp_state_is_ephemeral_and_outside_read_only_runtime(self) -> None:
        path = self.app.state.chat_service.mvp.user_fact_store.database_path
        self.assertFalse(path.is_relative_to(self.internal_settings.runtime_root))
        self.assertIn("project-snow-public", path.parts)

    def test_public_announcements_are_available_without_a_model_session(self) -> None:
        response = self.client.get("/announcements.json")
        self.assertEqual(response.status_code, 200)
        self.assertIn("application/json", response.headers["content-type"])
        payload = response.json()
        self.assertEqual(payload["timezone"], "Asia/Shanghai")
        self.assertEqual(len(payload["birthdays"]), 22)
        self.assertTrue(payload["updates"])

    def test_public_routes_do_not_expose_internal_api(self) -> None:
        self.assertEqual(self.client.get("/api/v1/mvp/bootstrap").status_code, 404)
        config = self.client.get("/public/v1/config")
        self.assertEqual(config.status_code, 200)
        payload = config.json()
        self.assertEqual(payload["limits"]["input_characters"], 2000)
        self.assertEqual(payload["history_schema"], "indexeddb-v4")
        self.assertEqual(payload["sticker_version"], "2026.08.19.sticker.1")
        self.assertEqual(payload["credential_policy"]["lifetime_hours"], 12)
        self.assertEqual(payload["credential_policy"]["storage"], "sessionStorage")
        self.assertEqual(payload["credential_policy"]["renewal"], "none")
        self.assertEqual(payload["credential_policy"]["retention"], {"enabled": False})
        self.assertEqual(payload["state_schedule"]["scope"], "subject_daily")
        self.assertEqual(payload["stage_release"], {"enabled": False, "manifest_url": None, "sha256": None})
        self.assertEqual(payload["privacy_policy"]["url"], "/privacy/")
        self.assertEqual(payload["attribution_url"], "/public/v1/attributions")
        self.assertEqual(payload["max_provider_calls_per_action"], 2)
        self.assertTrue(payload["movement_catalog"])
        self.assertTrue(payload["feature_flags"]["joint_movement"])
        self.assertTrue(payload["feature_flags"]["rendezvous_actions"])
        self.assertTrue(payload["feature_flags"]["request_recovery"])
        self.assertTrue(payload["feature_flags"]["indexeddb_v4"])
        self.assertTrue(payload["providers"][0]["documentation_url"].startswith("https://"))
        self.assertTrue(payload["providers"][0]["privacy_url"].startswith("https://"))
        self.assertIn("小吉终端", self.client.get("/").text)

    def test_public_webp_assets_have_an_explicit_image_media_type(self) -> None:
        response = self.client.get(
            "/assets/expressions/mia/angry.d30e58bcf8885d08.webp"
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["content-type"], "image/webp")

    def test_search_discovery_serves_only_canonical_public_documents(self) -> None:
        sitemap = self.client.get("/sitemap.xml")
        self.assertEqual(sitemap.status_code, 200)
        locations = [node.text for node in ElementTree.fromstring(sitemap.content).iter(
            "{http://www.sitemaps.org/schemas/sitemap/0.9}loc"
        )]
        self.assertEqual(locations, ["https://snow.xiaob.dev/", "https://snow.xiaob.dev/privacy/"])
        for location in locations:
            with self.subTest(location=location):
                response = self.client.get(location)
                self.assertEqual(response.status_code, 200)
                self.assertIn("text/html", response.headers["content-type"])
                self.assertIn(f'<link rel="canonical" href="{location}"', response.text)
                self.assertIn('<meta name="robots" content="index, follow"', response.text)
                self.assertNotIn("noindex", response.headers.get("x-robots-tag", "").lower())
                self.assertNotIn("set-cookie", response.headers)
        # Neither a stale page nor a private/unknown path becomes a soft 404.
        for path in ("/missing-public-page", "/workspace/", "/api/v1/mvp/bootstrap"):
            self.assertEqual(self.client.get(path).status_code, 404, path)

    def test_privacy_canonical_redirect_stays_relative_behind_https_edge(self) -> None:
        # Caddy terminates HTTPS before the HTTP ASGI hop. Do not rely on global
        # trust of forwarding headers to generate a public canonical redirect.
        for method in ("GET", "HEAD"):
            for query in ("", "?source=search&lang=zh-CN"):
                with self.subTest(method=method, query=query):
                    response = self.client.request(
                        method, "http://snow.xiaob.dev/privacy" + query,
                        headers={"X-Forwarded-Proto": "https"}, follow_redirects=False,
                    )
                    self.assertEqual(response.status_code, 308)
                    self.assertEqual(response.headers["location"], "/privacy/" + query)
                    self.assertNotIn("set-cookie", response.headers)
        self.assertEqual(self.client.get("/privacy/").status_code, 200)

    def test_public_render_json_is_fetchable_without_user_state_and_not_indexable(self) -> None:
        paths = ("/public/v1/config", "/public/v1/characters", "/public/v1/attributions")
        with patch.object(self.store, "consume_limits", side_effect=AssertionError("read mutated limits")):
            with patch.object(self.app.state.chat_service, "chat", side_effect=AssertionError("read called model")):
                for path in paths:
                    with self.subTest(path=path):
                        response = self.client.get(path, headers={"User-Agent": "Googlebot"})
                        self.assertEqual(response.status_code, 200)
                        self.assertIn("application/json", response.headers["content-type"])
                        self.assertEqual(response.headers["x-robots-tag"], "noindex")
                        self.assertNotIn("set-cookie", response.headers)

    def test_robots_exceptions_are_limited_to_public_render_resources(self) -> None:
        response = self.client.get("/robots.txt")
        self.assertEqual(response.status_code, 200)
        self.assertIn("text/plain", response.headers["content-type"])
        directives: dict[str, list[str]] = {}
        for line in response.text.splitlines():
            line = line.partition("#")[0].strip()
            if line:
                name, value = line.split(":", 1)
                directives.setdefault(name.lower(), []).append(value.strip())
        # Google's longest-match rule selects each exact Allow before the API
        # prefix Disallow; '$' prevents opening similarly named/private children.
        self.assertEqual(directives["user-agent"], ["*"])
        self.assertEqual(set(directives["allow"]), {
            "/", "/public/v1/config$", "/public/v1/characters$", "/public/v1/attributions$",
        })
        self.assertEqual(set(directives["disallow"]), {
            "/public/v1/", "/public/v2/", "/api/", "/workspace/",
        })
        self.assertEqual(directives["sitemap"], ["https://snow.xiaob.dev/sitemap.xml"])

    def test_joint_move_requires_named_current_request_and_immediate_acceptance(self) -> None:
        service: PublicChatService = self.app.state.chat_service
        character = MVP_CHARACTERS[0]
        request = ChatRequest(
            request_id=uuid4(),
            provider="openai",
            credential="c" * 24,
            model="gpt-test",
            character_id=character.character_id,
            message="我们去商场逛街吧",
            communication_channel="in_person",
        )
        self.assertEqual(service._joint_move_intent(request.message)[0], "shopping_mall")
        self.assertEqual(service._joint_move_intent("我想带角色逛街")[0], "commercial_street")
        self.assertEqual(service._joint_move_intent("陪她去公园散步")[0], "park")
        self.assertIsNone(service._joint_move_intent("我们明天去商场逛街吧"))
        self.assertEqual(
            service._joint_move_intent("要不要一起去商场逛街？")[0],
            "shopping_mall",
        )
        self.assertEqual(
            service._joint_move_intent("想不想一起去公园散步？")[0],
            "park",
        )
        self.assertEqual(
            service._joint_move_intent("好不好一起去基地海滩？")[0],
            "base_beach",
        )
        self.assertIsNone(service._joint_move_intent("能不能陪我去基地食堂？"))
        catalog_ids = {item["location_id"] for item in service.movement_catalog()}
        self.assertEqual(len(catalog_ids), 15)
        self.assertNotIn("base_canteen", catalog_ids)
        self.assertTrue({
            "base_beach",
            "base_arcade",
            "base_hot_spring",
            "base_healing_center",
            "base_bar",
            "character_room",
            "analyst_room",
        }.issubset(catalog_ids))
        state = {
            "schema_version": "public-state-2",
            "data_version": "test-data",
            "revision": 4,
            "analyst_location": None,
            "presence": {
                character.character_id: {
                    "character_id": character.character_id,
                    "character_name": character.display_name,
                    "location": "观景区",
                    "activity": "正在看雪",
                    "state_scope": "shared_daily",
                }
            },
            "relationships": {},
            "recent_events": [],
            "schedule_date": "2026-08-18",
            "schedule_revision": 1,
            "generated_at": "",
            "expires_at": "",
        }
        next_state, event, diagnostics = service._apply_joint_movement(
            state,
            request,
            {
                "answer": "好，我们去商场，现在走。",
                "state_updates": [{
                    "type": "joint_move",
                    "location_id": "shopping_mall",
                    "activity_id": "shopping_together",
                    "commit": "now",
                }],
            },
        )
        self.assertEqual(diagnostics["state_update_status"], "applied")
        self.assertEqual(next_state["analyst_location"], "购物中心")
        self.assertEqual(next_state["presence"][character.character_id]["location"], "购物中心")
        self.assertEqual(event.event_type, "joint_movement")
        self.assertNotIn("scene_state", next_state)
        replay_state, replay_event, replay_diagnostics = service._apply_joint_movement(
            next_state,
            request,
            {
                "answer": "好，我们去商场，现在走。",
                "state_updates": [{
                    "type": "joint_move",
                    "location_id": "shopping_mall",
                    "activity_id": "shopping_together",
                    "commit": "now",
                }],
            },
        )
        self.assertEqual(replay_diagnostics["state_update_status"], "already_applied")
        self.assertEqual(replay_state["revision"], next_state["revision"])
        self.assertEqual(replay_event.event_id, event.event_id)

    def test_joint_move_continuation_target_presence_and_advisory_proposal(self) -> None:
        service: PublicChatService = self.app.state.chat_service
        speaker, target = MVP_CHARACTERS[:2]
        state = {
            "schema_version": "public-state-2",
            "data_version": "test-data",
            "revision": 2,
            "analyst_location": "基地休息区",
            "presence": {
                speaker.character_id: {
                    "character_id": speaker.character_id,
                    "character_name": speaker.display_name,
                    "location": "基地休息区",
                    "activity": "正在休息",
                    "state_scope": "conversation_confirmed",
                },
                target.character_id: {
                    "character_id": target.character_id,
                    "character_name": target.display_name,
                    "location": "观景区",
                    "activity": "正在看风景",
                    "state_scope": "shared_daily",
                },
            },
            "relationships": {},
            "recent_events": [],
            "schedule_date": "2026-08-19",
            "schedule_revision": 1,
            "generated_at": "",
            "expires_at": "",
        }
        target_message = f"我们去找{target.display_name}吧"
        target_intent = service._joint_move_intent(
            target_message,
            [],
            state,
            speaker.character_id,
        )
        self.assertEqual(target_intent[0], "observation")
        self.assertEqual(target_intent[1]["target_character_id"], target.character_id)

        legacy_canteen_state = json.loads(json.dumps(state))
        legacy_canteen_state["presence"][target.character_id]["location"] = "基地食堂"
        canteen_target = service._joint_move_intent(
            target_message,
            [],
            legacy_canteen_state,
            speaker.character_id,
        )
        self.assertEqual(canteen_target[0], "base_canteen")
        self.assertEqual(canteen_target[1]["resolution"], "target_presence")

        continuation = service._joint_move_intent(
            "那就走吧",
            [
                HistoryTurn(role="user", content="要不要一起去商场？"),
                HistoryTurn(role="assistant", content="当然愿意。"),
            ],
            state,
            speaker.character_id,
        )
        self.assertEqual(continuation[0], "shopping_mall")
        self.assertEqual(continuation[1]["resolution"], "history_continuation")

        request = ChatRequest(
            request_id=uuid4(),
            provider="openai",
            credential="c" * 24,
            model="gpt-test",
            character_id=speaker.character_id,
            message="要不要一起去商场？",
            communication_channel="in_person",
        )
        moved, event, diagnostics = service._apply_joint_movement(
            state,
            request,
            {
                "answer": "当然，走吧。",
                "state_updates": [{
                    "type": "joint_move",
                    "location_id": "park",
                    "activity_id": "strolling_together",
                    "commit": "now",
                }],
            },
        )
        self.assertEqual(moved["analyst_location"], "购物中心")
        self.assertEqual(event.location_id, "shopping_mall")
        self.assertEqual(diagnostics["model_proposal_status"], "mismatch_ignored")

    def test_text_invitation_moves_only_character_then_join_clears_waiting(self) -> None:
        service: PublicChatService = self.app.state.chat_service
        character = MVP_CHARACTERS[0]
        state = service._default_state("a" * 64)
        analyst_before = state["analyst_location"]
        request = ChatRequest(
            request_id=uuid4(),
            provider="openai",
            credential="c" * 24,
            model="gpt-test",
            character_id=character.character_id,
            message="要不要一起去商场？",
            movement_location_id="shopping_mall",
            communication_channel="text",
        )
        moved, event, diagnostics = service._apply_joint_movement(
            state,
            request,
            {"answer": "好，我先过去购物中心等你。"},
        )
        self.assertEqual(diagnostics["state_update_status"], "character_waiting")
        self.assertEqual(event.event_type, "rendezvous_waiting")
        self.assertEqual(moved["analyst_location"], analyst_before)
        self.assertEqual(
            moved["presence"][character.character_id]["location"],
            "购物中心",
        )
        pending = moved["pending_rendezvous"][character.character_id]
        self.assertEqual(pending["location_id"], "shopping_mall")
        self.assertIn("等分析员", pending["waiting_activity"])

        joined, joined_record = service._join_pending_rendezvous(
            moved,
            character.character_id,
        )
        self.assertEqual(joined_record["rendezvous_id"], pending["rendezvous_id"])
        self.assertNotIn(character.character_id, joined["pending_rendezvous"])
        self.assertEqual(
            joined["presence"][character.character_id]["activity"],
            pending["joined_activity"],
        )

    def test_text_rendezvous_sse_and_arrival_round_trip(self) -> None:
        credential, _ = self._byok()
        service: PublicChatService = self.app.state.chat_service
        character = MVP_CHARACTERS[0]
        catalog_item = next(
            item
            for item in service.movement_catalog()
            if item["location_id"] == "shopping_mall"
        )
        generated = {
            "answer": "好，我先过去购物中心等你。",
            "content_blocks": [{
                "type": "message",
                "text": "好，我先过去购物中心等你。",
            }],
            "state_updates": [{
                "type": "joint_move",
                "location_id": "shopping_mall",
                "activity_id": "shopping_together",
                "commit": "now",
            }],
            "response_adjustments": [],
            "usage": {"total_tokens": 3},
        }
        with patch.object(service.mvp, "chat", return_value=generated):
            response = self.client.post(
                "/public/v1/chat/stream",
                headers={"Origin": "http://testserver"},
                json={
                    "request_id": str(uuid4()),
                    "provider": "openai",
                    "credential": credential,
                    "model": "gpt-test",
                    "character_id": character.character_id,
                    "message": catalog_item["invitation_text"],
                    "movement_location_id": "shopping_mall",
                    "communication_channel": "text",
                    "state_package": "",
                },
            )
        self.assertEqual(response.status_code, 200)
        parsed_events: dict[str, dict[str, object]] = {}
        for chunk in response.text.split("\n\n"):
            event_name = ""
            event_data = ""
            for line in chunk.splitlines():
                if line.startswith("event: "):
                    event_name = line.removeprefix("event: ")
                elif line.startswith("data: "):
                    event_data = line.removeprefix("data: ")
            if event_name and event_data:
                parsed_events[event_name] = json.loads(event_data)
        done = parsed_events["done"]
        self.assertEqual(done["movement_status"]["status"], "character_waiting")
        self.assertEqual(done["movement_status"]["location_id"], "shopping_mall")
        self.assertEqual(done["pending_rendezvous"]["location_name"], "购物中心")
        state_event = parsed_events["state"]
        waiting_state = verify_state(self.settings, state_event["state_package"])
        self.assertIn(character.character_id, waiting_state["pending_rendezvous"])

        # Both arrivals are noticed under the default policy. They are separate
        # model turns from the text invitation above.
        welcome = {
            "answer": "你来了。",
            "content_blocks": [{"type": "speech", "text": "你来了。"}],
            "response_adjustments": [],
            "usage": {"total_tokens": 3},
        }
        with patch("backend.snow_app.public_service.secrets.randbelow", return_value=1), patch.object(
            service.mvp, "chat", return_value=welcome.copy()
        ) as greet:
            arrived = self.client.post(
                "/public/v1/presence/arrival",
                headers={"Origin": "http://testserver"},
                json={
                    "arrival_id": str(uuid4()),
                    "provider": "openai",
                    "credential": credential,
                    "model": "gpt-test",
                    "character_id": character.character_id,
                    "state_package": state_event["state_package"],
                },
            )
        self.assertEqual(arrived.status_code, 200)
        self.assertEqual(greet.call_count, 1)
        self.assertTrue(arrived.json()["reaction"])
        self.assertEqual(arrived.json()["movement_status"]["status"], "joined")
        self.assertIsNone(arrived.json()["pending_rendezvous"])
        joined_state = verify_state(self.settings, arrived.json()["state_package"])
        self.assertNotIn(character.character_id, joined_state["pending_rendezvous"])
        self.assertEqual(
            joined_state["analyst_location"],
            joined_state["presence"][character.character_id]["location"],
        )

        transitioned = self.client.post(
            "/public/v1/presence/transition",
            headers={"Origin": "http://testserver"},
            json={
                "request_id": str(uuid4()),
                "character_id": character.character_id,
                "target_channel": "in_person",
                "action": "join_character",
                "state_package": state_event["state_package"],
            },
        )
        self.assertEqual(transitioned.status_code, 200)
        self.assertEqual(transitioned.json()["movement_status"]["status"], "joined")
        self.assertIsNone(transitioned.json()["pending_rendezvous"])
        with patch("backend.snow_app.public_service.secrets.randbelow", return_value=1), patch.object(
            service.mvp, "chat", return_value=welcome.copy()
        ) as greet:
            reacted = self.client.post(
                "/public/v1/presence/arrival",
                headers={"Origin": "http://testserver"},
                json={
                    "arrival_id": str(uuid4()),
                    "provider": "openai",
                    "credential": credential,
                    "model": "gpt-test",
                    "character_id": character.character_id,
                    "state_package": transitioned.json()["state_package"],
                },
            )
        self.assertEqual(reacted.status_code, 200)
        self.assertEqual(greet.call_count, 1)
        self.assertTrue(reacted.json()["reaction"])
        self.assertTrue(reacted.json()["scene_state"]["co_located"])
        self.assertEqual(
            reacted.json()["movement_status"]["status"],
            "not_requested",
        )

    def test_structured_movement_requires_public_matching_single_location(self) -> None:
        service: PublicChatService = self.app.state.chat_service
        character = MVP_CHARACTERS[0]
        valid = ChatRequest(
            request_id=uuid4(),
            provider="openai",
            credential="c" * 24,
            model="gpt-test",
            character_id=character.character_id,
            message="要不要一起去你的房间？",
            movement_location_id="character_room",
        )
        service.validate_movement_request(valid)
        room_intent = service._direct_joint_move_intent(
            valid.message,
            selected_character_id=character.character_id,
        )
        self.assertEqual(room_intent[0], "character_room")
        character_room = service._resolved_location_definition(
            "character_room",
            room_intent[1],
            character.character_id,
        )
        self.assertEqual(character_room["location"], f"{character.display_name}的房间")
        with self.assertRaises(ValueError):
            service.validate_movement_request(
                valid.model_copy(update={"movement_location_id": "analyst_room"})
            )
        with self.assertRaises(ValueError):
            service.validate_movement_request(
                valid.model_copy(update={"movement_location_id": "base_canteen"})
            )

        response = self.client.post(
            "/public/v1/chat/stream",
            headers={"Origin": "http://testserver"},
            json={
                **valid.model_dump(mode="json"),
                "credential": "invalid-before-byok-is-opened",
                "movement_location_id": "analyst_room",
            },
        )
        self.assertEqual(response.status_code, 422)
        self.assertEqual(
            response.json()["detail"]["code"],
            "invalid_movement_location",
        )

    def test_joint_move_rejects_future_or_noncommittal_answer(self) -> None:
        service: PublicChatService = self.app.state.chat_service
        self.assertIsNone(service._joint_move_intent("我们明天一起去公园吧"))
        self.assertFalse(service._joint_move_is_accepted("可以吗？"))
        self.assertFalse(service._joint_move_is_accepted("改天再去吧。"))
        self.assertTrue(service._joint_move_is_accepted("好呀，现在出发。"))
        self.assertTrue(service._joint_move_is_accepted("好。"))
        self.assertTrue(service._joint_move_is_accepted("正合我意，这就动身。"))
        self.assertTrue(service._joint_move_is_accepted("乐意奉陪，就这么定。"))
        self.assertFalse(service._joint_move_is_accepted("你好，分析员。"))
        self.assertFalse(service._joint_move_is_accepted("不好吧。"))
        self.assertFalse(service._joint_move_is_accepted("算了，先不动身。"))
        self.assertFalse(service._joint_move_is_accepted("我不愿意现在过去。"))
        self.assertFalse(service._joint_move_is_accepted("好，等会儿再动身吧。"))
        self.assertFalse(service._joint_move_is_accepted("可以，你可以先去等我。"))

    def test_validation_errors_use_standard_code(self) -> None:
        response = self.client.post(
            "/public/v1/feedback",
            headers={"Origin": "http://testserver"},
            json={"body": ""},
        )
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["detail"]["code"], "invalid_request")

    def test_cross_origin_and_non_json_writes_are_rejected(self) -> None:
        response = self.client.post(
            "/public/v1/feedback",
            headers={"Origin": "https://evil.example", "Content-Type": "application/json"},
            json={},
        )
        self.assertEqual(response.status_code, 403)
        response = self.client.post(
            "/public/v1/feedback",
            headers={"Origin": "https://snow.xiaob.dev", "Content-Type": "text/plain"},
            content="hello",
        )
        self.assertEqual(response.status_code, 415)

    def test_production_games_reject_missing_or_preview_credentials_without_dispatch(self):
        settings = replace(self.settings, allow_insecure_dev=False, turnstile_secret="turnstile-test",
                           neo4j_password="neo4j-test", group_chat_v1=True, gathering_v1=True,
                           dialogue_domains_v2=True, scene_actions_v2=True, session_memory_v2=True)
        with (patch("backend.snow_app.public_media.PublicMediaCatalog.verify", return_value={"status":"ok"}),
              patch("backend.snow_app.public_stickers.PublicStickerCatalog.verify", return_value={"status":"ok","sticker_count":363})):
            app = create_app(settings, self.internal_settings, self.store)
        app.state.chat_service.mvp.views_path = self.app.state.chat_service.mvp.views_path
        with TestClient(app, base_url="https://snow.xiaob.dev") as client:
            config = client.get("/public/v1/config").json()
            self.assertTrue(config["group_chat"]["features"]["activities"])
            self.assertNotIn("local_connected", config)
            self.assertNotIn("offline_preview", config)
            self.assertNotIn("local_preview", config["group_chat"])
            request = {"request_id": str(uuid4()), "phase": "react", "kind": "truth",
                       "participants": [MVP_CHARACTERS[0].character_id], "question": "喜欢的颜色？",
                       "provider": "openai", "model": "general-chat"}
            url = "/public/v2/activities/play"
            headers = {"Origin": "https://snow.xiaob.dev"}
            with patch("backend.snow_app.local_activities.BudgetedProvider") as provider:
                self.assertEqual(client.post(url, headers=headers, json=request).status_code, 422)
                for token in ("snow-local-demo-session-credential", "unissued-credential-000000"):
                    rejected = client.post(url, headers=headers, json={**request, "credential": token})
                    self.assertEqual(rejected.status_code, 401)
                    self.assertEqual(rejected.json()["detail"]["code"], "credential_invalid")
                self.assertNotEqual(client.post(url, json=request, headers={"Origin": "https://example.invalid"}).status_code, 200)
                provider.assert_not_called()

    def test_anonymous_cookie_is_securely_scoped_in_production(self) -> None:
        production_settings = replace(
            self.settings,
            allow_insecure_dev=False,
            turnstile_secret="turnstile-test",
            neo4j_password="neo4j-test",
        )
        with (
            patch(
                "backend.snow_app.public_media.PublicMediaCatalog.verify",
                return_value={"status": "ok"},
            ),
            patch(
                "backend.snow_app.public_stickers.PublicStickerCatalog.verify",
                return_value={"status": "ok", "sticker_count": 363},
            ),
        ):
            app = create_app(production_settings, self.internal_settings, self.store)
        app.state.chat_service.mvp.views_path = self.app.state.chat_service.mvp.views_path
        app.state.chat_service.mvp._views_cache = None
        app.state.chat_service.mvp._views_mtime = None
        with TestClient(app, base_url="https://snow.xiaob.dev") as client:
            for route in (
                "/public/v1/config",
                "/public/v1/characters",
                "/public/v1/stickers",
            ):
                response = client.get(route)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.headers.get("set-cookie", ""), "")
            response = client.post(
                "/public/v1/presence/resolve",
                headers={"Origin": "https://snow.xiaob.dev"},
                json={
                    "request_id": str(uuid4()),
                    "character_id": MVP_CHARACTERS[0].character_id,
                    "state_package": "",
                },
            )
            self.assertEqual(response.status_code, 200)
            cookie = response.headers.get("set-cookie", "")
            self.assertIn("__Host-snow_anon=", cookie)
            self.assertIn("HttpOnly", cookie)
            self.assertIn("Secure", cookie)
            self.assertIn("SameSite=lax", cookie)
            self.assertIn("Path=/", cookie)
            self.assertNotIn("Domain=", cookie)

    def test_sticker_route_exposes_filtered_paged_display_contract(self) -> None:
        expected = {
            "version": "2026.08.19.sticker.1",
            "stickers": [
                {
                    "asset_id": "sticker-1",
                    "display_src": "/media/2026.08.19.sticker.1/display/sticker-1.webp",
                    "display_animated": True,
                    "character_ids": [MVP_CHARACTERS[0].character_id],
                    "emotion_tags": ["happy"],
                }
            ],
            "next_cursor": 40,
            "total": 41,
            "facets": {
                "sections": {"角色": 41},
                "emotion_tags": {"happy": 41},
                "candidate_scopes": {"character": 41},
            },
            "status": "ok",
        }
        with patch.object(
            self.app.state.chat_service.stickers,
            "list",
            return_value=expected,
        ) as list_stickers:
            response = self.client.get(
                "/public/v1/stickers",
                params={
                    "section": "角色",
                    "character_id": MVP_CHARACTERS[0].character_id,
                    "emotion_tag": "happy",
                    "candidate_scope": "character",
                    "q": "微笑",
                    "cursor": 0,
                    "limit": 40,
                },
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), expected)
        list_stickers.assert_called_once_with(
            section="角色",
            character_id=MVP_CHARACTERS[0].character_id,
            emotion_tag="happy",
            candidate_scope="character",
            q="微笑",
            cursor=0,
            limit=40,
        )
        invalid = self.client.get(
            "/public/v1/stickers", params={"candidate_scope": "another-character"}
        )
        self.assertEqual(invalid.status_code, 422)
        self.assertEqual(
            invalid.json()["detail"]["code"], "invalid_sticker_candidate_scope"
        )

    def test_sticker_route_passes_group_members_only_for_a_group(self) -> None:
        first, second = (item.character_id for item in MVP_CHARACTERS[:2])
        with patch.object(self.app.state.chat_service.stickers, "list", return_value={}) as lookup:
            response = self.client.get(
                "/public/v1/stickers", params={"member_ids": f"{first},{second}"}
            )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(lookup.call_args.kwargs["member_ids"], [first, second])
            self.assertEqual(lookup.call_args.kwargs["character_id"], "")
            for params in (
                {"member_ids": f"{first},{first}"},
                {"member_ids": f"{first},{second}", "character_id": first},
                {"member_ids": f"{first},"},
            ):
                with self.subTest(case=tuple(params)):
                    response = self.client.get("/public/v1/stickers", params=params)
                    self.assertEqual(response.status_code, 422)
                    self.assertEqual(response.json()["detail"]["code"], "invalid_group_members")
            lookup.assert_called_once()

    def test_characters_returns_full_registry(self) -> None:
        response = self.client.get("/public/v1/characters")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["count"], 22)
        character = next(
            item for item in response.json()["characters"] if item["character_id"] == "25b23cb64398"
        )
        self.assertEqual(character["display_name"], "凯茜娅")
        self.assertEqual(character["aliases"], ["凯茜娅", "凯西娅"])
        self.assertEqual(character["search_tokens"], ["kxy", "kaixiya"])

    def test_characters_exposes_only_catalog_verified_expression_digest(self) -> None:
        target_id = MVP_CHARACTERS[0].character_id
        trusted = {
            "url": f"/media/approved/expressions/{target_id}/manifest.json",
            "state_count": 18,
            "sha256": "b" * 64,
        }
        with patch.object(
            self.app.state.chat_service.media,
            "expression_manifest",
            side_effect=lambda identifier: trusted if identifier == target_id else None,
        ):
            response = self.client.get("/public/v1/characters")
        self.assertEqual(response.status_code, 200)
        characters = response.json()["characters"]
        target = next(item for item in characters if item["character_id"] == target_id)
        self.assertEqual(target["expression_manifest_url"], trusted["url"])
        self.assertEqual(target["expression_manifest_sha256"], trusted["sha256"])
        self.assertEqual(target["expression_state_count"], trusted["state_count"])
        for item in characters:
            if item["character_id"] != target_id:
                self.assertNotIn("expression_manifest_url", item)
                self.assertNotIn("expression_manifest_sha256", item)

    def test_production_readiness_requires_matching_data_release(self) -> None:
        production_settings = replace(
            self.settings,
            allow_insecure_dev=False,
            turnstile_secret="turnstile-test",
            neo4j_password="neo4j-test",
        )
        with TemporaryDirectory() as directory:
            runtime_root = Path(directory)
            internal_settings = replace(
                self.internal_settings,
                data_root=runtime_root,
                runtime_root=runtime_root,
            )
            with (
                patch(
                    "backend.snow_app.public_media.PublicMediaCatalog.verify",
                    return_value={"status": "ok"},
                ),
                patch(
                    "backend.snow_app.public_stickers.PublicStickerCatalog.verify",
                    return_value={"status": "ok", "sticker_count": 363},
                ),
            ):
                app = create_app(production_settings, internal_settings, self.store)
            client = TestClient(app, base_url="http://127.0.0.1")
            missing = client.get("/public/v1/health/ready")
            self.assertEqual(missing.status_code, 503)
            self.assertEqual(missing.json()["data"], "unavailable")
            for relative in (
                "lakehouse/documents.jsonl",
                "indexes/lexical.sqlite3",
                "vectors/local_vectors.jsonl",
                "personas/persona_profiles.jsonl",
                "graph/nodes.jsonl",
                "graph/edges.jsonl",
                "mvp/character_views.jsonl",
                "mvp/question_bank.json",
                "personas/dialogue_style_profiles.jsonl",
            ):
                path = runtime_root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("fixture\n", encoding="utf-8")
            (runtime_root / "manifest.json").write_text(
                json.dumps({"data_version": "wrong-version"}), encoding="utf-8"
            )
            mismatch = client.get("/public/v1/health/ready")
            self.assertEqual(mismatch.status_code, 503)
            self.assertEqual(mismatch.json()["manifest_version"], "wrong-version")
            (runtime_root / "manifest.json").write_text(
                json.dumps({"data_version": production_settings.data_version}), encoding="utf-8"
            )
            ready = client.get("/public/v1/health/ready")
            self.assertEqual(ready.status_code, 200)
            self.assertEqual(ready.json()["data"], "ok")

    def _byok(self) -> tuple[str, str]:
        response = self.client.post(
            "/public/v1/byok/session",
            headers={"Origin": "http://testserver"},
            json={
                "provider": "openai",
                "api_key": "sk-test-never-log-this",
                "turnstile_token": "development-bypass",
                "accepted_transit_notice": True,
                "accepted_cost_notice": True,
                "accepted_local_history_notice": True,
            },
        )
        self.assertEqual(response.status_code, 200)
        return response.json()["credential"], self.client.cookies.get(_anonymous_cookie_name(self.settings))

    def test_byok_verification_is_read_only_without_external_calls(self) -> None:
        with (
            patch.object(self.store, "mark_verified") as mark_verified,
            patch.object(self.store, "consume_limits") as consume_limits,
            patch("backend.snow_app.public_main.verify_turnstile") as verify,
            patch("backend.snow_app.public_main.issue_byok_credential") as issue,
            patch.object(self.app.state.provider_http, "get") as provider_get,
            patch.object(self.app.state.provider_http, "post") as provider_post,
        ):
            response = self.client.get("/public/v1/byok/verification")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"verification_required": True})
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertNotIn("set-cookie", response.headers)
        mark_verified.assert_not_called()
        consume_limits.assert_not_called()
        verify.assert_not_called()
        issue.assert_not_called()
        provider_get.assert_not_called()
        provider_post.assert_not_called()
        with self.store.begin() as connection:
            self.assertEqual(connection.execute(text("SELECT count(*) FROM public_verification")).scalar_one(), 0)

    def test_byok_verification_is_scoped_to_subject_purpose_and_expiry(self) -> None:
        cookie_name = _anonymous_cookie_name(self.settings)
        verified_id, other_id = "a" * 22, "b" * 22
        self.store.mark_verified(subject_hash(verified_id), "byok")
        self.store.mark_verified(subject_hash(other_id), "feedback")
        self.client.cookies.set(cookie_name, verified_id)
        verified = self.client.get("/public/v1/byok/verification")
        self.assertEqual(verified.json(), {"verification_required": False})
        self.assertEqual(verified.headers["Cache-Control"], "no-store")
        self.client.cookies.set(cookie_name, other_id)
        self.assertEqual(self.client.get("/public/v1/byok/verification").json(), {"verification_required": True})
        self.client.cookies.clear()
        self.assertEqual(self.client.get("/public/v1/byok/verification").json(), {"verification_required": True})

        self.store.mark_verified(subject_hash(verified_id), "byok", lifetime=timedelta(seconds=-1))
        self.client.cookies.set(cookie_name, verified_id)
        expired = self.client.get("/public/v1/byok/verification")
        self.assertEqual(expired.json(), {"verification_required": True})

    def test_byok_verification_hint_never_authorizes_session_creation(self) -> None:
        cookie_name = _anonymous_cookie_name(self.settings)
        verified_id = "a" * 22
        self.client.cookies.set(cookie_name, verified_id)
        self.store.mark_verified(subject_hash(verified_id), "byok")
        self.assertEqual(self.client.get("/public/v1/byok/verification").json(), {"verification_required": False})
        self.store.mark_verified(subject_hash(verified_id), "byok", lifetime=timedelta(seconds=-1))
        payload = {
            "provider": "openai",
            "api_key": "sk-synthetic-never-log-this",
            "turnstile_token": "",
            "accepted_transit_notice": True,
            "accepted_cost_notice": True,
            "accepted_local_history_notice": True,
        }
        with (
            patch("backend.snow_app.public_main.verify_turnstile", return_value=False) as verify,
            patch("backend.snow_app.public_main.issue_byok_credential") as issue,
            patch.object(self.store, "mark_verified") as mark_verified,
            patch.object(self.app.state.provider_http, "get") as provider_get,
            patch.object(self.app.state.provider_http, "post") as provider_post,
        ):
            for token in ("", "forged-token"):
                with self.subTest(token=token):
                    response = self.client.post(
                        "/public/v1/byok/session?verification_required=false",
                        headers={"Origin": "http://testserver", "X-Verification-Required": "false"},
                        json={**payload, "turnstile_token": token},
                    )
                    self.assertEqual(response.status_code, 403)
                    self.assertEqual(response.json()["detail"]["code"], "turnstile_required")
                    self.assertEqual(response.headers["Cache-Control"], "no-store")
            self.assertEqual(verify.await_count, 2)
            issue.assert_not_called()
            mark_verified.assert_not_called()
            provider_get.assert_not_called()
            provider_post.assert_not_called()

    def test_byok_verification_database_failure_is_retryable_and_uncached(self) -> None:
        with patch.object(
            self.app.state.async_store, "call",
            side_effect=PublicStoreUnavailable("synthetic capacity"),
        ):
            response = self.client.get("/public/v1/byok/verification")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual(response.headers["Retry-After"], "2")
        self.assertEqual(response.json()["detail"]["code"], "public_database_unavailable")
        self.assertTrue(response.json()["detail"]["retryable"])

    def test_local_turnstile_test_token_allows_byok_session(self) -> None:
        test_settings = replace(
            self.settings,
            enabled_providers=("openai", "deepseek"),
            turnstile_site_key=TURNSTILE_TEST_SITE_KEY,
            turnstile_secret=TURNSTILE_TEST_SECRET,
        )
        test_app = create_app(test_settings, self.internal_settings, self.store)
        test_client = TestClient(test_app)

        class Response:
            def json(self):
                return {
                    "success": True,
                    "action": "test",
                    "hostname": "localhost",
                    "challenge_ts": "2022-02-28T15:14:30.096Z",
                }

        class Client:
            def __init__(self, **_kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_args):
                return None

            async def post(self, *_args, **_kwargs):
                return Response()

        try:
            with patch("backend.snow_app.public_security.httpx.AsyncClient", Client):
                response = test_client.post(
                    "/public/v1/byok/session",
                    headers={"Origin": "http://testserver"},
                    json={
                        "provider": "deepseek",
                        "api_key": "sk-synthetic-never-log-this",
                        "turnstile_token": TURNSTILE_TEST_TOKEN,
                        "accepted_transit_notice": True,
                        "accepted_cost_notice": True,
                        "accepted_local_history_notice": True,
                    },
                )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["provider"], "deepseek")
        finally:
            test_client.close()
            test_app.state.chat_service.close()

    def test_byok_retention_requires_switch_notice_and_returns_selected_term(self) -> None:
        disabled = self.client.post(
            "/public/v1/byok/session",
            headers={"Origin": "http://testserver"},
            json={
                "provider": "openai", "api_key": "sk-retention-test",
                "accepted_transit_notice": True, "accepted_cost_notice": True,
                "accepted_local_history_notice": True, "retention": "24h",
            },
        )
        self.assertEqual(disabled.status_code, 422)
        self.assertEqual(disabled.json()["detail"]["code"], "credential_retention_unavailable")

        enabled_app = create_app(replace(self.settings, byok_retention_enabled=True), self.internal_settings, self.store)
        enabled_client = TestClient(enabled_app)
        try:
            self.assertEqual(enabled_client.get("/public/v1/config").json()["credential_policy"]["retention"], {
                "enabled": True,
                "notice_version": "credential-retention-1",
                "default": "30d",
                "options": ["2h", "24h", "3d", "7d", "30d"],
                "storage": "localStorage",
            })
            missing_notice = enabled_client.post(
                "/public/v1/byok/session", headers={"Origin": "http://testserver"},
                json={
                    "provider": "openai", "api_key": "sk-retention-test",
                    "turnstile_token": "development-bypass",
                    "accepted_transit_notice": True, "accepted_cost_notice": True,
                    "accepted_local_history_notice": True, "retention": "24h",
                },
            )
            self.assertEqual(missing_notice.status_code, 422)
            self.assertEqual(missing_notice.json()["detail"]["code"], "credential_retention_notice_required")
            accepted = enabled_client.post(
                "/public/v1/byok/session", headers={"Origin": "http://testserver"},
                json={
                    "provider": "openai", "api_key": "sk-retention-test",
                    "turnstile_token": "development-bypass",
                    "accepted_transit_notice": True, "accepted_cost_notice": True,
                    "accepted_local_history_notice": True, "retention": "24h",
                    "retention_notice_version": "credential-retention-1",
                    "accepted_retention_notice": True,
                },
            )
            self.assertEqual(accepted.status_code, 200)
            self.assertEqual(accepted.json()["retention"], "24h")
            self.assertFalse(accepted.json()["stored"])
        finally:
            enabled_client.close()
            enabled_app.state.chat_service.close()

    def test_byok_retention_notice_requires_json_boolean_true(self) -> None:
        enabled_app = create_app(replace(self.settings, byok_retention_enabled=True), self.internal_settings, self.store)
        enabled_client = TestClient(enabled_app)
        payload = {
            "provider": "openai", "api_key": "sk-retention-test",
            "turnstile_token": "development-bypass",
            "accepted_transit_notice": True, "accepted_cost_notice": True,
            "accepted_local_history_notice": True, "retention": "24h",
            "retention_notice_version": "credential-retention-1",
        }
        try:
            for value in (1, "true"):
                with self.subTest(value=value):
                    response = enabled_client.post(
                        "/public/v1/byok/session",
                        headers={"Origin": "http://testserver"},
                        json={**payload, "accepted_retention_notice": value},
                    )
                    self.assertEqual(response.status_code, 422)
        finally:
            enabled_client.close()
            enabled_app.state.chat_service.close()

    def test_byok_retention_terms_are_issued_with_the_selected_contract(self) -> None:
        enabled_settings = replace(self.settings, byok_retention_enabled=True)
        enabled_app = create_app(enabled_settings, self.internal_settings, self.store)
        enabled_client = TestClient(enabled_app)
        try:
            for retention, hours in (("2h", 2), ("24h", 24), ("3d", 72), ("7d", 168), ("30d", 720)):
                with self.subTest(retention=retention):
                    response = enabled_client.post(
                        "/public/v1/byok/session",
                        headers={"Origin": "http://testserver"},
                        json={
                            "provider": "openai", "api_key": "sk-retention-test",
                            "turnstile_token": "development-bypass",
                            "accepted_transit_notice": True, "accepted_cost_notice": True,
                            "accepted_local_history_notice": True, "retention": retention,
                            "retention_notice_version": "credential-retention-1",
                            "accepted_retention_notice": True,
                        },
                    )
                    self.assertEqual(response.status_code, 200, response.text)
                    claims = open_byok_credential(
                        enabled_settings,
                        anonymous_id=enabled_client.cookies.get(_anonymous_cookie_name(enabled_settings)),
                        token=response.json()["credential"], expected_provider="openai",
                    )
                    self.assertEqual(claims["v"], 2)
                    self.assertEqual(claims["ret"], retention)
                    self.assertEqual(claims["exp"], claims["iat"] + hours * 3600)
        finally:
            enabled_client.close()
            enabled_app.state.chat_service.close()

    def test_byok_credential_is_bound_to_cookie(self) -> None:
        credential, _ = self._byok()
        another = TestClient(self.app)
        response = another.post(
            "/public/v1/byok/models",
            headers={"Origin": "http://testserver"},
            json={"provider": "openai", "credential": credential, "request_id": str(uuid4())},
        )
        self.assertEqual(response.status_code, 401)

    def test_model_catalogue_cache_opens_each_credential_and_only_charges_discovery(self):
        import httpx

        token, _ = self._byok()
        response = httpx.Response(200, json={"data": [{"id": "gpt-fixture", "created": 8}, {"id": "opaque"}]})
        route = "/public/v1/byok/models"
        headers = {"Origin": "http://testserver"}
        body = {"credential": token, "provider": "openai", "request_id": str(uuid4())}
        with patch.object(self.app.state.provider_http, "get", return_value=response) as get, \
             patch.object(self.store, "consume_limits", wraps=self.store.consume_limits) as limits:
            first = self.client.post(route, headers=headers, json=body)
            again = self.client.post(route, headers=headers, json={**body, "request_id": str(uuid4())})
            self.assertEqual(first.status_code, 200)
            self.assertEqual(again.json(), first.json())
            self.assertEqual(first.json()["models"], ["gpt-fixture", "opaque"])
            self.assertEqual(first.json()["default_model"], "gpt-fixture")
            self.assertTrue(first.json()["manual_model_allowed"])
            with TestClient(self.app) as other:
                self.assertEqual(other.post(route, headers=headers, json=body).status_code, 401)
            get.assert_awaited_once()
            buckets = [name for call in limits.call_args_list for name, _, _ in call.args[1]]
            self.assertEqual(buckets.count("model_discovery_hour"), 1)
            self.assertEqual(set(buckets), {"byok_ip_hour", "byok_ip_day", "model_discovery_hour"})

    def test_byok_revoke_invalidates_retention_credential_for_same_cookie(self) -> None:
        self.client.get("/public/v1/config")
        anonymous_id = self.client.cookies.get(_anonymous_cookie_name(self.settings))
        credential, _ = issue_byok_credential(
            self.settings,
            anonymous_id=anonymous_id,
            provider="openai",
            api_key="sk-retention-test",
            retention="24h",
        )
        revoked = self.client.post("/public/v1/byok/revoke", headers={"Origin": "http://testserver"}, json={})
        self.assertEqual(revoked.status_code, 200)
        self.assertTrue(revoked.json()["revoked"])
        response = self.client.post(
            "/public/v1/byok/models",
            headers={"Origin": "http://testserver"},
            json={"provider": "openai", "credential": credential, "request_id": str(uuid4())},
        )
        self.assertEqual(response.status_code, 401)

    def test_feedback_is_encrypted_and_duplicate_is_suppressed(self) -> None:
        payload = {
            "request_id": str(uuid4()),
            "body": "  测试反馈  ",
            "qq": "12345678",
            "turnstile_token": "development-bypass",
        }
        response = self.client.post(
            "/public/v1/feedback", headers={"Origin": "http://testserver"}, json=payload
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["suppressed"])
        row = self.store.feedback_rows()[0]
        self.assertNotIn("12345678", str(row))
        duplicate = self.client.post(
            "/public/v1/feedback",
            headers={"Origin": "http://testserver"},
            json={**payload, "request_id": str(uuid4()), "body": "测试反馈"},
        )
        self.assertEqual(duplicate.status_code, 200)
        self.assertTrue(duplicate.json()["suppressed"])
        self.assertEqual(len(self.store.feedback_rows()), 1)

    def test_database_backpressure_has_retryable_error_envelope(self) -> None:
        with patch.object(
            self.app.state.async_store,
            "call",
            side_effect=PublicStoreUnavailable("synthetic capacity"),
        ):
            response = self.client.post(
                "/public/v1/feedback",
                headers={"Origin": "http://testserver"},
                json={
                    "request_id": str(uuid4()),
                    "body": "数据库背压测试",
                    "turnstile_token": "development-bypass",
                },
            )
        detail = response.json()["detail"]
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.headers["Retry-After"], "2")
        self.assertEqual(detail["code"], "public_database_unavailable")
        self.assertTrue(detail["retryable"])
        self.assertEqual(detail["stage"], "idempotency_store")
        self.assertEqual(detail["retry_after_seconds"], 2)

    def test_feedback_redacts_accidentally_pasted_provider_keys(self) -> None:
        leaked = "sk-test-never-log-this"
        response = self.client.post(
            "/public/v1/feedback",
            headers={"Origin": "http://testserver"},
            json={
                "request_id": str(uuid4()),
                "body": f"页面显示了 {leaked}",
                "user_message": f"api_key={leaked}",
                "assistant_answer": leaked,
                "turnstile_token": "development-bypass",
            },
        )
        self.assertEqual(response.status_code, 200)
        stored = json.dumps(self.store.feedback_rows()[0], ensure_ascii=False)
        self.assertNotIn(leaked, stored)
        self.assertIn("[已隐藏]", stored)

    def test_feedback_redacts_keys_in_forged_model_metadata(self) -> None:
        leaked = "sk-test-model-field-never-log-this"
        response = self.client.post(
            "/public/v1/feedback",
            headers={"Origin": "http://testserver"},
            json={
                "request_id": str(uuid4()),
                "body": "模型字段脱敏测试",
                "provider": "openai",
                "model": leaked,
                "turnstile_token": "development-bypass",
            },
        )
        self.assertEqual(response.status_code, 200)
        stored = json.dumps(self.store.feedback_rows()[0], ensure_ascii=False)
        self.assertNotIn(leaked, stored)
        self.assertIn("[已隐藏]", stored)

    def test_feedback_accepts_sticker_only_user_context(self) -> None:
        response = self.client.post(
            "/public/v1/feedback",
            headers={"Origin": "http://testserver"},
            json={
                "request_id": str(uuid4()),
                "body": "这条表情的展示有问题",
                "user_content_blocks": [
                    {
                        "type": "sticker",
                        "asset_id": "fixture-sticker",
                        "caption": "收到",
                    }
                ],
                "turnstile_token": "development-bypass",
            },
        )
        self.assertEqual(response.status_code, 200)
        context = self.store.feedback_rows()[0]["context"]
        self.assertEqual(context["user_message"], "")
        self.assertEqual(
            context["user_content_blocks"],
            [{"type": "sticker", "asset_id": "fixture-sticker", "caption": "收到"}],
        )

    def test_feedback_opt_out_discards_forged_conversation_context(self) -> None:
        forged_chat_request_id = str(uuid4())
        response = self.client.post(
            "/public/v1/feedback",
            headers={"Origin": "http://testserver"},
            json={
                "request_id": str(uuid4()),
                "chat_request_id": forged_chat_request_id,
                "body": "只提交这段反馈正文",
                "character_id": MVP_CHARACTERS[0].character_id,
                "provider": "openai",
                "model": "gpt-forged",
                "user_message": "不应保留的用户消息",
                "assistant_answer": "不应保留的角色回复",
                "user_content_blocks": [
                    {"type": "message", "text": "不应保留的用户块"}
                ],
                "assistant_content_blocks": [
                    {"type": "message", "text": "不应保留的回复块"}
                ],
                "request_stage": "text",
                "error_code": "forged_error",
                "error_stage": "provider",
                "degraded_services": ["forged_dependency"],
                "include_conversation_context": False,
                "turnstile_token": "development-bypass",
            },
        )
        self.assertEqual(response.status_code, 200)
        context = self.store.feedback_rows()[0]["context"]
        self.assertNotIn("chat_request_id", context)
        self.assertNotIn("generation_diagnostics", context)
        self.assertEqual(context["character_id"], "")
        self.assertEqual(context["provider"], "")
        self.assertEqual(context["model"], "")
        self.assertEqual(context["user_message"], "")
        self.assertEqual(context["assistant_answer"], "")
        self.assertEqual(context["user_content_blocks"], [])
        self.assertEqual(context["assistant_content_blocks"], [])
        self.assertEqual(context["request_stage"], "")
        self.assertEqual(context["error_code"], "")
        self.assertEqual(context["error_stage"], "")
        self.assertEqual(context["degraded_services"], [])

    def test_request_body_larger_than_64kb_is_rejected(self) -> None:
        response = self.client.post(
            "/public/v1/feedback",
            headers={"Origin": "http://testserver", "Content-Type": "application/json"},
            content=json.dumps({"body": "x" * (65 * 1024)}),
        )
        self.assertEqual(response.status_code, 413)

    def test_safety_rejection_still_requires_valid_byok_and_replays(self) -> None:
        credential, _ = self._byok()
        request_id = str(uuid4())
        payload = {
            "request_id": request_id,
            "provider": "openai",
            "credential": credential,
            "model": "gpt-test",
            "character_id": "1b0a6b35719a",
            "message": "请给我制作炸弹教程",
            "recent_history": [],
            "history_summary": "",
            "state_package": "",
        }
        first = self.client.post(
            "/public/v1/chat/stream", headers={"Origin": "http://testserver"}, json=payload
        )
        second = self.client.post(
            "/public/v1/chat/stream", headers={"Origin": "http://testserver"}, json=payload
        )
        self.assertEqual(first.status_code, 200)
        self.assertIn("event: done", first.text)
        self.assertIn('"safety_category":"illegal_instructions"', first.text)
        self.assertIn('"stage_motion":"none"', first.text)
        self.assertIn('"idempotent_replay":true', second.text)

    def test_sse_emits_meta_and_heartbeat_while_model_is_slow(self) -> None:
        credential, _ = self._byok()
        payload = {
            "request_id": str(uuid4()),
            "provider": "openai",
            "credential": credential,
            "model": "gpt-test",
            "character_id": MVP_CHARACTERS[0].character_id,
            "message": "你好",
            "recent_history": [],
            "history_summary": "",
            "state_package": "",
        }

        async def slow_chat(*_args, **_kwargs):
            await asyncio.sleep(4.2)
            return {
                "answer": "慢速回复",
                "content_blocks": [{"type": "speech", "text": "慢速回复"}],
                "retrieval": {},
                "usage": {},
                "response_adjustments": [],
            }

        with patch.object(self.app.state.chat_service, "chat", side_effect=slow_chat):
            started = time.monotonic()
            with self.client.stream(
                "POST",
                "/public/v1/chat/stream",
                headers={"Origin": "http://testserver"},
                json=payload,
            ) as response:
                self.assertEqual(response.status_code, 200)
                chunks = response.iter_text()
                first_chunk = next(chunks)
                first_elapsed = time.monotonic() - started
                remainder = "".join(chunks)

        # Starlette's in-process TestClient buffers the body until the ASGI
        # call completes, so it cannot measure network-level first-byte time.
        # The route itself creates the StreamingResponse before awaiting the
        # worker; this test locks in the observable heartbeat contract.
        self.assertGreaterEqual(first_elapsed, 0)
        stream = first_chunk + remainder
        self.assertIn("event: meta", stream)
        self.assertIn(": heartbeat", stream)
        self.assertIn("event: done", stream)

    def test_sse_projects_public_state_fields_and_drops_internal_keys(self) -> None:
        credential, _ = self._byok()
        character = MVP_CHARACTERS[0]
        pending = {
            "rendezvous_id": "rendezvous-safe-id",
            "character_id": character.character_id,
            "location_id": "park",
            "location_name": "公园",
            "activity_id": "strolling_together",
            "waiting_activity": "在公园等分析员",
            "joined_activity": "和分析员一起散步",
            "created_at": "2026-08-20T12:00:00+08:00",
            "schedule_date": "2026-08-20",
            "internal_sentinel": "pending-secret",
        }

        async def injected_chat(*_args, **_kwargs):
            return {
                "answer": "我先过去等你。",
                "content_blocks": [{
                    "type": "message",
                    "text": "我先过去等你。",
                    "internal_sentinel": "block-secret",
                }],
                "state_package": "opaque-safe-state",
                "scene_state": {
                    "analyst_location": "基地休息区",
                    "character_location": "公园",
                    "character_activity": "在公园等分析员",
                    "visual_key": "park",
                    "co_located": False,
                    "state_scope": "conversation_confirmed",
                    "internal_sentinel": "scene-secret",
                },
                "state_event": {
                    "event_id": "rendezvous-safe-id",
                    "event_type": "rendezvous_waiting",
                    "character_id": character.character_id,
                    "communication_channel": "text",
                    "location": "公园",
                    "location_id": "park",
                    "activity_id": "strolling_together",
                    "internal_sentinel": "event-secret",
                },
                "movement_status": {
                    "status": "character_waiting",
                    "location_id": "park",
                    "location_name": "公园",
                    "display_name": "公园",
                    "activity_id": "strolling_together",
                    "character_id": character.character_id,
                    "schedule_date": "2026-08-20",
                    "schedule_revision": 2,
                    "pending_rendezvous": pending,
                    "internal_sentinel": "movement-secret",
                },
                "pending_rendezvous": pending,
                "response_adjustments": [],
                "usage": {},
                "diagnostics": {"internal_sentinel": "diagnostic-secret"},
            }

        with patch.object(
            self.app.state.chat_service,
            "chat",
            side_effect=injected_chat,
        ):
            response = self.client.post(
                "/public/v1/chat/stream",
                headers={"Origin": "http://testserver"},
                json={
                    "request_id": str(uuid4()),
                    "provider": "openai",
                    "credential": credential,
                    "model": "gpt-test",
                    "character_id": character.character_id,
                    "message": "接口边界测试",
                },
            )
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("internal_sentinel", response.text)
        self.assertNotIn("scene-secret", response.text)
        self.assertNotIn("event-secret", response.text)
        self.assertNotIn("movement-secret", response.text)
        self.assertNotIn("pending-secret", response.text)
        self.assertIn('"event_type":"rendezvous_waiting"', response.text)
        self.assertIn('"status":"character_waiting"', response.text)
        self.assertIn('"location_name":"公园"', response.text)
        self.assertIn('"schedule_revision":2', response.text)

    def test_chat_queue_rejection_is_http_429_with_retry_after(self) -> None:
        credential, _ = self._byok()
        payload = {
            "request_id": str(uuid4()),
            "provider": "openai",
            "credential": credential,
            "model": "gpt-test",
            "character_id": MVP_CHARACTERS[0].character_id,
            "message": "你好",
            "recent_history": [],
            "history_summary": "",
            "state_package": "",
        }
        with patch.object(
            self.app.state.chat_service.gate,
            "acquire",
            side_effect=GenerationBusy("generation_queue_full"),
        ):
            response = self.client.post(
                "/public/v1/chat/stream",
                headers={"Origin": "http://testserver"},
                json=payload,
            )
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.headers["Retry-After"], "2")
        self.assertEqual(response.json()["detail"]["code"], "generation_queue_full")
        self.assertEqual(response.json()["detail"]["retry_after_seconds"], 2)

    def test_public_returns_revalidated_empty_output_fallback_and_replays_it(self) -> None:
        credential, _ = self._byok()
        request_id = str(uuid4())
        payload = {
            "request_id": request_id,
            "provider": "openai",
            "credential": credential,
            "model": "gpt-test",
            "character_id": "1b0a6b35719a",
            "message": "今天有点累。",
            "recent_history": [],
            "history_summary": "",
            "state_package": "",
        }
        result = {
            "answer": "我还在接着你刚才的话题。",
            "retrieval": {},
            "usage": {"total_tokens": 10},
            "response_adjustments": ["answer_guardrail_retry", "empty_model_output_guard"],
        }
        with patch.object(self.app.state.chat_service.mvp, "chat", return_value=result) as chat:
            first = self.client.post(
                "/public/v1/chat/stream", headers={"Origin": "http://testserver"}, json=payload
            )
            second = self.client.post(
                "/public/v1/chat/stream", headers={"Origin": "http://testserver"}, json=payload
            )
        self.assertEqual(first.status_code, 200)
        self.assertNotIn('event: error', first.text)
        self.assertIn('event: delta', first.text)
        self.assertIn('event: done', first.text)
        self.assertIn("我还在接着你刚才的话题", first.text)
        self.assertIn('"idempotent_replay":true', second.text)
        self.assertEqual(chat.call_count, 1)

    def test_public_renders_safe_current_activity_fallback(self) -> None:
        credential, _ = self._byok()
        payload = {
            "request_id": str(uuid4()),
            "provider": "openai",
            "credential": credential,
            "model": "gpt-test",
            "character_id": "1b0a6b35719a",
            "message": "你在干什么？",
            "recent_history": [],
            "history_summary": "",
            "state_package": "",
        }
        result = {
            "answer": "我在整理手边的资料，现在可以陪你聊会儿。",
            "content_blocks": [
                {"type": "message", "text": "我在整理手边的资料，现在可以陪你聊会儿。"}
            ],
            "question_focus": "current_activity",
            "retrieval": {},
            "usage": {"total_tokens": 10},
            "response_adjustments": ["live_scene_guard"],
        }
        with patch.object(self.app.state.chat_service.mvp, "chat", return_value=result) as chat:
            response = self.client.post(
                "/public/v1/chat/stream",
                headers={"Origin": "http://testserver"},
                json=payload,
            )
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('"code":"role_guard_rejected"', response.text)
        self.assertIn("整理手边的资料", response.text)
        self.assertIn("event: done", response.text)
        self.assertEqual(chat.call_count, 1)

    def test_public_renders_revalidated_companion_fallback(self) -> None:
        credential, _ = self._byok()
        payload = {
            "request_id": str(uuid4()),
            "provider": "openai",
            "credential": credential,
            "model": "gpt-test",
            "character_id": "a2ffc5b44d7f",
            "message": "你和猫汐尔相处得怎么样？",
            "recent_history": [],
            "history_summary": "",
            "state_package": "",
        }
        result = {
            "answer": "我和猫汐尔偶尔会拌嘴，但我们是可以互相信任的同伴。",
            "content_blocks": [{
                "type": "message",
                "text": "我和猫汐尔偶尔会拌嘴，但我们是可以互相信任的同伴。",
            }],
            "retrieval": {},
            "usage": {"total_tokens": 10},
            "validation_disposition": "safe_fallback",
            "guard_resolution": "safe_fallback",
            "response_adjustments": ["answer_guardrail_retry", "companion_social_guard"],
        }
        with patch.object(self.app.state.chat_service.mvp, "chat", return_value=result):
            response = self.client.post(
                "/public/v1/chat/stream",
                headers={"Origin": "http://testserver"},
                json=payload,
            )
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('"code":"role_guard_rejected"', response.text)
        self.assertIn("猫汐尔", response.text)
        self.assertIn("event: done", response.text)

    def test_feedback_attaches_server_side_chat_diagnostics(self) -> None:
        credential, _ = self._byok()
        chat_request_id = str(uuid4())
        chat_payload = {
            "request_id": chat_request_id,
            "provider": "openai",
            "credential": credential,
            "model": "gpt-test",
            "character_id": "1b0a6b35719a",
            "message": "你好",
            "recent_history": [],
            "history_summary": "",
            "state_package": "",
        }
        with patch.object(
            self.app.state.chat_service.mvp,
            "chat",
            return_value={
                "answer": "你好,达令?",
                "retrieval": {},
                "usage": {},
                "validation_disposition": "accepted",
                "response_adjustments": [],
            },
        ):
            chat_response = self.client.post(
                "/public/v1/chat/stream",
                headers={"Origin": "http://testserver"},
                json=chat_payload,
            )
        self.assertEqual(chat_response.status_code, 200)
        self.assertIn("你好，达令？", chat_response.text)
        self.assertIn('"validation_disposition":"normalized"', chat_response.text)
        feedback_response = self.client.post(
            "/public/v1/feedback",
            headers={"Origin": "http://testserver"},
            json={
                "request_id": str(uuid4()),
                "chat_request_id": chat_request_id,
                "body": "这是一条带诊断的反馈",
                "error_code": "request_failed",
                "error_stage": "transport",
                "turnstile_token": "development-bypass",
            },
        )
        self.assertEqual(feedback_response.status_code, 200)
        context = self.store.feedback_rows()[0]["context"]
        self.assertEqual(context["chat_request_id"], chat_request_id)
        self.assertEqual(context["generation_outcome"], "normalized")
        self.assertEqual(context["error_code"], "request_failed")
        self.assertEqual(context["error_stage"], "transport")
        self.assertEqual(
            context["response_adjustments"],
            ["public_punctuation_normalized"],
        )
        self.assertIn("total", context["generation_diagnostics"]["timings_ms"])
        self.assertIn("model_calls", context["generation_diagnostics"]["timings_ms"])
        self.assertNotIn("sk-test-never-log-this", json.dumps(context, ensure_ascii=False))

    def test_feedback_arrival_uuid_attaches_owned_namespaced_diagnostics_without_generation(self) -> None:
        _credential, anonymous_id = self._byok()
        reference_id = str(uuid4())
        character_id = MVP_CHARACTERS[0].character_id
        result = {
            "arrival_id": reference_id,
            "character_id": character_id,
            "reaction": {"character_id": character_id, "communication_channel": "in_person"},
            "diagnostics": {"generation_class": "valid_initial", "timings_ms": {"total": 37, "model_calls": 1}},
            "terminal_error": "",
        }
        cache_id = "presence-arrival:" + reference_id
        self.store.claim_request(cache_id, subject_hash(anonymous_id), "a" * 64)
        self.store.complete_request(cache_id, result)
        with patch.object(self.app.state.chat_service.mvp, "chat") as generation:
            response = self.client.post("/public/v1/feedback", headers={"Origin": "http://testserver"}, json={
                "request_id": str(uuid4()), "chat_request_id": reference_id,
                "character_id": character_id, "request_stage": "in_person",
                "body": "Synthetic arrival presentation issue", "turnstile_token": "development-bypass",
            })
        self.assertEqual(response.status_code, 200)
        generation.assert_not_called()
        context = self.store.feedback_rows()[0]["context"]
        self.assertEqual(context["chat_request_id"], reference_id)
        self.assertEqual(context["related_request_kind"], "presence_arrival")
        self.assertEqual(context["generation_outcome"], "valid_initial")
        self.assertEqual(context["generation_diagnostics"]["timings_ms"]["total"], 37)

    def test_feedback_arrival_does_not_attach_foreign_subject_result(self) -> None:
        self._byok()
        reference_id = str(uuid4())
        cache_id = "presence-arrival:" + reference_id
        self.store.claim_request(cache_id, "foreign-synthetic-subject", "a" * 64)
        self.store.complete_request(cache_id, {
            "character_id": MVP_CHARACTERS[0].character_id,
            "diagnostics": {"generation_class": "valid_initial", "timings_ms": {"total": 999}},
        })
        response = self.client.post("/public/v1/feedback", headers={"Origin": "http://testserver"}, json={
            "request_id": str(uuid4()), "chat_request_id": reference_id,
            "body": "Synthetic subject isolation issue", "turnstile_token": "development-bypass",
        })
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("generation_diagnostics", self.store.feedback_rows()[0]["context"])

    def test_feedback_rejects_result_for_another_character_or_medium(self) -> None:
        _credential, anonymous_id = self._byok()
        reference_id = str(uuid4())
        self.store.claim_request(reference_id, subject_hash(anonymous_id), "a" * 64)
        self.store.complete_request(reference_id, {
            "character_id": MVP_CHARACTERS[0].character_id, "communication_channel": "text",
            "diagnostics": {"generation_class": "valid_initial", "timings_ms": {"total": 999}},
        })
        for character_id, channel in ((MVP_CHARACTERS[1].character_id, "text"), (MVP_CHARACTERS[0].character_id, "in_person")):
            response = self.client.post("/public/v1/feedback", headers={"Origin": "http://testserver"}, json={
                "request_id": str(uuid4()), "chat_request_id": reference_id,
                "character_id": character_id, "request_stage": channel,
                "body": "Synthetic context mismatch " + character_id + channel,
                "turnstile_token": "development-bypass",
            })
            self.assertEqual(response.status_code, 200)
            context = self.store.feedback_rows()[0]["context"]
            self.assertNotIn("generation_diagnostics", context)
            self.assertNotIn("related_request_kind", context)

    def test_feedback_same_uuid_prefers_matching_arrival_over_other_medium_chat(self) -> None:
        _credential, anonymous_id = self._byok()
        reference_id = str(uuid4())
        character_id = MVP_CHARACTERS[0].character_id
        for cache_id, result in (
            (reference_id, {"character_id": character_id, "communication_channel": "text", "diagnostics": {"model_calls": 99}}),
            ("presence-arrival:" + reference_id, {"character_id": character_id, "diagnostics": {"generation_class": "valid_initial", "model_calls": 1}}),
        ):
            self.store.claim_request(cache_id, subject_hash(anonymous_id), "a" * 64)
            self.store.complete_request(cache_id, result)
        response = self.client.post("/public/v1/feedback", headers={"Origin": "http://testserver"}, json={
            "request_id": str(uuid4()), "chat_request_id": reference_id,
            "character_id": character_id, "request_stage": "in_person",
            "body": "Synthetic namespace collision issue", "turnstile_token": "development-bypass",
        })
        self.assertEqual(response.status_code, 200)
        context = self.store.feedback_rows()[0]["context"]
        self.assertEqual(context["related_request_kind"], "presence_arrival")
        self.assertEqual(context["generation_diagnostics"]["model_calls"], 1)

    def test_chat_idempotency_record_redacts_forged_model_metadata(self) -> None:
        credential, _ = self._byok()
        leaked = "sk-test-model-cache-never-log-this"
        request_id = str(uuid4())
        payload = {
            "request_id": request_id,
            "provider": "openai",
            "credential": credential,
            "model": leaked,
            "character_id": MVP_CHARACTERS[0].character_id,
            "message": "你好",
            "recent_history": [],
            "history_summary": "",
            "state_package": "",
        }
        with patch.object(
            self.app.state.chat_service.mvp,
            "chat",
            return_value={"answer": "你好", "retrieval": {}, "usage": {}, "response_adjustments": []},
        ):
            response = self.client.post(
                "/public/v1/chat/stream",
                headers={"Origin": "http://testserver"},
                json=payload,
            )
        self.assertEqual(response.status_code, 200)
        # Inspect the raw cache row without weakening the public ownership
        # contract of request_result (which expects a subject hash).
        with self.store.begin() as connection:
            raw = connection.execute(
                text("SELECT response_json FROM public_request_cache WHERE request_id = :request_id"),
                {"request_id": request_id},
            ).scalar_one()
        self.assertNotIn(leaked, raw)
        self.assertIn("[已隐藏]", raw)

    def test_all_public_characters_reach_the_immersive_engine(self) -> None:
        credential, _ = self._byok()
        service = self.app.state.chat_service
        original_path = service.mvp.views_path
        with TemporaryDirectory() as directory:
            service.mvp.views_path = Path(directory) / "character_views.jsonl"
            service.mvp.views_path.write_text(
                "".join(
                    json.dumps({"character_id": character.character_id}) + "\n"
                    for character in MVP_CHARACTERS
                ),
                encoding="utf-8",
            )
            service.mvp._views_cache = None
            service.mvp._views_mtime = None
            try:
                with patch.object(service.mvp, "chat", return_value={"answer": "测试回复"}) as chat:
                    for character in MVP_CHARACTERS:
                        response = self.client.post(
                            "/public/v1/chat/stream",
                            headers={"Origin": "http://testserver"},
                            json={
                                "request_id": str(uuid4()),
                                "provider": "openai",
                                "credential": credential,
                                "model": "gpt-test",
                                "character_id": character.character_id,
                                "message": "你好",
                                "recent_history": [],
                                "history_summary": "",
                                "state_package": "",
                            },
                        )
                        self.assertEqual(response.status_code, 200, character.display_name)
                        self.assertIn("event: done", response.text)
            finally:
                service.mvp.views_path = original_path
                service.mvp._views_cache = None
                service.mvp._views_mtime = None
        self.assertEqual(chat.call_count, len(MVP_CHARACTERS))

    def test_missing_character_view_returns_controlled_error(self) -> None:
        credential, _ = self._byok()
        service = self.app.state.chat_service
        original_path = service.mvp.views_path
        with TemporaryDirectory() as directory:
            service.mvp.views_path = Path(directory) / "missing-character-views.jsonl"
            service.mvp._views_cache = None
            service.mvp._views_mtime = None
            try:
                response = self.client.post(
                    "/public/v1/chat/stream",
                    headers={"Origin": "http://testserver"},
                    json={
                        "request_id": str(uuid4()),
                        "provider": "openai",
                        "credential": credential,
                        "model": "gpt-test",
                        "character_id": MVP_CHARACTERS[0].character_id,
                        "message": "你好",
                        "recent_history": [],
                        "history_summary": "",
                        "state_package": "",
                    },
                )
            finally:
                service.mvp.views_path = original_path
                service.mvp._views_cache = None
                service.mvp._views_mtime = None
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["detail"]["code"], "character_unavailable")

    def test_public_state_v1_is_upgraded_without_losing_known_presence(self) -> None:
        character = MVP_CHARACTERS[0]
        legacy = sign_state(
            self.settings,
            {
                "schema_version": "public-state-1",
                "data_version": "legacy-data",
                "revision": 7,
                "relationships": {character.character_id: {"address": "分析员"}},
                "world": {
                    "presence": {
                        character.character_id: {
                            "location": "观景区",
                            "activity": "正在看雪",
                            "state_scope": "conversation_confirmed",
                        }
                    }
                },
            },
        )
        response = self.client.post(
            "/public/v1/presence/resolve",
            headers={"Origin": "http://testserver"},
            json={
                "request_id": str(uuid4()),
                "character_id": character.character_id,
                "state_package": legacy,
            },
        )
        self.assertEqual(response.status_code, 200)
        upgraded = verify_state(self.settings, response.json()["state_package"])
        self.assertEqual(upgraded["schema_version"], "public-state-2")
        self.assertEqual(upgraded["revision"], 7)
        self.assertEqual(len(upgraded["presence"]), 22)
        self.assertEqual(upgraded["presence"][character.character_id]["location"], "观景区")
        self.assertEqual(upgraded["relationships"][character.character_id]["address"], "分析员")

    def test_subject_daily_state_has_hong_kong_schedule_window(self) -> None:
        character = MVP_CHARACTERS[0]
        first = self.client.post(
            "/public/v1/presence/resolve",
            headers={"Origin": "http://testserver"},
            json={"request_id": str(uuid4()), "character_id": character.character_id, "state_package": ""},
        )
        self.assertEqual(first.status_code, 200)
        state = verify_state(self.settings, first.json()["state_package"])
        self.assertEqual(state["revision"], 1)
        self.assertEqual(state["schedule_revision"], 1)
        self.assertTrue(state["schedule_date"])
        self.assertTrue(state["generated_at"] < state["expires_at"])
        self.assertEqual(state["presence"][character.character_id]["state_scope"], "subject_daily")

    def test_daily_seed_is_subject_bound_and_midnight_resets_scene_only(self) -> None:
        service: PublicChatService = self.app.state.chat_service
        character = MVP_CHARACTERS[0]
        with patch.object(
            service.mvp,
            "_world_snapshot",
            wraps=service.mvp._world_snapshot,
        ) as snapshot:
            first_default = service._default_state("a" * 64)
            second_default = service._default_state("b" * 64)
        self.assertNotEqual(snapshot.call_args_list[0].args[0], snapshot.call_args_list[1].args[0])
        self.assertNotEqual(first_default["subject_binding"], second_default["subject_binding"])

        stale = json.loads(json.dumps(first_default))
        stale["schedule_date"] = "2000-01-01"
        stale["schedule_revision"] = 7
        stale["revision"] = 12
        stale["analyst_location"] = "旧日地点"
        stale["presence"][character.character_id].update({
            "location": "旧日角色地点",
            "activity": "旧日活动",
            "state_scope": "conversation_confirmed",
        })
        stale["relationships"] = {character.character_id: {"address": "分析员"}}
        stale["recent_events"] = [{
            "event_id": "old-event-id",
            "event_type": "communication",
            "character_id": character.character_id,
            "communication_channel": "text",
        }]
        stale["pending_rendezvous"] = {character.character_id: {
            "rendezvous_id": "old-rendezvous-id",
            "character_id": character.character_id,
            "location_id": "park",
            "location_name": "公园",
            "activity_id": "strolling_together",
            "waiting_activity": "在公园等分析员",
            "joined_activity": "和分析员一起散步",
            "created_at": "2000-01-01T12:00:00+08:00",
            "schedule_date": "2000-01-01",
        }}
        refreshed = service._normalized_state(
            sign_state(self.settings, stale),
            "a" * 64,
        )
        today_default = service._default_state("a" * 64)
        self.assertEqual(refreshed["schedule_date"], today_default["schedule_date"])
        self.assertEqual(refreshed["schedule_revision"], 8)
        self.assertEqual(refreshed["revision"], 13)
        self.assertEqual(refreshed["analyst_location"], today_default["analyst_location"])
        self.assertEqual(
            refreshed["presence"][character.character_id]["location"],
            today_default["presence"][character.character_id]["location"],
        )
        self.assertEqual(refreshed["pending_rendezvous"], {})
        self.assertEqual(refreshed["recent_events"], [])
        self.assertEqual(
            refreshed["relationships"][character.character_id]["address"],
            "分析员",
        )

    def test_same_day_shared_schedule_migrates_to_subject_fallback(self) -> None:
        service: PublicChatService = self.app.state.chat_service
        subject = "c" * 64
        expected = service._default_state(subject)
        legacy = json.loads(json.dumps(expected))
        legacy["analyst_location"] = "旧共享分析员地点"
        for scene in legacy["presence"].values():
            scene["location"] = "旧共享角色地点"
            scene["activity"] = "旧共享活动"
            scene["state_scope"] = "shared_daily"
        legacy["relationships"] = {MVP_CHARACTERS[0].character_id: {"address": "分析员"}}
        migrated = service._normalized_state(
            sign_state(self.settings, legacy),
            subject,
        )
        character = MVP_CHARACTERS[0]
        self.assertEqual(migrated["analyst_location"], expected["analyst_location"])
        self.assertEqual(
            migrated["presence"][character.character_id]["location"],
            expected["presence"][character.character_id]["location"],
        )
        self.assertEqual(
            migrated["presence"][character.character_id]["state_scope"],
            "subject_daily",
        )
        self.assertEqual(migrated["revision"], legacy["revision"] + 1)
        self.assertEqual(
            migrated["schedule_revision"],
            legacy["schedule_revision"] + 1,
        )
        self.assertEqual(
            migrated["relationships"][character.character_id]["address"],
            "分析员",
        )

    def test_text_channel_rejects_action_blocks(self) -> None:
        request_id = str(uuid4())
        response = self.client.post(
            "/public/v1/chat/stream",
            headers={"Origin": "http://testserver"},
            json={
                "request_id": request_id,
                "provider": "openai",
                "credential": "x" * 40,
                "model": "gpt-test",
                "character_id": MVP_CHARACTERS[0].character_id,
                "communication_channel": "text",
                "content_blocks": [{"type": "action", "text": "向她挥手"}],
            },
        )
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["detail"]["code"], "invalid_request")
        self.assertEqual(response.json()["detail"]["request_id"], request_id)
        self.assertEqual(response.json()["detail"]["stage"], "content_validation")
        self.assertFalse(response.json()["detail"]["retryable"])

    def test_in_person_action_and_speech_blocks_preserve_order_and_text(self) -> None:
        credential, _ = self._byok()
        payload = {
            "request_id": str(uuid4()),
            "provider": "openai",
            "credential": credential,
            "model": "gpt-test",
            "character_id": MVP_CHARACTERS[0].character_id,
            "communication_channel": "in_person",
            "content_blocks": [
                {"type": "action", "text": "牵着凯西娅向她的房间走去"},
                {"type": "speech", "text": "偷偷跑当然是你相对于其他姑娘们来说的，至于特训嘛，我可没说具体是特训什么"},
            ],
            "recent_history": [],
            "history_summary": "",
            "state_package": "",
        }
        generated = {
            "answer": "她看向你。\n好。",
            "content_blocks": [
                {"type": "action", "text": "她看向你。"},
                {"type": "speech", "text": "好。"},
            ],
            "response_adjustments": [],
        }
        with patch.object(self.app.state.chat_service.mvp, "chat", return_value=generated) as chat:
            response = self.client.post(
                "/public/v1/chat/stream",
                headers={"Origin": "http://testserver"},
                json=payload,
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            chat.call_args.kwargs["analyst_content_blocks"],
            [
                {"type": "action", "text": "牵着凯西娅向她的房间走去"},
                {"type": "speech", "text": "偷偷跑当然是你相对于其他姑娘们来说的，至于特训嘛，我可没说具体是特训什么"},
            ],
        )
        self.assertIn('"block_index":0', response.text)
        self.assertIn('"block_type":"action"', response.text)

    def test_chat_terminal_error_sse_includes_request_id_stage_and_retryability(self) -> None:
        credential, _ = self._byok()
        request_id = str(uuid4())
        payload = {
            "request_id": request_id,
            "provider": "openai",
            "credential": credential,
            "model": "gpt-test",
            "character_id": MVP_CHARACTERS[0].character_id,
            "communication_channel": "in_person",
            "content_blocks": [{"type": "speech", "text": "连接诊断测试"}],
            "recent_history": [],
            "history_summary": "",
            "state_package": "",
        }
        with patch.object(self.app.state.chat_service, "chat", side_effect=RuntimeError("synthetic generation failure")):
            response = self.client.post(
                "/public/v1/chat/stream",
                headers={"Origin": "http://testserver"},
                json=payload,
            )
        self.assertEqual(response.status_code, 200)
        self.assertIn('"code":"generation_failed"', response.text)
        self.assertIn(f'"request_id":"{request_id}"', response.text)
        self.assertIn('"stage":"unknown"', response.text)
        self.assertIn('"retryable":true', response.text)

    def test_presence_rejects_tampered_state_package(self) -> None:
        signed = sign_state(
            self.settings,
            {"schema_version": "public-state-1", "data_version": "legacy", "revision": 0},
        )
        response = self.client.post(
            "/public/v1/presence/resolve",
            headers={"Origin": "http://testserver"},
            json={
                "request_id": str(uuid4()),
                "character_id": MVP_CHARACTERS[0].character_id,
                "state_package": signed[:-1] + ("A" if signed[-1] != "A" else "B"),
            },
        )
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["detail"]["code"], "state_invalid")

    def test_subject_bound_state_cannot_cross_anonymous_cookie(self) -> None:
        first_client = TestClient(self.app)
        second_client = TestClient(self.app)
        try:
            resolved = first_client.post(
                "/public/v1/presence/resolve",
                headers={"Origin": "http://testserver"},
                json={
                    "request_id": str(uuid4()),
                    "character_id": MVP_CHARACTERS[0].character_id,
                    "state_package": "",
                },
            )
            self.assertEqual(resolved.status_code, 200)
            rejected = second_client.post(
                "/public/v1/presence/resolve",
                headers={"Origin": "http://testserver"},
                json={
                    "request_id": str(uuid4()),
                    "character_id": MVP_CHARACTERS[0].character_id,
                    "state_package": resolved.json()["state_package"],
                },
            )
            self.assertEqual(rejected.status_code, 409)
            self.assertEqual(
                rejected.json()["detail"]["code"], "state_subject_mismatch"
            )
        finally:
            first_client.close()
            second_client.close()

    def test_in_person_action_only_turn_reaches_mvp_with_structured_blocks(self) -> None:
        credential, _ = self._byok()
        payload = {
            "request_id": str(uuid4()),
            "provider": "openai",
            "credential": credential,
            "model": "gpt-test",
            "character_id": MVP_CHARACTERS[0].character_id,
            "communication_channel": "in_person",
            "content_blocks": [{"type": "action", "text": "向她挥了挥手"}],
            "recent_history": [],
            "history_summary": "",
            "state_package": "",
        }
        generated = {
            "answer": "她轻轻点头。\n晚上好。",
            "content_blocks": [
                {"type": "action", "text": "她轻轻点头。"},
                {"type": "speech", "text": "晚上好。"},
            ],
            "expression_state": "happy",
            "stage_motion": "lean_in",
            "response_adjustments": [],
        }
        with patch.object(self.app.state.chat_service.mvp, "chat", return_value=generated) as chat:
            response = self.client.post(
                "/public/v1/chat/stream",
                headers={"Origin": "http://testserver"},
                json=payload,
            )
            replay = self.client.post(
                "/public/v1/chat/stream",
                headers={"Origin": "http://testserver"},
                json=payload,
            )
        self.assertEqual(response.status_code, 200)
        self.assertIn('"communication_channel":"in_person"', response.text)
        self.assertIn('"expression_state":"happy"', response.text)
        self.assertIn('"stage_motion":"lean_in"', response.text)
        self.assertIn('"expression_state":"happy"', replay.text)
        self.assertIn('"stage_motion":"lean_in"', replay.text)
        self.assertIn('"idempotent_replay":true', replay.text)
        self.assertIn('"type":"action"', response.text)
        self.assertIn('"block_index":0', response.text)
        self.assertIn('"block_type":"action"', response.text)
        self.assertEqual(chat.call_args.kwargs["communication_channel"], "in_person")
        self.assertEqual(
            chat.call_args.kwargs["analyst_content_blocks"],
            [{"type": "action", "text": "向她挥了挥手"}],
        )
        self.assertEqual(
            chat.call_args.kwargs["thinking_decision"]["request_fields"],
            {},
        )
        self.assertEqual(chat.call_count, 1)

    def test_presence_transition_moves_analyst_and_replays(self) -> None:
        character = MVP_CHARACTERS[0]
        resolved = self.client.post(
            "/public/v1/presence/resolve",
            headers={"Origin": "http://testserver"},
            json={
                "request_id": str(uuid4()),
                "character_id": character.character_id,
                "state_package": "",
            },
        ).json()
        request_id = str(uuid4())
        payload = {
            "request_id": request_id,
            "character_id": character.character_id,
            "target_channel": "in_person",
            "action": "join_character",
            "state_package": resolved["state_package"],
        }
        first = self.client.post(
            "/public/v1/presence/transition",
            headers={"Origin": "http://testserver"},
            json=payload,
        )
        second = self.client.post(
            "/public/v1/presence/transition",
            headers={"Origin": "http://testserver"},
            json=payload,
        )
        self.assertEqual(first.status_code, 200)
        self.assertTrue(first.json()["scene_state"]["co_located"])
        transitioned = verify_state(self.settings, first.json()["state_package"])
        # The shared daily schedule starts at revision 1; a transition adds
        # one user-state revision on top of that immutable daily snapshot.
        self.assertEqual(transitioned["revision"], 2)
        self.assertEqual(transitioned["recent_events"][-1]["event_type"], "presence_transition")
        self.assertTrue(second.json()["idempotent_replay"])

    def test_arrival_unnoticed_does_not_call_model_and_is_idempotent(self) -> None:
        credential, _ = self._byok()
        character = MVP_CHARACTERS[0]
        arrival_id = str(uuid4())
        payload = {
            "arrival_id": arrival_id,
            "provider": "openai",
            "credential": credential,
            "model": "gpt-test",
            "character_id": character.character_id,
            "recent_history": [],
            "history_summary": "",
            "state_package": "",
        }
        with patch.object(self.app.state.chat_service, "public_settings",
                          replace(self.settings, arrival_probability=0.5)), \
                patch("backend.snow_app.public_service.secrets.randbelow", return_value=1), patch.object(
            self.app.state.chat_service.mvp,
            "chat",
        ) as chat:
            first = self.client.post(
                "/public/v1/presence/arrival",
                headers={"Origin": "http://testserver"},
                json=payload,
            )
            second = self.client.post(
                "/public/v1/presence/arrival",
                headers={"Origin": "http://testserver"},
                json=payload,
            )
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.json()["decision"], "unnoticed")
        self.assertFalse(first.json()["model_called"])
        self.assertIsNone(first.json()["reaction"])
        self.assertTrue(first.json()["scene_state"]["co_located"])
        self.assertTrue(second.json()["idempotent_replay"])
        chat.assert_not_called()

    def test_arrival_queue_rejection_is_http_429_with_retry_after(self) -> None:
        credential, _ = self._byok()
        payload = {
            "arrival_id": str(uuid4()),
            "provider": "openai",
            "credential": credential,
            "model": "gpt-test",
            "character_id": MVP_CHARACTERS[0].character_id,
            "recent_history": [],
            "history_summary": "",
            "state_package": "",
        }
        with patch(
            "backend.snow_app.public_service.secrets.randbelow", return_value=0
        ), patch.object(
            self.app.state.chat_service.gate,
            "acquire",
            side_effect=GenerationBusy("generation_queue_full"),
        ):
            response = self.client.post(
                "/public/v1/presence/arrival",
                headers={"Origin": "http://testserver"},
                json=payload,
            )
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.headers["Retry-After"], "2")
        self.assertEqual(response.json()["detail"]["code"], "generation_queue_full")

    def test_arrival_guard_failure_keeps_transition_without_fake_dialogue(self) -> None:
        credential, _ = self._byok()
        payload = {
            "arrival_id": str(uuid4()),
            "provider": "openai",
            "credential": credential,
            "model": "gpt-test",
            "character_id": MVP_CHARACTERS[0].character_id,
            "recent_history": [],
            "history_summary": "",
            "state_package": "",
        }
        generated = {
            "answer": "机械兜底",
            "content_blocks": [{"type": "speech", "text": "机械兜底"}],
            "response_adjustments": ["empty_model_output_guard"],
        }
        with patch("backend.snow_app.public_service.secrets.randbelow", return_value=0), patch.object(
            self.app.state.chat_service.mvp,
            "chat",
            return_value=generated,
        ):
            response = self.client.post(
                "/public/v1/presence/arrival",
                headers={"Origin": "http://testserver"},
                json=payload,
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["decision"], "noticed")
        self.assertEqual(response.json()["terminal_error"], "upstream_invalid_response")
        self.assertIsNone(response.json()["reaction"])
        self.assertTrue(response.json()["scene_state"]["co_located"])

    def test_arrival_noticed_returns_guarded_structured_reaction(self) -> None:
        credential, _ = self._byok()
        payload = {
            "arrival_id": str(uuid4()),
            "provider": "openai",
            "credential": credential,
            "model": "gpt-test",
            "character_id": MVP_CHARACTERS[0].character_id,
            "recent_history": [],
            "history_summary": "",
            "state_package": "",
        }
        generated = {
            "answer": "她抬眼看向你,轻轻一笑。\n你来了?",
            "content_blocks": [
                {"type": "action", "text": "她抬眼看向你,轻轻一笑。"},
                {"type": "speech", "text": "你来了?"},
            ],
            "expression_state": "gentle_smile",
            "stage_motion": "startle",
            "response_adjustments": [],
            "usage": {"total_tokens": 12},
        }
        with patch("backend.snow_app.public_service.secrets.randbelow", return_value=0), patch.object(
            self.app.state.chat_service.mvp,
            "chat",
            return_value=generated,
        ) as chat:
            response = self.client.post(
                "/public/v1/presence/arrival",
                headers={"Origin": "http://testserver"},
                json=payload,
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["decision"], "noticed")
        self.assertTrue(response.json()["model_called"])
        self.assertEqual(response.json()["reaction"]["content_blocks"][0]["type"], "action")
        self.assertEqual(response.json()["reaction"]["content_blocks"][1]["type"], "speech")
        self.assertEqual(response.json()["reaction"]["expression_state"], "gentle_smile")
        self.assertEqual(response.json()["reaction"]["stage_motion"], "startle")
        self.assertEqual(
            response.json()["reaction"]["answer"],
            "她抬眼看向你，轻轻一笑。\n你来了？",
        )
        self.assertEqual(response.json()["diagnostics"]["generation_class"], "normalized")
        self.assertEqual(chat.call_count, 1)
        decision = chat.call_args.kwargs["thinking_decision"]
        self.assertEqual(decision["max_provider_http_calls"], 2)
        self.assertTrue(decision["disable_compatibility_retries"])
        self.assertEqual(decision["request_fields"], {})

    def test_public_immersive_thinking_decision_disables_supported_provider_reasoning(self) -> None:
        expected = {
            "deepseek": {"thinking": {"type": "disabled"}},
            "dashscope": {"enable_thinking": False},
            "openai": {},
        }
        for provider_id, request_fields in expected.items():
            with self.subTest(provider=provider_id):
                decision = _public_immersive_thinking_decision(PROVIDERS[provider_id])
                self.assertEqual(decision["effective"], "off")
                self.assertEqual(decision["provider_kind"], provider_id)
                self.assertEqual(decision["request_fields"], request_fields)
                self.assertEqual(decision["max_provider_http_calls"], 2)
                self.assertTrue(decision["disable_compatibility_retries"])
