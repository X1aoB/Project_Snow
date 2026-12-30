"""Image rollback stops new work but must preserve charged results, including unknowns."""
from uuid import uuid4

import httpx
import pytest

from backend.snow_app.chat_images import CHECK
from tests import group_fixtures as group
from tests.test_chat_image_stream import GROUP, V1, V2, chat, group_request, send, single_provider  # noqa: F401
from tests.test_image_access import ORIGIN, RECOVERY, browser, check_payload  # noqa: F401
from tests.test_relay_api import site  # noqa: F401


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("Unexpected HTTP transport")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", unexpected)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", unexpected)


def test_discovery_does_not_advertise_disabled_images_or_mutate_cached_models(chat, monkeypatch):
    client, body = chat
    calls = []

    async def respond(url, **kwargs):
        calls.append(url.endswith("/models"))
        return httpx.Response(200, json={"data": [{"id": body["model"]}]})

    monkeypatch.setattr(client.app.state.provider_http, "get", respond)
    line = {key: body[key] for key in ("provider", "credential")}
    for enabled in (True, False, True):
        vars(client.app.state.public_settings)["image_input_v1"] = enabled
        models = client.post("/public/v1/byok/models", headers=ORIGIN, json={**line, "request_id": str(uuid4())})
        assert models.json()["chat_models"] == [body["model"]]
        assert models.json().get("image_input_models", []) == ([body["model"]] if enabled else [])
    assert calls == [True]


@pytest.mark.parametrize("switch", ["image_input_v1", "image_check_v1"])
@pytest.mark.parametrize("confirmed", [True, False])
def test_stop_paid_checks_but_recover_prior_receipts(browser, switch, confirmed):
    client, provider = browser
    provider.value = "correct" if confirmed else httpx.ReadTimeout("synthetic")
    payload = check_payload(client)
    first = client.post(CHECK, json=payload, headers=ORIGIN)
    assert first.status_code == (200 if confirmed else 409)
    receipt = first.json().get("detail", first.json())["usage"]
    assert receipt["accounting_status"] == ("confirmed" if confirmed else "unknown")

    vars(client.app.state.public_settings)[switch] = False
    config = client.get("/public/v1/config").json()
    assert config["image_input"] == {"enabled": switch != "image_input_v1", "check": False, "version": 1}
    assert not any(line["image_input_probe"] for line in config["providers"])
    assert any(line["image_input_models"] for line in config["providers"]) == (switch != "image_input_v1")
    blocked = client.post(CHECK, json=check_payload(client, "synthetic-new-model"), headers=ORIGIN)
    assert blocked.status_code == 403 and blocked.json()["detail"]["code"] == "image_check_disabled"
    assert blocked.headers["Cache-Control"] == "no-store"
    lookup = {key: payload[key] for key in ("request_id", "provider", "model")}
    replay = client.post(CHECK, json=lookup, headers=RECOVERY)
    details = replay.json().get("detail", replay.json())
    assert replay.status_code == first.status_code and details["usage"] == receipt and details["idempotent_replay"]
    assert client.post(CHECK, json={**lookup, "model": "different"}, headers=RECOVERY).status_code == 409
    assert client.post(CHECK, json={**lookup, "request_id": str(uuid4())}, headers=RECOVERY).status_code == 410
    assert len(provider.calls) == 1


@pytest.mark.parametrize("route,path", [("v1", V1), ("v2", V2), ("group", GROUP)])
def test_stop_uploads_before_decode_but_keep_json_recovery(chat, monkeypatch, route, path):
    client, body = chat
    settings = client.app.state.public_settings
    vars(settings)["image_check_v1"] = False  # Official models still work.
    if route == "group":
        payload = group_request(chat)
        provider = group.Provider([group.output(group.utterance(cid)) for cid in group.IDS[:2]])
        client.app.state.chat_service.provider_client = provider
        calls = provider.calls
    else:
        payload = (body if route == "v1" else
                   {"protocol": "public-dialogue-v2", "segment_id": str(uuid4()), "chat": body})
        calls = single_provider(client, monkeypatch)
    terminal = "state" if route == "group" else "done"
    receipt = dict(group.events(send(client, payload, route=route)))[terminal]["usage"]
    assert receipt["provider_calls"] == len(calls) > 0

    vars(settings)["image_input_v1"] = False
    blocked = send(client, payload, route=route, image=b"invalid")
    assert blocked.status_code == 403 and blocked.json()["detail"]["code"] == "image_input_disabled"
    assert blocked.headers["Cache-Control"] == "no-store"
    payload.get("chat", payload).pop("credential")
    replay = client.post(path, json=payload, headers=RECOVERY)
    assert dict(group.events(replay))[terminal]["usage"] == receipt
    assert len(calls) == receipt["provider_calls"]
