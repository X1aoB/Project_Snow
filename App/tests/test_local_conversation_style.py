"""No network, recordings, user content or private voice ids."""
from backend.snow_app.conversation_style import DIRECTION, NATURAL_REPLY, direction
from backend.snow_app.group_conversation import greeting, speaker_prompt
from scripts.communicator_demo_round import GUIDE_LINES, MOMENTS, local_conversation
from scripts.serve_communicator_200 import OFFLINE_MOMENTS, OFFLINE_OPENERS, offline_turn


def test_local_direction_preserves_the_speaker_and_never_elevates_dialogue_to_system_text():
    assert DIRECTION.keys() == MOMENTS.keys() == OFFLINE_MOMENTS.keys() == GUIDE_LINES.keys()
    for opening in OFFLINE_OPENERS:
        assert len({offline_turn(name, opening, "text")[0] for name in DIRECTION}) == 22
    cue = "今天有点累，陪我坐一会儿吧。"
    assert len({offline_turn(name, cue, "text")[0] for name in DIRECTION}) == 22
    assert len({direction(name, cue) for name in DIRECTION}) == 22
    assert "不追问" in direction("里芙", cue)
    assert "好好道别" in direction("里芙", "晚安")
    assert "需要展开" in direction("里芙", "详细解释")
    assert "需要展开" in direction("里芙", "为什么安静的时候反而睡不着？")
    assert "好好道别" not in direction("里芙", "「引用 晚安」那句话是哪天说的？")
    assert "客套话" in direction("芬妮", "好", ["听起来不错", "我能理解你"])
    assert "动作和话" in direction("芬妮", "走吧", scene="in_person")
    prior = ["保密甲？", "保密甲？？"]
    hint = direction("芬妮", "保密乙", prior)
    assert "连问" in hint and "开头相同" in hint and "保密" not in hint
    assert "连问" not in direction("芬妮", "好", prior[:1])
    assert "保密" not in direction("保密丙", "保密丁")


def test_opening_passes_the_turn_without_faking_input_or_repeating_a_speaker():
    registry = {cid: {"name": name} for cid, name in zip("abc", ["里芙", "芬妮", "肴"])}
    data = {"topic":"小聚开场，和刚到的大家打声招呼","trigger":"continue","communication_channel":"in_person",
            "mention":"", "mentions":[], "round_seq":1,"recent_history":[],"content_blocks":[]}
    result = local_conversation(data, list(registry), registry, {})
    assert [r["character_id"] for r in result] == list(registry)
    assert greeting(data) and not data["content_blocks"]
    previous = []
    for line in result:
        cid = line["character_id"]
        prompt, audience = speaker_prompt(data, cid, registry, list(registry), previous)
        assert "有衔接提示就顺着当下继续" in prompt and "自然开口" in prompt
        assert "别轮流报到" in prompt and "透露私人交流" in prompt and "假定自己旁听" in prompt
        assert audience["last_speaker"] == (previous[-1]["speaker"] if previous else None)
        assert not audience["clauses"] and not audience["priority"] and not audience["quotes"]
        assert "audience.delivery" in prompt and DIRECTION[registry[cid]["name"]] in audience["delivery"]
        assert line["content_blocks"][0]["text"] == MOMENTS[registry[cid]["name"]][0]
        previous.append({"speaker":cid, "content_blocks":line["content_blocks"]})

    # A real follow-up goes to the last speaker instead of replaying the opening.
    question = "刚才说要喝什么？"
    turn = {**data, "trigger":"user", "topic":"", "round_seq":2,
            "recent_history":[{"round_seq":data["round_seq"], "utterances":previous}],
            "content_blocks":[{"type":"speech", "text":question}]}
    assert not greeting(turn)
    replies = local_conversation(turn, list(registry), registry, {})
    assert replies[0]["character_id"] == previous[-1]["speaker"]
    assert all(r["content_blocks"][0]["text"] != MOMENTS[registry[r["character_id"]]["name"]][0] for r in replies)
    prompt, audience = speaker_prompt(turn, replies[0]["character_id"], registry, list(registry), [])
    assert "不用再打招呼" in prompt
    assert audience["clauses"] == [{"to":[], "words":question}]


def test_all_provider_payloads_get_the_same_role_priority_without_a_rewrite(tmp_path, monkeypatch):
    """Run the real prompt, adapter and validation with an in-memory HTTP transport."""
    import json
    from dataclasses import replace
    import httpx
    from backend.snow_app.config import Settings
    from backend.snow_app.mvp_service import MVPService
    from backend.snow_app.public_providers import PROVIDERS
    from backend.snow_app.public_service import _public_immersive_thinking_decision
    from backend.snow_app.repository import RuntimeRepository
    from scripts.prepare_ci_runtime import load_registry, write_character_views

    monkeypatch.setattr("backend.snow_app.mvp_service._load_local_environment", lambda: None)
    monkeypatch.setenv("APP_RUNTIME", str(tmp_path))
    monkeypatch.setenv("DATA_ROOT", str(tmp_path))
    monkeypatch.delenv("MVP_CHAT_DATABASE_PATH", raising=False)
    write_character_views(load_registry(), tmp_path / "mvp/character_views.jsonl")
    settings=replace(Settings.from_environment(),runtime_root=tmp_path, data_root=tmp_path)
    mvp=MVPService(settings,RuntimeRepository(settings),force_chat_enabled=True)
    calls=[]
    def reply(request):
        assert request.url.host=="127.0.0.1"
        body=json.loads(request.content)
        calls.append(body)
        text=upstream
        response={"answer":text,"content_blocks":[{"type":"message","text":text}],
                  "confidence":"medium","used_document_ids":[],"used_relation_candidate_ids":[],"state_updates":[]}
        if body.get("stream"):
            from tests.test_generation_latency_v2 import sse
            return httpx.Response(200,headers={"content-type": "text/event-stream"},
                                  text=sse([json.dumps(response,ensure_ascii=False)],usage={"total_tokens":20}))
        return httpx.Response(200,json={"choices":[{"message":{"content":json.dumps(response,ensure_ascii=False)},
                                  "finish_reason":"stop"}],"usage":{"total_tokens":20}})
    mvp._model_http_client.close()
    mvp._model_http_client=httpx.Client(transport=httpx.MockTransport(reply), trust_env=False)
    providers={"deepseek":"deepseek-chat","openai":"gpt-4o-mini","dashscope":"qwen-plus"}
    try:
        for kind,spec in PROVIDERS.items():
            model=providers.get(kind,"fixture")
            policy=_public_immersive_thinking_decision(spec,model=model)
            for active in (False, True):
                calls.clear()
                upstream="这话我收下了。我想听你慢慢说。" if not active else "来，肩膀借你。"
                mvp.reset_generation_diagnostics()
                mvp.local_conversation_style=active
                response=mvp.chat("芬妮","有点累，陪我坐一会儿吧。",
                    session_id="fixture-"+kind+str(active),communication_channel="text",
                    model_settings=("http://127.0.0.1:1","fixture",model),
                    thinking_decision=policy,remember_session=False,persist_exchange=False)
                assert len(calls)==1 and response["answer"]==("来，肩膀借你。" if active else "我想听你慢慢说。")
                system=calls[0]["messages"][0]
                assert system["role"]=="system"
                assert NATURAL_REPLY in system["content"]
                assert (DIRECTION["芬妮"] in system["content"])==active
                user=json.loads(calls[0]["messages"][1]["content"])
                assert ("陪伴可以只是一句回应" in user.get("delivery_hint", ""))==active
                assert "陪伴可以只是一句回应" not in system["content"]
                assert DIRECTION["里芙"] not in system["content"]
                assert calls[0]["model"]==model
    finally:
        mvp.close()
