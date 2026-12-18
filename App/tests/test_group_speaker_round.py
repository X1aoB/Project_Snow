"""The actual v2 route with a synthetic, metered HTTP provider."""
import asyncio
from collections import OrderedDict
import json

import httpx
import pytest

from backend.snow_app.public_contracts import SessionMemory
from backend.snow_app.public_providers import provider_spec
from backend.snow_app.group_delivery import GroupGenerationBudget
from backend.snow_app.group_generation import GroupSources, addressed_speakers
from backend.snow_app.session_context import sign_session_memory
from tests.group_fixtures import Harness, IDS, envelope, events, output, utterance
from tests.test_group_extended_protocol import extended


def signed(h, data, owner, kind, text):
    from backend.snow_app.group_memory import _scope_tag
    public = kind != "user_statement"
    memory = SessionMemory(memory_id=("g:" if public else "") + "fixture-" + owner + kind, kind=kind, value=text,
        source_request_id=data["request_id"], segment_id=data["group_id"],
        source_message_ids=[_scope_tag(data)] if public else [])
    return {"memory": memory.model_dump(mode="json"), "proof": sign_session_memory(
        h.settings, memory, subject_hash="synthetic-subject", character_id=owner)}


def prompts(h):
    return [json.loads(call["messages"][-1]["content"]) for call in h.provider.calls]


@pytest.mark.parametrize("words,expected", [
    ("今天天气晴朗，晚餐有美味佳肴。", []),
    ("今天终于放晴，晴空下摆了菜肴和酒肴。", []),
    ("晴天出门，品尝佳肴，大家怎么想？", []),
    ("晴、肴，你们怎么看？", ["晴", "肴"]),
    ("想请肴先说，然后问晴你觉得如何。", ["肴", "晴"]),
    ("晴觉得呢？也想听听肴的主意。", ["晴", "肴"]),
    ("我们问问小老师、芬妮·戈尔登，晴和肴也一起聊聊。", ["芙提雅", "芬妮", "晴", "肴"]),
])
def test_chinese_names_inside_ordinary_words_are_not_required_speakers(words, expected):
    registry = GroupSources(None).registry()
    data = {"mention":"", "content_blocks":[{"type":"message","text":words}]}
    names = [registry[cid]["name"] for cid in addressed_speakers(data, registry)]
    assert names == expected


def test_long_alias_wins_even_when_a_nested_character_can_be_an_ordinary_word():
    registry = {"short":{"name":"晴"}, "long":{"name":"成员甲","aliases":["晴天娃娃"]}}
    data = {"mention":"", "content_blocks":[{"type":"message","text":"晴天娃娃和晴，两位聊聊。"}]}
    assert addressed_speakers(data, registry) == ["long","short"]


@pytest.mark.parametrize("sticker", [False,True], ids=["weather-and-food","sticker-caption"])
def test_only_authored_name_addresses_reserve_a_speaker_http(sticker):
    async def check():
        registry = GroupSources(None).registry()
        ids = {card["name"]: cid for cid, card in registry.items()}
        members = [ids[name] for name in ["晴","肴","芬妮","米娅"]]
        chosen = ids["米娅"]
        h = Harness([json.dumps({"speakers":[chosen]}),output(utterance(chosen))])
        try:
            req = extended(h,"stickers")
            h.sources.registry = lambda: registry
            h.sources.available_ids = set(members)
            h.public.stickers.resolve = lambda _: {"caption":"会赢的\n芬妮·辉耀"}
            block = ({"type":"sticker","asset_id":"b5853c22244e","caption":"客户端标题"} if sticker
                     else {"type":"message","text":"今天天气晴朗，晚餐有美味佳肴。"})
            req["chat"].update(members=members, former_members=[], mention="", content_blocks=[block])
            state = dict(events(await h.post(req)))["state"]
            assert [row["character_id"] for row in state["utterances"]] == [chosen]
            assert [(row["purpose"],row["character_id"]) for row in state["usage"]["calls"]] == [
                ("director",None), ("speaker",chosen)]
            if sticker:
                assert prompts(h)[0]["user_input"][0]["caption"] == "会赢的\n芬妮·辉耀"
        finally:
            await h.close()
    asyncio.run(check())


def test_private_context_and_independent_director():
    async def check():
        a, b, c = IDS[:3]
        a_story, b_story, a_secret = "一起去蓝莓公园散步", "一起在灯塔看过雪", "我的私信号码是13501234567"
        h = Harness([output(utterance(a, text=a_secret)), output(utterance(a, text=a_story)),
                     '{"speakers":["' + b + '"]}', output(utterance(b))])
        try:
            req = extended(h, "shared_memory")
            d = req["chat"]
            d.update(members=[a,b,c], former_members=[], mention=a, content_blocks=[{"type":"message","text":"下午好"}])
            d["memories"] = {a: [signed(h,d,a,"shared_scene_event",a_story),
                                 signed(h,d,a,"user_statement",a_secret)],
                             b: [signed(h,d,b,"assistant_commitment",b_story)]}
            state = dict(events(await h.post(req)))["state"]
            assert [line["character_id"] for line in state["utterances"]] == [a,b]
            assert state["utterances"][0]["content_blocks"][0]["text"] == a_story
            first, repair, director, second = prompts(h)
            assert first["own_memories"] == repair["own_memories"] == [
                {"kind":"shared_scene_event", "value":a_story, "source":"group"}]
            assert second["own_memories"] == [{"kind":"assistant_commitment", "value":b_story,"source":"group"}]
            assert repair["repair"]["failure"] == "private_memory_disclosure"
            assert a_secret not in json.dumps([state, prompts(h)], ensure_ascii=False)
            assert b_story not in json.dumps([first, repair, director], ensure_ascii=False)
            for prompt, owner in ((first,a),(second,b)):
                assert [doc["id"] for doc in prompt["evidence"]] == ["doc-" + owner]
                assert prompt["persona"]["character_id"] == owner
                assert all("persona" not in card for card in prompt["other_cards"])
            assert not {"own_memories","persona","evidence","reviewed_relations"} & director.keys()
            assert a_story in json.dumps(second["previously_spoken"], ensure_ascii=False)
            assert a_story not in json.dumps({k:v for k,v in second.items() if k!="previously_spoken"}, ensure_ascii=False)
            assert [r["purpose"] for r in state["usage"]["calls"]] == ["speaker","repair","director","speaker"]
        finally:
            await h.close()
    asyncio.run(check())


def test_six_handles_quote_names_optional_order_unavailability():
    async def check():
        expected = [*IDS[:6], IDS[7], IDS[8], IDS[10], IDS[9]]
        h = Harness([*(output(utterance(cid)) for cid in expected[:-1]), json.dumps({"speakers":[IDS[9]]}),
                     output(utterance(IDS[9]))])
        try:
            req = extended(h, "quote","mentions")
            h.sources.available_ids.remove(IDS[6])
            req["chat"].update(members=IDS[:11], former_members=[], mention=IDS[0], mentions=IDS[:7],
                quote={"character_id":IDS[7],"text":"合成引用"},
                content_blocks=[{"type":"message","text":"角色9、角色11、角色2、角色9，大家聊聊。"}])
            state = dict(events(await h.post(req)))["state"]
            assert [row["character_id"] for row in state["utterances"]] == expected
            assert [row["utterance_index"] for row in state["utterances"]] == list(range(len(expected)))
            assert state["unavailable_members"] == [{"character_id":IDS[6],"reason":"character_data_unavailable"}]
            assert state["usage"]["provider_calls"] == len(expected)+1
            director = prompts(h)[-2]
            assert director["eligible"] == [IDS[9]]
        finally:
            await h.close()
    asyncio.run(check())


@pytest.mark.parametrize("gathering", [False,True], ids=["proactive","gathering"])
def test_limited_round_three_independent_speakers(gathering):
    async def check():
        h = Harness([output(utterance(cid, gathering=gathering)) for cid in IDS[:3]])
        try:
            text = extended(h, "proactive","gathering_tools")
            req = envelope(True) if gathering else text
            req["protocol"] = text["protocol"]
            req["chat"].update(members=IDS[:7], former_members=[], mention=IDS[0], round_seq=1)
            if gathering:
                req["chat"]["participants"] = IDS[:5]
            else:
                req["chat"].update(trigger="proactive", content_blocks=[])
            state = dict(events(await h.post(req)))["state"]
            assert [line["character_id"] for line in state["utterances"]] == IDS[:3]
            assert [prompt["speaker"] for prompt in prompts(h)] == IDS[:3]
            assert state["usage"]["provider_calls"] == 3
        finally:
            await h.close()
    asyncio.run(check())


def test_parameter_and_invalid_output_compete_for_one_round_repair(monkeypatch):
    monkeypatch.setenv("PUBLIC_OPENAI_PARAMETER_ADAPTER","on")
    monkeypatch.setattr("backend.snow_app.openai_completion._LEARNED", OrderedDict())
    async def check():
        h = Harness([output(utterance()), "{", output(utterance(IDS[2]))])
        try:
            req = extended(h, "mentions")
            req["chat"].update(model="gpt-6-sol", members=IDS[:3], former_members=[], mention=IDS[0], mentions=IDS[:3])
            attempts = []
            original = h.provider.post
            async def provider(url, **kwargs):
                attempts.append(kwargs["json"])
                if len(attempts) == 1:
                    return httpx.Response(400, json={"error":{"type":"invalid_request_error",
                        "code":"unsupported_parameter","param":"temperature"}, "usage":{
                            "prompt_tokens":0,"completion_tokens":0,"total_tokens":0}},request=httpx.Request("POST", url))
                return await original(url, **kwargs)
            h.provider.post = provider
            state = dict(events(await h.post(req)))["state"]
            assert [line["character_id"] for line in state["utterances"]] == [IDS[0],IDS[2]]
            assert state["disposition"] == "partial"
            assert state["unavailable_members"] == [{"character_id":IDS[1], "reason":"generation_validation"}]
            bills = state["usage"]["calls"]
            assert len(attempts) == len(bills) == 4
            assert [r["purpose"] for r in bills] == ["speaker","repair","speaker","speaker"]
            assert "temperature" in attempts[0] and "temperature" not in attempts[1]
            assert all(row["accounting_status"] == "confirmed" for row in bills)
            assert [r["total_tokens"] for r in bills] == [0,15,15,15]
        finally:
            await h.close()
    asyncio.run(check())


def test_empty_completion_retains_reported_usage_on_its_own_receipt():
    async def check():
        h = Harness(["",output(utterance()),output(utterance(IDS[1]))])
        try:
            req = extended(h, "mentions")
            req["chat"].update(members=IDS[:2], mention=IDS[0], mentions=IDS[:2])
            state = dict(events(await h.post(req)))["state"]
            assert state["usage"]["total_tokens"] == 45
            assert [(r["character_id"], r["purpose"], r["total_tokens"]) for r in state["usage"]["calls"]] == [
                (IDS[0],"speaker",15), (IDS[0],"repair",15), (IDS[1],"speaker",15)]
        finally:
            await h.close()
    asyncio.run(check())


def test_full_twenty_two_person_text_round_with_director_and_repair():
    async def check():
        h = Harness([json.dumps({"speakers":list(reversed(IDS))}), "{}", *(output(utterance(cid)) for cid in reversed(IDS))])
        try:
            req = extended(h, "mentions")
            req["chat"].update(members=IDS, former_members=[], mention="", content_blocks=[{"type":"message","text":"大家好"}])
            state = dict(events(await h.post(req)))["state"]
            assert [u["character_id"] for u in state["utterances"]] == list(reversed(IDS))
            assert [r["call_index"] for r in state["usage"]["calls"]] == list(range(24))
            assert state["usage"]["provider_calls"] == 24
        finally:
            await h.close()
    asyncio.run(check())


def test_first_validated_speaker_is_published_while_next_http_is_pending():
    async def check():
        h = Harness([output(utterance(cid)) for cid in IDS[:2]])
        second_entered, release = asyncio.Event(), asyncio.Event()
        original = h.provider.post
        published = []
        charged = []

        async def provider(url, **kw):
            if len(h.provider.calls) == 1:
                second_entered.set()
                await release.wait()
            return await original(url, **kw)

        async def append(row):
            published.append(row["character_id"])

        async def record(_):
            pass

        async def charge(**fields):
            charged.append(fields["character_id"])

        h.provider.post = provider
        d = envelope()["chat"]
        d.update(members=IDS[:2], mentions=IDS[:2], mention=IDS[0])
        prepared = h.service.prepare(d, "chat", "test", v2=True)
        prepared.update(on_utterance=append,on_call=record)
        task = asyncio.create_task(h.service.generate(d,"chat",prepared,provider_spec("openai",("openai",)),
                                   "synthetic",GroupGenerationBudget(4),charge))
        try:
            await asyncio.wait_for(second_entered.wait(),5)
            assert published == IDS[:1] and charged == IDS[:2]
        finally:
            release.set()
            await task
            await h.close()
    asyncio.run(check())
