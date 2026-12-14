import asyncio
from copy import deepcopy
from datetime import UTC, datetime, timedelta
import json
import logging
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import httpx
import jsonschema
import pytest

from backend.snow_app.dialogue_core import GenerationBudget, GenerationBudgetExceeded
from backend.snow_app.group_contracts import GroupError, request_hash, validate_envelope
from backend.snow_app.group_delivery import durable_document, GroupDeliveryJournal
from backend.snow_app.group_generation import BudgetedProvider, GroupSources, normalize_output, select_candidates
from backend.snow_app.group_logging import GroupLogFilter
from backend.snow_app.public_security import sign_state
from tests.group_fixtures import EXAMPLES, IDS, Harness, Sources, envelope, events, output, utterance


def run(test):
    return asyncio.run(test())


def turn(seq=1, speakers=None, partial=False):
    return {"round_id": str(uuid4()), "round_seq": seq, "communication_channel": "text",
        "status": "partial" if partial else "complete", "user": {"content_blocks": [{"type": "message", "text": "合成输入"}], "created_at": "2026-11-02T12:00:00Z"},
        "utterances": [{"speaker": cid, "content_blocks": [{"type": "message", "text": "合成发言"}], "created_at": "2026-11-02T12:00:01Z"} for cid in speakers or IDS[:1]]}


@pytest.mark.parametrize("name", [k for k, v in EXAMPLES.items() if isinstance(v.get("chat", v.get("summary")), dict)])
def test_approved_request_examples(name):
    value = deepcopy(EXAMPLES[name]); operation = "chat" if "chat" in value else "summary"
    assert validate_envelope(value, operation) == value[operation]


@pytest.mark.parametrize("patch,code", [
    ({"members": IDS[:1]}, "invalid_group_members"),
    ({"members": IDS[:2] + IDS[:1]}, "invalid_group_members"),
    ({"former_members": IDS[:1]}, "invalid_group_members"),
    ({"mention": IDS[2]}, "invalid_group_mention"),
    ({"participants": IDS[:2]}, "invalid_group_participants"),
    ({"content_blocks": [{"type": "action", "text": "合成"}]}, "invalid_request"),
    ({"recent_history": [turn(speakers=[IDS[2]])]}, "invalid_group_history"),
    ({"round_seq": 1, "recent_history": [turn()]}, "invalid_group_history"),
])
def test_semantic_rejections(patch, code):
    value = envelope(); value["chat"].update(patch)
    with pytest.raises(GroupError, match=code): validate_envelope(value, "chat")


def test_history_whole_rounds_and_former_members():
    value = envelope(); d = value["chat"]
    d.update(round_seq=3, former_members=[IDS[2]], recent_history=[turn(1, [IDS[2]]), turn(2, partial=True)])
    validate_envelope(value, "chat")
    d["recent_history"][1]["utterances"] = []
    with pytest.raises(GroupError, match="invalid_group_history"): validate_envelope(value, "chat")


def test_gathering_subset_and_mention():
    value = envelope(True)
    value["chat"]["members"] = IDS[:3]
    value["chat"]["mention"] = IDS[2]
    with pytest.raises(GroupError, match="invalid_group_mention"): validate_envelope(value, "chat")
    value["chat"]["mention"] = ""
    value["chat"]["participants"] = [IDS[0], IDS[3]]
    with pytest.raises(GroupError, match="invalid_group_participants"): validate_envelope(value, "chat")


def test_utf8_budget_and_hash_are_exact():
    value = envelope(); base = request_hash(value)
    value["chat"].pop("credential"); value["chat"]["reasoning_effort"] = None
    assert request_hash(value) == base
    value["chat"]["members"].reverse()
    assert request_hash(value) != base
    value["chat"]["state_package"] = "中" * 10923
    with pytest.raises(GroupError) as raised: validate_envelope(value, "chat")
    assert raised.value.status == 413
    with pytest.raises(GroupError) as raised: validate_envelope(envelope(), "chat", wire_bytes=65537)
    assert raised.value.status == 413


def test_candidate_alias_overlap_and_rotation():
    d = envelope()["chat"]; d.update(members=IDS, mention="", round_seq=3, content_blocks=[{"type": "message", "text": "合成角色12和角色3"}])
    selected = select_candidates(d, Sources().registry(), set(IDS))
    assert selected == [IDS[11], IDS[2], IDS[0]]  # role1 alias cannot steal role12
    d.update(content_blocks=[{"type": "message", "text": "大家好"}], recent_history=[turn(1, IDS[:3]), turn(2, [IDS[2], IDS[0]])])
    assert select_candidates(d, Sources().registry(), set(IDS)) == [IDS[3], IDS[0], IDS[4]]
    d["round_seq"] = 4
    assert select_candidates(d, Sources().registry(), set(IDS)) == [IDS[0], IDS[3], IDS[2]]


def test_limits_invalid_speakers_citations_and_text_performance():
    d = envelope()["chat"]; d["mention"] = ""
    rows = [utterance(IDS[20]), utterance(IDS[0]), utterance(IDS[0]), utterance(IDS[0]), utterance(IDS[1]), utterance(IDS[2])]
    rows[1].update(expression_state="neutral", stage_motion="lean_in")
    kept, disposition, error = normalize_output(output(*rows), data=d, candidates=IDS[:3], evidence={})
    assert [r["speaker"] for r in kept] == [IDS[0], IDS[0], IDS[1]]
    assert disposition == "partial" and error is None and "expression_state" not in kept[0]
    rows = [utterance(IDS[0]), utterance(IDS[1])]; rows[0]["used_document_ids"] = ["other-doc"]
    kept, _, _ = normalize_output(output(*rows), data=d, candidates=IDS[:2], evidence={IDS[1]: {"other-doc"}})
    assert [r["speaker"] for r in kept] == [IDS[1]]


@pytest.mark.parametrize("field,value", [("expression_state", []), ("stage_motion", {}), ("content_blocks", [{"type": {}, "text": "合成"}])])
def test_malformed_model_output_cannot_escape_validator(field, value):
    row = utterance(gathering=True); row[field] = value
    assert normalize_output(output(row), data=envelope(True)["chat"], candidates=IDS[:2], evidence={})[2]


def test_actual_provider_boundary_rejects_third_call():
    async def case():
        h = Harness(); charged = []
        async def charge(): charged.append(1)
        proxy = BudgetedProvider(h.provider, GenerationBudget(2), charge)
        for _ in range(2): await proxy.post("https://synthetic.invalid", json={})
        with pytest.raises(GenerationBudgetExceeded): await proxy.post("https://synthetic.invalid", json={})
        assert len(h.provider.calls) == len(charged) == 2
        await h.close()
    run(case)


def test_route_repairs_missing_mention_once_then_publishes_schema_valid_committed_round():
    async def case():
        h = Harness([output(utterance(IDS[1])), output(utterance(IDS[0]), utterance(IDS[1]))]); saved = []
        h.commit_observer = saved.append
        response = await h.post(); packets = events(response)
        assert response.status_code == 200 and len(h.provider.calls) == 2
        assert len(saved) == 1 and len(saved[0]["_group_blocks"]) == 2
        state = packets[-1][1]
        assert state["usage"] == {"accounting_status": "confirmed", "provider_calls": 2, "input_tokens": 20, "output_tokens": 10, "total_tokens": 30}
        schema = json.loads((Path(__file__).parents[1]/"docs/group-chat-v1/group-chat-v1.schema.json").read_text(encoding="utf-8"))
        for kind, data in packets:
            jsonschema.validate({"event": kind, "data": data}, {**schema, "$ref": "#/$defs/sse"})
        assert all("_group_blocks" not in data for _, data in packets)
        await h.close()
    run(case)


def test_second_failure_has_no_fabricated_reply_and_recovery_never_retries():
    async def case():
        h = Harness([output(utterance(IDS[1]))])
        response = await h.post(); assert events(response)[-1][1]["code"] == "generation_validation"
        recovery = await h.post(recovery=True)
        assert recovery.status_code == 422 and len(h.provider.calls) == 2
        await h.close()
    run(case)


def test_members22_only_three_full_personas_and_unavailable_mention_zero_calls():
    async def case():
        h = Harness(); value = envelope(); value["chat"]["members"] = IDS
        assert (await h.post(value)).status_code == 200
        assert sum(full for _, full in h.sources.cards) == 3
        value["chat"]["request_id"] = str(uuid4()); h.sources.available_ids.remove(IDS[0])
        assert (await h.post(value)).json()["detail"]["code"] == "group_mention_unavailable"
        assert len(h.provider.calls) == 1
        await h.close()
    run(case)


@pytest.mark.parametrize("text,gathering", [(False, False), (True, False), (False, True), (True, True)])
def test_four_independent_flag_combinations(text, gathering):
    async def case():
        h = Harness(); h.settings.group_chat_v1, h.settings.gathering_v1 = text, gathering
        a = await h.post()
        value = envelope(True); value["chat"]["request_id"] = str(uuid4())
        h.provider.responses = [output(utterance(gathering=True))]
        b = await h.post(value)
        assert (a.status_code, b.status_code) == (200 if text else 503, 200 if gathering else 503)
        await h.close()
    run(case)


def test_disabled_recovery_does_not_reopen_credential_or_current_registry():
    async def case():
        h = Harness(); await h.post(); h.settings.group_chat_v1 = False
        h.sources.registry = lambda: {}
        value = envelope(); value["chat"].pop("credential")
        response = await h.post(value, recovery=True)
        assert events(response)[-1][1]["idempotent_replay"] and h.opened == len(h.provider.calls) == 1
        value["chat"]["content_blocks"][0]["text"] += "改变"
        assert (await h.post(value, recovery=True)).status_code == 409
        value["chat"]["request_id"] = str(uuid4())
        assert (await h.post(value, recovery=True)).status_code == 410
        await h.close()
    run(case)


def test_gathering_performance_only_first_committed_block_and_no_world_return():
    async def case():
        row = utterance(gathering=True); row["content_blocks"].append({"type": "action", "text": "合成动作"})
        h = Harness([output(row)])
        value = envelope(True); original = deepcopy(value)
        packets = events(await h.post(value)); blocks = [v for k, v in packets if k == "committed_block"]
        assert len(blocks) == 2 and "performance" in blocks[0] and "performance" not in blocks[1]
        assert "state_package" not in packets[-1][1] and value == original
        await h.close()
    run(case)


def test_summary_one_call_failure_keeps_original_cursor():
    async def case():
        h = Harness(['{"summary": ""}'])
        value = {"protocol": "public-group-summary-v1", "summary": {k: v for k,v in envelope()["chat"].items() if k in {"request_id","provider","model","group_id","members","former_members","credential","history_summary","summary_through_seq"}}}
        value["summary"].update(target_through_seq=1, recent_history=[turn()])
        response = await h.post(value, summary=True)
        assert response.status_code == 422 and response.json()["detail"]["code"] == "summary_validation" and len(h.provider.calls) == 1
        assert value["summary"]["summary_through_seq"] == 0
        await h.close()
    run(case)


def test_shared_subject_mutex_and_provider_gate():
    async def case():
        h = Harness(); await h.acquire("synthetic-subject", "single-chat-existing")
        response = await h.post(); assert response.status_code == 429 and not h.provider.calls
        await h.release_subject("synthetic-subject", "single-chat-existing")
        for _ in range(4): await h.public.gate.acquire()
        h.public.gate.queued_limit = 0
        response = await h.post(); assert response.status_code == 429 and not h.provider.calls
        for _ in range(4): h.public.gate.release()
        await h.close()
    run(case)


def test_unknown_provider_result_is_durable_and_not_retried():
    async def case():
        h = Harness([httpx.ReadTimeout("synthetic secret cannot leak")])
        response = await h.post(); assert events(response)[-1][0] == "error"
        assert "secret" not in response.text
        await h.post(recovery=True)
        assert len(h.provider.calls) == 1
        await h.close()
    run(case)


def test_disconnect_cannot_cancel_durable_job():
    async def case():
        h = Harness(); h.provider.wait = asyncio.Event()
        task = asyncio.create_task(h.post()); await h.provider.entered.wait()
        task.cancel(); await asyncio.gather(task, return_exceptions=True)
        assert len(h.jobs) == 1
        h.provider.wait.set(); await asyncio.gather(*list(h.jobs.values()))
        response = await h.post(recovery=True)
        assert events(response)[-1][1]["idempotent_replay"] and len(h.provider.calls) == 1
        await h.close()
    run(case)


def test_logging_whitelist_drops_all_private_material():
    record = logging.LogRecord("snow.group", 20, __file__, 1, "group_generation_complete", ("secret",), None)
    record.credential = "secret"; record.provider_id = "private-provider"; record.chat_body = "private-body"
    record.provider_calls = 2; record.utterances = 3
    assert GroupLogFilter().filter(record)
    assert not any(s in repr(record.__dict__) for s in ("secret", "private-provider", "private-body"))
    assert record.provider_calls == 2 and record.utterances == 3
    record.msg = "private-body"; assert not GroupLogFilter().filter(record)


def summary_envelope():
    inner = {k: v for k,v in envelope()["chat"].items() if k in {"request_id","provider","model","group_id","members","former_members","credential","history_summary","summary_through_seq"}}
    inner.update(target_through_seq=1, recent_history=[turn()])
    return {"protocol": "public-group-summary-v1", "summary": inner}


def test_queued_summary_yields_to_chat_without_provider_call():
    async def case():
        h = Harness()
        for _ in range(4): await h.public.gate.acquire()
        summary = asyncio.create_task(h.post(summary_envelope(), summary=True))
        async with asyncio.timeout(3):
            while not h.background: await asyncio.sleep(0.001)
        chat = asyncio.create_task(h.post())
        result = await asyncio.wait_for(summary, 3)
        assert result.status_code == 409 and not h.provider.calls
        h.public.gate.release()
        assert (await chat).status_code == 200 and len(h.provider.calls) == 1
        for _ in range(3): h.public.gate.release()
        await h.close()
    run(case)


def test_started_summary_is_preserved_and_blocks_new_chat():
    async def case():
        h = Harness(['{"summary":"合成摘要"}']); h.provider.wait = asyncio.Event()
        task = asyncio.create_task(h.post(summary_envelope(), summary=True))
        await h.provider.entered.wait()
        assert not h.background
        assert (await h.post()).status_code == 429
        h.provider.wait.set(); result = await task
        assert result.status_code == 200 and result.json()["summary_through_seq"] == 1
        assert len(h.provider.calls) == 1
        assert h.store.consume_limits("synthetic-subject", [("chat_hour", "hour", 120)])["chat_hour"] == 1
        assert h.store.consume_limits("synthetic-subject", [("chat_day", "day", 600)])["chat_day"] == 2
        await h.close()
    run(case)


def test_world_signature_subject_expiry_and_read_only_projection():
    settings = SimpleNamespace(state_hmac_key=b"s"*32, state_key_id="synthetic", state_hmac_previous_key=None,
                               state_previous_key_id="", data_version="synthetic")
    source = GroupSources(SimpleNamespace(public_settings=settings))
    state = {"schema_version":"public-state-2", "data_version":"synthetic", "subject_binding":"subject",
        "expires_at":(datetime.now(UTC)+timedelta(hours=1)).isoformat(), "analyst_location":"合成地点", "schedule_date":"2026-11-02", "presence":{}}
    original = deepcopy(state)
    data = envelope(True)["chat"]; data["state_package"] = sign_state(settings, state)
    assert source.world(data, "subject")["analyst_location"] == "合成地点"
    assert state == original
    with pytest.raises(GroupError): source.world(data, "another-subject")
    state["expires_at"] = (datetime.now(UTC)-timedelta(seconds=1)).isoformat()
    data["state_package"] = sign_state(settings, state)
    with pytest.raises(GroupError): source.world(data, "subject")


def test_reviewed_shared_relationships_require_verified_edges_and_owned_documents():
    docs = [{"page_id":"p", "document_id":f"d{i}", "text":"合成关系证据"} for i in range(8)]
    edges = [{"from_id":"character:"+IDS[0], "to_id":"character:"+cid, "evidence_page_ids":["p"], "review_status":"verified"} for cid in IDS[1:5]]
    repository = SimpleNamespace(documents=lambda: docs, graph_edges=lambda: edges)
    source = GroupSources(SimpleNamespace(repository=repository))
    assert len(source.relations(IDS[:5])) == 6
    assert len(source.relations(IDS[:2])) == 2
    edges[0]["review_status"] = "candidate"
    assert source.relations(IDS[:2]) == []


def test_retrieval_candidates_share_one_deadline(monkeypatch):
    from threading import Event
    release_slow_workers = Event()
    import backend.snow_app.group_generation as module
    original_wait = asyncio.wait; deadlines = []
    async def bounded(tasks, timeout):
        deadlines.append(timeout)
        # Observe the fast task completing, then expire the shared deadline
        # while the slow workers are held. CPU load cannot change the outcome.
        await asyncio.wait_for(asyncio.shield(next(iter(tasks))), timeout=10)
        await asyncio.gather(*(task for task in tasks if task.get_name() == "group-profile"))
        return await original_wait(tasks, timeout=0)
    monkeypatch.setattr(module.asyncio, "wait", bounded)
    async def case():
        h = Harness(); d = envelope()["chat"]; d["members"] = IDS[:3]
        original_evidence = h.sources.evidence
        def evidence(cid, text, channel):
            if cid != IDS[0]:
                release_slow_workers.wait(timeout=20)
            return original_evidence(cid, text, channel)
        h.sources.evidence = evidence
        try:
            _, owned = await h.service.context(d, h.service.prepare(d, "chat", "synthetic-subject"))
            assert deadlines == [3] and owned[IDS[0]] and not owned[IDS[1]] and not owned[IDS[2]]
        finally:
            release_slow_workers.set()
            await h.close()
    run(case)
