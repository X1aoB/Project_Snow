"""Only synthetic credentials and in-process transports. Check the public boundary and the durable receipt."""

import asyncio
import json
import secrets
from copy import deepcopy
from uuid import uuid4

import httpx
import pytest

from backend.snow_app.generation_stream import (
    GenerationObserver,
    GenerationStreamPartialError,
    observe_generation,
    validate_generation_blocks,
)
from backend.snow_app.group_contracts import request_hash
from backend.snow_app.mvp_service import MVPProviderError, untrusted_model_host
from backend.snow_app.public_main import _anonymous_cookie_name
from backend.snow_app.public_providers import (
    ProviderRequestError,
    discover_model_catalogue,
    relay_provider_spec,
    simple_completion,
)
from backend.snow_app.public_security import subject_hash
from tests import group_fixtures as group
from tests.group_fixtures import events
from tests.test_chat_image_stream import CHECK, V1, VisualProvider, chat, send  # noqa: F401
from tests.test_generation_latency_v2 import envelope, model_service, sse
from tests.test_group_extended_protocol import extended
from tests.test_relay_api import CHAT, LOOKUP, ORIGIN, SESSION, mock_relay, site  # noqa: F401
from tests.test_relay_chat import BASE, MODEL, complete, discover  # noqa: F401


def escaped(value):
    return "".join(f"\\u{ord(c):04X}" for c in value)


def test_colliding_directory_entries_cannot_be_suggested_or_cached():
    # The original adapter fixture accidentally used the credential within the model id.
    bad = [{"id": "station/synthetic-chat"}, {"id": "station/" + escaped("synthetic")}]
    clean = discover(lambda _: httpx.Response(200, json={"data": bad + [{"id": MODEL}]}))
    assert clean == discover(lambda _: httpx.Response(200, json={"data": [{"id": MODEL}]}))
    with pytest.raises(ProviderRequestError) as exc:
        discover(lambda _: httpx.Response(200, json={"data": bad}))
    assert exc.value.code == "provider_model_discovery_failed"


def test_rejected_parameter_echo_is_not_retried(complete):  # noqa: F811
    calls = []

    def handler(request):
        calls.append(request.method)
        key = request.headers["Authorization"].removeprefix("Bearer ")
        return httpx.Response(
            400,
            json={
                "error": {
                    "type": "invalid_request_error",
                    "code": "unsupported_parameter",
                    "param": "max_tokens",
                    "message": escaped(key),
                }
            },
        )

    with pytest.raises((MVPProviderError, ProviderRequestError)) as exc:
        complete(handler)
    assert exc.value.code == "provider_parameter_rejected"
    assert calls == ["POST"]


def test_short_digit_key_does_not_hide_normal_text_or_survive_numeric_fields():
    async def run():
        key = str(10_000_000 + secrets.randbelow(90_000_000))
        spec = relay_provider_spec(BASE)

        def handler(req):
            if req.method == "GET":
                return httpx.Response(200, json={"data": [{"id": MODEL, "created": int(key)}]})
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": "好。"}}],
                    "usage": {"prompt_tokens": 3, "total_tokens": int(key)},
                },
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            catalogue = await discover_model_catalogue(spec, key, client=client)
            assert catalogue["model_details"][0]["created"] is None
            value, receipt = await simple_completion(
                spec, key, MODEL, system_prompt="s", user_prompt="u", client=client
            )
            assert value == "好。" and receipt == {"prompt_tokens": 3}

    asyncio.run(run())


def test_successful_relay_usage_observer_cannot_access_the_outgoing_request():
    async def run():
        seen = []

        def handler(_request):
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": "合成应答。"}}],
                    "usage": {"total_tokens": 7},
                },
            )

        async def observe(response):
            seen.append(response)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            reply, usage = await simple_completion(
                relay_provider_spec(BASE),
                secrets.token_hex(16),
                MODEL,
                system_prompt="s",
                user_prompt="u",
                client=client,
                on_provider_response=observe,
            )
        assert reply == "合成应答。" and usage == {"total_tokens": 7}
        (observed,) = seen
        assert observed.status_code == 200
        assert observed.json()["choices"][0]["message"]["content"] == reply
        assert observed.json()["usage"] == usage
        with pytest.raises(RuntimeError):
            _ = observed.request

    asyncio.run(run())


@pytest.mark.parametrize("status", [307, 400, 401, 429, 503])
def test_failed_http_call_exposes_only_status_and_safe_counts_to_observers(status):
    async def run():
        key = str(10_000_000 + secrets.randbelow(90_000_000))
        seen = []
        calls = []

        def handler(req):
            calls.append(req.method)
            return httpx.Response(
                status,
                headers={"x-echo": key},
                json={
                    "error": {"message": key},
                    "usage": {"total_tokens": int(key), "input_tokens": 5, "provider_calls": 78, "echo": key},
                },
            )

        async def record(response):
            seen.append(response)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            with pytest.raises(ProviderRequestError):
                await simple_completion(
                    relay_provider_spec(BASE),
                    key,
                    MODEL,
                    system_prompt="s",
                    user_prompt="u",
                    client=client,
                    on_provider_response=record,
                )
        assert calls == ["POST"] and len(seen) == 1
        (observed,) = seen
        assert observed.status_code == status
        assert "x-echo" not in observed.headers
        assert observed.json() == {"usage": {"input_tokens": 5}}
        with pytest.raises(RuntimeError):
            _ = observed.request

    asyncio.run(run())


def test_failed_probe_receipt_rejects_numeric_echo_and_keeps_one_call(chat):  # noqa: F811
    client, body = chat
    key = str(10_000_000 + secrets.randbelow(90_000_000))
    issued = client.post("/public/v1/byok/session", headers=ORIGIN, json={**SESSION, "api_key": key})
    calls = []

    class Failed(VisualProvider):
        async def post(self, url, **options):
            calls.append("POST")
            return httpx.Response(
                503,
                request=httpx.Request("POST", url),
                json={
                    "error": {"message": key},
                    "usage": {"total_tokens": int(key), "output_tokens": 4},
                },
            )

    client.app.state.chat_service.provider_client = Failed()
    check = {"request_id": str(uuid4()), "provider": "relay", "model": body["model"]}
    first = client.post(
        CHECK,
        json={**check, "credential": issued.json()["credential"], "confirm_charge": True},
        headers=ORIGIN,
    )
    replay = client.post(CHECK, json=check, headers=LOOKUP)
    for response in (first, replay):
        assert response.status_code == 409
        receipt = response.json()["detail"]["usage"]
        assert receipt["total_tokens"] is None and receipt["output_tokens"] == 4
        assert receipt["accounting_status"] == "unknown" and receipt["provider_calls"] == 1
    assert calls == ["POST"]


@pytest.mark.parametrize("kind", ["text", "nested", "parts", "sse", "escaped_sse"])
def test_echoes_are_terminal_on_both_adapters(complete, kind):  # noqa: F811
    calls = []

    def handler(request):
        calls.append(request.method)
        key = request.headers["Authorization"].removeprefix("Bearer ")
        content = "请看" + key
        if kind == "nested":
            content = envelope("请看" + key[:2] + escaped(key[2:]))
        if kind == "parts":
            content = [{"type": "text", "text": key[:3]}, {"type": "output_text", "text": key[3:]}]
        if kind.endswith("sse"):
            if kind == "escaped_sse":
                content = envelope("请看" + escaped(key))
            return httpx.Response(200, text=sse(list(content)))
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    with pytest.raises((MVPProviderError, ProviderRequestError)) as exc:
        complete(handler)
    assert exc.value.code == "provider_invalid_response" and not exc.value.failure
    assert calls == ["POST"]


def test_relay_stream_checks_complete_blocks_before_publication():
    key = secrets.token_hex(4)
    prefix, suffix = envelope("早上好。", key).split(',{"type":"message"', 1)
    suffix = '{"type":"message"' + suffix.replace(key, escaped(key))
    committed = []
    observer = GenerationObserver(on_verified_blocks=lambda rows: committed.append(rows) or True)

    class Chunks(httpx.SyncByteStream):
        def __iter__(self):
            yield sse([prefix + ","], finish=None).replace("data: [DONE]\n\n", "").encode()
            assert len(committed) == 1
            yield sse(list(suffix), usage={"total_tokens": 7, "echo": key}).encode()

    service = model_service(
        lambda _: httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=Chunks())
    )
    try:
        with (
            untrusted_model_host(BASE),
            observe_generation(observer),
            validate_generation_blocks(observer.publish),
        ):
            with pytest.raises(GenerationStreamPartialError):
                service._stream_model(
                    BASE + "/chat/completions",
                    body={"model": MODEL, "stream": True},
                    headers={"Authorization": "Bearer " + key},
                    timeout=1,
                    max_provider_http_calls=2,
                )
        assert len(committed) == 1 and len(committed[0]) == 1
        assert service.generation_diagnostics()["provider_http_calls"] == 1
        assert "echo" not in observer.usage
    finally:
        service.close()


@pytest.mark.parametrize("v2", [False, True])
def test_recovery_is_private_and_a_new_request_is_independent(site, monkeypatch, v2):  # noqa: F811
    app, client, cid = site
    vars(app.state.public_settings).update(dialogue_domains_v2=True, session_memory_v2=True)
    key = secrets.token_hex(4)
    methods = []

    def handle(request):
        methods.append(request.method)
        if request.method == "GET":
            return httpx.Response(200, json={"data": [{"id": MODEL}, {"id": "chat-" + key}]})
        text = envelope("早上好。")
        if methods.count("POST") == 1:
            text = envelope("请看" + escaped(key))
        return httpx.Response(
            200, text=sse(list(text), usage={"total_tokens": 7, "echo": key, "provider_calls": 88})
        )

    mock_relay(app, monkeypatch, handle)
    issued = client.post("/public/v1/byok/session", headers=ORIGIN, json={**SESSION, "api_key": key})
    line = {"provider": "relay", "credential": issued.json()["credential"]}
    for _ in range(2):
        result = client.post(
            "/public/v1/byok/models", headers=ORIGIN, json={**line, "request_id": str(uuid4())}
        )
        assert len(result.json()["chat_models"]) == 1
        assert not any(value in result.text for value in (key, escaped(key)))
    path = "/public/v2/chat/stream" if v2 else CHAT
    rid = str(uuid4())
    data = {**line, "request_id": rid, "model": MODEL, "character_id": cid, "message": "你好"}
    body = {"protocol": "public-dialogue-v2", "chat": data, "segment_id": str(uuid4())} if v2 else data
    first = client.post(path, headers={**ORIGIN, "X-Snow-Stream-Version": "2"}, json=body)
    del data["credential"]
    subject = subject_hash(client.cookies[_anonymous_cookie_name(app.state.public_settings)])
    saved = app.state.public_store.request_result(rid, subject)
    timings = saved["diagnostics"]["timings_ms"]
    assert timings["provider_http_calls"] == 1 and timings["total"] >= timings["initial_model_ms"] >= 0
    assert not any(value in json.dumps(saved) for value in (key, escaped(key)))
    replay = client.post(path, headers=LOOKUP, json=body)
    for response in (first, replay):
        assert response.status_code == 200
        assert not any(value in response.text for value in (key, escaped(key)))
        packets = dict(events(response))
        assert {"committed_block", "delta", "done"}.isdisjoint(packets)
        error = packets["error"]
        assert error["code"] == "provider_invalid_response" and error["request_id"] == rid
        assert error["retryable"] is False
        assert error["usage"]["provider_calls"] == 1 and error["usage"]["total_tokens"] == 7
    assert methods == ["GET", "POST"] and dict(events(replay))["meta"]["idempotent_replay"]
    data.update(request_id=str(uuid4()), credential=line["credential"])
    fresh = client.post(path, headers=ORIGIN, json=body)
    assert dict(events(fresh))["done"]["usage"]["provider_calls"] == 1
    assert methods == ["GET", "POST", "POST"]


@pytest.mark.parametrize("v2", [False, True])
def test_group_echo_never_commits_an_utterance_or_retries(v2):
    async def run():
        h = group.Harness()
        calls = []

        def handler(req):
            calls.append(req.method)
            key = req.headers["Authorization"].removeprefix("Bearer ")
            output = group.output(group.utterance(text="请看" + key))
            return httpx.Response(200, text=sse([output], usage={"total_tokens": 9, "echo": key}))

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            h.public.provider_client = client
            data = extended(h, "mentions") if v2 else group.envelope()
            if v2:
                h.settings.enabled_providers = ("relay",)
                data["chat"].update(members=group.IDS[:2], mention=group.IDS[0], mentions=group.IDS[:1])
            data["chat"].update(provider="relay", model=MODEL)
            try:
                first = await h.post(data)
                rid = data["chat"]["request_id"]
                status, saved = h.store.lookup_request(
                    "group-chat:" + rid, "synthetic-subject", request_hash(data)
                )
                assert status == "completed" and saved["terminal_error"] == "provider_invalid_response"
                assert not saved.get("utterances") and "utterance" not in dict(events(first))
                assert saved["usage"]["provider_calls"] == 1 and saved["usage"]["total_tokens"] == 9
                assert "echo" not in str(saved["usage"])
                recovery = deepcopy(data)
                del recovery["chat"]["credential"]
                replay = await h.post(recovery, recovery=True)
                assert (
                    dict(events(first))["error"]["code"]
                    == replay.json()["detail"]["code"]
                    == "provider_invalid_response"
                )
                assert calls == ["POST"] and h.opened == 1
            finally:
                await h.close()

    asyncio.run(run())


def test_image_reply_is_blocked_after_a_successful_consent_probe(chat, monkeypatch):  # noqa: F811
    from backend.snow_app import image_access

    client, body = chat
    key = secrets.token_hex(4)
    issued = client.post("/public/v1/byok/session", headers=ORIGIN, json={**SESSION, "api_key": key})
    body.update(provider="relay", credential=issued.json()["credential"])
    probe = VisualProvider()
    probe.value, probe.expected = "correct", "15386960"
    make = image_access.challenge
    monkeypatch.setattr(image_access, "challenge", lambda: (make()[0], probe.expected))
    client.app.state.chat_service.provider_client = probe
    request = {
        "request_id": str(uuid4()),
        "provider": "relay",
        "model": body["model"],
        "confirm_charge": True,
        "credential": body["credential"],
    }
    assert client.post(CHECK, json=request, headers=ORIGIN).json()["supported"]
    calls = []

    def handler(req):
        calls.append(req.method)
        return httpx.Response(200, json={"choices": [{"message": {"content": envelope(key)}}]})

    mock_relay(client.app, monkeypatch, handler)
    first = send(client, body)
    body.pop("credential")
    replay = client.post(V1, json=body, headers=LOOKUP)
    for response in (first, replay):
        assert not any(value in response.text for value in (key, escaped(key)))
        error = dict(events(response))["error"]
        assert error["code"] == "provider_invalid_response" and not error["retryable"]
        assert error["usage"]["provider_calls"] == 1 and error["usage"]["accounting_status"] == "unknown"
    assert len(probe.calls) == 1 and calls == ["POST"]


def test_echo_only_probe_never_unlocks_images_even_if_key_matches_challenge(chat, monkeypatch):  # noqa: F811
    from backend.snow_app import image_access

    client, body = chat
    key = f"{secrets.randbelow(100_000_000):08d}"
    issued = client.post("/public/v1/byok/session", headers=ORIGIN, json={**SESSION, "api_key": key})
    body.update(provider="relay", credential=issued.json()["credential"])
    probe = VisualProvider()
    probe.value = key
    make = image_access.challenge
    monkeypatch.setattr(image_access, "challenge", lambda: (make()[0], key))
    client.app.state.chat_service.provider_client = probe
    request = {
        "request_id": str(uuid4()),
        "provider": "relay",
        "model": body["model"],
        "confirm_charge": True,
        "credential": body["credential"],
    }
    first = client.post(CHECK, json=request, headers=ORIGIN)
    del request["credential"]
    del request["confirm_charge"]
    replay = client.post(CHECK, json=request, headers=LOOKUP)
    for response in (first, replay):
        assert response.status_code == 409
        result = response.json()["detail"]
        assert result["code"] == "image_check_uncertain" and result["supported"] is False
        assert result["usage"]["provider_calls"] == 1 and result["usage"]["total_tokens"] == 24
    detail = send(client, body).json()["detail"]
    assert detail["code"] == "image_check_uncertain" and detail["check_request_id"] == request["request_id"]
    assert not detail["retryable"]
    assert len(probe.calls) == 1
