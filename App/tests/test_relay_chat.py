"""Offline contract tests for discovery and both public relay HTTP adapters."""
from __future__ import annotations

import asyncio
import json
from copy import deepcopy

import httpx
import pytest

from backend.snow_app.generation_stream import (
    GenerationStreamError, read_completion_stream, validate_generation_blocks,
)
from backend.snow_app.group_contracts import request_hash
from backend.snow_app.mvp_service import MVPProviderError, untrusted_model_host
from backend.snow_app.public_main import _error_detail
from backend.snow_app.public_providers import (
    ProviderRequestError, discover_model_catalogue, relay_provider_spec, simple_completion,
)
from backend.snow_app.relay_url import normalise_relay_base_url
from tests.group_fixtures import Harness, envelope, events, output
from tests.test_generation_latency_v2 import decision, model_service, sse

BASE = "https://relay.example.com/tenant/openai/v1"
MODEL = "station/fixture-chat"


@pytest.fixture(params=["single", "group"])
def complete(request):
    """Exercise each real transport path against an in-process HTTP handler."""
    def run(handler, *, base=BASE, model=MODEL, budget=2):
        if request.param == "single":
            service = model_service(handler)
            try:
                with untrusted_model_host(base):
                    return service._call_model(
                        "system", "user", model_settings=(base, "synthetic", model),
                        thinking_decision={**decision("relay"), "max_provider_http_calls": budget},
                    )
            finally:
                service.close()

        async def group():
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                return await simple_completion(
                    relay_provider_spec(base), "synthetic", model,
                    system_prompt="system", user_prompt="user", client=client,
                    max_provider_http_calls=budget,
                )

        return asyncio.run(group())
    return run


def discover(handler, base=BASE):
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await discover_model_catalogue(relay_provider_spec(base), "synthetic", client=client)
    return asyncio.run(run())


@pytest.mark.parametrize("suffix,prefix", [
    ("", ""), ("/", ""), ("/v1/", "/v1"), ("/v1/chat/completions", "/v1"),
    ("/tenant/openai/chat/completions/", "/tenant/openai"),
])
def test_directory_and_chat_use_one_canonical_prefix(complete, suffix, prefix):
    host = "https://relay.example.com"
    base, _ = normalise_relay_base_url(host + suffix)
    calls = []

    def handle(req):
        calls.append((req.method, req.url.path))
        assert req.headers["authorization"] == "Bearer synthetic"
        if req.method == "GET":
            return httpx.Response(200, json={"data": [{"id": MODEL}]})
        body = json.loads(req.content)
        assert set(body) == {"model", "messages", "temperature", "max_tokens"}
        assert body["model"] == MODEL and body["max_tokens"] > 0
        assert [item["role"] for item in body["messages"]] == ["system", "user"]
        parts = [{"type": "text", "text": "o"}, {"type": "reasoning", "text": "hidden"},
                 {"type": "output_text", "text": "k"}]
        return httpx.Response(200, json={"choices": [{"message": {"content": parts}}],
                                         "usage": {"total_tokens": 7, "provider_calls": 900}})

    assert discover(handle, base)["chat_models"] == [MODEL]
    assert complete(handle, base=base) == ("ok", {"total_tokens": 7})
    assert calls == [("GET", prefix + "/models"), ("POST", prefix + "/chat/completions")]


@pytest.mark.parametrize("status,code,expected", [
    (401, "", "provider_credential_rejected"), (402, "", "provider_quota_exhausted"),
    (403, "permission_denied", "provider_model_unavailable"),
    (403, "unsupported_country_region_territory", "provider_region_unavailable"),
    (403, "insufficient_quota", "provider_quota_exhausted"),
    (404, "model_not_found", "provider_model_unavailable"),
    (400, "model_not_found", "provider_model_unavailable"),
    (404, "", "provider_endpoint_unavailable"), (405, "", "provider_endpoint_unavailable"),
    (429, "insufficient_quota", "provider_quota_exhausted"),
    (429, "rate_limit_exceeded", "provider_rate_limited"),
    (400, "unsupported_value", "provider_parameter_rejected"), (422, "", "provider_parameter_rejected"),
    (302, "", "provider_redirect_rejected"), (503, "insufficient_quota", "provider_unavailable"),
])
def test_listed_model_can_be_rejected_without_retry_or_error_echo(complete, status, code, expected):
    methods = []

    def handler(req):
        methods.append(req.method)
        if req.method == "GET":
            return httpx.Response(200, json={"data": [{"id": MODEL}]})
        return httpx.Response(status, headers={"location": BASE + "/next"},
                              json={"error": {"code": code, "param": "private", "message": "private"}})

    assert discover(handler)["models"] == [MODEL]
    with pytest.raises((MVPProviderError, ProviderRequestError)) as caught:
        complete(handler)
    assert caught.value.code == expected
    assert _error_detail(expected, caught.value.status_code)["stage"] == "provider"
    assert "private" not in repr(caught.value.failure)
    assert methods == ["GET", "POST"]


@pytest.mark.parametrize("status,payload,expected", [
    (403, {"error": {"code": "permission_denied"}}, "provider_model_discovery_failed"),
    (401, {}, "provider_credential_rejected"), (404, {}, "provider_endpoint_unavailable"),
    (429, {"error": {"type": "insufficient_quota"}}, "provider_quota_exhausted"),
    (429, {}, "provider_rate_limited"), (200, {"data": {}}, "provider_model_discovery_failed"),
    (200, {"error": {"message": "private"}}, "provider_model_discovery_failed"),
])
def test_directory_error_is_not_an_empty_success(status, payload, expected):
    with pytest.raises(ProviderRequestError) as caught:
        discover(lambda _: httpx.Response(status, json=payload))
    assert caught.value.code == expected


@pytest.mark.parametrize("budget", [1, 2])
def test_only_explicit_parameter_rejection_uses_a_remaining_call(complete, budget):
    fields = []

    def handler(req):
        body = json.loads(req.content)
        fields.append(set(body))
        assert body["model"] == MODEL
        if "max_tokens" in body:
            return httpx.Response(400, json={"error": {
                "type": "invalid_request_error", "code": "unsupported_parameter", "param": "max_tokens",
            }})
        assert body["max_completion_tokens"] > 0 and "temperature" not in body
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    if budget == 1:
        with pytest.raises((MVPProviderError, ProviderRequestError)) as caught:
            complete(handler, budget=budget)
        assert caught.value.code == "provider_parameter_rejected"
    else:
        assert complete(handler, budget=budget)[0] == "ok"
    assert len(fields) == budget


def test_unrequested_sse_is_consumed_once_without_early_publication(complete):
    seen = []
    stream = 'data: {"choices":[{"delta":{"reasoning_content":"hidden"}}]}\n\n'
    stream += sse(["o", "k"], usage={"prompt_tokens": 4, "completion_tokens": 3, "total_tokens": 7})

    def handler(req):
        seen.append(req.method)
        assert "stream" not in json.loads(req.content)
        return httpx.Response(200, headers={"content-type": "text/event-stream; charset=UTF-8"},
                              text=stream.replace("\n", "\r\n"))

    with validate_generation_blocks(lambda _: pytest.fail("unverified block published")):
        assert complete(handler) == ("ok", {"prompt_tokens": 4, "completion_tokens": 3, "total_tokens": 7})
    assert seen == ["POST"]


def test_split_event_size_includes_the_newlines():
    reply = httpx.Response(200, text="data:" + "x" * 131072 + "\ndata:" + "x" * 131072 + "\n\n")
    with pytest.raises(GenerationStreamError, match="provider_sse_event_too_large"):
        read_completion_stream(reply)


@pytest.mark.parametrize("fault,expected", [
    ("timeout", "provider_timeout"), ("network", "provider_network_error"),
    ("incomplete", "provider_stream_incomplete"), ("invalid_sse", "provider_stream_incomplete"),
    ("malformed", "provider_invalid_response"), ("missing", "provider_invalid_response"),
    ("reasoning", "provider_invalid_response"), ("truncated", "provider_invalid_response"),
])
@pytest.mark.parametrize("adapter", ["on", "off"])
def test_ambiguous_outcome_never_resends(complete, fault, expected, adapter, monkeypatch):
    monkeypatch.setenv("PUBLIC_OPENAI_PARAMETER_ADAPTER", adapter)
    calls = []

    def handler(req):
        calls.append(req.method)
        if fault == "timeout":
            raise httpx.ReadTimeout("synthetic")
        if fault == "network":
            raise httpx.ReadError("synthetic")
        if fault == "incomplete":
            return httpx.Response(200, text=sse(["partial"], finish=None))
        if fault == "invalid_sse":
            return httpx.Response(200, text='data: {"choices":42}\n\n')
        if fault == "malformed":
            return httpx.Response(200, text="<html>error</html>")
        if fault == "missing":
            return httpx.Response(200, json={"error": {"message": "synthetic"}})
        if fault == "truncated":
            return httpx.Response(200, json={"choices": [{"message": {"content": "unfinished"},
                                                          "finish_reason": "length"}]})
        return httpx.Response(200, json={"choices": [{"message": {"reasoning_content": "hidden"}}]})

    with pytest.raises((MVPProviderError, ProviderRequestError)) as caught:
        complete(handler)
    assert caught.value.code == expected and calls == ["POST"]


@pytest.mark.parametrize("length", [160, 161, 200])
@pytest.mark.parametrize("finish", ["stop", None])
def test_group_stream_receipt_and_recovery_do_not_reopen_the_provider(finish, length):
    model = "chat-" + "雪" * (length - 6) + "🌨"

    async def run():
        h = Harness()
        calls = []

        def handler(req):
            calls.append(req.method)
            assert json.loads(req.content)["model"] == model
            return httpx.Response(200, text=sse([output()], finish=finish, usage={"total_tokens": 7}))

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            h.public.provider_client = client
            request = envelope()
            request["chat"].update(provider="relay", model=model)
            try:
                first = await h.post(request)
                assert first.status_code == 200
                rid = request["chat"]["request_id"]
                status, saved = h.store.lookup_request("group-chat:" + rid, "synthetic-subject", request_hash(request))
                assert status == "completed" and saved["usage"]["provider_calls"] == 1
                recovery = deepcopy(request)
                del recovery["chat"]["credential"]
                replay = await h.post(recovery, recovery=True)
                if finish:
                    assert saved["usage"]["total_tokens"] == 7
                    assert replay.status_code == 200 and saved["utterances"]
                else:
                    assert saved["usage"]["accounting_status"] == "unknown"
                    error = next(data for event, data in events(first) if event == "error")
                    assert error["code"] == "provider_stream_incomplete" and error["request_id"] == rid
                    assert replay.json()["detail"]["code"] == error["code"]
                assert calls == ["POST"] and h.opened == 1
            finally:
                await h.close()
    asyncio.run(run())
