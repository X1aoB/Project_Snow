"""Exercise the production director, single-chat speaker rules and real HTTP budget with fixtures."""
import asyncio
from copy import deepcopy
from hashlib import sha256
import json
from types import SimpleNamespace
from collections import OrderedDict

import httpx
import pytest

from backend.snow_app.dialogue_style import StyleSettings
from backend.snow_app.group_contracts import request_hash
from backend.snow_app.group_generation import GroupSources
from backend.snow_app.group_speaker import _peer_claim
from backend.snow_app.mvp_policy import MVP_CHARACTERS
from backend.snow_app.mvp_service import MVPService
from tests.group_fixtures import Harness, envelope, events, output, utterance
from tests.test_dialogue_domains import document, retrieval_service
from tests.test_group_backend import summary_envelope


@pytest.mark.parametrize("operation, invalid", [("chat", False), ("chat", True), ("summary", False)])
def test_parameter_retry_uses_shared_operation_budget(operation, invalid, monkeypatch):
    monkeypatch.setenv("PUBLIC_OPENAI_PARAMETER_ADAPTER", "on")
    monkeypatch.setattr("backend.snow_app.openai_completion._LEARNED", OrderedDict())
    async def exercise():
        request = summary_envelope() if operation == "summary" else envelope()
        inner = request[operation]
        inner["model"] = "gpt-6-sol"
        content = '{"summary":"合成摘要"}' if operation == "summary" else "{" if invalid else output()
        harness = Harness([content])
        send = harness.provider.post
        attempts = []
        async def provider(url, **kw):
            attempts.append(deepcopy(kw["json"]))
            if len(attempts) == 1:
                return httpx.Response(400, json={"error": {"type": "invalid_request_error",
                    "code": "unsupported_parameter", "param": "temperature"}}, request=httpx.Request("POST", url))
            return await send(url, **kw)
        harness.provider.post = provider
        try:
            response = await harness.post(request, summary=operation == "summary")
            assert response.status_code == 200
            stored = harness.store.lookup_request("group-" + operation + ":" + inner["request_id"],
                          "synthetic-subject", request_hash(request))[1]
            assert len(attempts) == stored["usage"]["provider_calls"] == 2
            assert "temperature" in attempts[0] and "temperature" not in attempts[1]
            assert stored["usage"]["accounting_status"] == "confirmed"
            if invalid:
                assert stored["terminal_error"] == "generation_validation"
                assert not any(k == "committed_block" for k, _ in events(response))
            elif operation == "summary":
                assert response.json()["summary"] == "合成摘要"
            else:
                assert stored["disposition"] == "complete"
        finally:
            await harness.close()
    asyncio.run(exercise())


def test_member_claim_polarity_and_verified_pair():
    registry = {"a": {"name": "成员甲"}, "b": {"name": "成员乙"}, "c": {"name": "成员丙"}}
    claim = lambda text, evidence=(): _peer_claim(text, "a", registry, evidence)
    assert claim("我和成员乙已经结婚了。")
    assert claim("成员乙，我是你的妻子。")
    assert claim("成员乙和成员丙已经结婚。")
    assert not claim("如果我和成员乙结婚，应该会有婚礼。")
    assert not claim("我和成员乙已经结婚？")
    assert not claim("我和成员乙没有结婚。")
    assert claim("我和成员乙没有结婚，不过我和成员丙已经结婚。")
    relation = {"speakers": ["a", "b"], "text": "成员甲和成员乙还没有结婚。"}
    assert claim("我和成员乙已经结婚。", [relation])
    assert not claim("我和成员乙已经结婚。", [{**relation, "text": "成员甲和成员乙已经结婚。"}])


def test_utterances_use_each_speakers_own_guard(monkeypatch):
    fenny, mia = [next(c for c in MVP_CHARACTERS if c.display_name == name) for name in ("芬妮", "米娅")]
    async def exercise():
        h = Harness([output(utterance(fenny.character_id, text="少废话。"), utterance(mia.character_id, text="少废话。"),
                            utterance(mia.character_id, text="我是你的妻子。"))])
        h.sources.registry = lambda: {c.character_id: {"name": c.display_name} for c in (fenny, mia)}
        h.sources.available_ids = {fenny.character_id, mia.character_id}
        def rules(cid, data, docs):
            c = fenny if cid == fenny.character_id else mia
            return {}, {"character": c, "style_settings": StyleSettings(), "session_context": {"turns": []},
                        "hits": [], "communication_context": {"channel": "text"}}
        h.sources.speaker_rules = rules
        try:
            req = envelope()
            req["chat"].update(members=[fenny.character_id, mia.character_id], mention="", former_members=[])
            state = dict(events(await h.post(req)))["state"]
            assert state["disposition"] == "partial"
            assert [(u["character_id"], u["content_blocks"][0]["text"]) for u in state["utterances"]] == [
                (mia.character_id, "少废话。")]
        finally:
            await h.close()
    asyncio.run(exercise())


def test_ranked_annotated_evidence_and_character_prompt_use_mainline(monkeypatch, tmp_path):
    fenny = next(c for c in MVP_CHARACTERS if c.display_name == "芬妮")
    doc = document("synthetic-story", "main_story", "旁白=雪落下了。")
    service = retrieval_service([doc], fenny)
    service.runtime_root = tmp_path
    service._relationship_background = MVPService._relationship_background
    service._character_expression_reference = lambda c: {"voice_evidence": [{"quote": "合成口吻", "speaker": c.display_name}]}
    monkeypatch.setenv("PUBLIC_STORY_ANNOTATIONS_V1", "on")
    (tmp_path / "story").mkdir()
    (tmp_path / "story/annotations.v1.json").write_text(json.dumps({"schema_version": 1, "rows": [
        {"kind": "narration", "locations": [{"document_id": doc["document_id"], "start": 0, "body_start": 3,
          "end": len(doc["text"]), "document_sha256": sha256(doc["text"].encode()).hexdigest()}]}]}), encoding="utf-8")
    source = GroupSources(SimpleNamespace(mvp=service, repository=service.repository,
                                         public_settings=SimpleNamespace(dialogue_domains_v2=True)))
    query = "原作当时发生了什么？"
    data = envelope()["chat"]
    docs = source.evidence(fenny.character_id, query)
    assert docs == [{"id": doc["document_id"], "text": "（旁白）雪落下了。"}]
    assert service._rerank_hits.called
    rules, guard = source.speaker_rules(fenny.character_id, data, docs)
    assert "own_birthday_today" in rules["today_context"]
    assert "occasion" not in rules["today_context"]
    assert "芬妮" in rules["identity_rule"] and rules["identity_rule"] == service._self_knowledge_rule(fenny)
    assert rules["voice_rule"] == service._character_voice_rule(fenny)
    assert rules["character_expression_reference"]["voice_evidence"][0]["speaker"] == "芬妮"
    assert guard["character"].character_id == fenny.character_id


@pytest.mark.parametrize("gathering", [False, True])
def test_speaker_posts_hits_and_role_not_retrieval_catalog(gathering):
    from tests.test_group_called_speakers import ask, line

    async def exercise():
        h = Harness()
        target = next(iter(h.sources.registry()))
        approved = {"review_status": "approved", "mvp_status": "verified", "evidence_quote": "已审核线索"}
        note = {"quote": "这一段人物经历需要在不同的阶段引用。" * 30, "source": "same-source"}
        phases = ("latest_state_evidence", "current", "transitions", "past", "evidence")
        profile = {"address_terms": ["分析员"], "narrative_evolution": {phase: [note] for phase in phases}}
        view = {"character_id": target, "aliases": ["小名"], "active_traits": ["沉稳"],
                "data_policy": {"stable_facts": "verified"}, "document_origins": {"internal-only": "index"},
                "retrieval_document_ids": ["internal-only"] * 4000, "future_index": ["internal-only"],
                "provisional_relations": [approved, {**approved, "review_status": "pending_review",
                                                      "evidence_quote": "未经审核的猜测"}]}
        original = deepcopy((view, profile))
        mvp = SimpleNamespace(_views=lambda: {target: view}, _dialogue_profiles=lambda: {target: profile},
                              _cached_dialogue_profile_prompt_context=lambda cid, raw: raw)
        source = GroupSources(SimpleNamespace(mvp=mvp))
        source.registry = h.sources.registry
        h.sources.card = source.card
        first, second, third = list(h.sources.registry())[:3]
        own_relation = {"id": "shared", "speakers": [first, second], "text": "经审核的共同经历"}
        h.sources.relations = lambda scope: [
            own_relation, {"id": "unrelated", "speakers": [second, third], "text": "别人的经历"}
        ]
        h.provider.responses = [line(target, gathering=gathering)]
        try:
            request = ask(h, [target], gathering=gathering)
            state = dict(events(await h.post(request)))["state"]
            assert state["utterances"][0]["character_id"] == target
            assert len(h.provider.calls) == len(state["usage"]["calls"]) == 1
            encoded = h.provider.calls[0]["messages"][-1]["content"]
            assert "internal-only" not in encoded and "未经审核的猜测" not in encoded
            prompt = json.loads(encoded)
            assert prompt["evidence"] == [{"id": "doc-" + target, "text": "合成证据"}]
            assert prompt["reviewed_relations"] == [own_relation]
            assert "别人的经历" not in encoded
            card = prompt["persona"]
            assert card["character_view"] == {"character_id": target, "aliases": ["小名"],
                "active_traits": ["沉稳"], "data_policy": view["data_policy"], "provisional_relations": [approved]}
            assert card["persona"]["address_terms"] == ["分析员"]
            arc = card["persona"]["narrative_evolution"]
            assert arc["entries"] == [note] and all(arc[k] == [0] for k in phases)
            assert (view, profile) == original
            assert "character_view" not in source.card(target)
        finally:
            await h.close()
    asyncio.run(exercise())
