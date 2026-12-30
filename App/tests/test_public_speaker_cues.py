"""Check the published route, including relay and face-to-face projection."""

import json
from uuid import uuid4

import httpx
import pytest

from backend.snow_app.conversation_style import DIRECTION, NATURAL_REPLY
from backend.snow_app.public_security import new_anonymous_id
from tests.group_fixtures import events
from tests.test_chat_image_stream import colocate
from tests.test_generation_latency_v2 import envelope
from tests.test_image_access import credential
from tests.test_relay_api import CHAT, ORIGIN, mock_relay, site  # noqa: F401


@pytest.mark.parametrize(
    "provider,model",
    [
        ("deepseek", "deepseek-v4-flash"),
        ("dashscope", "qwen3.8-max"),
        ("relay", "fixture"),
    ],
)
@pytest.mark.parametrize("face", [False, True])
def test_public_dialogue_receives_its_own_acting_cue(site, monkeypatch, provider, model, face):  # noqa: F811
    app, client, cid = site
    vars(app.state.public_settings).update(enabled_providers=(provider,), verified_block_stream=False)
    client.cookies.set("snow_anon_dev", new_anonymous_id())
    body = {
        "provider": provider,
        "credential": credential(client, provider),
        "model": model,
        "character_id": cid,
        "request_id": str(uuid4()),
        "message": "我想安静一会儿。synthetic-detail",
    }
    if face:
        colocate(client, body)
    calls = []

    def answer(req):
        calls.append(json.loads(req.content))
        response = envelope("好。", channel="speech" if face else "message")
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": response}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 22, "completion_tokens": 7, "total_tokens": 29},
            },
        )

    mock_relay(app, monkeypatch, answer)
    response = client.post(CHAT, headers=ORIGIN, json=body)
    assert "done" in dict(events(response))
    assert len(calls) == 1
    system, user = (p["content"] for p in calls[0]["messages"])
    assert NATURAL_REPLY in system and DIRECTION["里芙"] in system
    assert DIRECTION["芬妮"] not in system and "synthetic-detail" not in system
    hint = json.loads(user)["delivery_hint"]
    assert "陪伴可以只是一句回应" in hint and "synthetic-detail" not in hint
    assert ("动作和话" in hint) == face
