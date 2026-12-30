"""Exercise the real credential opener, paid-call guard, receipt and scoped proof."""
import asyncio
import base64
from contextlib import asynccontextmanager
from dataclasses import replace
from io import BytesIO
import json
from uuid import uuid4

from fastapi.testclient import TestClient
import httpx
from PIL import Image
import pytest
from sqlalchemy import text

from backend.snow_app import image_access, model_catalogue as catalogue
from backend.snow_app.chat_images import CHECK
from backend.snow_app.config import Settings
from backend.snow_app.model_catalogue import image_capability, image_input_config, model_catalogue
from backend.snow_app.public_main import create_app
from backend.snow_app.public_providers import PROVIDERS, discover_model_catalogue, relay_provider_spec
from backend.snow_app.public_security import issue_byok_credential, new_anonymous_id
from backend.snow_app.public_store import PublicStore, PublicStoreUnavailable
from tests.test_public_api import _settings


ORIGIN = {"Origin": "http://testserver"}
RECOVERY = {**ORIGIN, "X-Snow-Recovery-Only": "1"}


class VisualProvider:
    def __init__(self):
        self.calls = []
        self.status = 200
        self.value = "incorrect"
        self.expected = None

    async def post(self, url, **options):
        self.calls.append((url, options["json"]))
        if isinstance(self.value, Exception):
            raise self.value
        content = self.expected if self.value == "correct" else self.value
        reply = {"choices": [{"message": {"content": content}}],
                 "usage": {"prompt_tokens": 21, "completion_tokens": 3, "total_tokens": 24,
                           "provider_calls": 77, "echo": "synthetic-untrusted-echo"}}
        if self.status == 400:
            reply = {"error": {"type": "invalid_request_error", "code": "unsupported_parameter",
                               "param": "temperature", "message": "synthetic-untrusted-echo"}}
        return httpx.Response(self.status, request=httpx.Request("POST", url), json=reply)

    @asynccontextmanager
    async def stream(self, method, url, **options):
        assert method == "POST"
        yield await self.post(url, **options)


def credential(client, provider="relay", base="https://relay.example/v1"):
    settings = client.app.state.public_settings
    anonymous = client.cookies.get("snow_anon_dev")
    token, _ = issue_byok_credential(settings, anonymous_id=anonymous, provider=provider,
                                     api_key="synthetic-not-for-dispatch", relay_base=base if provider == "relay" else None)
    return token


def check_payload(client, model="gpt-4o"):
    return {"request_id": str(uuid4()), "provider": "relay", "credential": credential(client), "model": model,
            "confirm_charge": True}


@pytest.fixture
def browser(tmp_path, monkeypatch):
    settings = replace(_settings(), enabled_providers=("openai", "deepseek", "relay", "dashscope", "moonshot"))
    internal = Settings(data_root=tmp_path / "data", runtime_root=tmp_path / "runtime",
                        chat_enabled=False, embedding_model="synthetic", allowed_origins=["http://testserver"])
    app = create_app(settings, internal, PublicStore(settings.database_url))
    provider = VisualProvider()
    app.state.chat_service.provider_client = provider
    generate = image_access.challenge

    def observe_card():
        card, provider.expected = generate()
        return card, provider.expected

    monkeypatch.setattr(image_access, "challenge", observe_card)
    with TestClient(app) as client:
        client.cookies.set("snow_anon_dev", new_anonymous_id())
        yield client, provider


def test_exact_combination_rejects_same_model_on_another_adapter_or_a_changed_origin(browser):
    client, provider = browser
    config = client.get("/public/v1/config").json()
    assert config["image_input"]["check"] and config["image_input"]["version"] == 1
    lines = {row["provider_id"]: row for row in config["providers"]}
    assert "deepseek-flash" in lines["deepseek"]["image_input_models"]
    assert "deepseek-v4-pro" in lines["deepseek"]["image_input_unsupported_models"]
    assert lines["relay"]["image_input_models"] == [] and lines["relay"]["image_input_probe"]
    assert not image_input_config(PROVIDERS["codex_subscription"])["image_input_probe"]
    assert image_capability(PROVIDERS["deepseek"], "deepseek-v4-pro") == "unsupported"
    assert image_capability(PROVIDERS["openai"], "gpt-6-luna") == "official"
    assert image_capability(PROVIDERS["moonshot"], "kimi-k3.2-flash") == "unsupported"
    assert image_capability(PROVIDERS["dashscope"], "qwen3.7-max") == "probe"
    assert image_capability(PROVIDERS["openai"], "gpt-4o-custom") == "probe"
    assert image_capability(PROVIDERS["openai"], "GPT-4O") == "probe"
    assert image_capability(PROVIDERS["openai"], "gpt-image-1") == "unsupported"
    assert image_capability(relay_provider_spec(PROVIDERS["openai"].base_url), "gpt-4o") == "probe"
    altered = replace(PROVIDERS["openai"], base_url="https://invalid.example/v1")
    assert image_capability(altered, "gpt-6-luna") == "unsupported"
    records = [{"id": name} for name in ("gpt-6-luna", "gpt-4o-custom", "unreviewed")]
    assert model_catalogue("openai", records, reviewed_first=False)["image_input_models"] == ["gpt-6-luna"]
    assert "image_input_models" not in model_catalogue("relay", records, reviewed_first=False)
    assert not provider.calls

    async def discover():
        transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"data": records}))
        async with httpx.AsyncClient(transport=transport) as http:
            return await discover_model_catalogue(altered, "fixture", client=http)

    assert "image_input_models" not in asyncio.run(discover())


def test_official_shutdown_disables_new_official_image_calls_and_discovery_only(monkeypatch):
    from datetime import UTC, datetime

    monkeypatch.setattr(catalogue, "_OPENAI_4_SHUTDOWN", datetime(2000, 1, 1, tzinfo=UTC))
    assert image_capability(PROVIDERS["openai"], "gpt-4o") == "unsupported"
    assert "gpt-4o" not in image_input_config(PROVIDERS["openai"])["image_input_models"]
    assert "image_input_models" not in model_catalogue("openai", [{"id": "gpt-4o"}], reviewed_first=False)
    assert image_capability(relay_provider_spec(PROVIDERS["openai"].base_url), "gpt-4o") == "probe"
    monkeypatch.setattr(catalogue, "_OPENAI_4_SHUTDOWN", datetime.max.replace(tzinfo=UTC))
    assert image_capability(PROVIDERS["openai"], "gpt-4o") == "official"


def test_probe_requires_strict_consent_and_accepts_no_user_picture_or_unknown_fields(browser):
    client, provider = browser
    payload = check_payload(client)
    for changes in ({"confirm_charge": 1}, {"confirm_charge": False}, {"image_url": "https://example.invalid"},
                    {"provider": "deepseek", "credential": credential(client, "deepseek"), "model": "deepseek-v4-pro"},
                    {"provider": "openai", "credential": credential(client, "openai")}):
        response = client.post(CHECK, json={**payload, **changes}, headers=ORIGIN)
        assert response.status_code in (403, 422)
    assert client.post(CHECK, json=payload, headers=RECOVERY).status_code == 410
    assert client.post(CHECK, json=payload).status_code == 403
    assert not provider.calls


@pytest.mark.parametrize("status,value,expected", [
    (200, "incorrect", "image_check_failed"),
    (400, "correct", "image_check_failed"),
    (503, "correct", "image_check_uncertain"),
    (201, "correct", "image_check_uncertain"),
    (200, httpx.ReadTimeout("synthetic-untrusted-echo"), "image_check_uncertain"),
    (200, "correct", ""),
])
def test_probe_reads_actual_card_and_reconciles_on_original_request_only(browser, status, value, expected):
    client, provider = browser
    provider.status, provider.value = status, value
    payload = check_payload(client)
    response = client.post(CHECK, json=payload, headers=ORIGIN)
    assert len(provider.calls) == 1
    assert response.headers["Cache-Control"] == "no-store"
    details = response.json().get("detail", response.json())
    assert details.get("code", "") == expected
    assert details["supported"] == (not expected)
    assert details["usage"]["provider_calls"] == 1
    assert details["request_id"] == payload["request_id"]
    if not expected:
        assert 0 < details["expires_in"] <= 600 and details["usage"]["total_tokens"] == 24
    if expected == "image_check_uncertain":
        assert details["usage"]["accounting_status"] == "unknown"
        renewed = check_payload(client)
        duplicate = client.post(CHECK, json=renewed, headers=ORIGIN)
        assert duplicate.status_code == 409
        assert duplicate.json()["detail"]["request_id"] == payload["request_id"]
    url, body = provider.calls[0]
    assert url == "https://relay.example/v1/chat/completions"
    assert body["model"] == payload["model"]
    parts = body["messages"][-1]["content"]
    assert provider.expected not in (body["messages"][0]["content"] + parts[0]["text"])
    image = parts[1]["image_url"]["url"]
    assert image.startswith("data:image/jpeg;base64,")
    assert Image.open(BytesIO(base64.b64decode(image.split(",")[-1]))).size == (640, 144)
    restored = {k: v for k, v in payload.items() if k not in {"credential", "confirm_charge"}}
    for fields, headers in ((restored, RECOVERY), (payload, ORIGIN), ({**payload, "request_id": str(uuid4())}, ORIGIN)):
        again = client.post(CHECK, json=fields, headers=headers)
        replay = again.json().get("detail", again.json())
        assert replay["idempotent_replay"] and replay["usage"] == details["usage"]
        assert replay["request_id"] == payload["request_id"]
    wrong = client.post(CHECK, json={**restored, "model": "different"}, headers=RECOVERY)
    assert wrong.status_code == 409
    wrong = client.post(CHECK, json={**payload, "credential": credential(client)}, headers=ORIGIN)
    assert wrong.status_code == 409
    client.cookies.set("snow_anon_dev", new_anonymous_id())
    assert client.post(CHECK, json=restored, headers=RECOVERY).status_code == 409
    assert len(provider.calls) == 1
    with client.app.state.public_store.begin() as db:
        results = str(db.execute(text("SELECT * FROM public_request_cache")).all())
        assert db.execute(text("SELECT count FROM public_rate_limit WHERE scope='image_check_day'")).scalar_one() == 1
    for private in (payload["credential"], image, "synthetic-untrusted-echo", "synthetic-not-for-dispatch", "relay.example"):
        assert private not in results and private not in json.dumps(details)


def test_probe_reconciles_a_lost_commit_ack_without_second_http_request(browser, monkeypatch):
    client, provider = browser
    store = client.app.state.public_store
    complete = store.complete_request

    def lost(*args, **kwargs):
        complete(*args, **kwargs)
        raise PublicStoreUnavailable("synthetic ack lost")

    monkeypatch.setattr(store, "complete_request", lost)
    provider.value = "correct"
    payload = check_payload(client)
    response = client.post(CHECK, json=payload, headers=ORIGIN)
    assert response.status_code == 200 and response.json()["idempotent_replay"]
    assert client.post(CHECK, json=payload, headers=RECOVERY).json()["supported"]
    assert len(provider.calls) == 1
