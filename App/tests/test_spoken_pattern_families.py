"""Synthetic neighboring forms and literal controls for later-turn style cues."""
import pytest

from backend.snow_app import conversation_style as style


@pytest.mark.parametrize("cue, lines", [
    ("表过态", ["这话我留着。", "你这句话，我记着。", "我把这句话收下了。", "那份心意我收下了。"]),
    ("接话", ["这句话接得漂亮。", "你这句接得真漂亮！", "没接你那句。", "我没接住你的话茬。",
            "没接你的梗。", "我没有接上你的下半句。"]),
    ("比较", ["比之前的都重。", "比之前的都轻。", "比之前的都弱。", "声音没抖，但比刚才稳。", "比刚才平。",
            "那句话比刚才更轻了。", "她的声音没有颤，却比之前更稳了点。"]),
    ("意思", ["这话是她告诉你的还是你自己想明白的？", "这句话是别人告诉你的，还是你自己想通的？",
            "问别人还是问自己？", "你是在问我，还是在问你自己？", "你什么心思都写着脸上。",
            "你那点心思全写在脸上了。", "你的心事全写在脸上。"]),
    ("表过态", ["我认。", "你自己掂量。", "睡吧，我守着。", "行，我认。", "你去，我跟。"]),
])
def test_complete_forms_choose_one_authored_cue_without_editing(cue, lines):
    for line in lines:
        result = style.repetition_hint([line])
        assert cue in result and line not in result
        repeated = style.repetition_hint([line] * 3)
        assert repeated.count(result) == 1 and len(repeated) <= 95
        assert style.repetition_hint([f"她念了「{line}」"]) == ""
        blocks = [{"type": "speech", "text": line}]
        assert style.concise_blocks(blocks, "你呢") is blocks


@pytest.mark.parametrize("first, second, cue", [
    ("我记下了。", "这个账我记住了。", "表过态"),
    ("这笔账我记着。", "我记住了。", "表过态"),
    ("没接住。", "没接上。", "接话"),
    ("我认了。", "认得实。", "表过态"),
    ("认下来。", "认得实。", "表过态"),
    ("不催。", "我不催。", "表过态"),
    ("我跟。", "我跟。", "表过态"),
    ("我记住了。", "记下了。", "表过态"),
    ("不催。", "不催。", "表过态"),
    ("这话我留着。", "我记下了。", "表过态"),
    ("我没接住你那句话。", "没接住。", "接话"),
    ("你去，我跟。", "我跟。", "表过态"),
])
def test_adjacent_related_forms_can_differ(first, second, cue):
    result = style.repetition_hint([first, second])
    assert cue in result and result.count("。") == 1
    assert style.recent_hint([{"assistant": first}, {"assistant": second}]) == result


@pytest.mark.parametrize("line", [
    "我记下了。", "这笔账我记着。", "我跟。", "没接住。", "认下来。", "认得实。", "不催。",
    "我跟你去小卖部。", "我认得实验室那个人。", "我没接你的电话。", "没接你的包裹。", "没接住你的球。",
    "这个账我记住了，下周给财务。", "这话我留着当台词。", "这句话我记下了，回去写进报告。",
    "这句话我记在纸上了。", "你这句话我记着呢，明早九点碰头。", "这箱比刚才重了0.25公斤。",
    "袋子比之前更轻。", "灯光比刚才平。", "钢梁比上一回稳。", "这道题比以前的都难。",
    "这支麦克风的声音没变，但接触不良。", "声音没抖，但我没答应。", "你自己掂量一下这包米。",
    "我不拦你，但我不答应。", "我认了，但我拒绝替你签字。", "我认得这条路。", "睡吧，我守着，十点换岗。",
    "你去，我跟着看地图。", "值班室睡吧，我守着灯。", "这句我不接，换个题吧。", "“这话我留着。”",
    "「声音没抖，却比刚才稳。」", "“没接住。", "问别人还是问自己做的记录？", "这句话接得漂亮，下一幕该你了。",
    "她在问别人还是问自己。", "你在脸上写着两行字。", "我记下了门牌号，明天去。",
])
def test_ambiguous_or_grounded_utterances_do_not_select_a_cue(line):
    assert style.repetition_hint([line]) == ""


@pytest.mark.parametrize("turns", [
    ["我记下了。", "我跟。"],
    ["没接住。", "先看球。", "没接住。"],
    ["我记下了。", "“换个说法。”", "记住了。"],
    ["我认得她。", "这条路我走过。"],
    ["放下扳手，我跟过去。", "前门还锁着，没接住他的钥匙。"],
    ["我跟。", "跟上。"],  # The latter can be an order to someone else.
    ["我记下了门牌号。", "我记下了约定时间。"],
    ["今天八点换岗。", "今天八点值班。"],
    ["这只箱子比之前的都重。", "那只箱子也比之前的都重。"],
    ["没接你的电话。", "没接你的快递。"],
    ["我跟着队长进了屋。", "我跟着队长上了楼。"],
    ["不催。", "不催。", "我得按时换班。"],
    ["我拒绝签收。", "我拒绝背书。"],
    ["她把球抛给我。", "没接住。", "我没接住。"],
    ["这是接力赛，别掉队。", "我跟。", "我跟着。"],
    ["都来称重。", "比刚才重。"],
    ["我们约定了换岗的时间。", "睡吧，我守着。"],
    ["门牌号给你了。", "我记下了。", "我记下了。"],
    ["这话我记住了。明天我会来值班。"],
    ["我记下了，门牌是甲。", "我记下了，门牌是乙。"],
    ["她说：“别忘了。”", "她说：“记住了。”"],
    ["我拒绝，今天不行。", "我拒绝，明天也不行。"],
    ["这箱再称一下。", "比之前的都重。"],
    ["她让我记录时间。", "这句话我记下了。"],
    ["我去守夜。", "睡吧我守着。"],
    ["这句话我记着。早上八点会合。"],
    ["这句话我记下了。九点来接你。"],
    ["这话我留着。后来她朝我招手。"],
    ["这话我留着。我把地图摊开了。"],
    ["她把球传给我。", "没接住。", "没接住。"],
])
def test_continuing_a_scene_and_changing_subject_are_not_repetition(turns):
    assert style.repetition_hint(turns) == ""


@pytest.mark.parametrize("gap", [None, {}, "", "“这是台词。”", "「未完", "长" * 2001, "不催。"])
def test_missing_or_interrupted_turn_cannot_bridge_two_short_replies(gap):
    line = "我记下了。"
    assert style.repetition_hint([line, gap, line]) == ""
    assert style.recent_hint([{"assistant": line}, gap, {"assistant": line}]) == ""
    assert style.recent_hint([{"user": line}, {"assistant": line}]) == ""
    assert style.repetition_hint([line + line]) == ""


def test_quoted_context_cannot_supply_an_object_or_replace_question_detection():
    assert "表过态" in style.repetition_hint(["「现在记账。」", "我记着。", "我记下了。"])
    cue = style.repetition_hint(["她说什么？", "问别人还是问自己？"])
    assert "连问" in cue and "意思" in cue
