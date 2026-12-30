"""Real prompt assembly with synthetic inputs, temporary state and in-memory transports."""
from __future__ import annotations

import asyncio
import json
from collections import Counter
from itertools import product
from statistics import quantiles
from time import perf_counter_ns
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from backend.snow_app import conversation_style as style
from backend.snow_app import proactive_message
from backend.snow_app.config import Settings
from backend.snow_app.dialogue_core import WorldState
from backend.snow_app.group_conversation import speaker_prompt
from backend.snow_app.mvp_policy import MVP_CHARACTERS
from backend.snow_app.mvp_service import MVPService
from backend.snow_app.public_contracts import HistoryTurn, LetterRequest
from backend.snow_app.public_service import PublicChatService
from backend.snow_app.repository import RuntimeRepository
from scripts.prepare_ci_runtime import load_registry, write_character_views
from scripts.spoken_review_210 import CHANNELS, RATINGS, SITUATIONS, export_review, load_cases, review_rows
from tests.group_fixtures import Harness, envelope, events, utterance
from tests.test_generation_latency_v2 import decision
from tests.test_generation_latency_v2 import envelope as single_envelope
from tests.test_group_extended_protocol import extended

SCENES = load_cases("scenes")
SPEAKERS = {c.display_name: c.character_id for c in MVP_CHARACTERS}
CUES = {
    "日常": ("接上对方", "有偏好就先"),
    "沉默": ("不追问",),
    "安慰": ("不好受",),
    "争执": ("分歧",),
    "玩笑": ("玩笑里",),
    "久别": ("重逢",),
}


def cases(*channels):
    rows = [r for r in SCENES if r["channel"] in channels]
    return pytest.mark.parametrize("case", rows, ids=lambda r: r["id"])


def test_independent_inputs_and_reserve_coverage_without_grading_the_reserve():
    assert len(SCENES) == 22 * 6
    assert Counter((c["speaker"], c["situation"]) for c in SCENES) == Counter(product(SPEAKERS, SITUATIONS))
    reserve = load_cases("holdout")
    assert Counter((c["channel"], c["situation"]) for c in reserve) == Counter(product(CHANNELS, SITUATIONS))
    assert set(SPEAKERS) == {c["speaker"] for c in reserve}
    rows = SCENES + reserve
    assert len({r["prompt"] for r in rows}) == len({r["detail"] for r in rows}) == len(rows)
    assert all(r["detail"] in r["prompt"] for r in rows)
    assert {c["channel"] for c in SCENES} == set(CHANNELS)


def check_cue(case, system, cue):
    assert style.NATURAL_REPLY in system
    assert case["prompt"] not in system + cue
    assert style.DIRECTION[case["speaker"]] in system + cue
    assert not any(s in system + cue for name, s in style.DIRECTION.items() if name != case["speaker"])
    assert any(fragment in cue for fragment in CUES[case["situation"]])
    assert ("动作和话" in cue) == (case["channel"] in {"面对面", "小聚"})


@pytest.fixture(scope="module")
def single_service(tmp_path_factory):
    root = tmp_path_factory.mktemp("single_synthetic_210")
    write_character_views(load_registry(), root / "mvp/character_views.jsonl")
    settings = Settings(data_root=root, runtime_root=root, chat_enabled=True,
                        embedding_model="fixture", allowed_origins=[], mvp_chat_enabled=True)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("backend.snow_app.mvp_service._load_local_environment", lambda: None)
        service = MVPService(settings, RuntimeRepository(settings), force_chat_enabled=True,
                             conversation_database_path=root / "fixture.sqlite3")
        service.local_conversation_style = True
        service._model_http_client.close()
        try:
            yield service
        finally:
            service.close()


@cases("单聊", "面对面")
def test_single_channel_sends_only_the_selected_cue_once(case, single_service):
    face = case["channel"] == "面对面"
    channel = "in_person" if face else "text"
    session_id, world_id = "fixture-" + case["id"], "world-" + case["id"]
    cid = SPEAKERS[case["speaker"]]
    session = single_service._empty_session_context()
    session.update(character_id=cid, communication_channel=channel)
    world = WorldState({"world_session_id": world_id, "created_at": "2026-10-13T00:00:00Z",
                        "analyst_location": "休息室" if face else "大厅",
                        "presence": {cid: {"location": "休息室", "activity": "休息"}}})
    calls = []

    def synthetic(request):
        calls.append(json.loads(request.content))
        line = single_envelope("嗯。", channel="speech" if face else "message")
        return httpx.Response(200, json={"choices": [{"message": {"content": line}, "finish_reason": "stop"}],
                                        "usage": {"total_tokens": 5}})

    single_service.reset_generation_diagnostics()
    with (httpx.Client(transport=httpx.MockTransport(synthetic), trust_env=False) as client,
          single_service.isolated_state(session_id, world_id, session, world)):
        single_service._model_http_client = client
        single_service.chat(case["speaker"], case["prompt"], session_id=session_id,
                            world_session_id=world_id, communication_channel=channel,
                            model_settings=("https://example.invalid/v1", "fixture", "deepseek-flash"),
                            thinking_decision=decision(stream=False),
                            persist_exchange=False, remember_session=False)
    assert len(calls) == 1
    system, user = (msg["content"] for msg in calls[0]["messages"])
    assert case["prompt"] in user
    check_cue(case, system, json.loads(user)["delivery_hint"])


@pytest.mark.parametrize("prompt,bad,detail", [
    ("我拿了些西餐过来，今天先吃点工作餐，下次再带你出去吃好吗？",
     "我还没决定吃什么。你有想吃的，就告诉我吧。", "工作餐"),
    ("不如，你亲口告诉我，你想让我做什么呢",
     "我刚结束一轮基础训练。现在可以陪你聊会儿。", "心意"),
])
def test_failed_rewrite_reuses_the_same_local_fallback_budget(single_service, prompt, bad, detail):
    session_id, world_id = "fallback-" + detail, "world-" + detail
    cid = SPEAKERS["里芙"]
    session = single_service._empty_session_context()
    session.update(character_id=cid, communication_channel="in_person")
    world = WorldState({"world_session_id": world_id, "created_at": "2026-10-13T00:00:00Z",
                        "analyst_location": "休息室", "presence": {cid: {"location": "休息室", "activity": "休息"}}})
    calls = []

    def synthetic(request):
        calls.append(None)
        line = single_envelope(bad, channel="speech")
        return httpx.Response(200, json={"choices": [{"message": {"content": line}, "finish_reason": "stop"}],
                                        "usage": {"total_tokens": 5}})

    single_service.reset_generation_diagnostics()
    with (httpx.Client(transport=httpx.MockTransport(synthetic), trust_env=False) as client,
          single_service.isolated_state(session_id, world_id, session, world)):
        single_service._model_http_client = client
        result = single_service.chat(cid, prompt, session_id=session_id, world_session_id=world_id,
            communication_channel="in_person", model_settings=("https://example.invalid/v1", "fixture", "deepseek-flash"),
            thinking_decision=decision(stream=False), persist_exchange=False, remember_session=False)
    assert len(calls) == 2
    assert detail in result["answer"]
    assert not PublicChatService._joint_move_is_accepted(result["answer"])
    assert result["content_blocks"] == [{"type": "speech", "text": result["answer"]}]


@cases("群聊", "小聚")
def test_directed_group_projects_the_listener_and_has_no_extra_speaker(case):
    async def exercise():
        face = case["channel"] == "小聚"
        cid = SPEAKERS[case["speaker"]]
        members = [cid, next(key for key in SPEAKERS.values() if key != cid)]
        line = {**utterance(cid, gathering=face, text="嗯。"), "next_speaker": ""}
        h = Harness([json.dumps(line, ensure_ascii=False)])
        try:
            h.sources.available_ids = set(SPEAKERS.values())
            h.sources.registry = lambda: {key: {"name": name} for name, key in SPEAKERS.items()}
            text = extended(h, "mentions", "gathering_tools")
            request = envelope(True) if face else text
            request["protocol"] = text["protocol"]
            request["chat"].update(turn_style="natural", members=members, former_members=[], mention=cid,
                                   mentions=[cid], content_blocks=[{
                                       "type": "speech" if face else "message", "text": case["prompt"],
                                   }])
            if face:
                request["chat"]["participants"] = members
            state = dict(events(await h.post(request)))["state"]
            assert len(h.provider.calls) == state["usage"]["provider_calls"] == 1
            assert [u["character_id"] for u in state["utterances"]] == [cid]
            system, user = (msg["content"] for msg in h.provider.calls[0]["messages"])
            audience = json.loads(user)["audience"]
            assert audience["priority"] == [cid]
            assert "".join(c["words"] for c in audience["clauses"]) == case["prompt"]
            check_cue(case, system, audience["delivery"])
        finally:
            await h.close()
            h.store.engine.dispose()

    asyncio.run(exercise())


@cases("来信")
def test_letter_uses_the_scene_only_as_previous_dialogue(case, monkeypatch):
    facade = PublicChatService.__new__(PublicChatService)
    service = proactive_message.ProactiveMessageService(None, facade, None, None)
    monkeypatch.setattr(service, "_tone_reference", lambda _: "合成语气参考")
    monkeypatch.setattr(proactive_message.speech_time, "quiet_now", lambda: False)
    monkeypatch.setattr(proactive_message.speech_time, "local_now", lambda: None)
    completion = AsyncMock(return_value=("嗯。", {"total_tokens": 5}))
    monkeypatch.setattr(proactive_message, "simple_completion", completion)
    payload = LetterRequest.model_construct(
        model="synthetic", character_id=SPEAKERS[case["speaker"]], local_hour=12,
        recent_history=[HistoryTurn(role="user", content=case["prompt"])],
    )
    brief = service.letter_brief(payload, SimpleNamespace(location="休息室", activity="休息"))
    data = asyncio.run(service.generate(payload, brief, None, "synthetic", on_publication=lambda: None))
    assert data["status"] == "completed" and completion.await_count == 1
    call = completion.await_args.kwargs
    system = call["system_prompt"]
    assert case["speaker"] in system and style.NATURAL_REPLY in system and "主动找他聊天" in system
    assert case["prompt"] not in system and "他：" + case["prompt"] in call["user_prompt"]
    assert call["max_provider_http_calls"] == 1


@pytest.mark.parametrize("split,size", [("scenes", 132), ("holdout", 30), ("controls", 28)])
def test_review_sheets_have_balanced_separate_keys_but_no_invented_ratings(split, size, tmp_path):
    sheet, key = review_rows(split, 210)
    assert len(sheet) == len(key) == size
    assert (sheet, key) == review_rows(split, 210)
    assert key != review_rows(split, 211)[1]
    assert len({r["编号"] for r in sheet}) == len({r["样例"] for r in key}) == size
    assert all("样例" not in row and "类别" not in row for row in sheet)
    assert all(not row["依据"] and not row["偏好"] for row in sheet)
    assert all(not row[side + rating] for row in sheet for side in ("A", "B") for rating in RATINGS)
    assert set(Counter(r["A"] for r in key).values()) == {size // 2}
    if split == "controls":
        assert sum(r["A"] == r["B"] for r in sheet) == 20
        assert all(r["A"] and r["B"] for r in sheet)
    else:
        assert all(not r["A"] and not r["B"] for r in sheet)
        assert Counter(r["先采集"] for r in key) == {"基线": size // 2, "候选": size // 2}
    out = tmp_path / split
    report = export_review(split, 210, out)
    assert report == {"split": split, "count": size, "model_calls": 0, "human_ratings": 0}
    assert {file.name for file in out.iterdir()} == {"blind.csv", "coordinator.csv", "manifest.json"}
    with pytest.raises(FileExistsError):
        export_review(split, 211, out)


def test_local_cost_by_channel():
    """Only the cue, group routing note and local fragment checks. No HTTP or storage."""
    samples = {channel: [] for channel in CHANNELS}
    registry = {cid: {"name": name} for name, cid in SPEAKERS.items()}
    history = ["这句我记下了。你呢？", "还有什么可以帮你吗？"]
    for _ in range(10):
        for case in SCENES:
            name, channel, prompt = case["speaker"], case["channel"], case["prompt"]
            face = channel in {"面对面", "小聚"}
            kind, scene = ("speech", "in_person") if face else ("message", "text")
            cid = SPEAKERS[name]
            blocks = [{"type": kind, "text": part} for part in ("牌上写着「12:", "30、", "大厅」。")]
            data = {
                "communication_channel": scene, "trigger": "user", "mention": cid, "mentions": [cid],
                "content_blocks": [{"type": kind, "text": prompt}],
                "recent_history": [{"utterances": [
                    {"speaker": cid, "content_blocks": [{"type": kind, "text": s}]} for s in history
                ]}],
            }
            started = perf_counter_ns()
            if channel in {"群聊", "小聚"}:
                speaker_prompt(data, cid, registry, list(registry), [])
            elif channel == "来信":
                style.repetition_hint(history)
            else:
                style.direction(name, prompt, history, scene=scene)
                style.join_fragments(style.concise_blocks(blocks, prompt), prompt)
            samples[channel].append((perf_counter_ns() - started) / 1_000_000)
    for channel, times in samples.items():
        p95 = quantiles(times, n=100)[94]
        print(f"{channel} n={len(times)} local p95={p95:.3f}ms")
        assert p95 < 2
