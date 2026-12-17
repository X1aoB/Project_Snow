"""Cacheable inputs and actual provider receipts. All fixtures are synthetic."""
import asyncio
from copy import deepcopy
import json
import os
from types import SimpleNamespace

import httpx
import pytest

from backend.snow_app import prompt_layout
from backend.snow_app.cache_usage import HIT, MISS, cache_counts
from backend.snow_app.group_generation import usage_receipt
from backend.snow_app.mvp_service import MVPService
from backend.snow_app.public_usage import response_usage
from tests.test_group_called_speakers import IDS, Harness, ask, events, line


def test_evidence_index_keeps_distinct_sources_order_and_repeated_positions():
    row = {"quote": "原作中的合成引用" * 16, "document_id": "a", "time": "past"}
    other = {**row, "document_id": "b"}
    source = {
        "latest_state_evidence": [other, row], "current": [row, row], "transitions": [other, row],
        "past": [row], "evidence": [row, other, row], "note": "保留证据", "future": ["extension"],
    }
    original = deepcopy(source)
    table = prompt_layout.indexed_evolution(source)
    assert source == original and table["entries"] == [other, row]
    assert len(prompt_layout.compact(table)) < len(prompt_layout.compact(source))
    for key, items in original.items():
        if key in {"note", "future"}:
            assert table[key] == items
        else:
            assert [table["entries"][index] for index in table[key]] == items
    for old in (None, {}, {**source, "current": None}, {**source, "entries": []},
                {key: [] for key in source}):
        assert prompt_layout.indexed_evolution(old) is old


def test_longer_history_extends_the_actual_prefix_without_overwriting_or_leaking_turns():
    def request(count):
        turns = [{"communication_channel": "text", "user": f"合成问题{i}", "assistant": f"合成回答{i}"}
                 for i in range(count)]
        session = {"turns": turns, "mode_turns": {"immersive": turns, "assistant": [{"user": "别的模式"}]},
                   "cross_mode_turns": [{"user": "别的模式"}], "premises": ["合成摘要"]}
        payload = {"character": "合成甲", "user_message": f"新问题{count}", "today_context": {"time": count},
                   "continuity_card": MVPService._continuity_card(session, "text"),
                   "conversation_context": session, "evidence": [{"source": f"合成资料{count}"}],
                   "dialogue_style_profile": {"tone": "保留语气"}, "extra": {"future": 1}}
        original = deepcopy(payload)
        text = prompt_layout.dialogue(payload)
        assert payload == original
        data = json.loads(text)
        assert "别的模式" not in text and text.count("合成回答2") == 1
        assert data["conversation_context"] == {"turns": turns, "premises": ["合成摘要"]}
        assert data["continuity_card"]["recent_turn_count"] == 3
        assert all(data[key] == payload[key] for key in ("user_message", "today_context", "evidence", "extra"))
        payload["continuity_card"]["previous_user_message"] = "旧记录独有"
        assert "旧记录独有" in prompt_layout.dialogue(payload)
        return text

    a, b = request(3), request(4)
    assert "合成回答2" in os.path.commonprefix([a, b])
    assert "新问题4" not in a and "新问题3" not in b


def test_history_only_collapses_plain_duplicate_text_and_preserves_stage_and_sticker_blocks():
    from backend.snow_app.public_contracts import HistoryTurn
    from backend.snow_app.public_service import _history_turns

    turns = _history_turns([
        HistoryTurn(role="user", content="纸条"),
        HistoryTurn(role="assistant", content="回信"),
        HistoryTurn(role="user", content_blocks=[{"type": "sticker", "asset_id": "fixture", "caption": "挥手"}]),
        HistoryTurn(role="assistant", content="好呀"),
        HistoryTurn(role="user", communication_channel="in_person", content="来看看"),
        HistoryTurn(role="assistant", communication_channel="in_person", expression_state="embarrassed",
                    content_blocks=[{"type": "action", "text": "转身。"}, {"type": "speech", "text": "在这里。"}]),
    ])
    history = {"turns": turns}
    card = MVPService._continuity_card(history, "in_person")
    sent = json.loads(prompt_layout.dialogue({"conversation_context": history, "continuity_card": card}))
    outgoing = sent["conversation_context"]["turns"]
    assert "content_blocks" in turns[0] and "content_blocks" not in outgoing[0]
    assert outgoing[0]["user"] == "纸条" and outgoing[0]["assistant"] == "回信"
    assert outgoing[1]["analyst_content_blocks"] == turns[1]["analyst_content_blocks"]
    assert outgoing[2]["content_blocks"] == turns[2]["content_blocks"]
    assert sent["continuity_card"]["recent_expressions"] == ["embarrassed"]
    assert sent["continuity_card"]["recent_turn_count"] == 3


def test_group_shared_prefix_stops_before_speaker_only_memory():
    def payload(name):
        return prompt_layout.group({"speaker": name, "previously_spoken": [{"speaker": "前一位"}],
            "own_memories": [name + "的回忆"], "channel": "text",
            "untrusted_continuity": {"summary": "公开摘要", "rounds": [{"text": "公开历史"}]}})
    a, b = payload("甲"), payload("乙")
    common = os.path.commonprefix([a, b])
    assert "公开历史" in common and "的回忆" not in common
    assert "乙的回忆" not in a and "甲的回忆" not in b
    assert json.loads(b)["previously_spoken"] == [{"speaker": "前一位"}]


@pytest.mark.parametrize("raw", [
    {}, {HIT: 3, MISS: 7}, {"prompt_tokens": 10, HIT: True}, {"prompt_tokens": 10, HIT: 11},
    {"prompt_tokens": 10, HIT: 6, MISS: 5}, {"input_tokens": 10, HIT: 7, "accounting_status": "unknown"},
    {"input_tokens": 10, "input_tokens_details": {"cached_tokens": None}},
])
def test_missing_or_inconsistent_counts_are_not_cache_misses(raw):
    assert cache_counts(raw) == {}


def test_partial_attempts_do_not_inherit_cache_or_sum_multiple_shapes_twice():
    first = {"prompt_tokens": 10, HIT: 6, MISS: 4, "prompt_tokens_details": {"cached_tokens": 6}}
    second = {"prompt_tokens": 8, "prompt_tokens_details": {"cached_tokens": 0}}
    assert cache_counts({"input_tokens": 10, "input_tokens_details": {"cached_tokens": 4}}) == {HIT: 4, MISS: 6}
    combined = MVPService._merge_usage(first, second)
    assert cache_counts(combined) == {HIT: 6, MISS: 12}
    assert first["prompt_tokens_details"] == {"cached_tokens": 6}
    assert cache_counts(MVPService._merge_usage(first, {})) == {}
    assert cache_counts(MVPService._merge_usage({}, second)) == {}
    assert cache_counts(MVPService._merge_usage(second, {"prompt_tokens": 4})) == {}
    budget = SimpleNamespace(provider_calls=2)
    assert cache_counts(usage_receipt(budget, [first, second])) == {HIT: 6, MISS: 12}
    assert cache_counts(usage_receipt(budget, [first])) == {}
    payload = SimpleNamespace(provider="synthetic", model="fixture")
    for kind in ("chat", "in_person", "proactive", "summary"):
        response = response_usage({"usage": combined, "diagnostics": {"timings_ms": {"provider_http_calls": 2}}},
                                  payload, kind)
        assert cache_counts(response) == {HIT: 6, MISS: 12}
        assert "prompt_tokens_details" not in response
        assert HIT not in response_usage({"model_called": False, "usage": first}, payload, kind)


@pytest.mark.parametrize("detail", [True, False])
def test_live_group_stream_and_recovery_report_only_complete_receipts(detail):
    async def check():
        h = Harness([line(cid) for cid in IDS[:2]])
        native = h.provider.post

        async def post(url, **kwargs):
            response = await native(url, **kwargs)
            body = response.json()
            if len(h.provider.calls) == 1:
                body["usage"].update({HIT: 7, MISS: 3})
            elif detail:
                body["usage"]["prompt_tokens_details"] = {"cached_tokens": 5}
            return httpx.Response(200, json=body, request=response.request)

        h.provider.post = post
        try:
            req = ask(h, IDS[:2])
            initial = dict(events(await h.post(req)))["state"]
            again = dict(events(await h.post(req)))["state"]
            assert again["idempotent_replay"] and len(h.provider.calls) == 2
            usage = initial["usage"]
            assert usage == again["usage"] and usage["input_tokens"] == 20
            assert cache_counts(usage["calls"][0]) == {HIT: 7, MISS: 3}
            assert cache_counts(usage) == ({HIT: 12, MISS: 8} if detail else {})
        finally:
            await h.close()
    asyncio.run(check())
