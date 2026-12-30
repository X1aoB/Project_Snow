"""Synthetic model listings and generation responses for the public BYOK paths."""
import asyncio
from collections import OrderedDict
import json

import httpx
import pytest

from backend.snow_app import openai_completion
from backend.snow_app.model_capabilities import public_model_profiles
from backend.snow_app.model_catalogue import ModelCatalogueCache, model_catalogue
from backend.snow_app.public_providers import (
    PROVIDERS, ProviderRequestError, discover_model_catalogue, simple_completion,
)
from tests.test_generation_latency_v2 import decision, model_service


@pytest.mark.parametrize("provider,chat,other", [
    ("openai", "gpt-8.1", "gpt-image-8.9"),
    ("deepseek", "deepseek-v9-pro", "deepseek-ocr"),
    ("dashscope", "qwen5.2-plus", "qwen5-embedding"),
    ("zhipu", "glm-8", "cogview-9"),
    ("moonshot", "kimi-k8", "kimi-audio"),
    ("anthropic", "claude-opus-8-1", "claude-tts"),
    ("xai", "grok-8", "grok-imagine-video"),
    ("gemini", "models/gemini-8-pro", "models/imagen-8"),
    ("relay", "station/gpt-8.1", "station/text-embedding-8"),
], ids=["openai", "deepseek", "dashscope", "zhipu", "moonshot", "anthropic", "xai", "gemini", "relay"])
def test_official_and_relay_wire_listings(provider, chat, other):
    def respond(req):
        assert req.method == "GET" and req.url.path.endswith("/models")
        return httpx.Response(200, json={"data": [
            {"id": other, "created": 300}, {"id": chat, "created_at": "2026-01-02T00:00:00Z"},
            {"id": "unrecognized-900"}, {"id": None},
        ]})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            return await discover_model_catalogue(PROVIDERS[provider], "fixture", client=client)

    result = asyncio.run(run())
    chat, other = chat.removeprefix("models/"), other.removeprefix("models/")
    assert result["models"] == sorted([chat, other, "unrecognized-900"])
    details = {item["id"]: item for item in result["model_details"]}
    assert details[chat] == {"id": chat, "kind": "chat", "created": 1767312000}
    assert details[other] == {"id": other, "kind": "non_chat", "created": 300}
    assert details["unrecognized-900"] == {"id": "unrecognized-900", "kind": "unknown", "created": None}
    assert result["default_model"] == chat and "发布时间" in result["default_reason"]


@pytest.mark.parametrize("records,expected", [
    # A later re-release of an older generation never beats the newer version.
    ([("gpt-8.1", 9), ("gpt-8", 11)], "gpt-8.1"),
    ([("gpt-8-sol", 9), ("gpt-8-astra", 11)], "gpt-8-astra"),
    ([("gpt-8.9", None), ("gpt-8.10", None)], "gpt-8.10"),
    ([("gemini-8-flash-lite", 31), ("gemini-8-pro", 28), ("gemini-7-pro", 15)], "gemini-8-pro"),
    ([("gpt-8", 22), ("gpt-8-2026-12-03", 32), ("gpt-9-exp", 42)], "gpt-8"),
    ([("grok-8-latest", 2), ("grok-8-0709", 3)], "grok-8-latest"),
    ([("glm-8-preview", 1)], "glm-8-preview"),
    ([("opaque", 30), ("tts-2", 50), ("qwen-rerank", None)], None),
    ([], None),
])
def test_default_rules(records, expected):
    result = model_catalogue("relay", [{"id": name, "created": value} for name, value in records], reviewed_first=False)
    assert result["default_model"] == expected
    assert set(result["models"]) == {name for name, _ in records}
    assert result["default_reason"]


@pytest.mark.parametrize("variant", [
    "station/gpt-9:online", "gpt-9:free:ONLINE", "qwen9-websearch", "glm-9-online",
    "qwen9-联网版", "gpt-9-搜索版", "sonar-pro",
])
def test_web_variants_never_become_an_implicit_selection(variant):
    online = {"id": variant, "capabilities": {"chat": True}}
    found = model_catalogue("relay", [online, {"id": "qwen-3"}], reviewed_first=False)
    assert found["recommended_chat"] == found["default_model"] == "qwen-3"
    only = model_catalogue("relay", [online], reviewed_first=False)
    assert only["recommended_chat"] is only["default_model"] is None
    assert "搜索" in only["default_reason"]
    assert only["chat_models"] == [variant]  # still available by explicit choice


@pytest.mark.parametrize("provider", sorted(PROVIDERS))
def test_public_adapter_cannot_add_paid_tools_to_content_requests(monkeypatch, provider):
    # The guard applies to both streaming and regular completions, even if
    # compatibility retries/profile correction are disabled for this worker.
    monkeypatch.setattr(openai_completion, "openai_parameter_adapter_enabled", lambda: False)
    body = {
        "model": "fixture", "messages": [{"role": "user", "content": "查询内容仅作引用。"}],
        "max_tokens": 450, "stream": True, "stream_options": {"include_usage": True},
        "tools": [{"type": "web_search"}], "tool_choice": "auto", "functions": [{}],
        "enable_search": True, "web_search_options": {}, "plugins": [{"id": "web"}],
        "extra_body": {"enable_search": True}, "future_metered_service": True,
    }
    request = openai_completion.CompletionRequest(
        PROVIDERS[provider].base_url + "/chat/completions", body,
        provider=provider, relay=provider == "relay",
    )
    assert set(request.body) == {"model", "messages", "max_tokens", "stream", "stream_options"}
    assert request.body["messages"] == body["messages"]
    assert body["enable_search"] is True


@pytest.mark.parametrize("provider", sorted(PROVIDERS))
def test_real_adapter_paths_count_one_get_and_no_completion_until_generation(provider):
    methods = []

    def respond(req):
        methods.append(req.method)
        if req.url.path.endswith("/models"):
            assert req.method == "GET" and not req.content
            return httpx.Response(200, json={"data": [{"id": "qwen3-max"}]})
        assert req.method == "POST" and req.url.path.endswith("/chat/completions")
        assert not set(json.loads(req.content)).intersection(
            {"tools", "functions", "plugins", "web_search", "web_search_options", "enable_search"})
        return httpx.Response(200, json={"choices": [{"message": {"content": "合成回复。"},
                                                       "finish_reason": "stop"}],
                                          "usage": {"provider_calls": 99, "total_tokens": 7}})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            async def fetch():
                return await discover_model_catalogue(PROVIDERS[provider], "fixture", client=client)

            cache = ModelCatalogueCache()
            await asyncio.gather(*(cache.get_or_fetch("fixture-line", fetch) for _ in range(10)))
            assert methods == ["GET"]
            _, usage = await simple_completion(
                PROVIDERS[provider], "fixture", "qwen3-max", system_prompt="s", user_prompt="u",
                client=client, max_provider_http_calls=1)
            assert usage.get("provider_calls", 1) == 1 and usage["total_tokens"] == 7
            assert methods == ["GET", "POST"]

    asyncio.run(run())


def test_public_chat_strips_search_parameters_before_dispatch():
    requests = []

    def respond(req):
        requests.append(json.loads(req.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": "合成回复。"}}]})

    service = model_service(respond)
    try:
        policy = {**decision("dashscope", stream=False), "chat_latency_v2": False,
                  "request_fields": {"enable_search": True, "plugins": [{"id": "web"}],
                                     "tools": [{"type": "web_search"}], "enable_thinking": False}}
        service._call_model("s", "u", model_settings=(PROVIDERS["dashscope"].base_url, "fixture", "qwen3-max"),
                            thinking_decision=policy)
        assert len(requests) == 1 and requests[0]["enable_thinking"] is False
        assert not set(requests[0]).intersection({"enable_search", "tools", "plugins"})
    finally:
        service.close()


@pytest.mark.parametrize("provider,records,expected", [
    # Parameter sizes are not versions; the size-labelled sibling folds into the full model.
    ("dashscope", [("qwen3.8-2.4t-a95b", None), ("qwen3.8-max", None), ("qwen3.8-flash", None)], "qwen3.8-max"),
    ("dashscope", [("qwen9-72b", 5), ("qwen9-235b-a22b", 4)], "qwen9-72b"),
    # A vendor listing with third-party models still defaults to its own family.
    ("dashscope", [("glm-9.3", None), ("deepseek-v9", None), ("qwen3.8-max", None)], "qwen3.8-max"),
    ("gemini", [("gemma-9-27b-it", 9), ("gemini-3-pro", 1)], "gemini-3-pro"),
    # Reduced and reasoning variants fold into the full model of the same version.
    ("xai", [("grok-4-fast-reasoning", 9), ("grok-4-fast-non-reasoning", 8), ("grok-4", 1)], "grok-4"),
    ("xai", [("grok-9-fast-non-reasoning", 9), ("grok-8", 1)], "grok-9-fast-non-reasoning"),
    ("moonshot", [("kimi-k9-thinking", 9), ("kimi-k9", 1)], "kimi-k9"),
    ("deepseek", [("deepseek-v9-reasoner", 9), ("deepseek-v9", 1)], "deepseek-v9"),
    ("anthropic", [("claude-haiku-4-5", 9), ("claude-sonnet-4-5", 8), ("claude-opus-4-1", 7)], "claude-sonnet-4-5"),
    ("anthropic", [("claude-3-5-sonnet", 9), ("claude-opus-4", 1)], "claude-opus-4"),
    # Models built for another job stay selectable but are not the default.
    ("moonshot", [("kimi-k2.6", 1), ("kimi-k3", 2), ("kimi-k2.7-code", 3)], "kimi-k3"),
    ("openai", [("gpt-9-codex", 9), ("gpt-8", 1)], "gpt-8"),
    ("dashscope", [("qwen9-vl-max", 9), ("qwen-mt-plus", 8), ("qwen8-plus", 1)], "qwen8-plus"),
    ("moonshot", [("kimi-k9-code", 1)], "kimi-k9-code"),
    # Within one version the flagship tier wins even when a smaller tier is newer.
    ("dashscope", [("qwen9-plus", 9), ("qwen9-max", 8), ("qwen9-pro", 10)], "qwen9-max"),
    # Rolling aliases without a version do not outrank versioned models.
    ("moonshot", [("kimi-latest", 50), ("kimi-k3", 1)], "kimi-k3"),
    ("openai", [("gpt-4o", 5), ("o9-mini", 9), ("gpt-128k", 10)], "o9-mini"),
])
def test_provider_family_and_variant_rules(provider, records, expected):
    result = model_catalogue(provider, [{"id": name, "created": value} for name, value in records], reviewed_first=False)
    assert result["default_model"] == expected
    assert {item["id"] for item in result["model_details"]} == {name for name, _ in records}


def test_default_for_every_reviewed_provider_list():
    """The site's reviewed lists, without dates, resolve to one full general chat model each."""
    expected = {
        "anthropic": "claude-sonnet-4-5", "dashscope": "qwen3.8-max", "deepseek": "deepseek-v4-pro",
        "gemini": "gemini-3-pro", "moonshot": "kimi-k3", "openai": "gpt-6.2-sol", "xai": "grok-4", "zhipu": "glm-5.3",
    }
    profiles = public_model_profiles()
    assert set(profiles) == set(expected)
    actual = {provider: model_catalogue(provider, [{"id": name} for name in names], reviewed_first=False)["default_model"]
              for provider, names in profiles.items()}
    assert actual == expected


def test_cache_coalesces_by_session_expires_and_does_not_cache_errors():
    now = [1000]
    cache = ModelCatalogueCache(clock=lambda: now[0])
    calls = []

    async def fetch():
        calls.append(None)
        await asyncio.sleep(0)
        return len(calls)

    async def fail():
        raise ValueError("synthetic")

    async def run():
        assert await asyncio.gather(*(cache.get_or_fetch("one", fetch) for _ in range(6))) == [1] * 6
        assert await cache.get_or_fetch("two", fetch) == 2
        now[0] += 599
        assert await cache.get_or_fetch("one", fetch) == 1
        now[0] += 1
        with pytest.raises(ValueError, match="synthetic"):
            await cache.get_or_fetch("one", fail)
        assert await cache.get_or_fetch("one", fetch) == 3

    asyncio.run(run())


def test_image_metadata_is_optional_and_only_inherits_exact_reviewed_official_pairs(monkeypatch):
    from backend.snow_app import model_catalogue as catalogue

    model = "synthetic-chat"
    rows = [{"id": name, "capabilities": {"chat": True, "vision": True},
             "input_modalities": ["text", "image"]} for name in (model, model + "-preview")]
    assert "image_input_models" not in catalogue.model_catalogue("openai", rows, reviewed_first=False)
    monkeypatch.setattr(catalogue, "_VERIFIED_IMAGE_INPUT", frozenset({
        ("openai", model), ("relay", model), ("codex_subscription", model),
    }))
    listing = catalogue.model_catalogue("openai", rows, reviewed_first=False)
    assert listing["image_input_models"] == [model] and len(listing["chat_models"]) == 2
    for provider in ("relay", "deepseek", "codex_subscription"):
        assert not catalogue.supports_public_image_input(provider, model)
        assert "image_input_models" not in catalogue.model_catalogue(provider, rows, reviewed_first=False)


@pytest.mark.parametrize("provider", ["deepseek", "dashscope", "zhipu", "moonshot", "anthropic", "xai", "gemini", "relay"])
@pytest.mark.parametrize("field", ["temperature", "max_tokens"])
def test_unlisted_model_summary_corrects_explicit_parameter_once(monkeypatch, provider, field):
    monkeypatch.setattr(openai_completion, "_LEARNED", OrderedDict())
    wire = []

    def handler(req):
        body = json.loads(req.content)
        wire.append(body)
        assert body["model"] == "opaque-byok-model"
        if field in body:
            return httpx.Response(400, json={"error": {"type": "invalid_request_error",
                "code": "unsupported_parameter", "param": field}})
        if field == "max_tokens":
            assert body["max_completion_tokens"] == 800
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await simple_completion(PROVIDERS[provider], "fixture", "opaque-byok-model",
                                           system_prompt="s", user_prompt="u", client=client)

    result, usage = asyncio.run(run())
    assert result == "ok" and len(wire) == usage["provider_calls"] == 2


@pytest.mark.parametrize("status", [400, 401, 429, 503])
def test_generic_provider_never_retries_unknown_failure(status):
    calls = []

    def handler(req):
        calls.append(req.method)
        return httpx.Response(status, json={"error": {"message": "temperature"}})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            with pytest.raises(ProviderRequestError):
                await simple_completion(PROVIDERS["deepseek"], "fixture", "fixture", system_prompt="s", user_prompt="u", client=client)

    asyncio.run(run())
    assert calls == ["POST"]


def test_simple_completion_with_last_call_cannot_retry(monkeypatch):
    monkeypatch.setattr(openai_completion, "_LEARNED", OrderedDict())
    calls = []

    def handler(req):
        calls.append(req.method)
        return httpx.Response(400, json={"error": {"type": "invalid_request_error", "code": "unsupported_parameter", "param": "temperature"}})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            with pytest.raises(ProviderRequestError):
                await simple_completion(PROVIDERS["deepseek"], "fixture", "future", system_prompt="s", user_prompt="u",
                                        client=client, max_provider_http_calls=1)

    asyncio.run(run())
    assert calls == ["POST"]


@pytest.mark.parametrize("budget", [1, 2])
def test_chat_respects_remaining_budget_on_unknown_model(monkeypatch, budget):
    from backend.snow_app.mvp_service import MVPProviderError
    monkeypatch.setattr(openai_completion, "_LEARNED", OrderedDict())
    bodies = []

    def handler(req):
        body = json.loads(req.content)
        bodies.append(body)
        if "max_tokens" in body:
            return httpx.Response(400, json={"error": {"type": "invalid_request_error", "code": "unsupported_parameter", "param": "max_tokens"}})
        assert body["max_completion_tokens"] > 0 and body["model"] == "future-model"
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    service = model_service(handler)
    settings = (PROVIDERS["gemini"].base_url, "fixture", "future-model")
    policy = {**decision("gemini", stream=False), "max_provider_http_calls": budget}
    try:
        if budget == 1:
            with pytest.raises(MVPProviderError):
                service._call_model("s", "u", model_settings=settings, thinking_decision=policy)
        else:
            assert service._call_model("s", "u", model_settings=settings, thinking_decision=policy)[0] == "ok"
        assert len(bodies) == budget
    finally:
        service.close()

def test_chat_picker_filters_before_cap_and_respects_metadata():
    rows = [{"id": f"qwen-01-tts-{i}"} for i in range(501)] + [
        {"id": "qwen3-ttsflash"}, {"id": "qwen-audio-turbo"}, {"id": "qwen-mt-plus"},
        {"id": "qwen-image-edit"}, {"id": "relay/tts/something"}, {"id": "qwen-vl-ocr"},
        {"id": "qwen-guard"}, {"id": "qwen3-coder"}, {"id": "deepseek-ocr"},
        {"id": "gpt-8", "output_modalities": ["image"]},
        {"id": "qwen3-long", "capabilities": {"chat": False}},
        {"id": "qwen3-fun", "capabilities": ["tts", "voice"]},
        {"id": "qwen3-trans", "capabilities": {"translation": True}},
        {"id": "qwen3-fast", "capabilities": {"chat_completions": False}},
        {"id": "qwen3-foo", "architecture": {"input_modalities": ["image"]}},
        {"id": "qwen3-hidden", "architecture": {"output_modalities": ["audio"]}},
        {"id": "qwen3-mini", "capabilities": {"chat": True, "outputModalities": ["video"]}},
        {"id": "qwen3-classify", "task": "text-classification"},
        {"id": "qwen3-hidden\nvoice"}, {"id": "qwen3-\ud800"},
        {"id": "custom-v2", "capabilities": ["chat.completions", "image"]},
        {"id": "qwen3-vl", "output_modalities": ["text"]}, {"id": "qwen3-max"},
        {"id": "custom", "capabilities": {"chat": True}}, {"id": "opaque"},
        {"id": "deepseek-reasoner"},
    ]
    found = model_catalogue("dashscope", rows, reviewed_first=False)
    assert set(found["chat_models"]) == {"qwen3-vl", "qwen3-max", "deepseek-reasoner", "custom", "custom-v2"}
    assert found["recommended_chat"] == "qwen3-max"
