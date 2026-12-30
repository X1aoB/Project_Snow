"""Synthetic speech fixtures. No provider, user runtime or dialogue logging."""
from __future__ import annotations

import json
from statistics import quantiles
from time import perf_counter_ns

import pytest

from backend.snow_app import conversation_style as style
from backend.snow_app.generation_stream import GenerationObserver, GenerationStreamPartialError
from backend.snow_app.group_conversation import address_parts, speaker_prompt
from backend.snow_app.group_generation import normalize_output
from backend.snow_app.group_speaker_round import validate_line
from backend.snow_app.mvp_policy import MVP_CHARACTERS
from backend.snow_app.mvp_service import MVPService


@pytest.mark.parametrize("character", MVP_CHARACTERS, ids=lambda c: c.display_name)
@pytest.mark.parametrize("scene,prompt,line", [
    ("text", "帮我记下来", "这句我记下了。我选樱桃派。"),
    ("in_person", "你说什么", "“这话我收下了。”"),
    ("group", "哪个更重", "这箱比刚才重了0.25公斤。"),
    ("gathering", "会换岗吗", "睡吧，我守着，23:45换班。"),
    ("letter", "好啊", "我不拦你，但我不答应。"),
    ("holiday", "晚安", "你先睡吧，我守着……🌙"),
])
def test_22_speakers_six_contexts_preserve_meaning(character, scene, prompt, line):
    kind = "speech" if scene in {"in_person", "gathering"} else "message"
    blocks = [{"type": kind, "text": line}]
    assert style.DIRECTION[character.display_name] in style.direction(character.display_name, prompt, scene=scene)
    assert style.concise_blocks(blocks, prompt) is blocks
    assert MVPService._render_content_blocks(blocks) == line


@pytest.mark.parametrize("text", [
    "这句我记下了。", "这话我收下了。我喜欢你。", "行，我认。", "这句我不接。",
    "你去我跟。", "我不拦。", "稳！", "比刚才重。", "声音没抖，但比刚才稳。", "睡吧，我守着。",
    "你自己掂量。", "这句话我就记住了。", "这番话我收到了。", "比之前更轻。", "我把这句话收下了。",
])
def test_stance_is_a_cue_never_a_reason_to_drop_a_line(text):
    assert "表过态" in style.repetition_hint([text])
    assert "表过态" not in style.repetition_hint(["「" + text + "」"])
    blocks = [{"type": "message", "text": text}]
    assert style.concise_blocks(blocks, "你呢") is blocks


@pytest.mark.parametrize("prefix", [
    "这句我记下了。", "这话我收下了。", "这句话，我就收到了！", "我把这句记下了。", "这番话我记住啦。",
])
def test_trim_only_complete_unambiguous_opening_in_same_block(prefix):
    answer = "我更喜欢樱桃派。"
    blocks = [{"type": "action", "text": "她点头。"}, {"type": "speech", "text": prefix + answer}]
    short = style.concise_blocks(blocks, "选什么口味")
    assert short == [blocks[0], {"type": "speech", "text": answer}]
    assert blocks[1]["text"] == prefix + answer
    assert style.concise_blocks(short, "喜欢什么") is short
    for incoming in ("记住我的偏好", "请朗读原话", "不要改", "明天几点", '"请重复"', "这句是口头禅",
                     "上次我们说到哪了", "你说过的原句是什么", "刚才我提过的那句话呢"):
        assert style.concise_blocks(blocks, incoming) is blocks
    assert style.concise_blocks(blocks, "好呀", protected=[prefix]) is blocks
    for tail in ("", "我喜欢芬妮。", "我选第二个……", "我不想喝牛奶。", "我想吃3.5块。", "我喜欢“稳”。",
                 "我想听你说", "我选明天早上。", "我喜欢草莓🍓。", "我想听你讲，但是别去。"):
        keep = [{"type": "message", "text": prefix + tail}]
        assert style.concise_blocks(keep, "口味呢") is keep


@pytest.mark.parametrize("phrase", [
    "这话稳。", "我认。", "我不催你。", "这句话，我不接。", "你去，我跟。",
    "声音没抖，但比刚才稳了。", "比刚才要更重。", "比刚才又轻了。", "你自己掂量。",
])
def test_formula_variants_guide_future_turns_but_keep_current_commitments(phrase):
    assert "表过态" in style.repetition_hint([phrase])
    assert style.repetition_hint([f"曾经说过「{phrase}」"]) == ""
    for text in (phrase, phrase + "我喜欢樱桃派。", "我喜欢樱桃派。" + phrase):
        raw = [{"type": "speech", "text": text}]
        assert style.concise_blocks(raw, "你喜欢哪种派") is raw


@pytest.mark.parametrize("text", [
    "感谢你的提问！我想听些小故事。", "很高兴为你解答。我想听些小故事。",
    "关于你提出的问题，我的回答是：我想听些小故事。",
    "我想听些小故事。希望我的回答能对你有所帮助！",
])
def test_service_formulas_require_a_complete_preference_and_never_edit_a_citation(text):
    blocks = [{"type": "message", "text": text}]
    expected = [{"type": "message", "text": "我想听些小故事。"}]
    assert style.concise_blocks(blocks, "你想听什么？") == expected
    assert style.concise_blocks(blocks, "扮演客服回答吧") is blocks
    assert style.concise_blocks(blocks, "保持原格式") is blocks
    assert style.concise_blocks(blocks, "你想听什么", protected=["故事"]) is blocks
    for line in (text.replace("小故事", "不一样的故事"), f"“{text}”", text + "你呢？"):
        kept = [{"type": "message", "text": line}]
        assert style.concise_blocks(kept, "你想听什么") is kept


def test_questions_tails_and_service_cues_are_bounded_to_the_speakers_own_turns():
    assert "连问" in style.repetition_hint(["刚才去哪儿？怎么不说话？"])
    assert "连问" in style.repetition_hint(["想吃吗？！", "有空吗？……"])
    assert "连问" in style.repetition_hint(["我会选黄的，你呢", "那你觉得呢～"])
    assert "收尾" in style.repetition_hint(["好呀，慢慢说就好。", "嗯，慢慢说就好！"])
    assert "客套话" in style.repetition_hint(["感谢你的提问。"])
    assert "客套话" in style.repetition_hint(["如果你愿意，随时告诉我。", "你的感受很重要。"])
    for one in ("你会选哪个？？！", "地铁站写着“您需要帮助吗？”你看到了吗？", "我认为杯子很稳。"):
        assert style.repetition_hint([one]) == ""
    assert "连问" not in style.recent_hint([{"assistant": "热水。", "user": "你呢？"}] * 2)
    worst = "感谢你的提问。这话稳。声音比刚才更轻。还有什么可以帮你？"
    assert len(style.repetition_hint([worst] * 3)) <= 95


@pytest.mark.parametrize("channel,prompt", [
    ("text", "@芬妮 先别问为什么。@里芙 你选哪个口味？"),
    ("in_person", "芬妮，先别问为什么。里芙，你选哪个口味？"),
])
def test_group_delivery_uses_only_the_request_addressed_to_this_listener(channel, prompt):
    registry = {"a": {"name": "芬妮"}, "b": {"name": "里芙"}}
    kind = "message" if channel == "text" else "speech"
    data = {"communication_channel": channel, "content_blocks": [{"type": kind, "text": prompt}],
            "recent_history": [], "mention": "", "mentions": [], "trigger": "user"}
    previous = [{"speaker": "a", "content_blocks": [{"type": kind, "text": "不如问问里芙？"}]}]
    note, first = speaker_prompt(data, "a", registry, list(registry), [])
    second_note, second = speaker_prompt(data, "b", registry, list(registry), previous)
    assert first["clauses"] == second["clauses"]
    assert "不追问" in first["delivery"] and "偏好就先" not in first["delivery"]
    assert "不追问" not in second["delivery"] and "偏好就先" in second["delivery"]
    assert "同伴问到你" in second["delivery"] and "问问里芙" not in second["delivery"]
    assert note == second_note and prompt not in note


def test_same_visible_result_cannot_replace_the_original_published_prefix():
    observed = GenerationObserver(on_verified_blocks=lambda b: True)
    raw = {"type": "message", "text": "这句我记下了。我想吃樱桃派。"}
    context = {"_original_spoken_block": raw}
    observed.publish(style.concise_blocks([raw], "你呢"))
    assert style.published_prefix([raw], observed, context) == observed.published_blocks
    other = {**raw, "text": "这话我收下了。我想吃樱桃派。"}
    with pytest.raises(GenerationStreamPartialError):
        style.published_prefix([other], observed, context)


@pytest.mark.parametrize("kind", ["message", "speech"])
@pytest.mark.parametrize("text", [
    "他说“门口有「七号」这几个字。”", "我说的是『坐一会儿』。", "读过《春日》吗？",
    '标牌写着"雨天慢行"。', "牌上写着‘雨天’。", "早晨07:05:12响过。", "下午3：21见。",
    "山楂、红枣、桂圆。", "别急，慢慢喝。", "要记得：带钥匙。", "等一下……我想到了！",
])
def test_every_cut_inside_a_quote_clock_or_punctuation_is_lossless(kind, text):
    # Move one boundary through the entire phrase. Cuts outside protected
    # spans remain exactly where the author chose to pause.
    from re import finditer
    spans = [m.span() for m in finditer(
        r"“.*?”|『.*?』|《.*?》|\".*?\"|‘.*?’|07:05:12|3：21|……|.[、，：].", text)]
    for at in range(1, len(text)):
        fragments = [{"type": kind, "text": piece} for piece in (text[:at], text[at:])]
        merged = style.join_fragments(fragments, "说吧")
        assert "".join(b["text"] for b in merged) == text
        if any(start < at < end for start, end in spans) or text[at] in "。！？":
            assert merged == [{"type": kind, "text": text}]
        else:
            assert merged is fragments
        assert style.join_fragments(merged, "说吧") is merged


def test_final_regrouping_respects_actions_metadata_literal_data_and_acked_prefix():
    def line(text, **extra):
        return {"type": "speech", "text": text, **extra}

    for blocks in (
        [line("我说“甲。"), line("乙。")],
        [line("我说“甲。"), line("乙」。")],
        [line("读作“hello"), line("world”。")],
        [line("一、"), {"type": "action", "text": "她抬眼。"}, line("二。")],
        [line("一、"), {"type": "message", "text": "二。"}],
        [line("一、", speaker="a"), line("二。", speaker="b")],
        [line("甲、"), {"type": "sticker", "asset_id": "synthetic"}, line("乙。")],
        [line("甲。"), line("乙。")], [line("甲"), line("乙")], [line("7"), line("22")],
        [line("http://example.invalid/12:"), line("45")],
    ):
        assert style.join_fragments(blocks, "继续") is blocks
    blocks = [line("原文。"), line("一、"), line("二、"), line("三。"), line("你好。")]
    assert style.join_fragments(blocks, "请分条发") is blocks
    assert style.join_fragments(blocks, "继续", published=2) == [
        *blocks[:2], line("二、三。"), blocks[4]]
    assert style.join_fragments(blocks, "继续", published=4) is blocks


def test_joined_text_must_pass_existing_guards_and_memory_indices_are_immutable():
    from unittest.mock import Mock
    service = MVPService.__new__(MVPService)
    service._answer_guardrail_violations = Mock(return_value=["unsupported_quote:synthetic"])
    blocks = [{"type": "speech", "text": part} for part in ("「合成", "引语」。")]
    context = {"_allow_short_opening": True}
    assert service._spoken_reply(blocks, context, "好") is blocks  # incomplete stream
    for field in ("memory_candidates", "used_document_ids", "used_relation_candidate_ids"):
        assert service._spoken_reply(blocks, context, "好", final={field: ["ref"]}) is blocks
    service._answer_guardrail_violations.assert_not_called()
    assert service._spoken_reply(blocks, context, "好", final={}) is blocks
    service._answer_guardrail_violations.assert_called_once()
    service._answer_guardrail_violations.return_value = []
    expected = [{"type": "speech", "text": "「合成引语」。"}]
    assert service._spoken_reply(blocks, context, "好", final={}) == expected


def test_history_is_owner_local_short_and_never_elevated():
    registry = {"a": {"name": "芬妮"}, "b": {"name": "里芙"}}
    body = '芬妮，你说“里芙……你呢？”的时候是12:30吗？！'
    data = {"communication_channel": "in_person", "content_blocks": [{"type": "speech", "text": body}],
            "recent_history": [], "mention": "", "mentions": [], "trigger": "user"}
    previous = [{"speaker": "b", "content_blocks": [{"type": "speech", "text": "这句我记下了。合成私语？"}]}] * 2
    note, first = speaker_prompt(data, "a", registry, list(registry), previous)
    _, second = speaker_prompt(data, "b", registry, list(registry), previous)
    assert first["clauses"] == [{"to": ["a"], "words": body}]
    assert "连问" not in first["delivery"] and "连问" in second["delivery"]
    assert "合成私语" not in note + second["delivery"]
    assert address_parts("@芬妮 还好吗？！", registry, registry) == [{"to": ["a"], "words": "还好吗？！"}]
    assert style.repetition_hint(["行，我认。", "甲", "乙", "丙"]) == ""
    assert "客套话" in style.repetition_hint(["如果你愿意", "我感到非常荣幸"])


def test_group_candidate_keeps_guard_citation_and_private_context_checks():
    data = {"communication_channel": "text", "mention": "", "content_blocks": [{"type": "message", "text": "喝什么"}]}
    text = "这句话我收下了。我想喝热牛奶。"
    line = {"speaker": "a", "content_blocks": [{"type": "message", "text": text}], "used_document_ids": []}
    def run(**kw):
        raw = json.dumps({"utterances": [line], "uncertainties": []})
        rows, status, error = normalize_output(raw, data=data, candidates=["a"], evidence={"a": {"ref"}}, **kw)
        assert status == "complete" and not error
        return rows[0]["content_blocks"][0]["text"]
    assert run() == "我想喝热牛奶。"
    assert run(guard=lambda _, blocks, __: blocks[0]["text"] != text) == text
    assert run(private_guard=lambda _, answer: answer != text) == text
    for key in ("memories", "speaker_links"):
        data[key] = {"a": ["synthetic"]}
        assert run() == text
        data[key] = {"b": ["synthetic"]}
        assert run() == "我想喝热牛奶。"
        del data[key]
    line["used_document_ids"] = ["ref"]
    assert run() == text


@pytest.mark.parametrize("speaker", ["a", "b"])
def test_quoted_prompt_preserves_original_wording_without_reattributing_the_speaker(speaker):
    registry = {"a": {"name": "芬妮"}, "b": {"name": "里芙"}}
    quote = {"character_id": "b", "text": "记住这件事。"}
    data = {"communication_channel": "text", "mention": "a", "mentions": ["a"], "quote": dict(quote),
            "content_blocks": [{"type": "message", "text": "喝什么"}]}
    text = "这句我记下了。我想喝热牛奶。"
    raw = json.dumps({"speaker": speaker, "content_blocks": [{"type": "message", "text": text}],
                      "used_document_ids": []})
    row, issue = validate_line(raw, speaker, data, {}, None, None, None)
    assert issue is None and row["speaker"] == speaker and row["content_blocks"][0]["text"] == text
    assert data["quote"] == quote
    _, audience = speaker_prompt(data, speaker, registry, list(registry), [])
    assert audience["priority"] == ["a", "b"] and audience["quotes"] == quote
    other, issue = validate_line(raw, "b" if speaker == "a" else "a", data, {}, None, None, None)
    assert other is None and issue
    plain, issue = validate_line(raw, speaker, {**data, "quote": None}, {}, None, None, None)
    assert not issue and plain["content_blocks"][0]["text"] == "我想喝热牛奶。"


@pytest.mark.parametrize("message", [
    "这么久才来找你，我这阵子换了工作。",
    "好久没来找你了！", "我已经半年没有去见你了。", "隔了三周这才又来见你。", "嗨，我好久没来找你聊天啦。",
])
def test_retrospective_greetings_do_not_disclose_or_force_a_location(message):
    scene = {"character_location": "医疗室", "analyst_location": "大厅", "co_located": False}
    assert not MVPService._is_visit_request(message)
    assert MVPService._question_focus(message) != "location"
    assert not MVPService._visit_location_missing(message, "好久不见。", {"raw_scene_state": scene})
    assert "character_location" not in MVPService._scene_state_for_prompt(scene, message, "general")


@pytest.mark.parametrize("message", [
    "那我去找你？", "能来见你吗？", "我打算三天后去见你。", "等我忙完再来找你。",
    "隔了三周才来找你？", "我已经很久没来找你了，现在可以去见你吗？", "好久没来找你了。我现在就过去找你。",
    "那我到你那里吧。", "明天再去你那里。", "下周我终于能来见你了！",
])
def test_real_visit_still_exposes_location_and_preserves_the_existing_missing_location_guard(message):
    scene = {"character_location": "医疗室", "analyst_location": "大厅", "co_located": False}
    assert MVPService._is_visit_request(message)
    assert MVPService._visit_location_missing(message, "好。", {"raw_scene_state": scene})
    assert MVPService._scene_state_for_prompt(scene, message, "general")["character_location"] == "医疗室"


@pytest.mark.parametrize("text", ["芬妮，抬头看看。", "我没点头。", "我想看看你笑了没有。", "她笑了？！",
                                  "我在12:30点头。", "我看着她……", "我说“她笑了。”", "她说我笑了。",
                                  "我笑了不代表我同意。", "她笑了！？", "我没点头说“好”。"])
def test_ambiguous_stage_prose_is_not_a_direction(text):
    blocks = [{"type": "speech", "text": text}]
    assert MVPService._normalize_content_blocks({"content_blocks": blocks}, "in_person", text, "芬妮") == blocks
    assert MVPService._communication_block_violations("", text, "in_person", blocks) == []


@pytest.mark.parametrize("text", ["她点头说“你不去吗？”", "我看着你说道：今天12:30见。", "她点头：“你去吗？”"])
def test_mixed_directions_are_still_rejected_when_dialogue_contains_a_protected_detail(text):
    blocks = [{"type": "speech", "text": text}]
    assert "in_person_speech_contains_action" in MVPService._communication_block_violations(
        "", text, "in_person", blocks,
    )


def test_all_empty_greetings_are_distinct_and_do_not_restart_the_same_topic():
    replies = set()
    for person in MVP_CHARACTERS:
        context = {"character": person, "user_message": "早安", "session_context": {"turns": []}}
        for i in range(4):
            reply = MVPService._casual_check_in_fallback(context)
            if not i:
                replies.add(reply)
            assert reply.startswith("早安") and all(t["assistant"] != reply for t in context["session_context"]["turns"])
            context["session_context"]["turns"].append({"assistant": reply})
    assert len(replies) == 22


def test_synthetic_turn_cost():
    history = ["这句我记下了。" + "甲" * 300, "如果你愿意，" + "乙" * 300 + "？", "听起来" + "丙" * 300 + "？"]
    blocks = [{"type": "message", "text": "这话我收下了。我更想喝一杯热奶茶。"}]
    samples = []
    for _ in range(50):
        for name in style.DIRECTION:
            start = perf_counter_ns()
            style.direction(name, "选什么口味", history)
            style.concise_blocks(blocks, "选什么口味")
            samples.append(perf_counter_ns() - start)
    p95 = quantiles(samples, n=100)[94] / 1_000_000
    print(f"22 × 50 synthetic history + block checks, p95 {p95:.3f} ms")
    assert p95 < 2
