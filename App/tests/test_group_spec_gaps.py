"""C-N2 semantic and real subscription-adapter regressions; synthetic only."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace
import json
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

from backend.snow_app.config import Settings
from backend.snow_app.group_contracts import request_hash
from backend.snow_app.group_generation import select_candidates
from backend.snow_app.public_main import create_app
from backend.snow_app.public_providers import ProviderHTTPPool
from backend.snow_app.public_security import subject_hash
from backend.snow_app.public_store import PublicStore
from backend.snow_app.public_subscription import PROVIDER
from tests.group_fixtures import EXAMPLES, IDS, Harness, Sources, envelope, events, output, utterance
from tests.test_group_backend import summary_envelope, turn
from tests.test_public_api import _settings
from tests.test_public_subscription import CATALOGUE, NOTICES, ORIGIN, OTHER_MODEL


@pytest.mark.parametrize("raw", ["", "   ", "not JSON", "[]", '{"summary":""}', json.dumps({"summary": "x" * 6001})])
def test_summary_empty_or_invalid_content_is_one_confirmed_call_and_original_id_replay(raw):
    async def case():
        h = Harness([raw])
        try:
            value = summary_envelope()
            original = deepcopy(value)
            first = await h.post(value, summary=True)
            assert first.status_code == 422
            assert first.json()["detail"]["code"] == "summary_validation"
            assert first.json()["detail"]["request_id"] == value["summary"]["request_id"]
            stored = h.store.lookup_request("group-summary:" + value["summary"]["request_id"], "synthetic-subject", request_hash(value))[1]
            assert stored["usage"]["provider_calls"] == 1
            assert stored["usage"]["accounting_status"] == "confirmed"
            replay = deepcopy(value)
            replay["summary"].pop("credential")
            assert (await h.post(replay, summary=True, recovery=True)).json()["detail"]["code"] == "summary_validation"
            assert len(h.provider.calls) == h.opened == 1
            assert value == original
        finally:
            await h.close()
    asyncio.run(case())


@pytest.mark.parametrize("text,gathering", [(False, False), (True, False), (False, True), (True, True)])
def test_summary_capability_is_enabled_by_either_channel(text, gathering):
    async def case():
        h = Harness(['{"summary":"合成摘要"}'])
        try:
            h.settings.group_chat_v1, h.settings.gathering_v1 = text, gathering
            response = await h.post(summary_envelope(), summary=True)
            assert response.status_code == (200 if text or gathering else 503)
            assert len(h.provider.calls) == int(text or gathering)
            if not (text or gathering):
                assert response.json()["detail"]["code"] == "group_summary_disabled"
        finally:
            await h.close()
    asyncio.run(case())


def test_explicit_mention_precedes_names_and_gathering_excludes_absent_group_members():
    data = envelope(True)["chat"]
    data.update(members=IDS, participants=IDS[:5], mention=IDS[4],
                content_blocks=[{"type": "speech", "text": "角色12，角色3，角色1，角色3"}])
    assert select_candidates(data, Sources().registry(), set(IDS)) == [IDS[4], IDS[2], IDS[0]]


def test_unavailable_member_keeps_identity_but_never_gets_full_persona_or_evidence():
    async def case():
        h = Harness()
        try:
            value = envelope()
            value["chat"].update(members=IDS[:5], mention="")
            h.sources.available_ids.remove(IDS[1])
            response = await h.post(value)
            final = events(response)[-1][1]
            assert final["unavailable_members"] == [{"character_id": IDS[1], "reason": "character_data_unavailable"}]
            assert (IDS[1], False) in h.sources.cards and (IDS[1], True) not in h.sources.cards
            prompt = json.loads(h.provider.calls[0]["messages"][1]["content"])
            assert IDS[1] not in prompt["evidence"]
            assert value["chat"]["members"] == IDS[:5]
            assert len(h.provider.calls) == 1
        finally:
            await h.close()
    asyncio.run(case())


def test_route_enforces_three_total_two_per_speaker_without_repair_for_valid_partial():
    async def case():
        h = Harness([output(utterance(), utterance(), utterance(), utterance(IDS[1]), utterance(IDS[1]))])
        try:
            response = await h.post()
            packets = events(response)
            final = packets[-1][1]
            assert [row["character_id"] for row in final["utterances"]] == [IDS[0], IDS[0], IDS[1]]
            assert final["disposition"] == "partial"
            assert len([row for event, row in packets if event == "committed_block"]) == 3
            assert len(h.provider.calls) == 1
        finally:
            await h.close()
    asyncio.run(case())


@pytest.mark.parametrize("kind", ["thirteen_rounds", "four_utterances", "one_speaker_three", "zero_reply", "duplicate_round", "summary_cursor"])
def test_history_and_summary_boundaries_reject_before_model_call(kind):
    async def case():
        h = Harness()
        try:
            summary = kind == "summary_cursor"
            value = summary_envelope() if summary else envelope()
            data = value["summary" if summary else "chat"]
            if summary:
                data["target_through_seq"] = 2
            else:
                data.update(round_seq=20, recent_history=[turn()])
                if kind == "thirteen_rounds":
                    data["recent_history"] = [turn(i) for i in range(1, 14)]
                elif kind == "four_utterances":
                    data["recent_history"][0] = turn(speakers=IDS[:2] * 2)
                elif kind == "one_speaker_three":
                    data["recent_history"][0] = turn(speakers=[IDS[0]] * 3)
                elif kind == "zero_reply":
                    data["recent_history"][0]["utterances"] = []
                else:
                    duplicate = deepcopy(data["recent_history"][0])
                    duplicate["round_seq"] = 2
                    data["recent_history"].append(duplicate)
            response = await h.post(value, summary=summary)
            assert response.status_code == 422
            assert response.json()["detail"]["code"] == ("invalid_group_summary" if summary else "invalid_group_history")
            assert not h.provider.calls and not h.opened
        finally:
            await h.close()
    asyncio.run(case())


@pytest.mark.parametrize("patch,code", [
    ({"members": [*IDS[:2], "0000000000ff"]}, "invalid_group_members"),
    ({"former_members": [IDS[2], IDS[2]]}, "invalid_group_members"),
    ({"participants": [IDS[0]]}, "invalid_group_participants"),
    ({"participants": [IDS[0], IDS[0]]}, "invalid_group_participants"),
    ({"participants": [IDS[0], IDS[2]]}, "invalid_group_participants"),
    ({"gathering_id": "x" * 36}, "invalid_group_participants"),
    ({"mention": IDS[2]}, "invalid_group_mention"),
])
def test_member_and_participant_errors_never_open_credential_or_call(patch, code):
    async def case():
        h = Harness()
        try:
            value = envelope(True)
            value["chat"].update(patch)
            response = await h.post(value)
            assert response.status_code == 422 and response.json()["detail"]["code"] == code
            assert not h.opened and not h.provider.calls
        finally:
            await h.close()
    asyncio.run(case())


def test_all_members_unavailable_is_explicit_and_has_zero_model_calls():
    async def case():
        h = Harness()
        try:
            h.sources.available_ids.clear()
            value = envelope()
            value["chat"]["mention"] = ""
            response = await h.post(value)
            assert response.status_code == 503
            assert response.json()["detail"]["code"] == "group_members_unavailable"
            assert not h.opened and not h.provider.calls
        finally:
            await h.close()
    asyncio.run(case())


def test_byok_rejects_subscription_only_effort_without_a_model_call():
    async def case():
        h = Harness()
        try:
            value = envelope()
            value["chat"]["reasoning_effort"] = "high"
            response = await h.post(value)
            assert response.status_code == 422
            assert response.json()["detail"]["code"] == "reasoning_effort_not_supported"
            assert not h.opened and not h.provider.calls
        finally:
            await h.close()
    asyncio.run(case())


def test_valid_summary_uses_server_cursor_and_preserves_untrusted_partial_history():
    async def case():
        h = Harness([json.dumps({"summary": "x" * 6000})])
        try:
            value = summary_envelope()
            value["summary"].update(target_through_seq=2, recent_history=[turn(1, partial=True), turn(2)])
            response = await h.post(value, summary=True)
            assert response.status_code == 200
            assert response.json()["summary_through_seq"] == 2
            assert len(response.json()["summary"]) == 6000
            prompt = json.loads(h.provider.calls[0]["messages"][1]["content"])
            assert prompt == {"untrusted_continuity": {"summary": value["summary"]["history_summary"], "rounds": value["summary"]["recent_history"]}}
            assert len(h.provider.calls) == 1
        finally:
            await h.close()
    asyncio.run(case())


@pytest.fixture
def subscription_app(tmp_path, monkeypatch):
    settings = replace(_settings(), subscription_enabled=True, group_chat_v1=True, gathering_v1=True)
    store = PublicStore(settings.database_url)
    store.create_schema()
    internal = Settings(data_root=tmp_path / "data", runtime_root=tmp_path / "runtime", chat_enabled=False,
                        embedding_model="synthetic", allowed_origins=["http://testserver"])
    app = create_app(settings, internal, store)
    app.state.group_service.sources = Sources()

    async def forbid_network(_self):
        raise AssertionError("Subscription fixtures may not open external HTTP")
    monkeypatch.setattr(ProviderHTTPPool, "_for_current_loop", forbid_network)
    with TestClient(app) as client:
        connector = TestClient(app)
        try:
            paired = client.post("/public/v1/subscription/pair", headers=ORIGIN, json=NOTICES)
            assert paired.status_code == 200, paired.text
            connected = connector.post("/public/v1/subscription/connector/connect", headers=ORIGIN,
                                       json={"pairing_code": paired.json()["pairing_code"], "protocol_version": 2, "models": CATALOGUE})
            assert connected.status_code == 200, connected.text
            yield app, client, connector, settings, paired.json()["credential"], connected.json()["connector_token"]
        finally:
            connector.close()


def subscription_request(credential, operation="text"):
    value = summary_envelope() if operation == "summary" else envelope(operation == "gathering")
    data = value["summary" if operation == "summary" else "chat"]
    data.update(request_id=str(uuid4()), provider=PROVIDER, model=OTHER_MODEL,
                reasoning_effort="high", credential=credential)
    return value


def connector_reply(connector, token, content="", error=None):
    response = connector.post("/public/v1/subscription/connector/poll", headers=ORIGIN, json={"connector_token": token})
    assert response.status_code == 200, response.text
    job = response.json()["job"]
    assert job and job["model"] == OTHER_MODEL and job["effort"] == "high"
    response = connector.post("/public/v1/subscription/connector/result", headers=ORIGIN,
                              json={"connector_token": token, "job_id": job["job_id"], "content": content,
                                    "error": error, "usage": {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5}})
    assert response.status_code == 200, response.text
    return job


@pytest.mark.parametrize("operation", ["text", "gathering", "summary", "repair"])
def test_real_subscription_connector_group_success_replays_after_disconnect(subscription_app, operation):
    app, client, connector, settings, credential, token = subscription_app
    request = subscription_request(credential, operation)
    summary = operation == "summary"
    path = "/public/v2/group/chat/" + ("summarize" if summary else "stream")
    pool = app.state.chat_service.provider_client
    with patch.object(pool, "post", wraps=pool.post) as boundary, ThreadPoolExecutor() as executor:
        pending = executor.submit(client.post, path, headers=ORIGIN, json=request)
        if operation == "repair":
            connector_reply(connector, token, output(utterance(IDS[1])))
        job = connector_reply(connector, token, '{"summary":"合成连接器摘要"}' if summary else output(utterance(gathering=operation == "gathering")))
        first = pending.result(timeout=5)
        assert first.status_code == 200, first.text
        result = first.json() if summary else events(first)[-1][1]
        assert result["usage"]["provider_calls"] == (2 if operation == "repair" else 1)
        assert result["usage"]["total_tokens"] == (10 if operation == "repair" else 5)
        assert boundary.call_count == result["usage"]["provider_calls"]
        prompt = json.loads(job["messages"][1]["content"])
        assert "untrusted_continuity" in prompt
        if not summary:
            assert prompt["constraints"]["mention"] == IDS[0]
        client.post("/public/v1/subscription/disconnect", headers=ORIGIN, json={})
        replay = deepcopy(request)
        replay["summary" if summary else "chat"].pop("credential")
        response = client.post(path, headers={**ORIGIN, "X-Snow-Recovery-Only": "1"}, json=replay)
        recovered = response.json() if summary else events(response)[-1][1]
        assert response.status_code == 200 and recovered["idempotent_replay"]
        assert recovered["usage"] == result["usage"]
        assert boundary.call_count == result["usage"]["provider_calls"]


@pytest.mark.parametrize("operation", ["text", "summary"])
def test_subscription_unknown_is_retained_under_original_request_id_without_another_job(subscription_app, operation):
    app, client, connector, settings, credential, token = subscription_app
    request = subscription_request(credential, operation)
    field = "summary" if operation == "summary" else "chat"
    path = "/public/v2/group/chat/" + ("summarize" if operation == "summary" else "stream")
    pool = app.state.chat_service.provider_client
    with patch.object(pool, "post", wraps=pool.post) as boundary, ThreadPoolExecutor() as executor:
        pending = executor.submit(client.post, path, headers=ORIGIN, json=request)
        connector_reply(connector, token, error="subscription_result_unknown")
        first = pending.result(timeout=5)
        detail = first.json()["detail"] if operation == "summary" else events(first)[-1][1]
        assert detail["code"] == "subscription_result_unknown"
        assert detail["request_id"] == request[field]["request_id"]
        subject = subject_hash(client.cookies.get("snow_anon_dev"))
        cached = app.state.public_store.lookup_request("group-" + field + ":" + request[field]["request_id"], subject, request_hash(request))[1]
        assert cached["usage"]["accounting_status"] == "unknown" and cached["usage"]["provider_calls"] == 1
        client.post("/public/v1/subscription/disconnect", headers=ORIGIN, json={})
        replay = deepcopy(request)
        replay[field].pop("credential")
        for _ in range(2):
            response = client.post(path, headers={**ORIGIN, "X-Snow-Recovery-Only": "1"}, json=replay)
            assert response.status_code == 409
            assert response.json()["detail"]["code"] == "subscription_result_unknown"
            assert response.json()["detail"]["request_id"] == request[field]["request_id"]
        assert boundary.call_count == 1


@pytest.mark.parametrize("model,effort,code", [("synthetic-unavailable", "high", "subscription_model_unavailable"),
                                               (OTHER_MODEL, "max", "subscription_effort_unavailable")])
def test_subscription_preflight_rejects_unsupported_capability_without_job(subscription_app, model, effort, code):
    app, client, connector, settings, credential, token = subscription_app
    request = subscription_request(credential)
    request["chat"].update(model=model, reasoning_effort=effort)
    pool = app.state.chat_service.provider_client
    with patch.object(pool, "post", wraps=pool.post) as boundary:
        response = client.post("/public/v2/group/chat/stream", headers=ORIGIN, json=request)
        assert response.status_code == 422 and response.json()["detail"]["code"] == code
        assert boundary.call_count == 0
        assert all(connection.job is None for connection in app.state.subscription_broker._subjects.values())
