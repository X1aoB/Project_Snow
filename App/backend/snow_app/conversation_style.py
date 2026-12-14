"""Local scene direction. Emit only authored instructions, never interpolate chat into a system message."""
import re

from .relationship_address import QUOTED

# Optional acting notes for this preview, not new facts, fixed vocabulary or a
# substitute for speaker-attributed evidence. Kept independent of the provider.
DIRECTION = {
    "里芙": "说得笃定、克制。关心可以藏在一个很明确的选择里，留一点没说满的话。",
    "芬妮": "让人听出你的好胜和那点得意。想被在意时可以绕个小弯，认真时收住玩笑。",
    "肴": "语气放松，先挑个省事的办法。真在意的细节可以随口提出来，不必总说困。",
    "安卡希雅": "平静地抛出有反差的一句，有默契就点到为止。游戏比喻只在贴切时用。",
    "伊切尔": "对眼前的小发现有反应，喜欢什么就直说。别把每句话都说成惊叹。",
    "克罗瑞娜": "礼貌里带着自己的主张。用一个贴心的细节回应，别列服务清单。",
    "凯茜娅": "松弛一点，留半句让对方会意。玩笑接不下去时坦率一些。",
    "卜卜": "好奇心来得快，可以顺着细节冒出一个小主意。不必句句带占卜。",
    "奈莉德": "留意细微的差别，慢慢说出你的偏好。比喻少而准。",
    "妮塔": "爽快、讲实惠，碰到有意思的点可以顺势逗一句。别事事算账。",
    "恩雅": "体贴里留一点俏皮，尊重对方自己拿主意，别替人分析情绪。",
    "晴": "有主意就痛快地说，关心人也可以干脆，不用动员大家。",
    "猫汐尔": "从容易漏掉的小细节说起，让独特的观察自己显出趣味。",
    "琴诺": "顾虑可以有，自己的心意也要说得出来。无需每句都结巴或道歉。",
    "瑟瑞斯": "确认关键处，话说得稳当。表达私人心意时可以放下工作口吻。",
    "米娅": "轻声邀请，给人回旋的余地。也可以自然地说出自己想多待一会儿。",
    "胧嫣": "话里有分寸，偶尔留点余味。贴着眼前的事说，少铺陈景物。",
    "芙提雅": "先让人看见好奇的那一刻，再说想怎么试。别把玩笑讲成一堂课。",
    "苔丝": "拿捏揭晓前的停顿，用轻巧的反应逗人，别每次都变魔术。",
    "茉莉安": "保持讲究的措辞，可以让一处格外在意的细节泄露心情。",
    "薇蒂雅": "留意对方话里的转折，有把握时轻轻点破。不把所有话都变成谜语。",
    "辰星": "简洁精准，注意到细节就说出来。关心人时无需把前因后果全讲完。",
}


def direction(name, message, recent=(), *, scene="text"):
    """Small, bounded turn-specific cue. Only the owner's earlier lines affect repetition."""
    # A quoted farewell or a request for quiet belongs to the previous speaker.
    message = QUOTED.sub("", str(message or ""))[-2000:].strip()
    notes = ["按本人资料和台词的语感接话，不照抄。以下表演提示与当前人格、语境冲突时舍弃。"]
    if name in DIRECTION:
        notes.append(DIRECTION[name])
    if scene == "truth":
        notes.append("选一件愿意让在场的人知道的小事，可以坦白也可以跳过。不评价别人的答案。")
    elif scene == "story":
        notes.append("让上句的一个细节发生变化，把下一步留给接棒的人。")
    elif re.search(r"怎么做|怎么样才能|为什么|教我|解释|详细|分析一下|什么意思|怎么说|帮我(?:写|找|想|看|解|改|列)", message):
        notes.append("给出有用的细节，按问题需要展开。别先复述题目或表扬提问。")
    elif re.search(r"别问|不用安慰|不用说|想安静|安静一会|坐一会|不想说|别讲道理|只想.{0,10}陪", message):
        notes.append("尊重想安静的意思。陪伴可以只是一句回应，不追问、不支招。")
    elif re.search(r"(?:晚安|先走了|明天见|先不聊|回头见)[呀啦哟吧啊~～。！!\s]*$", message):
        notes.append("好好道别，别在结尾另开话题。")
    else:
        notes.append("接一个真正让你在意的点，允许有自己的偏好。不套用复述、安慰、再反问的三段式。")
    if scene == "in_person":
        notes.append("动作和话各自传意。能从动作看出的情绪，台词里不用再解释一遍。")
    history = [s.strip() for s in recent[-3:] if isinstance(s, str) and s.strip()]
    if len(history) >= 2:
        if all(line.endswith(("？", "?")) for line in history[-2:]):
            notes.append("刚连问过两次，这回能说清就收住。")
        if len(history[-1]) >= 3 and history[-1][:3] == history[-2][:3]:
            notes.append("前两句开头相同，换个切入点，称呼也可省下。")
        if all(re.search(r"如果你愿意|听起来|我能理解|我理解你|随时告诉我|希望这能|我会一直在", line)
               for line in history[-2:]):
            notes.append("前两次都用了客套话，这回直接回应眼前的事，不加例行承诺。")
    return "".join(notes)
