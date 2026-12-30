"""Full synthetic HTTP stack through the real parser, prompt, provider and replay ledger."""
from base64 import b64decode
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from io import BytesIO
import json
from uuid import uuid4

import httpx
from PIL import Image
import pytest
from sqlalchemy import text

from backend.snow_app.chat_images import CHECK, STREAM, VISION_INSTRUCTION
from backend.snow_app.public_contracts import ChatRequest, DialogueV2ChatRequest
from backend.snow_app.public_main import _dialogue_v2_request_body, _model_request_body, _request_hash
from backend.snow_app.public_security import new_anonymous_id, sign_state, subject_hash
from tests import group_fixtures as group
from tests.group_fixtures import events
from tests.test_chat_images import picture
from tests.test_generation_latency_v2 import envelope
from tests.test_image_access import ORIGIN, RECOVERY, VisualProvider, credential
from tests.test_relay_api import mock_relay, site


V1 = "/public/v1/chat/stream"
V2 = "/public/v2/chat/stream"
GROUP = "/public/v2/group/chat/stream"


def send(client, payload, *, route="v1", image=None, headers=None):
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
    return client.post(STREAM, content=raw + (image if image is not None else picture()), headers={
        **ORIGIN, "Content-Type": "application/octet-stream", "X-Snow-Chat-Route": route,
        "X-Snow-Envelope-Bytes": str(len(raw)), "X-Snow-Image-Consent": "1", "X-Snow-Stream-Version": "2",
        **(headers or {}),
    })


@pytest.fixture
def chat(site, monkeypatch):
    app, client, cid = site
    settings = app.state.public_settings
    vars(settings).update(enabled_providers=("openai", "relay", "deepseek", "dashscope", "zhipu", "moonshot",
                                             "gemini", "xai"),
                          dialogue_domains_v2=True, session_memory_v2=True, group_chat_v1=True, gathering_v1=True,
                          group_features=("mentions", "continue_chat", "shared_memory"))
    app.state.group_service.sources = group.Sources()
    client.cookies.set("snow_anon_dev", new_anonymous_id())
    line = {"provider": "openai", "model": "gpt-5-mini", "credential": credential(client, "openai")}
    return client, {**line, "character_id": cid, "message": "[图片]", "request_id": str(uuid4())}


def colocate(client, body):
    app = client.app
    subject = subject_hash(client.cookies["snow_anon_dev"])
    world = app.state.chat_service._default_state(subject)
    world["analyst_location"] = world["presence"][body["character_id"]]["location"]
    body.update(communication_channel="in_person", state_package=sign_state(app.state.public_settings, world))


def received_picture(body, *, prefix=True):
    system, user = body["messages"]
    assert VISION_INSTRUCTION in system["content"]
    assert user["role"] == "user" and len(user["content"]) == 2
    prompt, image = user["content"]
    assert prompt["type"] == "text" and image["type"] == "image_url"
    url = image["image_url"]["url"]
    assert url.startswith("data:image/jpeg;base64,") is prefix
    decoded = Image.open(BytesIO(b64decode(url.split(",")[-1])))
    assert decoded.format == "JPEG" and decoded.size == (32, 16)
    assert not decoded.getexif()
    return prompt["text"], url


def single_provider(client, monkeypatch, *, channel="message", failure="", status=200):
    calls = []

    def respond(request):
        body = json.loads(request.content)
        calls.append((str(request.url), body))
        if failure == "timeout":
            raise httpx.ReadTimeout("synthetic-private-provider-id")
        if status == 400:
            return httpx.Response(400, json={"error": {"type": "invalid_request_error",
                "code": "unsupported_parameter", "param": "max_tokens", "message": "synthetic-private-provider-id"}})
        data = json.loads(envelope("红色很显眼。", channel=channel))
        data["memory_candidates"] = [{"kind": "shared_scene_event", "value": "synthetic-private-vision"}]
        answer = json.dumps(data, ensure_ascii=False)
        if failure == "echo":
            answer = envelope(body["messages"][1]["content"][1]["image_url"]["url"])
        if failure == "escaped_echo":
            answer = envelope("data:image/jpeg;base64,example").replace("image", r"\u0069mage")
        if failure == "object":
            answer = {"text": answer}
        if failure == "empty":
            answer = ""
        return httpx.Response(status, json={
            "choices": [{"message": {"content": answer}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 20, "completion_tokens": 5, "total_tokens": 25,
                      "provider_calls": 77, "unsafe": "synthetic-private-provider-id"},
        })

    mock_relay(client.app, monkeypatch, respond)
    return calls


@pytest.mark.parametrize("route,face", [("v1", False), ("v1", True), ("v2", False), ("v2", True)])
def test_single_and_face_use_first_attempt_only_and_old_snapshot_hash(chat, monkeypatch, route, face):
    client, body = chat
    if face:
        colocate(client, body)
        body["message"] = "这张图是什么颜色？"
    calls = single_provider(client, monkeypatch, channel="speech" if face else "message")
    if route == "v2":
        request = {"protocol": "public-dialogue-v2", "segment_id": str(uuid4()), "chat": body}
        digest = _request_hash(_dialogue_v2_request_body(DialogueV2ChatRequest.model_validate(request)))
    else:
        request = body
        digest = _request_hash(_model_request_body(ChatRequest.model_validate(body)))
    assert client.get("/public/v1/config").json()["image_input"]["enabled"]
    raw = picture()
    first = send(client, request, route=route, image=raw)
    assert first.status_code == 200
    packets = dict(events(first))
    assert "done" in packets, packets.get("error")
    receipt = packets["done"]["usage"]
    assert receipt["provider_calls"] == 1 and receipt["total_tokens"] == 25
    assert receipt["image_input"] and receipt["accounting_status"] == "confirmed"
    assert packets["done"]["content_blocks"] == [{"type": "speech" if face else "message", "text": "红色很显眼。"}]
    assert not packets.get("state", {}).get("session_memories")
    assert calls[0][0] == "https://api.openai.com/v1/chat/completions"
    prompt, data = received_picture(calls[0][1])
    assert body["message"] in prompt
    assert calls[0][1]["model"] == body["model"]
    assert "stream" not in calls[0][1] and "max_completion_tokens" in calls[0][1]
    assert "image_url" not in prompt
    duplicate = send(client, request, route=route)
    assert dict(events(duplicate))["meta"]["idempotent_replay"]
    assert send(client, request, route=route, image=picture(color="blue")).status_code == 409
    if route == "v2":
        assert send(client, {**request, "segment_id": str(uuid4())}, route=route).status_code == 409
    token = body.pop("credential")
    path = V2 if route == "v2" else V1
    replay = client.post(path, json=request, headers=RECOVERY)
    assert dict(events(replay))["done"]["usage"] == receipt
    assert dict(events(replay))["meta"]["idempotent_replay"]
    with client.app.state.public_store.begin() as db:
        cached = db.execute(text("SELECT request_hash, response_json FROM public_request_cache WHERE request_id=:id"),
                            {"id": body["request_id"]}).one()
        assert cached.request_hash == digest
        records = str(db.execute(text("SELECT * FROM public_request_cache")).all())
        assert db.execute(text("SELECT count FROM public_rate_limit WHERE scope='chat_day'")).scalar_one() == 1
    for value in (data, token, "synthetic-private-provider-id", "synthetic-private-vision", sha256(raw).hexdigest()):
        assert value not in cached.response_json + records + first.text + replay.text
    client.cookies.set("snow_anon_dev", new_anonymous_id())
    assert client.post(path, json=request, headers=RECOVERY).status_code == 409
    assert len(calls) == 1


def group_request(chat, meeting=False):
    client, body = chat
    request = group.envelope(meeting)
    request["protocol"] = "public-group-chat-v2"
    ids = group.IDS[:2]
    data = request["chat"]
    data.update({key: body[key] for key in ("provider", "model", "credential", "request_id")})
    data.update(members=group.IDS[:3] if meeting else ids, former_members=[], mention=ids[0], mentions=ids,
                content_blocks=[{"type": "speech" if meeting else "message", "text": "[图片]"}])
    if meeting:
        data.update(participants=ids)
    return request


@pytest.mark.parametrize("meeting", (False, True))
@pytest.mark.parametrize("natural", (False, True))
def test_group_and_gathering_send_only_one_image_and_share_only_published_words(chat, meeting, natural):
    client, body = chat
    request = group_request(chat, meeting)
    data = request["chat"]
    if natural:
        data["turn_style"] = "natural"
    provider = group.Provider([group.output(group.utterance(group.IDS[0], gathering=meeting, text="红色很显眼。")),
                               group.output(group.utterance(group.IDS[1], gathering=meeting, text="这颜色很适合做围巾。"))])
    client.app.state.chat_service.provider_client = provider
    result = send(client, request, route="group")
    assert result.status_code == 200, result.text
    packets = dict(events(result))
    assert "state" in packets, packets.get("error")
    state = packets["state"]
    assert len(state["utterances"]) == 2 and len(provider.calls) == 2
    first, second = provider.calls
    channel = "speech" if meeting else "message"
    for sent in (first, second):
        instruction = sent["messages"][0]["content"]
        assert '"type":"' + channel + '"' in instruction
        assert "频道类型" not in instruction
        assert ('"stage_motion":"none"' in instruction) == meeting
    assert ("必须说在 speech 内" in first["messages"][0]["content"]) == meeting
    assert VISION_INSTRUCTION not in second["messages"][0]["content"]
    _, data_url = received_picture(first)
    second_text = second["messages"][-1]["content"]
    assert isinstance(second_text, str) and "红色很显眼" in second_text
    assert "image_url" not in second_text and data_url not in second_text
    assert not state.get("member_memories") and not state.get("remember_sources")
    calls = state["usage"]["calls"]
    assert state["usage"]["provider_calls"] == 2 and state["usage"]["total_tokens"] == 30
    assert [c.get("image_input", False) for c in calls] == [True, False]
    assert [c["character_id"] for c in calls] == group.IDS[:2]
    if meeting:
        for body_sent in provider.calls:
            assert group.IDS[2] not in json.dumps(body_sent)
    assert send(client, request, route="group", image=picture(color="blue")).status_code == 409
    data.pop("credential")
    replay = client.post(GROUP, json=request, headers=RECOVERY)
    assert dict(events(replay))["state"]["usage"] == state["usage"]
    changed = deepcopy(request)
    changed["chat"]["group_id"] = str(uuid4())
    assert client.post(GROUP, json=changed, headers=RECOVERY).status_code == 409
    if meeting:
        changed = deepcopy(request)
        changed["chat"]["participants"] = changed["chat"]["participants"][::-1]
        assert client.post(GROUP, json=changed, headers=RECOVERY).status_code == 409
    with client.app.state.public_store.begin() as db:
        stored = db.execute(text("SELECT response_json FROM public_request_cache WHERE request_id=:id"),
                            {"id": "group-chat:" + body["request_id"]}).scalar_one()
        assert data_url not in stored + replay.text + result.text
        assert db.execute(text("SELECT count FROM public_rate_limit WHERE scope='chat_day'")).scalar_one() == 2
    assert len(provider.calls) == 2


@pytest.mark.parametrize("failure,status", [("timeout", 200), ("empty", 200), ("echo", 200), ("escaped_echo", 200),
                                             ("object", 200), ("", 400), ("", 503)])
def test_image_failure_fences_original_id_no_compatibility_or_validation_resend(chat, monkeypatch, failure, status):
    client, body = chat
    calls = single_provider(client, monkeypatch, failure=failure, status=status)
    first = send(client, body)
    assert first.status_code == 200
    packets = dict(events(first))
    assert "error" in packets and "done" not in packets
    receipt = packets["error"]["usage"]
    assert receipt["provider_calls"] == 1 and receipt["image_input"]
    assert packets["error"]["retryable"] is False
    if failure == "timeout" or status == 503:
        assert receipt["accounting_status"] == "unknown"
    assert "data:image" not in first.text and "synthetic-private-provider-id" not in first.text
    assert send(client, body).status_code == 200
    body.pop("credential")
    replay = client.post(V1, json=body, headers=RECOVERY)
    assert dict(events(replay))["error"]["usage"] == receipt
    assert len(calls) == 1


@pytest.mark.parametrize("meeting", (False, True))
@pytest.mark.parametrize("reply", ["invalid", group.output(group.utterance(
    text="data:image/jpeg;base64,example")).replace("image", r"\u0069mage")])
def test_group_silence_preserves_paid_receipt_and_enables_a_separate_text_continuation(chat, meeting, reply):
    client, _ = chat
    original = group_request(chat, meeting)
    provider = group.Provider([reply])
    client.app.state.chat_service.provider_client = provider
    response = send(client, original, route="group")
    state = dict(events(response))["state"]
    assert state["utterances"] == [] and state["disposition"] == "stopped"
    assert state["usage"]["calls"][0]["image_input"] and state["usage"]["total_tokens"] == 15
    replay = client.post(GROUP, json=original, headers=RECOVERY)
    assert dict(events(replay))["state"]["usage"] == state["usage"]
    assert len(provider.calls) == 1
    followup = deepcopy(original)
    body = followup["chat"]
    prior = {"round_id": body["request_id"], "round_seq": body["round_seq"], "status": "stopped",
             "communication_channel": body["communication_channel"], "utterances": [],
             "user": {"created_at": "2026-12-01T19:00:00+08:00", "content_blocks": body["content_blocks"]}}
    body.update(request_id=str(uuid4()), round_seq=body["round_seq"] + 1, trigger="continue",
                recent_history=[prior], content_blocks=[])
    assert send(client, followup, route="group").status_code == 422
    assert len(provider.calls) == 1
    provider.responses.extend([group.output(group.utterance(cid, gathering=meeting)) for cid in group.IDS[:2]])
    next_round = client.post(GROUP, json=followup, headers=ORIGIN)
    assert dict(events(next_round))["state"]["usage"]["provider_calls"] == 2
    assert len(provider.calls) == 3
    assert all(isinstance(row["messages"][-1]["content"], str) for row in provider.calls[1:])


def test_group_timeout_reconciles_every_attempt_but_never_repeats_original_pixels(chat):
    client, _ = chat
    original = group_request(chat)
    provider = group.Provider([httpx.ReadTimeout("fixture-private-provider-id")])
    client.app.state.chat_service.provider_client = provider
    result = send(client, original, route="group")
    error = dict(events(result))["error"]
    assert not error["retryable"] and error["usage"]["accounting_status"] == "unknown"
    assert error["usage"]["calls"][0]["image_input"]
    assert error["usage"]["provider_calls"] == 1
    replay = client.post(GROUP, json=original, headers=RECOVERY)
    assert replay.json()["detail"]["usage"] == error["usage"]
    assert len(provider.calls) == 1


def test_no_public_image_to_other_endpoints_bad_origins_or_silent_incompatible_models(chat, monkeypatch):
    client, body = chat
    calls = single_provider(client, monkeypatch)
    unusable = {**body, "model": "unreviewed-vision"}
    assert send(client, unusable).json()["detail"]["code"] == "image_input_unverified"
    unsupported = {**body, "model": "deepseek-v4-pro", "credential": credential(client, "deepseek"),
                   "provider": "deepseek"}
    assert send(client, unsupported).json()["detail"]["code"] == "image_input_unsupported"
    assert send(client, body, headers={"X-Snow-Record-Session": "wrong"}).status_code == 409
    assert send(client, body, headers={"X-Snow-Image-Consent": "0"}).status_code == 403
    assert send(client, body, headers={"Origin": "https://different.example"}).status_code == 403
    assert send(client, body, headers={"X-Snow-Recovery-Only": "1"}).status_code == 422
    assert send(client, body, route="circle").status_code == 422
    assert send(client, body, image=picture("GIF")).status_code == 422
    assert send(client, body, image=picture() + picture()).status_code == 422
    assert send(client, {**body, "image_url": "https://fixture.invalid"}).status_code == 422
    assert send(client, {**body, "message": "测" * 24000}).status_code == 413
    assert send(client, {**body, "provider": "relay", "credential": credential(client)}).status_code == 409
    headers = {**ORIGIN, "Content-Type": "application/octet-stream"}
    for path in (V1, V2, GROUP, CHECK, "/public/v2/circle", "/public/v2/chat/summarize", "/public/v1/feedback"):
        assert client.post(path, headers=headers, content=picture()).status_code == 415
    assert client.post(V1, headers=ORIGIN, json={"message": "x" * 65536}).status_code == 413
    invalid_json = client.post(STREAM, headers=ORIGIN, json={})
    assert invalid_json.status_code == 415
    old_group = group_request(chat)
    old_group["protocol"] = "public-group-chat-v1"
    old_group["chat"].pop("mentions")
    assert send(client, old_group, route="group").status_code == 422
    assert not calls


def test_real_relay_probe_unlocks_only_its_exact_credential_origin_and_model(chat, monkeypatch):
    client, body = chat
    body.update(provider="relay", credential=credential(client))
    assert send(client, body).json()["detail"]["code"] == "image_input_unverified"
    provider = VisualProvider()
    provider.value, provider.expected = "correct", "15386960"
    from backend.snow_app import image_access
    make = image_access.challenge
    monkeypatch.setattr(image_access, "challenge", lambda: (make()[0], provider.expected))
    client.app.state.chat_service.provider_client = provider
    request = {"request_id": str(uuid4()), "provider": "relay", "model": body["model"], "confirm_charge": True,
               "credential": body["credential"]}
    assert client.post(CHECK, json=request, headers=ORIGIN).json()["supported"]
    calls = single_provider(client, monkeypatch)
    for changed in ({"model": "gpt-4o"}, {"credential": credential(client, base="https://other.example/v1")},
                    {"credential": credential(client)}):
        response = send(client, {**body, **changed})
        assert response.json()["detail"]["code"] == "image_input_unverified"
    assert not calls
    result = send(client, body)
    assert dict(events(result))["done"]["usage"]["provider_calls"] == 1
    assert len(provider.calls) == len(calls) == 1 and calls[0][0] == "https://relay.example/v1/chat/completions"
    received_picture(calls[0][1])
    assert calls[0][1]["model"] == request["model"]
    assert "response_format" not in calls[0][1]


@pytest.mark.parametrize("provider,model,base", [
    ("zhipu", "glm-4.6v", "https://open.bigmodel.cn/api/paas/v4"),
    ("moonshot", "kimi-k3", "https://api.moonshot.cn/v1"),
    ("dashscope", "qwen3.7-plus", "https://dashscope.aliyuncs.com/compatible-mode/v1"),
    ("deepseek", "deepseek-flash", "https://api.deepseek.com/v1"),
    ("gemini", "gemini-3.5-flash", "https://generativelanguage.googleapis.com/v1beta/openai"),
    ("xai", "grok-4.7", "https://api.x.ai/v1"),
    ("openai", "gpt-6-luna", "https://api.openai.com/v1"),
])
def test_official_adapters_project_their_own_image_contract(chat, monkeypatch, provider, model, base):
    client, body = chat
    calls = single_provider(client, monkeypatch)
    body.update(provider=provider, model=model, credential=credential(client, provider))
    response = send(client, body)
    assert dict(events(response))["done"]["usage"]["provider_calls"] == 1
    assert len(calls) == 1
    endpoint, sent = calls[0]
    assert endpoint == base + "/chat/completions" and sent["model"] == model
    received_picture(sent, prefix=provider != "zhipu")
    if provider == "moonshot":
        assert "temperature" not in sent and "max_tokens" not in sent and "max_completion_tokens" in sent
        assert sent["reasoning_effort"] == "low"
    if provider == "deepseek":
        assert sent["thinking"] == {"type": "disabled"}
    if provider == "dashscope":
        assert sent["enable_thinking"] is False


def test_interrupted_image_generation_reports_unknown_on_legacy_recovery(chat, monkeypatch):
    client, payload = chat
    calls = single_provider(client, monkeypatch)
    digest = _request_hash(_model_request_body(ChatRequest.model_validate(payload)))
    rid = payload["request_id"]
    subject = subject_hash(client.cookies["snow_anon_dev"])
    store = client.app.state.public_store
    assert store.claim_request(rid, subject, digest, owner_token="expired",
                               image_binding=("image-input:" + rid, "a" * 64))[0] == "claimed"
    with store.begin() as db:
        db.execute(text("UPDATE public_request_leases SET lease_expires_at=:expires WHERE request_id=:id"),
                   {"expires": datetime.now(UTC) - timedelta(seconds=3), "id": rid})
    payload.pop("credential")
    for _ in range(2):
        error = dict(events(client.post(V1, json=payload, headers=RECOVERY)))["error"]
        assert error["code"] == "generation_interrupted" and error["retryable"] is False
        assert error["usage"]["accounting_status"] == "unknown" and error["usage"]["image_input"]
        assert error["usage"]["provider_calls"] is None
        store.recover_expired_requests()
    assert calls == []


def test_unknown_check_links_to_its_original_receipt_on_chat_even_after_renewal(chat):
    client, body = chat
    provider = VisualProvider()
    provider.value = httpx.ReadTimeout("synthetic")
    client.app.state.chat_service.provider_client = provider
    probe = {"request_id": str(uuid4()), "provider": "relay", "model": body["model"],
             "credential": credential(client), "confirm_charge": True}
    assert client.post(CHECK, json=probe, headers=ORIGIN).status_code == 409
    body.update(provider="relay", credential=credential(client))
    detail = send(client, body).json()["detail"]
    assert detail["code"] == "image_check_uncertain" and detail["request_id"] == body["request_id"]
    assert detail["check_request_id"] == probe["request_id"]
    assert len(provider.calls) == 1


def test_progress_reserves_for_the_actual_speaker_and_recovers_silence_only_after_stopping():
    import asyncio
    from backend.snow_app.group_delivery import GroupProgress, public_result

    async def save(document, charge=False):
        return document

    async def exercise():
        progress = GroupProgress(group.envelope()["chat"], [], save, lambda document: None)
        await progress.reserve("speaker", group.IDS[0], image_input=True)
        record = progress.document["usage"]["calls"][0]
        with pytest.raises(ValueError, match="image receipt"):
            await progress.settle({**record, "character_id": group.IDS[1]})
        with pytest.raises(ValueError, match="invalid image call"):
            await progress.reserve("speaker", group.IDS[1], image_input=True)
        active = public_result({**progress.document, "in_progress": True}, True)
        assert active["disposition"] == "partial"
        stopped = public_result(progress.document, True)
        assert stopped["disposition"] == "stopped" and stopped["usage"] == active["usage"]

    asyncio.run(exercise())
