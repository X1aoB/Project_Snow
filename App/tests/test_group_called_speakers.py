"""Addressed speakers get the reserved turn or an explicit failure. No substitute."""
import asyncio
import json
from uuid import uuid4

import pytest

from backend.snow_app import group_conversation as turns
from tests.group_fixtures import IDS, Harness, envelope, events, utterance
from tests.test_group_extended_protocol import extended


def ask(h, targets, *, gathering=False):
    extended(h, "mentions", "gathering_tools", "continue_chat", "topic")
    req = envelope(gathering)
    req["protocol"] = "public-group-chat-v2"
    req["chat"].update(turn_style="natural", members=IDS[:4], former_members=[],
                       mention=targets[0] if targets else "", mentions=targets)
    if gathering:
        req["chat"]["participants"] = IDS[:3]
    return req


def line(cid, *, gathering=False, wrap=False):
    raw = json.dumps({**utterance(cid, gathering=gathering), "next_speaker": ""})
    return f"```json\n{raw}\n```" if wrap else raw


def test_unavailable_name_and_too_many_direct_names_fail_before_any_call():
    async def scenario():
        h = Harness()
        try:
            req = ask(h, IDS[:4])
            assert (await h.post(req)).json()["detail"]["code"] == "group_call_limit"
            req = ask(h, IDS[1:2])
            h.sources.available_ids.remove(IDS[1])
            assert (await h.post(req)).json()["detail"]["code"] == "group_mention_unavailable"
            req = ask(h, [], gathering=True)
            req["chat"]["content_blocks"] = [{"type": "speech", "text": "我想听听合成角色2怎么看。"}]
            assert (await h.post(req)).json()["detail"]["code"] == "group_mention_unavailable"
            assert not h.provider.calls
        finally:
            await h.close()
    asyncio.run(scenario())


@pytest.mark.parametrize("gathering", [False, True])
def test_ordered_addresses_even_after_a_model_tried_to_end_early(gathering):
    async def scenario():
        order = [IDS[2], IDS[1], IDS[0]]
        h = Harness([line(cid, gathering=gathering, wrap=True) for cid in order])
        try:
            req = ask(h, order, gathering=gathering)
            result = dict(events(await h.post(req)))["state"]
            assert [u["character_id"] for u in result["utterances"]] == order
            assert [r["purpose"] for r in result["usage"]["calls"]] == ["speaker"] * 3
            assert result["disposition"] == "complete"
            assert dict(events(await h.post(req)))["state"]["idempotent_replay"]
            assert len(h.provider.calls) == 3
        finally:
            await h.close()
    asyncio.run(scenario())


def test_an_action_only_is_not_a_reply_and_a_wrong_actor_cannot_take_the_turn():
    async def scenario():
        a,b,c = IDS[:3]
        bad = {**utterance(a,gathering=True),"content_blocks":[{"type":"action","text":"向前走了两步"}]}
        h = Harness([json.dumps(bad),line(c,gathering=True,wrap=True),line(b,gathering=True)])
        try:
            req = ask(h, [a,b], gathering=True)
            result = dict(events(await h.post(req)))["state"]
            assert [u["character_id"] for u in result["utterances"]] == [b]
            assert result["disposition"] == "partial"
            assert [u["character_id"] for u in result["unavailable_members"]] == [a]
            assert [json.loads(c["messages"][-1]["content"])["speaker"] for c in h.provider.calls] == [a,a,b]
            assert len(h.provider.calls) == 3
        finally:
            await h.close()
    asyncio.run(scenario())


def test_opening_is_about_the_current_venue_without_past_letters_or_group_subjects():
    async def scenario():
        h = Harness([line(cid,gathering=True) for cid in (IDS[2],IDS[0],IDS[1])])
        try:
            req = ask(h, [], gathering=True)
            h.public.movement_catalog = lambda: [{"display_name":"合成天台"}]
            req["chat"].update(location="合成天台",topic="小聚开场，和刚到的大家打声招呼",
                               trigger="continue",content_blocks=[],round_seq=3,
                               history_summary="旧群摘要", summary_through_seq=1,recent_history=[{
                                   "round_id":str(uuid4()), "round_seq":2, "status":"complete",
                                   "communication_channel":"text","trigger":"proactive",
                                   "user":{"created_at":"2026-12-01T11:04:22Z","content_blocks":[]},
                                   "utterances":[{"speaker":IDS[0],"created_at":"2026-12-01T11:04:23Z",
                                                  "content_blocks":[{"type":"message","text":"之前的主动信件"}]}]}])
            response = await h.post(req)
            assert response.status_code == 200, response.json().get("detail",{}).get("code")
            assert len(dict(events(response))["state"]["utterances"]) == 3
            for index,call in enumerate(h.provider.calls):
                raw = call["messages"][-1]["content"]
                assert "之前的主动信件" not in raw and "旧群摘要" not in raw and "合成地点" not in raw
                prompt = json.loads(raw)
                assert prompt["gathering_location"] == "合成天台"
                assert len(prompt["previously_spoken"]) == index
                assert not prompt["own_memories"]
        finally:
            await h.close()
    asyncio.run(scenario())


def test_no_repair_of_foreign_or_untrusted_fragments():
    original = line(IDS[0], wrap=True)
    for text in ["先说一句"+original, original+"别的话", original+original]:
        assert turns.parse_line(text, IDS[0]) == (text, None)
