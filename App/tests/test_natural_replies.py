"""Small local repairs, preserved words and private prompt scope. All examples are synthetic."""
from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from backend.snow_app import conversation_style
from backend.snow_app.heim_circle.generation import _instruction
from backend.snow_app.mvp_policy import MVP_CHARACTERS
from backend.snow_app.mvp_service import MVPService
from backend.snow_app.public_service import PublicChatService


@pytest.mark.parametrize("person", MVP_CHARACTERS, ids=lambda person: person.display_name)
def test_private_feed_uses_only_the_invited_character_and_does_not_force_a_question(person):
    for replying in (False, True):
        system = _instruction(person.character_id, "合成口吻", replying)
        assert person.display_name in system and "合成口吻" in system
        assert "私人海姆圈" in system and "世界圈" not in system and "玩家" not in system
        assert "不必用问题收尾" in system and "话说完整再分块" not in system
        assert "虚构共同经历" in system and "承诺后续行动" in system
        assert ("already_liked" in system) is replying
        assert ("指定评论" in system) is replying
        assert [name for name, note in conversation_style.DIRECTION.items() if note in system] == [person.display_name]


@pytest.mark.parametrize("message,focus,word", [
    ("我带了工作餐，下次再出去吃。", "shared_meal", "工作餐"),
    ("这顿吃火锅。", "shared_meal", "火锅"),
    ("不如你说说心意。", "open_invitation", "心意"),
    ("今晚去散散步吧。", "general", "走走"),
    ("一起去公园吧。", "general", "时间"),
])
def test_unsupported_invitation_cannot_become_a_plan_or_an_action(message, focus, word):
    context = {"user_message": message, "question_focus": focus,
               "relationship_address_memory": {"preferred_address": "搭档"}}
    line = (MVPService._warm_invitation_fallback(context) if focus == "general"
            else MVPService._natural_dialogue_fallback(context))
    assert line.startswith("搭档，") and word in line
    context["public_state_update_catalog"] = [{"movement_mode": "rendezvous"}]
    for reply in (line, MVPService._empty_model_output_fallback(context),
                  MVPService._signature_overuse_fallback(context)):
        assert all(term not in reply for term in ("记下", "说定", "过去等你", "靠近", "答应", "移开目光"))
        assert not reply.endswith("？")
        assert not PublicChatService._joint_move_is_accepted(reply)
        assert not PublicChatService._joint_move_is_accepted(reply, rendezvous=True)
        assert MVPService._text_rendezvous_semantics_violations(reply, context) == []


def test_repeated_location_preserves_an_explicit_conditional_offer_only():
    context = {"character": SimpleNamespace(display_name="卜卜"), "raw_scene_state": {"character_location": "资料室"}}
    assert MVPService._visit_location_fallback(context) == "我在资料室。"
    assert "我等你" in MVPService._visit_followup_fallback(context, "我在资料室呢，你要过来的话，卜卜就在这里等你。")
    for original in ("", "我不等你。", "“你要过来的话，我就在这里等你。”", "她在等你。"):
        assert "等你" not in MVPService._visit_followup_fallback(context, original)


def test_legacy_invitation_repair_cannot_turn_a_question_quote_or_hesitation_into_consent():
    context = {"user_message": "一起出去走走吧。", "public_state_update_catalog": [{"movement_mode": "rendezvous"}]}
    for original in ("当然还没想好。", "你愿意一起去吗？", "她说“好，我们一起去吧。”", "好，但是先别出发。", ""):
        text = MVPService._text_rendezvous_fallback(context, original)
        assert "等你" not in text and not PublicChatService._joint_move_is_accepted(text, rendezvous=True)
    yes = MVPService._text_rendezvous_fallback(context, "好，我们一起去吧。")
    assert "我先过去等你" in yes and PublicChatService._joint_move_is_accepted(yes, rendezvous=True)


@pytest.mark.parametrize("safe", ["不。", "别去！", "不用。", "明天。", "三点。", "我选茶。", "你说过“这句我记下了”。"])
def test_short_refusals_facts_and_quotes_survive_sentence_repairs(safe):
    assert MVPService._unprompted_logistics_fallback(safe + "我们去合成广场集合。") == safe
    assert MVPService._continuity_fallback("我刚完成训练。" + safe) == safe
    assert MVPService._scene_privacy_fallback("我在合成仓库。" + safe,
        {"raw_scene_state": {"character_location": "合成仓库"}}) == safe


def test_removed_empty_lines_use_the_established_context_or_a_cautious_reply():
    greeting = {"question_focus": "casual_check_in", "user_message": "中午好！",
                "character": SimpleNamespace(display_name="里芙")}
    assert MVPService._unprompted_logistics_fallback("我们去合成广场集合。", greeting).startswith("中午好")
    outfit = {"question_focus": "costume_detail", "style_context": {
        "status": "active", "resolution": "exact", "armor_name": "合成装甲", "costume_name": "合成套装"}}
    assert MVPService._direct_answer_fallback(outfit) == "「合成套装」是「合成装甲」的时装。"
    fact = "合成故事中的约定是明天三点。"
    narrative = {"question_focus": "evidence_answer", "hits": [{"text": "story_summary: " + fact}]}
    assert MVPService._empty_model_output_fallback(narrative) == fact
    assert set(conversation_style.DIRECTION) == {p.display_name for p in MVP_CHARACTERS}
    answers = [MVPService._casual_check_in_fallback({**greeting, "character": person}) for person in MVP_CHARACTERS]
    assert len(set(answers)) == len(answers)
    assert sum(text.endswith("？") for text in answers) <= 2


def test_live_answers_keep_the_verified_detail_without_inventing_a_location_or_recent_action():
    scene = {"status": "active", "subject_role": "self"}
    context = {"live_scene": scene, "question_focus": "location"}
    assert "基地" not in MVPService._empty_model_output_fallback(context)
    scene["location"] = "合成地点"
    assert MVPService._empty_model_output_fallback(context) == "我在合成地点。"
    scene["activity"] = "正在整理资料"
    assert MVPService._empty_model_output_fallback(context) == "我在合成地点，正在整理资料。"
    context["question_focus"] = "current_activity"
    assert MVPService._empty_model_output_fallback(context) == "我正在整理资料。"
    scene["activity"] = "刚完成例行检查"
    assert MVPService._empty_model_output_fallback(context) == "我刚完成例行检查。"


@pytest.mark.parametrize("message", ["今天吃什么？", "你吃了什么？", "喝水了吗？", "想喝点什么？"])
def test_daily_meals_are_on_topic_without_promising_to_go_together(message):
    options = set()
    for turns in range(3):
        context = {"question_focus": "food_or_drink", "user_message": message,
                   "session_context": {"turns": [{} for _ in range(turns)]},
                   "local_now": datetime(2026, 10, 25, 13, tzinfo=ZoneInfo("Asia/Hong_Kong"))}
        line = MVPService._direct_answer_fallback(context)
        blocks = [{"type": "speech", "text": line}]
        assert MVPService._direct_answer_focus_violations(line, context, blocks, message) == []
        assert MVPService._unsupported_current_food_claims(line, context, blocks) == []
        assert not PublicChatService._joint_move_is_accepted(line)
        assert "我陪你" not in line
        options.add(line)
    assert len(options) == 3
