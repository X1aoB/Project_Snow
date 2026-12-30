"""Public HTTP, sealed credentials and read-only replay with synthetic data."""
from __future__ import annotations

import json
from contextlib import asynccontextmanager
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.snow_app.accounts.routes import DOCUMENTS, PREFIX
from backend.snow_app.config import Settings
from backend.snow_app.mvp_policy import MVP_CHARACTERS
from backend.snow_app.public_contracts import ChatRequest, DialogueV2ChatRequest
from backend.snow_app.public_main import (
    _anonymous_cookie_name, _dialogue_v2_request_body, _model_request_body, _request_hash, create_app,
)
from backend.snow_app.public_security import subject_hash
from tests import group_fixtures
from tests.group_fixtures import events
from tests.test_account_routes import Site, settings_for
from tests.test_generation_latency_v2 import envelope, sse
from tests.test_public_request_recovery import settings


ORIGIN = {"Origin": "http://testserver"}
LOOKUP = {**ORIGIN, "X-Snow-Recovery-Only": "1"}
BASE = "https://relay.example.com/custom/v1"
CHAT = "/public/v1/chat/stream"
SESSION = {
    "provider": "relay", "api_key": "synthetic-fixture", "turnstile_token": "development-bypass",
    "accepted_transit_notice": True, "accepted_cost_notice": True, "accepted_local_history_notice": True,
    "base_url": BASE + "/chat/completions/",
}


def mock_relay(app, monkeypatch, handler):
    """Exercise real httpx response iteration with no external transport."""
    transport = httpx.MockTransport(handler)

    @asynccontextmanager
    async def stream(*args, **kwargs):
        async with httpx.AsyncClient(transport=transport) as upstream:
            async with upstream.stream(*args, **kwargs) as reply:
                yield reply

    monkeypatch.setattr(app.state.provider_http, "stream", stream)
    app.state.chat_service.mvp._model_http_client.close()
    app.state.chat_service.mvp._model_http_client = httpx.Client(transport=transport)


@pytest.fixture
def site(tmp_path, monkeypatch):
    monkeypatch.setattr("backend.snow_app.mvp_service._load_local_environment", lambda: None)
    public = replace(settings(), enabled_providers=("relay",), auto_create_schema=True,
                     verified_block_stream=True, chat_latency_v2=True)
    internal = Settings(data_root=tmp_path, runtime_root=tmp_path, chat_enabled=True,
                        embedding_model="fixture", allowed_origins=[], mvp_chat_enabled=True)
    app = create_app(public, internal)
    service = app.state.chat_service
    character = next(c for c in MVP_CHARACTERS if c.display_name == "里芙")
    monkeypatch.setattr(service.mvp, "_views", lambda: {character.character_id: {"character_id": character.character_id}})
    monkeypatch.setattr(service.mvp, "retrieve", lambda *_args, **_kwargs: {
        "character": character, "question_focus": "casual_check_in", "conversation_mode": "natural_chat",
        "mode": "immersive", "query_intents": (), "hits": [], "provisional_relations": [],
        "fusion": "fixture", "vector_available": False, "session_context": {"turns": []},
    })
    monkeypatch.setattr(service, "sticker_candidates", lambda **_kwargs: [])
    with TestClient(app) as client:
        yield app, client, character.character_id


def test_relay_address_errors_never_issue_credentials_or_attempt_discovery(site):
    _, client, _ = site
    for address in ("", BASE + "/x" * 128, BASE + "?debug", "http://relay.example.com/v1",
                    "https://[relay.example.com/v1", "https://relay.internal/v1"):
        result = client.post("/public/v1/byok/session", headers=ORIGIN, json={**SESSION, "base_url": address})
        assert result.status_code == 422 and result.json()["detail"]["code"] == "relay_url_invalid"
        assert "credential" not in result.text and "synthetic-fixture" not in result.text
    invalid = client.post("/public/v1/byok/session", headers=ORIGIN, json={**SESSION, "api_key": ""})
    assert invalid.json()["detail"]["code"] == "invalid_request"


@pytest.mark.parametrize("length", [160, 161, 200])
@pytest.mark.parametrize("finish", ["stop", None])
def test_relay_session_discovery_full_single_chat_and_exact_receipt(site, monkeypatch, length, finish):
    app, client, cid = site
    model = "chat-" + "雪" * (length - 6) + "🌨"
    calls = []

    def handler(request):
        calls.append((request.method, str(request.url)))
        if request.method == "GET":
            return httpx.Response(200, json={"data": [{"id": model}, {"id": "x" * 201}]})
        body = json.loads(request.content)
        assert body["model"] == model
        assert "response_format" not in body and "stream" not in body
        return httpx.Response(200, text=sse([envelope("早上好。")], finish=finish, usage={"total_tokens": 7}))

    mock_relay(app, monkeypatch, handler)
    issued = client.post("/public/v1/byok/session", headers=ORIGIN, json=SESSION)
    assert issued.status_code == 200 and issued.json()["relay_host"] == "relay.example.com"
    line = {"provider": "relay", "credential": issued.json()["credential"]}
    found = client.post("/public/v1/byok/models", headers=ORIGIN, json={**line, "request_id": str(uuid4())})
    assert found.json()["chat_models"] == [model]
    request = {**line, "request_id": str(uuid4()), "model": model, "character_id": cid, "message": "早上好"}
    first = client.post(CHAT, headers={**ORIGIN, "X-Snow-Stream-Version": "2"}, json=request)
    assert first.status_code == 200
    del request["credential"]
    replay = client.post(CHAT, headers=LOOKUP, json=request)
    assert replay.status_code == 200 and dict(events(replay))["meta"]["idempotent_replay"]
    for result in (first, replay):
        packets = dict(events(result))
        key = "done" if finish else "error"
        assert packets[key]["usage"]["provider_calls"] == 1
        if finish:
            assert packets[key]["usage"]["total_tokens"] == 7
            assert packets[key]["content_blocks"] == [{"type": "message", "text": "早上好。"}]
        else:
            assert packets[key]["code"] == "provider_stream_incomplete"
            assert packets[key]["stage"] == "provider" and packets[key]["request_id"] == request["request_id"]
            assert {"committed_block", "delta", "done"}.isdisjoint(packets)
    assert calls == [("GET", BASE + "/models"), ("POST", BASE + "/chat/completions")]


def test_hosted_relay_keeps_its_sealed_prefix_across_devices_and_recovery_after_withdrawal(tmp_path, monkeypatch):
    running = Site(settings_for(tmp_path, enabled_providers=("relay",), group_chat_v1=True,
                                qdrant_url="", embedding_url="", neo4j_uri=""))
    running.app.state.group_service.sources = group_fixtures.Sources()
    model = "chat-" + "m" * 155
    calls = []

    def handler(req):
        calls.append((req.method, str(req.url)))
        if req.method == "GET":
            return httpx.Response(200, json={"data": [{"id": model}]})
        assert json.loads(req.content)["model"] == model
        return httpx.Response(200, text=sse([group_fixtures.output()], usage={"total_tokens": 7}))

    mock_relay(running.app, monkeypatch, handler)
    with TestClient(running.app):
        first, other = running.browser(), running.browser()
        first.sign_in()
        other.sign_in()
        first.post("/public/v1/byok/session", **SESSION, store="account",
                   accepted_key_hosting=DOCUMENTS["key_hosting"])
        line = other.get()["line"]
        assert set(line) == {"provider", "credential", "model", "retention", "expires_ms"}
        discovery = {"provider": "relay", "request_id": str(uuid4()), "credential": line["credential"]}
        assert other.post("/public/v1/byok/models", **discovery)["chat_models"] == [model]
        other.post(PREFIX + "/line", action="model", model=model)
        assert other.post(PREFIX + "/line", 422, action="model", model=model + "x") == "hosted_model_too_long"
        assert first.get()["line"]["model"] == model
        request = group_fixtures.envelope()
        request["chat"].update(provider="relay", credential=line["credential"], model=model)
        path = "/public/v2/group/chat/stream"
        sent = other.client.post(path, headers=ORIGIN, json=request)
        assert dict(events(sent))["state"]["usage"]["total_tokens"] == 7
        first.post(PREFIX + "/line", action="withdraw")
        assert other.post("/public/v1/byok/models", 401, **discovery) == "line_expired"
        del request["chat"]["credential"]
        replay = other.client.post(path, headers=LOOKUP, json=request)
        assert dict(events(replay))["state"]["idempotent_replay"]
        assert calls == [("GET", BASE + "/models"), ("POST", BASE + "/chat/completions")]


@pytest.mark.parametrize("v2", [False, True])
def test_credential_free_snapshot_reads_only_original_receipt_even_when_it_arrives_late(site, v2):
    app, client, cid = site
    store = app.state.public_store
    rid = str(uuid4())
    path = "/public/v2/chat/stream" if v2 else CHAT
    chat = {"request_id": rid, "provider": "relay", "model": "synthetic-chat",
            "character_id": cid, "message": "synthetic"}
    snapshot = {"protocol": "public-dialogue-v2", "chat": chat, "segment_id": str(uuid4())} if v2 else chat
    # No header means a normal generation, still requiring the original credential contract.
    assert client.post(path, headers=ORIGIN, json=snapshot).status_code == 422
    bad_headers = {**ORIGIN, "X-Snow-Recovery-Only": "0"}
    assert client.post(path, headers=bad_headers, json=snapshot).status_code == 422
    subject = subject_hash(client.cookies.get(_anonymous_cookie_name(app.state.public_settings)))
    issued = ChatRequest(**chat, credential="synthetic-expired-credential")
    original = _dialogue_v2_request_body(DialogueV2ChatRequest(
        chat=issued, segment_id=snapshot["segment_id"])) if v2 else _model_request_body(issued)
    claim = store.claim_request
    with patch.object(store, "claim_request", side_effect=AssertionError("unexpected claim")), \
            patch("backend.snow_app.public_main.open_byok_credential", side_effect=AssertionError("unexpected auth")):
        miss = client.post(path, headers=LOOKUP, json=snapshot)
        assert miss.status_code == 410 and miss.json()["detail"]["code"] == "request_result_unavailable"
        assert miss.json()["detail"]["retryable"] is False
        assert claim(rid, subject, _request_hash(original))[0] == "claimed"
        store.complete_request(rid, {"answer": "synthetic reply", "diagnostics": {"timings_ms": {"provider_http_calls": 1}}})
        late = client.post(path, headers=LOOKUP, json=snapshot)
        assert late.status_code == 200 and dict(events(late))["meta"]["idempotent_replay"]
        assert dict(events(late))["done"]["usage"]["provider_calls"] == 1
        chat["credential"] = "synthetic-replaced-credential"
        assert client.post(path, headers=LOOKUP, json=snapshot).status_code == 200
        chat["model"] = "different-chat"
        assert client.post(path, headers=LOOKUP, json=snapshot).status_code == 409
        chat["model"] = issued.model
        old_session = dict(client.cookies)
        client.cookies.clear()
        assert client.post(path, headers=LOOKUP, json=snapshot).status_code == 409
        client.cookies.clear()
        client.cookies.update(old_session)
        with store.begin() as db:
            db.execute(text("UPDATE public_request_cache SET expires_at='2000-01-01' WHERE request_id=:rid"),
                       {"rid": rid})
        expired = client.post(path, headers=LOOKUP, json=snapshot)
        assert expired.status_code == 410 and not expired.json()["detail"]["retryable"]
