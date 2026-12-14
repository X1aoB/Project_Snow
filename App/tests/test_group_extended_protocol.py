import asyncio
from copy import deepcopy
from dataclasses import replace
import json
from types import SimpleNamespace

import pytest

from backend.snow_app.group_contracts import GroupError, validate_envelope
from backend.snow_app.public_contracts import SessionMemory
from backend.snow_app.session_context import sign_session_memory
from tests.group_fixtures import IDS, Harness, envelope, events, output, utterance
from tests.test_public_api import _settings


def extended(h, *features):
    settings = replace(_settings(), group_features=tuple(features), session_memory_v2=True)
    vars(h.settings).update(vars(settings))
    h.settings.group_chat_v1 = h.settings.gathering_v1 = True
    h.public.stickers = SimpleNamespace(resolve=lambda aid: {"caption": "雪花"} if aid == "snow" else None)
    h.public.sticker_candidates = lambda **kw: ([{"asset_id": "snow", "caption": "雪花"}]
                                              if kw["character_id"] == IDS[0] else [])
    request = envelope()
    request["protocol"] = "public-group-chat-v2"
    return request


def test_v2_sticker_round_owned_catalog_recovery_and_v1_rejection():
    async def scenario():
        sticker = {**utterance(), "content_blocks": [{"type": "sticker", "asset_id": "snow", "caption": "wrong"}]}
        h = Harness([output(sticker), output({**sticker, "speaker": IDS[1]})])
        try:
            req = extended(h, "stickers")
            req["chat"]["content_blocks"] = [{"type": "sticker", "asset_id": "snow", "caption": "wrong"}]
            req["chat"].update(members=IDS[:2], mention=IDS[0], mentions=IDS[:2])
            h.settings.group_features += ("mentions",)
            with pytest.raises(GroupError):
                validate_envelope({**req, "protocol": "public-group-chat-v1"}, "chat")
            response = await h.post(req)
            state = dict(events(response))["state"]
            assert state["protocol"] == req["protocol"] and state["disposition"] == "partial"
            assert [line["character_id"] for line in state["utterances"]] == [IDS[0]]
            assert state["utterances"][0]["content_blocks"] == [{"type": "sticker", "asset_id": "snow", "caption": "雪花"}]
            prompt = json.loads(h.provider.calls[0]["messages"][-1]["content"])
            assert prompt["user_input"] == state["utterances"][0]["content_blocks"]
            h.settings.group_features = ()
            replay = dict(events(await h.post(req, recovery=True)))["state"]
            assert replay["utterances"] == state["utterances"] and replay["idempotent_replay"]
            assert len(h.provider.calls) == 3
        finally:
            await h.close()
    asyncio.run(scenario())


def test_missing_sticker_and_disabled_proactive_fail_before_generation():
    async def scenario():
        h = Harness()
        try:
            req = extended(h, "stickers")
            req["chat"]["content_blocks"] = [{"type": "sticker", "asset_id": "unknown"}]
            assert (await h.post(req)).json()["detail"]["code"] == "sticker_unavailable"
            req["chat"].update(content_blocks=[], trigger="proactive", members=IDS[:2], mention="")
            assert (await h.post(req)).json()["detail"]["code"] == "group_feature_disabled"
            assert not h.provider.calls
            h.settings.group_features = ("proactive",)
            h.provider.responses = [output(utterance(cid)) for cid in IDS[:2]]
            assert dict(events(await h.post(req)))["state"]["disposition"] == "complete"
            assert "主动开启" in h.provider.calls[0]["messages"][0]["content"]
        finally:
            await h.close()
    asyncio.run(scenario())


def test_private_memory_stays_out_of_prompt_and_failed_speaker_is_skipped():
    async def scenario():
        value = "明天下午我只去合成花园"
        h = Harness([output(utterance(IDS[1])), output(utterance(IDS[0], text=value))])
        try:
            req = extended(h, "shared_memory", "mentions")
            data = req["chat"]
            memory = SessionMemory(memory_id="fixture-memory", kind="user_statement", value=value,
                                   source_request_id=data["request_id"], segment_id=data["group_id"])
            receipt = {"memory": memory.model_dump(mode="json"), "proof": sign_session_memory(
                h.settings, memory, subject_hash="synthetic-subject", character_id=IDS[0])}
            data.update(members=IDS[:2], mention=IDS[1], mentions=[IDS[1], IDS[0]], memories={IDS[0]: [receipt]})
            denied = dict(events(await h.post(req)))
            assert denied["state"]["disposition"] == "partial"
            assert [row["character_id"] for row in denied["state"]["utterances"]] == [IDS[1]]
            assert len(h.provider.calls) == 3
            for call in h.provider.calls:
                assert value not in json.dumps(call, ensure_ascii=False)
        finally:
            await h.close()
    asyncio.run(scenario())


def test_quote_mentions_are_stably_ordered_and_topic_is_attributed():
    async def scenario():
        h = Harness([output(utterance(cid)) for cid in IDS[:3]] + ['{"speakers":[]}'])
        try:
            req = extended(h, "mentions", "quote", "topic", "continue_chat")
            req["chat"].update(members=IDS[:4], former_members=[], mention=IDS[2],
                mentions=[IDS[0], IDS[1]], quote={"character_id": IDS[2], "text": "合成引用"},
                topic="合成用户话题", trigger="continue", content_blocks=[])
            state = dict(events(await h.post(req)))["state"]
            assert [u["character_id"] for u in state["utterances"]] == IDS[:3]
            assert len(h.provider.calls) == 4
            prompt = json.loads(h.provider.calls[0]["messages"][1]["content"])
            assert prompt["user_supplied_context"] == {"topic": "合成用户话题", "quote": req["chat"]["quote"]}
            assert prompt["user_input"] == []
            assert [json.loads(call["messages"][1]["content"])["speaker"] for call in h.provider.calls[:3]] == IDS[:3]
        finally:
            await h.close()
    asyncio.run(scenario())


def test_missing_second_mentioned_speaker_keeps_published_prefix():
    async def scenario():
        h = Harness([output(utterance(IDS[0]))])
        try:
            req = extended(h, "mentions")
            req["chat"].update(members=IDS[:2], mention=IDS[0], mentions=IDS[:2])
            for invalid in ([IDS[0], IDS[0]], [*IDS[:2], IDS[8]], IDS[:4]):
                with pytest.raises(GroupError):
                    validate_envelope({**req, "chat": {**req["chat"], "mentions": invalid}}, "chat")
            packets = dict(events(await h.post(req)))
            assert packets["state"]["disposition"] == "partial"
            assert packets["committed_block"]["character_id"] == IDS[0]
            assert len(h.provider.calls) == 3
        finally:
            await h.close()
    asyncio.run(scenario())


def test_gathering_location_uses_product_catalog_and_keeps_world_untouched():
    async def scenario():
        h = Harness([output(utterance(gathering=True))])
        try:
            extended(h, "gathering_tools")
            req = envelope(True)
            req["protocol"] = "public-group-chat-v2"
            req["chat"].update(participants=IDS[:2], mention=IDS[0])
            h.provider.responses = [output(utterance(cid, gathering=True)) for cid in IDS[:2]]
            h.public.movement_catalog = lambda: [{"display_name": "合成聚会地点"}]
            req["chat"]["location"] = "无效地点"
            assert (await h.post(req)).json()["detail"]["code"] == "invalid_group_participants"
            assert not h.provider.calls
            req["chat"]["location"] = "合成聚会地点"
            assert dict(events(await h.post(req)))["state"]["disposition"] == "complete"
            prompt = json.loads(h.provider.calls[0]["messages"][1]["content"])
            assert prompt["gathering_location"] == "合成聚会地点"
            assert prompt["world_background"]["analyst_location"] == "合成地点"
        finally:
            await h.close()
    asyncio.run(scenario())
