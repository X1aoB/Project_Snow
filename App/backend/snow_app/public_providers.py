"""Fixed official BYOK provider adapters plus the sealed third-party relay.

A custom base URL is only ever the relay's base, opened from its credential.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import httpx

from .config import openai_parameter_adapter_enabled
from .model_catalogue import image_chat_parameters, image_input_config, model_catalogue
from .openai_completion import CompletionRequest, ProviderFailure
from .relay_completion import (
    RelayReplyError,
    echoes_credential,
    normalise_relay_completion,
    relay_observation,
)


# A relay station is an attacker-choosable upstream, so its response body is
# read in chunks and refused past this ceiling instead of being buffered whole
# (official vendors are trusted hosts and keep the plain path). 2 MiB
# comfortably holds a model list or any legitimate single-turn completion JSON.
RELAY_RESPONSE_BYTE_CAP = 2 * 1024 * 1024


class ProviderHTTPPool:
    """Reuse one bounded async HTTP pool per running public API process.

    Test clients can create a fresh event loop for each request, so the pool
    lazily replaces a client that belongs to an old loop.  Production uvicorn
    workers normally keep one loop for their entire lifetime.
    """

    def __init__(self, subscription_broker=None) -> None:
        self.subscription_broker = subscription_broker
        self._client: httpx.AsyncClient | None = None
        self._loop: Any | None = None
        self._lock = asyncio.Lock()

    async def _for_current_loop(self) -> httpx.AsyncClient:
        loop = asyncio.get_running_loop()
        async with self._lock:
            if self._client is None or self._loop is not loop:
                previous = self._client
                self._client = httpx.AsyncClient(
                    timeout=None,
                    follow_redirects=False,
                    limits=httpx.Limits(max_connections=32, max_keepalive_connections=16),
                )
                self._loop = loop
                if previous is not None:
                    try:
                        await previous.aclose()
                    except Exception:
                        # A client tied to a closed test loop cannot always be
                        # awaited from the replacement loop; dropping it is
                        # safe because no request is shared across loops.
                        pass
            return self._client

    async def client(self) -> httpx.AsyncClient:
        """The pooled client, for callers that need more than ``get``."""
        return await self._for_current_loop()

    async def get(self, url: str, **kwargs: Any) -> httpx.Response:
        if str(url).startswith("https://codex-subscription.invalid"):
            from .public_subscription import BASE_URL, SubscriptionError, relay_authorization
            if url != BASE_URL + "/models" or self.subscription_broker is None:
                raise SubscriptionError("subscription_disabled", 404)
            catalogue = self.subscription_broker.catalogue(relay_authorization(kwargs.get("headers")))
            return httpx.Response(200, json={"data": [{"id": item["id"]} for item in catalogue]},
                                  request=httpx.Request("GET", url))
        client = await self._for_current_loop()
        return await client.get(url, **kwargs)

    async def post(self, url: str, **kwargs: Any) -> httpx.Response:
        if str(url).startswith("https://codex-subscription.invalid"):
            from .public_subscription import BASE_URL, SubscriptionError, relay_authorization
            if url != BASE_URL + "/chat/completions" or self.subscription_broker is None:
                raise SubscriptionError("subscription_disabled", 404)
            payload = await self.subscription_broker.complete_async(
                relay_authorization(kwargs.get("headers")), kwargs.get("json") or {}, kwargs.get("timeout", 180),
            )
            return httpx.Response(200, json=payload, request=httpx.Request("POST", url))
        client = await self._for_current_loop()
        return await client.post(url, **kwargs)

    @asynccontextmanager
    async def stream(self, method: str, url: str, **kwargs: Any):
        # Only relay requests stream, and a relay can never be the in-process
        # subscription broker.
        if str(url).startswith("https://codex-subscription.invalid"):
            from .public_subscription import SubscriptionError
            raise SubscriptionError("subscription_disabled", 404)
        client = await self._for_current_loop()
        async with client.stream(method, url, **kwargs) as response:
            yield response

    async def close(self) -> None:
        async with self._lock:
            client, self._client = self._client, None
            self._loop = None
            if client is not None:
                await client.aclose()


@dataclass(frozen=True)
class ProviderSpec:
    provider_id: str
    display_name: str
    base_url: str
    documentation_url: str
    privacy_url: str
    # Where the user creates a key ("" if none / not applicable).
    console_url: str = ""
    # "official" for a fixed-domain vendor adapter, "relay" for a user-entered
    # third-party transit station whose base_url is sealed per credential.
    kind: str = "official"
    # Short zh-CN note shown in the UI/config ("" when there is nothing to warn).
    caveat: str = ""


PROVIDERS: dict[str, ProviderSpec] = {
    "codex_subscription": ProviderSpec(
        "codex_subscription", "Codex 订阅", "https://codex-subscription.invalid/v1",
        "https://developers.openai.com/codex/app-server/", "https://openai.com/policies/privacy-policy/",
    ),
    "openai": ProviderSpec(
        "openai",
        "OpenAI",
        "https://api.openai.com/v1",
        "https://platform.openai.com/docs",
        "https://openai.com/policies/privacy-policy/",
        console_url="https://platform.openai.com/api-keys",
        caveat="使用数据共享赠送额度时，请在 OpenAI 平台核对模型范围和用量。超出范围或额度后可能按正常价格计费。",
    ),
    "deepseek": ProviderSpec(
        "deepseek",
        "DeepSeek",
        "https://api.deepseek.com/v1",
        "https://api-docs.deepseek.com/",
        "https://cdn.deepseek.com/policies/zh-CN/deepseek-privacy-policy.html",
        console_url="https://platform.deepseek.com/api_keys",
    ),
    "dashscope": ProviderSpec(
        "dashscope",
        "阿里云百炼",
        "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "https://help.aliyun.com/zh/model-studio/",
        "https://www.alibabacloud.com/help/en/legal/latest/privacy-policy",
        console_url="https://bailian.console.aliyun.com/?apiKey=1",
    ),
    "zhipu": ProviderSpec(
        "zhipu",
        "智谱",
        "https://open.bigmodel.cn/api/paas/v4",
        "https://open.bigmodel.cn/dev/api",
        "https://docs.bigmodel.cn/cn/terms/privacy-policy",
        console_url="https://open.bigmodel.cn/usercenter/apikeys",
    ),
    "moonshot": ProviderSpec(
        "moonshot",
        "Moonshot",
        "https://api.moonshot.cn/v1",
        "https://platform.moonshot.cn/docs",
        "https://platform.kimi.com/docs/agreement/userprivacy",
        console_url="https://platform.moonshot.cn/console/api-keys",
    ),
    "anthropic": ProviderSpec(
        "anthropic",
        "Anthropic Claude",
        # The OpenAI-compatible layer lives under the same host; keep the
        # trailing slash so _official_url rstrips to a clean origin.
        "https://api.anthropic.com/v1/",
        "https://docs.anthropic.com/en/api/openai-sdk",
        "https://www.anthropic.com/legal/privacy",
        console_url="https://console.anthropic.com/settings/keys",
        caveat="Anthropic 官方说明其 OpenAI 兼容层主要用于测试与迁移对比，长期/生产建议用原生 API。",
    ),
    "xai": ProviderSpec(
        "xai",
        "xAI Grok",
        "https://api.x.ai/v1",
        "https://docs.x.ai/docs/api-reference",
        "https://x.ai/legal/privacy-policy",
        console_url="https://console.x.ai/",
    ),
    "gemini": ProviderSpec(
        "gemini",
        "Google Gemini",
        "https://generativelanguage.googleapis.com/v1beta/openai/",
        "https://ai.google.dev/gemini-api/docs/openai",
        "https://ai.google.dev/gemini-api/terms",
        console_url="https://aistudio.google.com/app/apikey",
    ),
    # Relay (第三方中转站) is a per-credential adapter: the real base_url is
    # sealed into each BYOK credential, never read from this dict.  This
    # sentinel only advertises the provider in /config and carries the UI
    # caveat; relay_provider_spec() builds the live spec from the sealed claim.
    "relay": ProviderSpec(
        "relay",
        "第三方中转站",
        "https://relay.invalid/v1",
        "",
        "",
        console_url="",
        kind="relay",
        caveat="第三方中转站由你自行选择与信任，密钥与对话内容会经由该站点转发，风险自担。",
    ),
}


def _official_url(spec: ProviderSpec, path: str) -> str:
    """Construct a request URL only from the immutable adapter definition."""

    return f"{spec.base_url.rstrip('/')}/{path.lstrip('/')}"


# Anthropic's version header. Its OpenAI-compatible layer accepts a standard
# Authorization: Bearer, but /models and the native surface also look for the
# x-api-key + anthropic-version pair, so we send both and the request works on
# either path.
ANTHROPIC_VERSION = "2023-06-01"


def _auth_headers(spec: ProviderSpec, api_key: str, *, json_body: bool = False) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {api_key}"}
    if json_body:
        headers["Content-Type"] = "application/json"
    else:
        headers["Accept"] = "application/json"
    if spec.provider_id == "anthropic":
        headers["x-api-key"] = api_key
        headers["anthropic-version"] = ANTHROPIC_VERSION
    return headers


def relay_provider_spec(base_url: str) -> ProviderSpec:
    """Build the live relay adapter from a base URL sealed in a credential.

    The base URL is never taken from a request body here — callers pass the
    value already opened from the BYOK claim. The returned spec reuses the
    normal OpenAI-compatible discover/completion code path with provider_id
    "relay" so every route resolves identically.
    """

    relay = PROVIDERS["relay"]
    return ProviderSpec(
        provider_id="relay",
        display_name=relay.display_name,
        base_url=base_url,
        documentation_url=relay.documentation_url,
        privacy_url=relay.privacy_url,
        console_url=relay.console_url,
        kind="relay",
        caveat=relay.caveat,
    )


class ProviderRequestError(RuntimeError):
    def __init__(self, code: str, status_code: int = 502, *, failure: ProviderFailure | None = None,
                 counts: dict[str, int] | None = None):
        self.failure = failure
        self.counts = counts or {}
        super().__init__(code)
        self.code = code
        self.status_code = status_code


async def _bounded_relay_request(
    client: ProviderHTTPPool | None,
    method: str,
    url: str,
    *,
    timeout: float,
    **kwargs: Any,
) -> httpx.Response:
    """Send one relay request and return its response with a bounded body.

    The body is streamed and refused past ``RELAY_RESPONSE_BYTE_CAP`` decoded
    bytes, so a hostile station cannot make the API buffer an unbounded (or
    decompression-bomb) payload. Status and JSON handling stay with the caller.
    """

    async def bounded(response: httpx.Response) -> httpx.Response:
        body = bytearray()
        async for chunk in response.aiter_bytes():
            body.extend(chunk)
            if len(body) > RELAY_RESPONSE_BYTE_CAP:
                raise ProviderRequestError("provider_response_too_large")
        headers = [(key, value) for key, value in response.headers.items()
                   if key.lower() not in {"content-encoding", "content-length", "transfer-encoding"}]
        return httpx.Response(response.status_code, headers=headers, content=bytes(body),
                              request=response.request)

    if client is not None:
        async with client.stream(method, url, timeout=timeout, **kwargs) as response:
            return await bounded(response)
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as request_client:
        async with request_client.stream(method, url, **kwargs) as response:
            return await bounded(response)


def provider_spec(provider_id: str, enabled: tuple[str, ...]) -> ProviderSpec:
    provider_id = str(provider_id or "").casefold()
    if provider_id not in enabled or provider_id not in PROVIDERS:
        raise ProviderRequestError("provider_not_enabled", 422)
    return PROVIDERS[provider_id]


async def discover_models(
    spec: ProviderSpec,
    api_key: str,
    timeout: float = 30,
    *,
    client: ProviderHTTPPool | None = None,
) -> list[str]:
    catalogue = await discover_model_catalogue(spec, api_key, timeout, client=client)
    return catalogue["models"]


async def discover_model_catalogue(
    spec: ProviderSpec, api_key: str, timeout: float = 30, *, client: ProviderHTTPPool | None = None,
) -> dict[str, Any]:
    if spec.provider_id == "codex_subscription" and client is None:
        raise ProviderRequestError("subscription_not_connected", 409)
    try:
        if spec.kind == "relay":
            response = await _bounded_relay_request(
                client, "GET", _official_url(spec, "models"),
                headers=_auth_headers(spec, api_key), timeout=timeout,
            )
        elif client is not None:
            response = await client.get(
                _official_url(spec, "models"),
                headers=_auth_headers(spec, api_key),
                timeout=timeout,
            )
        else:
            async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as request_client:
                response = await request_client.get(
                    _official_url(spec, "models"),
                    headers=_auth_headers(spec, api_key),
                )
    except httpx.TimeoutException as exc:
        raise ProviderRequestError("provider_timeout", 504) from exc
    except httpx.HTTPError as exc:
        raise ProviderRequestError("provider_network_error") from exc
    if 300 <= response.status_code < 400:
        raise ProviderRequestError("provider_redirect_rejected")
    if response.is_error and (spec.kind == "relay" or
                              (spec.provider_id == "openai" and openai_parameter_adapter_enabled())):
        failure = CompletionRequest.classify(response, 1, discovery=True, relay=spec.kind == "relay")
        if spec.kind != "relay":
            failure.log("other")
        raise ProviderRequestError(failure.public_code, failure.public_status, failure=failure)
    if response.status_code in {401, 403}:
        raise ProviderRequestError("provider_credential_rejected", 401)
    if response.status_code >= 400:
        raise ProviderRequestError("provider_model_discovery_failed")
    try:
        payload: Any = response.json()
    except (ValueError, RecursionError) as exc:
        raise ProviderRequestError("provider_invalid_response") from exc
    records = payload.get("data") if isinstance(payload, dict) else None
    filtered = False
    if spec.kind == "relay":
        if not isinstance(records, list) or payload.get("error"):
            raise ProviderRequestError("provider_model_discovery_failed")
        # Filter before ranking. A model id can be copied to several fields
        # in the cached catalogue, then to a request snapshot on the phone.
        clean = [row for row in records if not (isinstance(row, dict) and isinstance(row.get("id"), str)
                                                 and echoes_credential(row["id"], api_key))]
        filtered = len(clean) != len(records)
        records = clean
    catalogue = model_catalogue(spec.provider_id, records,
                                reviewed_first=spec.provider_id == "openai" and openai_parameter_adapter_enabled())
    if filtered and not catalogue["models"]:
        raise ProviderRequestError("provider_model_discovery_failed")
    if spec.kind == "relay" and api_key.isdecimal():
        for row in catalogue["model_details"]:
            if api_key in str(row["created"]):
                row["created"] = None
    if not image_input_config(spec)["image_input_models"]:
        catalogue.pop("image_input_models", None)
    return catalogue


async def simple_completion(
    spec: ProviderSpec,
    api_key: str,
    model: str,
    *,
    system_prompt: str,
    user_prompt: str,
    max_tokens: int = 800,
    timeout: float = 120,
    client: ProviderHTTPPool | None = None,
    reasoning_effort: str | None = None,
    max_provider_http_calls: int = 2,
    on_provider_response: Callable[[httpx.Response], Awaitable[None]] | None = None,
    image=None, image_turn: bool = False,
) -> tuple[str, dict[str, Any]]:
    if spec.provider_id == "codex_subscription" and client is None:
        raise ProviderRequestError("subscription_not_connected", 409)
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": 0.2,
        "max_tokens": max_tokens,
    }
    if spec.provider_id == "codex_subscription" and reasoning_effort is not None:
        body["reasoning_effort"] = reasoning_effort
    if image is not None:
        body["messages"][1]["content"] = [{"type": "text", "text": user_prompt}, image.part(spec.provider_id)]
    if image is not None or image_turn:
        max_provider_http_calls = 1
        image_chat_parameters(spec.provider_id, model, body)
    endpoint = _official_url(spec, "chat/completions")
    request = CompletionRequest(endpoint, body, relay=spec.kind == "relay", provider=spec.provider_id)

    async def send():
        if spec.kind == "relay":
            return await _bounded_relay_request(
                client, "POST", endpoint,
                headers=_auth_headers(spec, api_key, json_body=True), json=request.body, timeout=timeout,
            )
        if client is not None:
            return await client.post(
                endpoint,
                headers=_auth_headers(spec, api_key, json_body=True),
                json=request.body,
                timeout=timeout,
            )
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as request_client:
            return await request_client.post(endpoint, headers=_auth_headers(spec, api_key, json_body=True),
                                             json=request.body)

    async def send_and_record():
        response = await send()
        if spec.kind == "relay":
            try:
                response = normalise_relay_completion(response, api_key=api_key)
            except RelayReplyError as exc:
                if exc.counts and on_provider_response is not None:
                    # Preserve only safe usage for the already reserved call.
                    usage_only = httpx.Response(response.status_code, json={"usage": exc.counts})
                    await on_provider_response(usage_only)
                raise ProviderRequestError(str(exc), counts=exc.counts) from None
        if on_provider_response is not None:
            observed = relay_observation(response, api_key) if spec.kind == "relay" else response
            await on_provider_response(observed)
        return response

    try:
        response = await send_and_record()
        if request.retry_validation(response, budget_available=max_provider_http_calls >= 2):
            response = await send_and_record()
    except httpx.TimeoutException as exc:
        raise ProviderRequestError("provider_timeout", 504) from exc
    except httpx.HTTPError as exc:
        raise ProviderRequestError("provider_network_error") from exc
    if 300 <= response.status_code < 400:
        raise ProviderRequestError("provider_redirect_rejected")
    if (request.active or request.relay) and response.is_error:
        failure = request.logged_failure(response)
        raise ProviderRequestError(failure.public_code, failure.public_status, failure=failure)
    if response.status_code in {401, 403}:
        raise ProviderRequestError("provider_credential_rejected", 401)
    if response.status_code == 429:
        raise ProviderRequestError("provider_rate_limited", 429)
    if response.status_code >= 400:
        raise ProviderRequestError("provider_request_failed")
    try:
        payload = response.json()
        if image is not None or image_turn:
            from .chat_images import text_reply
            content = text_reply(payload, response.status_code)
            if content is None:
                raise ProviderRequestError("provider_invalid_response")
        else:
            content = payload["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError, RecursionError) as exc:
        raise ProviderRequestError("provider_invalid_response") from exc
    if not isinstance(content, str) or not content.strip():
        raise ProviderRequestError("provider_empty_response")
    usage = dict(payload["usage"]) if isinstance(payload.get("usage"), dict) else {}
    # The vendor may supply token counts, but only the local adapter knows
    # how many completion requests we dispatched. Keep absent fields absent.
    if "provider_calls" in usage or (request.openai and request.active) or request.attempts > 1:
        usage["provider_calls"] = request.attempts
    return content.strip(), usage
