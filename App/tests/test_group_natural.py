"""An opt-in short round uses the same durable, speaker-owned v2 pipeline."""
import asyncio
import json
import threading

import pytest

from backend.snow_app import group_conversation as turns
from backend.snow_app.relationship_address import spoken_block
from tests.group_fixtures import Harness, IDS, events, utterance
from tests.test_group_extended_protocol import extended


def test_shared_sources_overlap_personal_retrieval_without_losing_citations():
    async def scenario():
        a, b = IDS[:2]
        h = Harness([json.dumps({**utterance(a), "used_document_ids": ["reviewed"], "next_speaker": ""})])
        gate = threading.Barrier(3, timeout=2)
        counts = []
        card = h.sources.card

        def read_card(cid, full=False):
            if cid == a and not full:
                gate.wait()
            return card(cid, full)

        def relations(scope):
            counts.append("relations")
            gate.wait()
            return [{"id": "reviewed", "speakers": [a, b], "text": "合成关系"}]

        def evidence(cid, query, channel):
            if cid == a:
                gate.wait()
            return [{"id": "own", "text": "合成证据"}]

        h.sources.card, h.sources.relations, h.sources.evidence = read_card, relations, evidence
        try:
            req = extended(h, "mentions")
            req["chat"].update(turn_style="natural", members=[a, b], former_members=[], mention=a, mentions=[a],
                               content_blocks=[{"type": "message", "text": "早安"}])
            state = dict(events(await h.post(req)))["state"]
            assert counts == ["relations"] and len(h.provider.calls) == 1
            from backend.snow_app.conversation_style import NATURAL_REPLY
            assert NATURAL_REPLY in h.provider.calls[0]["messages"][0]["content"]
            assert state["utterances"][0]["used_document_ids"] == ["reviewed"]
            prompt = json.loads(h.provider.calls[0]["messages"][-1]["content"])
            assert prompt["evidence"][0]["id"] == "own" and prompt["other_cards"][0]["character_id"] == b
        finally:
            await h.close()
    asyncio.run(scenario())


def test_conversation_language_never_rewrites_a_job_title_or_quoted_story():
    cid = "ca0144ccd81b"
    assert spoken_block(cid, "分析员……还好吗？") == "亲爱的……还好吗？"
    assert spoken_block(cid, "早安分析员。") == "早安亲爱的。"
    assert spoken_block(cid, "分析员你先去吧。") == "亲爱的你先去吧。"
    assert spoken_block("1b0a6b35719a", "谢谢你，分析员~") == "谢谢你，达令~"
    for line in ["分析员负责安排路线。", "『分析员，你好』是书里的句子。", "她提到分析员。", "作为分析员，我明白。", "分析员，负责数据复核。"]:
        assert spoken_block(cid, line) == line


def test_gathering_calls_only_present_people_in_order_without_an_extra_director():
    registry = {"a": {"name": "芬妮"}, "b": {"name": "米娅", "aliases": ["米米"]},
                "c": {"name": "晴"}, "d": {"name": "里芙"}}
    seated = ["a", "b", "c"]
    data = {"communication_channel": "in_person", "turn_style": "natural", "participants": seated,
            "content_blocks": [{"type": "speech", "text": "里芙、米米和芬妮，你们想去哪里？"}]}
    assert turns.order(data, registry, seated) == ["b", "a"]
    spoken = [{"character_id":"b", "content_blocks":[{"type":"speech", "text":"你也来吗？"}]}]
    assert turns.next_turn(data, registry, ["b", "a"], spoken, "c", set()) == "a"
    assert turns.next_turn(data, registry, seated, spoken + [{**spoken[0],"character_id":"a"}], "b", set()) is None
    data.update(mentions=["c", "a"], content_blocks=[{"type":"speech", "text":"说说吧。"}])
    assert turns.order(data, registry, seated) == ["c","a"]
    prompt, audience = turns.speaker_prompt(data, "a", registry, seated, [])
    assert "@" not in prompt and audience["clauses"][0]["to"] == ["c", "a"]
    assert turns.direct_names("天气放晴，前面是“米米和芬妮，你们好”。", registry) == []


def test_in_room_priority_and_clause_boundaries():
    registry = {"a": {"name": "甲乙"}, "b": {"name": "丙丁"}, "c": {"name": "晴"}}
    parts = turns.address_parts("我先选。@甲乙 喝茶吗？大家自己来，@丙丁 你呢？", registry, list(registry))
    assert [x["to"] for x in parts] == [[], ["a"], [], ["b"]]
    assert turns.direct_names("放晴后我遇到了甲乙。", registry) == []
    mixed = "先记下「@晴 开始吧！」。＠丙丁 你想喝什么，大家也说说吧，@甲乙 @晴 你们呢？"
    parts = turns.address_parts(mixed, registry, list(registry))
    assert [x["to"] for x in parts] == [[], ["b"], [], ["a", "c"]]
    assert parts[0]["words"] == "先记下「@晴 开始吧！」。"
    assert turns.priority({"content_blocks": [{"type": "message", "text": mixed}]}, registry, list(registry))[0] == "b"
    assert turns.direct_names("请读“晴，你好”。", registry) == []
    assert turns.address_parts("没有提到谁。", registry, []) == [{"to": [], "words": "没有提到谁。"}]
    assert turns.direct_names("丙丁，你问甲乙了吗？", registry) == ["b"]
    assert turns.priority({"content_blocks": [], "mentions":["b"], "quote":{"character_id":"a"}}, registry, list(registry)) == ["b", "a"]


@pytest.mark.parametrize("reply_back", [True, False])
def test_first_call_is_a_speaker_and_next_speakers_have_only_confirmed_context(reply_back):
    async def scenario():
        a, b = IDS[:2]
        def line(cid, words, hand):
            return json.dumps({**utterance(cid, text=words), "next_speaker": hand}, ensure_ascii=False)
        h = Harness([line(a, "我们去窗边看看？", b), line(b, "我刚好留了两个位置。", a if reply_back else ""),
                     line(a, "那就说好了。", b)])
        try:
            req = extended(h, "mentions")
            req["chat"].update(turn_style="natural", members=[a,b], former_members=[], mention=a, mentions=[a],
                               content_blocks=[{"type":"message","text":"@合成角色1 你想去哪里？"}])
            result = dict(events(await h.post(req)))["state"]
            expected = [a,b,a] if reply_back else [a,b]
            assert [u["character_id"] for u in result["utterances"]] == expected
            assert [row["purpose"] for row in result["usage"]["calls"]] == ["speaker"]*len(expected)
            for i, call in enumerate(h.provider.calls):
                prompt = json.loads(call["messages"][-1]["content"])
                assert prompt["speaker"] == expected[i]
                assert prompt["audience"]["clauses"][0]["to"] == [a]
                assert [r["speaker"] for r in prompt["previously_spoken"]] == expected[:i]
                assert [r["content_blocks"] for r in prompt["previously_spoken"]] == [
                    r["content_blocks"] for r in result["utterances"][:i]]
                assert set(prompt["evidence"][0]) == {"id","text"}
            again = dict(events(await h.post(req)))["state"]
            assert again["idempotent_replay"] and again["utterances"] == result["utterances"]
            assert len(h.provider.calls) == len(expected)
        finally:
            await h.close()
    asyncio.run(scenario())


def test_routing_suggestions_cannot_authorize_other_people_or_continue_indefinitely():
    registry = {k:{"name": k} for k in ["a","b","x"]}
    data = {"mentions":["a"], "content_blocks":[{"type":"message","text":"早安"}]}
    first = {"character_id":"a","content_blocks":[{"type":"message","text":"早安。"}]}
    assert turns.next_turn(data, registry, ["a","b"], [first], "x", set()) is None
    assert turns.next_turn(data, registry, ["a","b"], [first], "a", set()) is None
    assert turns.next_turn(data, registry, ["a","b"], [first], "b", {"b"}) is None
    assert turns.next_turn(data, registry, ["a","b"], [first]*3, "b", set()) is None
def test_shared_relations_scan_once_with_same_document_and_per_pair_order():
    from types import SimpleNamespace
    from backend.snow_app.group_generation import GroupSources

    a,b,c=IDS[:3]
    def edge(x,y,pages,status="verified"):
        return {"from_id":"character:"+x,"to_id":"character:"+y,
                "evidence_page_ids":pages,"review_status":status}

    calls=[]
    def documents():
        calls.append("scan")
        return [{"page_id":p,"document_id":i,"text":"合成文本"} for p,i in
                [("outside","x"),("page2","b"),("page1","a"),("page1","a"),("page3","c")]]
    edges=[edge(a,b,["outside"],"draft"),edge(a,a,["outside"])]
    sources=GroupSources(SimpleNamespace(repository=SimpleNamespace(documents=documents,graph_edges=lambda:edges)))
    assert sources.relations([a,b,c])==[] and not calls
    edges.extend([edge(b,a,["page1","page2"]),edge(a,b,["page3"]),edge(c,b,["page3","page1"])])
    result=sources.relations([a,b,c])
    assert calls==["scan"]
    assert [row["id"] for row in result]==["b","a","a","c"]
    assert [row["speakers"] for row in result]==[sorted([a,b])]*2+[sorted([b,c])]*2
