"""No account, production runtime or external connection is used here."""
import asyncio
from dataclasses import replace
import json
from uuid import uuid4

import pytest

from backend.snow_app import local_activities as plays
from backend.snow_app.public_security import PublicSecurityError
from backend.snow_app.session_context import verify_session_memory
from tests.group_fixtures import Harness, IDS, Sources
from tests.test_public_api import _settings


class Cast(Sources):
    def __init__(self, public):
        super().__init__()
        self.public = public

    def card(self, cid, full=False):
        return {**super().card(cid, full), "name": "测试角色"}


def game(**changes):
    return {"request_id": str(uuid4()), "phase": "react", "kind": "poll",
            "participants": IDS[:3], "question": "选哪一杯？", "options": ["红茶", "绿茶"],
            "provider": "openai", "credential": "not-a-real-credential-example", "model": "general-chat", **changes}


def site(monkeypatch, responses):
    h = Harness(responses)
    h.settings.allow_insecure_dev = True
    h.settings.session_memory_v2 = True
    monkeypatch.setattr(plays, "GroupSources", Cast)

    @h.app.middleware("http")
    async def permitted(request, call_next):
        request.state.local_activities = request.headers.get("X-Test-Local") != "no"
        request.state.local_preview_byok = request.headers.get("X-Test-Connected") != "no"
        return await call_next(request)

    async def open_key(*_args):
        return {"api_key": "synthetic"}

    plays.install(h.app, h.settings, h.public, h.async_store, open_credential=open_key,
                  relay_spec=lambda spec, claims: spec, acquire=h.acquire, release=h.release_subject,
                  claim=lambda *args: h.async_store.call("claim_request", *args),
                  complete=lambda *args: h.async_store.call("complete_request", *args),
                  drop=lambda *args: h.async_store.call("release_request", *args))
    return h


BASE = "/public/v2/activities/"


def test_private_ballots_and_exact_recovery_do_not_publish_owners(monkeypatch):
    async def run():
        h = site(monkeypatch, ['{"choice":0,"text":"discarded"}', '{"choice":1}', '{"choice":0}'])
        try:
            data = game()
            result = await h.client.post(BASE + "play", json=data)
            assert result.status_code == 200
            public = result.json()
            assert public["counts"] == [2, 1]
            assert set(public) == {"request_id", "counts", "usage"}
            assert public["usage"]["provider_calls"] == 3 and public["usage"]["total_tokens"] == 45
            assert public["usage"]["accounting_status"] == "confirmed"
            for call in h.provider.calls:
                payload = json.loads(call["messages"][-1]["content"])
                assert payload["published"] == [] and set(payload) == {"activity", "speaker", "options", "prompt", "time", "place", "published"}
            key = {"request_id": data["request_id"]}
            assert (await h.client.post(BASE + "receipt", json=key)).json() == public
            assert (await h.client.post(BASE + "play", json=data)).json() == public
            assert (await h.client.post(BASE + "play", json=dict(data, question="另一题？"))).status_code == 409
            other = await h.client.post(BASE + "receipt", json=key, headers={"X-Test-Subject": "elsewhere"})
            assert other.status_code == 410
            assert len(h.provider.calls) == 3 and not h.owners
        finally:
            await h.close()
    asyncio.run(run())


def test_reject_incompatible_or_private_material_before_any_call(monkeypatch):
    async def run():
        h = site(monkeypatch, [])
        try:
            for data in [game(provider="CoDeX_SuBsCrIpTiOn"), game(provider="codex_subscription", reasoning_effort="high"),
                         game(reasoning_effort="high"), game(model="qwen3-tts-flash"), game(credential=""), game(history=[]), game(kind="unknown"),
                         game(published=["公开的投票之前不能有回答"]), game(options=["x"]), game(options=["x", "x"]),
                         game(phase="topic", published=["秘密"]), game(question="请输入密码"),
                         game(participants=IDS[:1]*2), game(participants=IDS[:7]), game(participants=["unknown"]),
                         game(kind="story", options=[]), game(kind="date", options=[])]:
                assert (await h.client.post(BASE + "play", json=data)).status_code == 422
            for restriction in ["X-Test-Local", "X-Test-Connected"]:
                assert (await h.client.post(BASE + "play", json=game(), headers={restriction: "no"})).status_code == 404
            assert not h.provider.calls and not h.owners
        finally:
            await h.close()
    asyncio.run(run())


def test_an_uncertain_attempt_is_covered_by_the_same_receipt(monkeypatch):
    async def run():
        h = site(monkeypatch, [TimeoutError(), '{"text":"合成续写"}'])
        try:
            data = game(kind="story", options=[], published=["测试开头"], participants=IDS[:1])
            response = await h.client.post(BASE + "play", json=data)
            assert response.json()["answers"] == [None]
            assert response.json()["usage"]["accounting_status"] == "unknown"
            assert response.json()["usage"]["provider_calls"] == 1
            assert (await h.client.post(BASE + "play", json=data)).json() == response.json()
            assert len(h.provider.calls) == 1 and not h.owners
        finally:
            await h.close()
    asyncio.run(run())


def test_only_independent_players_overlap_and_no_extra_request_is_dispatched(monkeypatch):
    async def run():
        h = site(monkeypatch, ['{"choice":0,"text":"选第一项"}'])
        try:
            data = game(kind="match", participants=IDS[:6])
            h.provider.wait = asyncio.Event()
            playing = asyncio.create_task(h.client.post(BASE + "play", json=data))
            await asyncio.wait_for(h.provider.entered.wait(), timeout=3)
            for _ in range(100):
                if len(h.provider.calls) == 2:
                    break
                await asyncio.sleep(.01)
            assert len(h.provider.calls) == 2
            duplicate = await h.client.post(BASE + "play", json=data)
            assert duplicate.status_code == 409
            assert (await h.client.post(BASE + "play", json=game())).status_code == 429
            h.provider.wait.set()
            result = (await playing).json()
            assert len(result["answers"]) == len(h.provider.calls) == 6
            assert result["usage"]["provider_calls"] == 6
            assert not h.owners
        finally:
            h.provider.wait.set()
            await h.close()
    asyncio.run(run())


def test_topic_only_public_prompt_and_single_speaker_story(monkeypatch):
    async def run():
        h = site(monkeypatch, ['{"text":"测试题","options":["甲","乙"]}', '{"text":"后续内容"}'])
        try:
            result = (await h.client.post(BASE + "play", json=game(phase="topic"))).json()
            assert result["answers"] == [{"text": "测试题", "options": ["甲", "乙"]}]
            assert len(h.provider.calls) == 1
            prompt = json.loads(h.provider.calls[0]["messages"][-1]["content"])
            assert len(prompt["present"]) == 3 and "speaker" not in prompt
            story = game(kind="story", participants=IDS[1:2], published=["第一位的公开续写"], options=[])
            result = (await h.client.post(BASE + "play", json=story)).json()
            assert result["answers"] == [{"text": "后续内容"}]
            prompt = json.loads(h.provider.calls[1]["messages"][-1]["content"])
            assert prompt["published"] == story["published"]
            assert prompt["speaker"]["persona"] == "合成人设"
        finally:
            await h.close()
    asyncio.run(run())


def test_only_participants_can_recall_and_no_fiction_is_signed():
    settings = replace(_settings(), session_memory_v2=True)
    data = plays.Note.model_validate({key: game()[key] for key in ("request_id", "participants", "kind")})
    memories = plays.journal_receipts(data, settings, Cast(None), "test-subject")
    assert set(memories) == set(data.participants)
    assert "选哪一杯" not in json.dumps(memories, ensure_ascii=False)
    assert plays.journal_receipts(data.model_copy(update={"kind":"story"}), settings, Cast(None), "test-subject") == {}
    assert plays.journal_receipts(data.model_copy(update={"kind":"truth"}), settings, Cast(None), "test-subject") == {}
    first = memories[IDS[0]]["proof"]
    assert verify_session_memory(settings, first, subject_hash="test-subject", character_id=IDS[0]).kind == "communicator_topic"
    for who, viewer in [("test-subject", IDS[-1]), ("other-owner", IDS[0])]:
        with pytest.raises(PublicSecurityError):
            verify_session_memory(settings, first, subject_hash=who, character_id=viewer)


def test_transport_error_stops_undispatched_voters_and_only_reconciles(monkeypatch):
    async def run():
        h = site(monkeypatch, [TimeoutError(), '{"choice":1}'])
        try:
            data = game(participants=IDS[:6])
            response = (await h.client.post(BASE + "play", json=data)).json()
            count = len(h.provider.calls)
            assert 1 <= count <= 2
            assert response["usage"]["accounting_status"] == "unknown"
            assert response["usage"]["provider_calls"] == count
            assert response["counts"] == [0, count - 1]
            assert (await h.client.post(BASE + "receipt", json={"request_id": data["request_id"]})).json() == response
            assert (await h.client.post(BASE + "play", json=data)).json() == response
            assert len(h.provider.calls) == count and not h.owners
        finally:
            await h.close()
    asyncio.run(run())
