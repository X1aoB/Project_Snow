"""Phone, real public chat and a synthetic relay. Every upstream transport is in process."""

import json

import httpx
import pytest

from backend.snow_app.mvp_policy import MVP_CHARACTERS
from tests.browser.site import KEY, LIFU, Site
from tests.browser.test_conversation import STORED
from tests.test_generation_latency_v2 import envelope, sse

MODEL = "test-chat-1"
ANSWER = "一起去湖边走走吧。"


class RelayPhone(Site):
    """Site installs both callbacks as MockTransport handlers before startup."""

    def _relay(self, request):
        if request.url.host != "relay.example.com" or request.headers.get("authorization") != f"Bearer {KEY}":
            return self._reject(request)
        if request.method == "GET" and request.url.path == "/custom/v1/models":
            self.calls.append("catalogue")
            records = [{"id": MODEL}, {"id": "test-chat-2"}]
            if self.replies[0] == "echo":
                records.insert(0, {"id": "test-chat-" + KEY})
            return httpx.Response(200, json={"data": records})
        if (request.method != "POST" or request.url.path != "/custom/v1/chat/completions"
                or json.loads(request.content).get("model") != MODEL):
            return self._reject(request)
        self.calls.append("chat")
        mode = self.replies.pop(0)
        if mode == "incomplete":
            return httpx.Response(200, text=sse([envelope("不完整的合成回答")], finish=None))
        if mode == "echo":
            text = envelope("不应公布" + KEY)
            edge = text.index(KEY) + len(KEY) // 2
            return httpx.Response(200, text=sse([text[:edge], text[edge:]], usage={"total_tokens": 7}))
        assert mode == "valid"
        return httpx.Response(200, text=sse([envelope(ANSWER)], usage={"total_tokens": 7}))

    _model = _arrival = _relay


@pytest.fixture
def running_site(tmp_path, monkeypatch):
    monkeypatch.setattr("backend.snow_app.mvp_service._load_local_environment", lambda: None)
    site = RelayPhone(tmp_path, enabled_providers=("deepseek", "relay"), verified_block_stream=True,
                      chat_latency_v2=True, qdrant_url="", embedding_url="", neo4j_uri="")
    site.calls, site.replies = [], []
    service = site.app.state.chat_service
    del service.chat  # Restore the application's chat path in place of the standard browser stub.
    character = next(item for item in MVP_CHARACTERS if item.character_id == LIFU)
    monkeypatch.setattr(service.mvp, "retrieve", lambda *_args, **_kwargs: {
        "character": character, "question_focus": "casual_check_in", "conversation_mode": "natural_chat",
        "mode": "immersive", "query_intents": (), "hits": [], "provisional_relations": [],
        "fusion": "fixture", "vector_available": False, "session_context": {"turns": []},
    })
    monkeypatch.setattr(service, "sticker_candidates", lambda **_kwargs: [])
    with site.running() as opened:
        yield opened


def connect(me, suffix):
    me.scene_settled()
    me.run("await host.openCharacter(value); void host.openConnect()", LIFU)
    box = me.page.locator("dialog.connect[open]")
    box.get_by_role("button", name="高级", exact=False).click()
    box.get_by_role("button", name="中转站", exact=True).click()
    address = box.get_by_label("中转站地址", exact=True)
    address.fill("https://relay.example.com/custom/v1" + suffix)
    box.get_by_label("API Key", exact=True).fill(KEY)
    box.get_by_label("接通时自己选择模型").check()
    box.get_by_role("button", name="接通", exact=True).click()
    picker = me.page.locator("dialog.model-picker[open]")
    target = picker.get_by_role("option").filter(has_text=MODEL)
    target.wait_for()
    assert not contains_secret(me)
    assert picker.get_by_role("option").count() == 2
    target.click()
    box.wait_for(state="detached")
    assert me.site.calls == ["catalogue"]


def contains_secret(me):
    return KEY in me.run(STORED) or KEY in me.page.locator("body").inner_text()


@pytest.mark.parametrize(("failure", "suffix", "notice"), [
    ("incomplete", "/chat/completions/", "服务商的回复中途断开了"),
    ("echo", "", "服务商没有返回可用的对话内容"),
])
def test_relay_phone_recovers_without_resending_the_previous_request(visitor, failure, suffix, notice):
    me = visitor(phone=True)
    me.site.replies[:] = [failure, "valid"]
    connect(me, suffix)
    me.say("一起散散步吗")
    me.page.get_by_text(notice, exact=False).first.wait_for()
    me.until("return !host.busy()")
    assert me.site.calls == ["catalogue", "chat"]
    assert not contains_secret(me)
    assert me.page.locator("#message-input").is_editable()
    assert "不完整的合成回答" not in me.page.locator("#timeline").inner_text()
    me.say("那去哪里好")
    me.page.locator("#timeline").get_by_text(ANSWER).wait_for()
    me.until("return !host.busy()")
    assert me.site.calls == ["catalogue", "chat", "chat"] and not me.site.replies
    assert not contains_secret(me)
    me.page.reload()
    me.page.locator("#timeline").get_by_text(ANSWER).wait_for(state="attached")
    me.scene_settled()
    assert not contains_secret(me)
    assert me.site.calls == ["catalogue", "chat", "chat"]
    assert not me.site.unexpected_service
