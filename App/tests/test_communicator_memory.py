"""Group observations remain with the signed owner and the audience that witnessed them."""
from datetime import datetime
from types import SimpleNamespace
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest

from backend.snow_app.dialogue_history import sign_link, speaker_links
from backend.snow_app.group_memory import attach_group_memories, prepare_group_memories, private_echo
from backend.snow_app.mvp_policy import MVP_CHARACTERS
from backend.snow_app.session_context import verify_session_memory


def test_witness_receipts_link_speakers_owners_and_attendance():
    settings = SimpleNamespace(group_features=("shared_memory",), session_memory_v2=True,
                               state_hmac_key=b"S" * 32, state_key_id="test", state_hmac_previous_key=None)
    a, b, absent = [c for c in MVP_CHARACTERS if c.selector_enabled][:3]
    data = dict(request_id=str(uuid4()), group_id=str(uuid4()), members=[c.character_id for c in (a,b,absent)],
                participants=[a.character_id,b.character_id], communication_channel="in_person",
                content_blocks=[{"type":"action","text":"展示合成的卡片"}])
    result = {"utterances":[{"character_id":a.character_id,
                             "content_blocks":[{"type":"speech","text":"我答应整理卡片。"}]}]}
    attach_group_memories(settings, "browser-a", data, result)
    receipts = result["member_memories"]
    assert set(receipts) == {a.character_id,b.character_id}
    b_memory = [r["memory"] for r in receipts[b.character_id]]
    assert any(a.display_name + "说：我答应整理卡片。" in m["value"] for m in b_memory)
    assert not any(m["kind"] == "assistant_commitment" for m in b_memory)
    assert any(r["memory"]["kind"] == "assistant_commitment" for r in receipts[a.character_id])
    data["memories"] = receipts
    common = prepare_group_memories(settings, "browser-a", data)
    assert common[b.character_id] == [
        {"kind": m["kind"], "value": m["value"], "source": "group"} for m in b_memory
    ]
    own = receipts[b.character_id][0]
    assert verify_session_memory(settings, own["proof"], subject_hash="browser-a", character_id=b.character_id).value == b_memory[0]["value"]
    assert not any(prepare_group_memories(settings,"browser-b",data).values())
    forged = {**data, "memories":{b.character_id:receipts[a.character_id]}}
    assert not prepare_group_memories(settings,"browser-a",forged)[b.character_id]
    # The audience is a set. Reordering the same witnesses preserves the receipt,
    # but a different audience, room or channel is not permission to repeat it.
    reordered = {**data, "participants":list(reversed(data["participants"]))}
    assert prepare_group_memories(settings,"browser-a",reordered) == common
    assert not private_echo(settings,"browser-a",reordered,b.character_id,b_memory[0]["value"])
    for altered in ({"participants":data["members"]}, {"participants":[absent.character_id,b.character_id]},
                    {"group_id":str(uuid4())}, {"communication_channel":"text"}):
        later = {**data, **altered}
        assert prepare_group_memories(settings,"browser-a",later)[b.character_id] == []
        assert private_echo(settings,"browser-a",later,b.character_id,b_memory[0]["value"])
    departed = {**data, "participants":[a.character_id,absent.character_id]}
    assert b.character_id not in prepare_group_memories(settings,"browser-a",departed)
    del data["memories"][b.character_id]
    assert b.character_id not in prepare_group_memories(settings,"browser-a",data)

def test_explicit_private_preference_is_checked_without_sharing_the_fact():
    from backend.snow_app.group_memory import _private_user_preference_conflict
    memory = SimpleNamespace(kind="user_statement", value="我不喜欢苦咖啡。")
    assert _private_user_preference_conflict(memory,"分析员喜欢苦咖啡。")
    assert not _private_user_preference_conflict(memory,"我喜欢苦咖啡。")
    assert not _private_user_preference_conflict(memory,"你喜欢安静的地方。")


def test_only_signed_shared_events_and_promises_travel_from_single_chat():
    from backend.snow_app.public_contracts import SessionMemory
    from backend.snow_app.session_context import sign_session_memory
    settings = SimpleNamespace(group_features=("shared_memory",), session_memory_v2=True,
                               state_hmac_key=b"S" * 32, state_key_id="test", state_hmac_previous_key=None)
    a, b = [c.character_id for c in MVP_CHARACTERS[:2]]
    data = dict(group_id=str(uuid4()), members=[a,b], communication_channel="text", memories={})
    def receipt(owner, kind, value):
        m = SessionMemory(memory_id=uuid4().hex, segment_id=uuid4(), source_request_id=uuid4(), kind=kind, value=value)
        return {"memory": m.model_dump(mode="json"),
                "proof": sign_session_memory(settings, m, subject_hash="ctx", character_id=owner)}
    a_rows = [receipt(a, "shared_scene_event", "一起去过观景台看雨。"),
              receipt(a, "assistant_commitment", "我答应下周整理手账。"),
              receipt(a, "user_statement", "下周末和你约会。"),
              receipt(a, "user_statement", "我的手机号是139-0000-4782。"),
              receipt(a, "communicator_topic", "聊到你喜欢薄荷烤梨"),
              receipt(a, "user_statement", "我喜欢咖啡。"),
              receipt(a, "user_statement", "我叫小明。")]
    b_rows = [receipt(b, "shared_scene_event", "一起去了资料室。")]
    data["memories"] = {a: a_rows, b: [*b_rows, a_rows[0]]}
    # A signature proves who owns this memory, not that the room heard it.
    def verified(owner, rows):
        return [verify_session_memory(settings, row["proof"], subject_hash="ctx", character_id=owner)
                for row in rows]
    assert [(m.kind, m.value) for m in verified(a, a_rows[:2])] == [
        ("shared_scene_event", "一起去过观景台看雨。"), ("assistant_commitment", "我答应下周整理手账。")]
    assert [m.value for m in verified(b, b_rows)] == ["一起去了资料室。"]
    assert prepare_group_memories(settings, "ctx", data) == {a: [], b: []}
    assert private_echo(settings,"ctx",data,a,"一起去过观景台看雨。")
    assert private_echo(settings,"ctx",data,a,"我答应下周整理手账。")
    assert private_echo(settings,"ctx",data,b,"一起去了资料室。")
    assert not private_echo(settings,"ctx",data,b,"一起去过观景台看雨。")
    assert private_echo(settings,"ctx",data,a,"她跟我说过：下周末和你约会。")
    assert private_echo(settings,"ctx",data,a,"分析员的电话是 13900004782。")
    assert not private_echo(settings,"ctx",data,b,"拨 13900004782。")
    assert private_echo(settings,"ctx",data,a,"分析员提到薄荷烤梨。")
    assert private_echo(settings,"ctx",data,a,"分析员很喜欢咖啡。")
    assert private_echo(settings,"ctx",data,a,"分析员的名字是小明。")
    assert not private_echo(settings,"ctx",data,a,"我喜欢咖啡，你呢？")
    assert not private_echo(settings,"ctx",data,b,"分析员很喜欢咖啡。")


@pytest.mark.parametrize("channel, origin, line, activity", [
    ("text", "通讯器", "我准备练琴。", "器乐练习"),
    ("in_person", "面对面", "我准备折纸鹤。", "手工制作"),
], ids=["communicator", "in-person"])
def test_only_the_present_owner_gets_a_limited_continuation(channel, origin, line, activity):
    settings = SimpleNamespace(group_features=("shared_memory",), session_memory_v2=True,
                               state_hmac_key=b"S" * 32, state_key_id="test", state_hmac_previous_key=None)
    a, b, absent = [c.character_id for c in MVP_CHARACTERS[:3]]
    request = SimpleNamespace(character_id=a, segment_id=uuid4(), communication_channel=channel)
    blocks = [{"type":"message" if channel == "text" else "speech", "text":line}]
    link = sign_link(settings, "ctx", request, blocks)
    assert link
    day = datetime.now(ZoneInfo("Asia/Hong_Kong")).date().isoformat()
    room = dict(members=[a,b,absent], participants=[a,b], communication_channel="in_person",
                speaker_links={a:[link], b:[link]}, recent_history=[])
    expected = {a:[{"from":origin, "when":"今天", "activity":activity}]}
    assert speaker_links(settings, "ctx", room, day) == expected
    assert not speaker_links(settings, "another", room, day)
    assert not speaker_links(settings, "ctx", {**room, "participants":[b,absent]}, day)
    # Public progress by the same speaker replaces the hint. Another speaker cannot consume it.
    for speaker in (b, a):
        room["recent_history"] = [{"utterances":[{"speaker":speaker, "content_blocks":blocks}]}]
        assert speaker_links(settings, "ctx", room, day) == (expected if speaker == b else {})


def test_full_text_round_remembers_one_whole_meaningful_promise_from_the_last_speaker():
    settings = SimpleNamespace(group_features=("shared_memory",), session_memory_v2=True,
                               state_hmac_key=b"S" * 32, state_key_id="test", state_hmac_previous_key=None)
    cards = [c for c in MVP_CHARACTERS if c.selector_enabled]
    data = dict(request_id=str(uuid4()), group_id=str(uuid4()), members=[c.character_id for c in cards],
                communication_channel="text", content_blocks=[{"type":"message","text":"大家觉得呢？"}])
    result = {"utterances":[{"character_id":c.character_id,"content_blocks":[
        {"type":"message","text":("我们在合成示例里谈到了这一件很长的事情。") + str(index)}]} for index,c in enumerate(cards)]}
    promise = "我答应把大家今天挑出来的花种按颜色和播种时间分好，并在每个纸袋上写清品种。"
    result["utterances"][-1]["content_blocks"][0]["text"] = promise
    attach_group_memories(settings, "ctx", data, result)
    for owner in data["members"]:
        rows = result["member_memories"][owner]
        assert len(rows) == 1
        assert rows[0]["memory"]["value"] == "群聊中" + cards[-1].display_name + "说：" + promise
        assert rows[0]["memory"]["kind"] == ("assistant_commitment" if owner == cards[-1].character_id else "shared_scene_event")


def test_greetings_questions_plans_and_major_topics_leave_no_transcript():
    s = SimpleNamespace(group_features=("shared_memory",),session_memory_v2=True,state_hmac_key=b"S"*32,
                        state_key_id="test",state_hmac_previous_key=None)
    members = [c.character_id for c in MVP_CHARACTERS[:2]]
    d = dict(request_id=str(uuid4()),group_id=str(uuid4()),members=members,communication_channel="text")
    for question in ("早上好！","今天吃了饭吗？","我准备明天去旅行。","主线里我已经喝了水。"):
        d["content_blocks"]=[{"type":"message","text":question}]
        result={"utterances":[{"character_id":members[0],"content_blocks":[{"type":"message","text":"早上好！"}]}]}
        attach_group_memories(s,"ctx",d,result)
        assert not result.get("member_memories")
    d["content_blocks"]=[{"type":"message","text":"我喜欢白色的栀子花，尤其是雨后刚开放的时候。"}]
    result={"utterances":[{"character_id":members[0],"content_blocks":[{"type":"message","text":"听起来很香。"}]}]}
    attach_group_memories(s,"ctx",d,result)
    for rows in result["member_memories"].values():
        assert len(rows)==1 and rows[0]["memory"]["kind"]=="communicator_topic"


def test_gathering_shared_action_requires_both_present_actions_once_per_person():
    s = SimpleNamespace(group_features=("shared_memory",),session_memory_v2=True,state_hmac_key=b"S"*32,
                        state_key_id="test",state_hmac_previous_key=None)
    a,b,absent = [c.character_id for c in MVP_CHARACTERS[:3]]
    d = dict(request_id=str(uuid4()),group_id=str(uuid4()),members=[a,b,absent],participants=[a,b],
             communication_channel="in_person",content_blocks=[{"type":"action","text":"我端起茶杯喝了一口。"}])
    def rows(action):
        return {"utterances":[{"character_id":a,"content_blocks":[{"type":"action","text":action}]},
                              {"character_id":b,"content_blocks":[{"type":"speech","text":"很好。"}]}]}
    result = rows("我也端起杯子喝了一口茶。")
    attach_group_memories(s,"ctx",d,result)
    assert set(result["member_memories"]) == {a,b}
    for receipts in result["member_memories"].values():
        assert len(receipts)==1 and receipts[0]["memory"]["kind"]=="shared_scene_event"
        assert "我也端起杯子喝了一口茶。" in receipts[0]["memory"]["value"]
    for response in ("我以后想喝杯茶。","我只是站在那里。"):
        result=rows(response)
        attach_group_memories(s,"ctx",d,result)
        assert not result.get("member_memories")


def test_final_prefix_prefers_each_owners_own_promise_over_early_discussion():
    from backend.snow_app.group_delivery import public_result
    s = SimpleNamespace(group_features=("shared_memory",),session_memory_v2=True,state_hmac_key=b"S"*32,
                        state_key_id="test",state_hmac_previous_key=None)
    a,b = [c.character_id for c in MVP_CHARACTERS[:2]]
    d = dict(request_id=str(uuid4()),group_id=str(uuid4()),members=[a,b],communication_channel="text",
             content_blocks=[{"type":"message","text":"我喜欢读科幻小说。"}])
    result={"utterances":[{"character_id":a,"content_blocks":[{"type":"message","text":"你好。"}]}]}
    attach_group_memories(s,"ctx",d,result)
    assert "member_memories" not in public_result({**result,"in_progress":True})
    assert all(rows[0]["memory"]["kind"]=="communicator_topic" for rows in result["member_memories"].values())
    result["utterances"].append({"character_id":b,"content_blocks":[{"type":"message","text":"我承诺以后把书按颜色排列整齐。"}]})
    attach_group_memories(s,"ctx",d,result)
    assert result["member_memories"][b][0]["memory"]["kind"] == "assistant_commitment"
    assert result["member_memories"][a][0]["memory"]["kind"] == "shared_scene_event"
