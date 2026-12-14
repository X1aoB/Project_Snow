from types import SimpleNamespace

import pytest

from backend.snow_app.public_usage import group_usage, response_usage


@pytest.mark.parametrize("kind", ["chat", "in_person", "proactive", "arrival", "summary"])
def test_numeric_projection_and_unknown_usage(kind):
    payload = SimpleNamespace(provider="openai", model="synthetic-model")
    value = response_usage({"usage": {"prompt_tokens": 0, "completion_tokens": 7, "private": "omit",
                                      "calls": ["omit"], "accounting_status": "omit", "provider_calls": 1}}, payload, kind)
    assert value == {"input_tokens": 0, "prompt_tokens": 0, "output_tokens": 7, "completion_tokens": 7,
                     "provider_calls": 1, "provider": "openai", "model": "synthetic-model", "kind": kind,
                     "total_tokens": None}
    assert response_usage({}, payload, kind)["provider_calls"] is None


@pytest.mark.parametrize("operation,channel,trigger,kind", [
    ("chat", "text", "user", "group_chat"), ("chat", "in_person", "user", "gathering"),
    ("chat", "text", "proactive", "group_proactive"), ("summary", "text", "", "group_summary"),
])
def test_group_journal_keeps_per_call_breakdown(operation, channel, trigger, kind):
    calls = [{"purpose": p, "accounting_status": "unknown"} for p in ["director", "speaker", "repair"]]
    raw = {"provider_calls": len(calls), "accounting_status": "unknown", "calls": calls}
    value = group_usage(raw, {"provider": "relay", "model": "future-model",
                            "communication_channel": channel, "trigger": trigger}, operation)
    assert value["provider_calls"] == 3 and value["kind"] == kind and value["calls"] == calls
    assert value["input_tokens"] is None and value["output_tokens"] is None


def test_group_summary_validation_receipt_replays_without_new_call():
    import asyncio
    from tests.group_fixtures import Harness
    from tests.test_group_backend import summary_envelope
    from tests.test_group_extended_protocol import extended

    async def scenario():
        h = Harness(['{"summary": ""}'])
        try:
            extended(h, "mentions")
            value = summary_envelope()
            value["protocol"] = "public-group-summary-v2"
            first = await h.post(value, summary=True)
            replay = await h.post(value, summary=True, recovery=True)
            assert first.status_code == replay.status_code == 422
            assert replay.json()["detail"]["usage"] == first.json()["detail"]["usage"]
            receipt = first.json()["detail"]["usage"]
            assert receipt["kind"] == "group_summary" and receipt["provider_calls"] == 1
            assert len(h.provider.calls) == 1
        finally:
            await h.close()
    asyncio.run(scenario())


def test_solo_call_counter_comes_from_actual_http_boundary():
    payload = SimpleNamespace(provider="deepseek", model="synthetic")
    value = response_usage({"usage": {"provider_calls": 99, "prompt_tokens": False},
                            "diagnostics": {"timings_ms": {"provider_http_calls": 2}}}, payload, "chat")
    assert value["provider_calls"] == 2 and value["input_tokens"] is None
