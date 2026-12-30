"""Local scene direction. Emit only authored instructions, never interpolate chat into a system message."""
import re

# Static across providers and proxy transports. No dialogue, provider options,
# generated examples or regex tables belong in this instruction.
NATURAL_VOICE = (
    "用自己的口气接上眼前的事，直接说想法。省去客套和空泛表态。"
    "只在有依据时提起记忆和约定。话说完就可以停，不必用问题收尾。"
)
NATURAL_REPLY = NATURAL_VOICE + "话说完整再分块，别拆开引语、时间和列举。"

# These forms only select a cue for a later turn. Match the whole utterance:
# a named object, a measurement or a following condition can change its meaning.
_WORDS = r"(?:你(?:说的)?)?[这那]一?(?:句话?|番话|话)"
_RECEIPT = re.compile(
    rf"(?:(?:{_WORDS}|[这那]一?份心意)[，,]?我|我(?:把)?{_WORDS})"
    r"(?:先|就|算是|可)?(?:收[下到着]|记[下住着]|留着|接[住下着]|不[接收])(?:来)?[了啦吧呢]?"
)
_STANCE = re.compile(
    rf"(?:[行好嗯][，,])?(?:我认了?|我不[拦催]你?|(?:{_WORDS}[，,]?)?稳)"
    r"|你[去走][，,]?我就?跟|你自己(?:掂量|看着办)|你?先?[睡歇]吧[，,]?我(?:在这儿?)?守着"
)
_COMPARE = re.compile(
    rf"(?:{_WORDS}|(?:[你我她他]的?)?(?:声音|语气|尾音)(?:没有?[抖颤变][，,]?(?:但是?|却|可是))?)?"
    r"比起?(?:刚才|之前|方才|上一[回次句]|刚刚)的?[都要还又]?(?:更|稍微|稍稍)?"
    r"[重稳轻沉真实软硬弱平]了?(?:一些|一点|些|点)?"
)
_EXCHANGE = re.compile(
    rf"{_WORDS}[，,]?你?接得[真挺很]?(?:漂亮|好|巧|妙)"
    r"|我?没有?接[住上]?你的?(?:[这那]一?句话?|[上下]半句|话[头茬题]?|(?:[这那]个)?(?:梗|玩笑))"
)
_INFERENCE = re.compile(
    rf"{_WORDS}是?(?:[她他]们?|别人)告诉你的[，,]?还是你自己想(?:明白|通|出来)的"
    r"|你?是?在?问(?:别人|我|她|他)[，,]?还是在?问你?自己"
    r"|你的?(?:(?:什么|那点)?心[思事]|心里想什么)[都全]?写[在着]脸上了?"
)

# An isolated short acknowledgment can be literal. Only link adjacent,
# self-contained replies of the same kind, never two words in one answer.
_SHORT = re.compile(
    r"(?P<note>(?:这[笔个]账[，,]?)?我?记[下住着]了?)"
    r"|(?P<catch>我?没接[住上])|(?P<admit>我认了?|我?认(?:下来|得实)了?)"
    r"|(?P<wait>我?不催你?)|(?P<follow>我[也就]?跟[上着]?)"
)
# A previous turn can supply the missing object of a short answer.
_SCENE = {
    "note": re.compile(r"记账|账单|记录|门牌|约定|时间|拒绝|签字"),
    "compare": re.compile(r"称[重一下]|重量|公斤|千克|箱子|包裹"),
    "catch": re.compile(r"[抛扔]|[传接打投]球|球[飞落传投]"),
    "follow": re.compile(r"接力|带路|跟队|掉队"),
    "stance": re.compile(r"约定|换[岗班]|值班|守夜|签字|拒绝"),
}
_CUES = {
    "stance": "已经表过态，直接说打算或理由。",
    "compare": "已经表过态，没具体依据就别再作比较或评点声音。",
    "catch": "刚评过接话方式，直接回应对方说的事。",
    "inference": "刚猜过对方的意思，这回讲自己的想法。",
}
_COMMITMENT = re.compile(r"记[下住着]|拒绝|不答应|约定|换[岗班]|值班|守夜")
_SERVICE = re.compile(r"很高兴为你|感谢你的(?:提问|分享)|还有什么.{0,8}帮|希望(?:我的)?回答")
_COMFORT = re.compile(
    r"听起来|我(?:完全|很|非常)?能理解|我理解你|如果你愿意|随时告诉我|希望这能|我会一直在|"
    r"对我来说这意味着|我感到非常|感谢你的信任|有任何.{0,8}(?:联系|随时)|"
    r"希望(?:我的)?建议.{0,6}(?:有用|帮助)|你的感受.{0,4}重要|" + _SERVICE.pattern
)
_QUESTION = re.compile(r"[?？][！!？?…~～\s]*")
_TAIL = re.compile(r"(?:你(?:呢|觉得呢|怎么看|说呢|想呢)|好不好|可以吗|怎么样|对吧|是吧)$")
_ENDING = " 。？！!?…～~，,；;.\n\t\r"
_CLAUSE_BREAK = re.compile(r"[。？！!?…～~，,；;\n]+")
_QUOTE_PAIRS = {"“": "”", "‘": "’", "「": "」", "『": "』", "《": "》", "〈": "〉", '"': '"', "'": "'"}
_QUOTE_MARK = re.compile("[" + "".join(_QUOTE_PAIRS) + "".join(_QUOTE_PAIRS.values()) + "]")


def _quote_spans(text):
    """Outermost balanced quotation spans, or None for ambiguous punctuation."""
    spans, stack, start = [], [], 0
    for mark in _QUOTE_MARK.finditer(text):
        i, token = mark.start(), mark[0]
        if (token in {"'", "’"} and 0 < i < len(text) - 1
                and text[i - 1].isascii() and text[i - 1].isalnum()
                and text[i + 1].isascii() and text[i + 1].isalnum()):
            continue
        if stack and token == stack[-1]:
            stack.pop()
            if not stack and len(spans) >= 64:
                return None
            if not stack:
                spans.append((start, i + 1))
        elif token in _QUOTE_PAIRS and len(stack) < 8:
            if not stack:
                start = i
            stack.append(_QUOTE_PAIRS[token])
        else:
            return None
    return None if stack else spans


def _unquoted(text):
    if not text.strip(_ENDING):
        return text.strip()[:8]
    spans = _quote_spans(text)
    if spans is None:
        return ""
    if not spans:
        return text.strip()
    parts, pos = [], 0
    for start, end in spans:
        parts.append(text[pos:start])
        pos = end
    return " ".join([*parts, text[pos:]]).strip()


def _form(turn):
    """Return the family and whether the form stands on its own."""
    if not isinstance(turn, str) or len(turn) > 320 or _QUOTE_MARK.search(turn):
        return None, False
    text = turn.strip(_ENDING)
    if _EXCHANGE.fullmatch(text):
        return "catch", True
    if _INFERENCE.fullmatch(text):
        return "inference", True
    if _COMPARE.fullmatch(text):
        return "compare", True
    if _RECEIPT.fullmatch(text):
        return "note", True
    # A stock opening can precede a personal response in the same block.
    first, stop, rest = text.partition("。")
    if (stop and _RECEIPT.fullmatch(first) and re.match(r"我(?:更|最|还是)?(?:喜欢|想|选|偏爱)", rest)
            and not _KEEP_PROMPT.search(rest) and not _KEEP_ANSWER.search(rest)):
        return "note", True
    short = _SHORT.fullmatch(text)
    if short:
        return short.lastgroup, bool(_STANCE.fullmatch(text))
    if _STANCE.fullmatch(text):
        return ("follow" if text.endswith("跟") else "stance"), True
    return None, False


def _pattern_hint(recent, prior):
    """Use one specific cue, silence a literal fragment, or defer to general cues."""
    family, complete = _form(recent[-1])
    if family is None:
        return None
    context = _SCENE.get(family, _SCENE["stance"])
    if any(context.search(s) for s in prior):
        return ""
    if not complete and (len(recent) < 2 or _form(recent[-2])[0] != family):
        return ""
    return _CUES.get(family, _CUES["stance"])


def repetition_hint(recent):
    """Bounded, speaker-local selection. Never return anything from the input."""
    # Ignore overlong entries instead of mistaking one end of a cut quote for speech.
    lines = []
    for turn in recent[-3:]:
        plain = _unquoted(turn) if isinstance(turn, str) and len(turn) <= 2000 else ""
        lines.append(plain if len(plain) <= 320 else plain[:160] + "\n" + plain[-160:])
    signs = []
    if not lines or not lines[-1]:
        return ""
    cue = _pattern_hint(recent, lines[:-1])
    last = lines[-1]
    questions = _QUESTION.finditer(last)
    if next(questions, None) and next(questions, None):
        signs.append("刚连问了好几句，这回说完就停。")
    if len(lines) >= 2 and lines[-2]:
        a, b = lines[-2:]
        end_a, end_b = a.rstrip(_ENDING), b.rstrip(_ENDING)
        if not signs and all(_QUESTION.search(line[len(end):]) or _TAIL.search(end)
                             for line, end in ((a, end_a), (b, end_b))):
            signs.append("刚连问过两次，这回说完就停。")
        # A repeated subject or a shared comparison inside different clauses
        # can be a necessary part of a continuing scene.
        if cue is None and not any(_QUOTE_MARK.search(s) for s in recent[-2:]):
            first, second = (_CLAUSE_BREAK.split(line) for line in (end_a, end_b))
            if len(first[-1]) >= 4 and first[-1] == second[-1] and not _COMMITMENT.search(first[-1]):
                signs.append("别重复上两次的收尾。")
            if len(first[0]) >= 3 and first[0] == second[0] and not _COMMITMENT.search(first[0]):
                signs.append("前两句开头相同，换个说法。")
    if _SERVICE.search(last) or (len(lines) >= 2 and all(_COMFORT.search(line) for line in lines[-2:])):
        signs.append("省下客套话，讲自己在意的细节。")
    return "".join(signs) + (cue or "")


def recent_hint(turns):
    return repetition_hint([t.get("assistant") if isinstance(t, dict) else None for t in turns[-3:]])


# Remove at most ONE free-standing stock acknowledgment or service formula in an unpublished
# verbal block. Restrict both sides of the edit instead of deleting clauses
# containing suspect words. Refusals, promises, comparisons, names, quotes,
# instructions to remember things and ambiguous continuations are preserved.
_PREFERENCE = (
    r"(?P<answer>我(?:更|还是|倒是|最|比较|倒)?(?:喜欢|想吃|想喝|想听|想试|想看|想去|选|挑|偏爱)"
    r"[\u3400-\u9fff，、]{3,100}[。！!])"
)
_EMPTY_OPENING = re.compile(
    r"(?:(?:这(?:一)?(?:句(?:话)?|话|番话)[，,]?我(?:就|可)?(?:收下|收到|记下|记住)(?:了|啦)|"
    r"我(?:把)?这(?:一)?(?:句(?:话)?|话)(?:收下|记下|记住)了)[。！!]|"
    r"(?:感谢你的提问|很高兴(?:能)?(?:为你解答|回答你的问题))[。！!]|"
    r"(?:关于你(?:提出)?的问题[，,])?我的回答是[：:])\s*" + _PREFERENCE
)
_EMPTY_CLOSING = re.compile(
    _PREFERENCE + r"\s*希望(?:我的|这个)回答(?:能)?(?:对你有所帮助|对你有帮助|帮到你)[。！!]"
)
_KEEP_PROMPT = re.compile(
    r"记|忘|收|存|原文|原话|原句|台词|重复|复述|模仿|改写|翻译|引用|朗读|写|念|口头禅|约定|答应|"
    r"上次|上回|那天|当时|刚才|说过|提过|讲过|答过|"
    r"照说|照读|照着|一字|扮演|演一|客服|客套|格式|开头|结尾|接龙|逐字|保持|保留|加上|"
    r"别|不|没|拒|禁止|保密|边界|守夜|值班|重量|公斤|kg|时间|今天|明天|点钟|分钟|[\d“”「」『』‘’\"'《》]"
)
_KEEP_ANSWER = re.compile(
    r"没|不|别|无|拒|等到|刚才|昨天|今天|明天|[一二三四五六七八九十两]+[时点月日号]|但是|不过|记|收下"
)


def concise_blocks(blocks, message, *, protected=()):
    """Leave block count, order and metadata unchanged, including memory indices."""
    if len(message) > 600 or _KEEP_PROMPT.search(message):
        return blocks
    for i, block in enumerate(blocks):
        if block.get("type") not in {"speech", "message"}:
            continue
        text = block.get("text") or ""
        if len(text) > 150:
            break
        match = _EMPTY_OPENING.fullmatch(text) or _EMPTY_CLOSING.fullmatch(text)
        if not match or _KEEP_ANSWER.search(match["answer"]):
            break
        if any(name in text for name in DIRECTION) or any(term and term in text for term in protected):
            break
        return [*blocks[:i], {**block, "text": match["answer"]}, *blocks[i + 1:]]
    return blocks


def published_prefix(blocks, observer, context):
    """Require the original provider prefix even if two variants would trim alike."""
    published = observer.published_blocks
    original = context.get("_original_spoken_block")
    if published and original:
        if not blocks or blocks[0] != original:
            observer.fail("published_prefix_changed")
        blocks = [published[0], *blocks[1:]]
    observer.ensure_prefix(blocks)
    return blocks


_CLOCK = re.compile(r"(?<!\d)(?:[01]?\d|2[0-3])[:：][0-5]\d(?:[:：][0-5]\d)?(?!\d)")
_KEEP_LAYOUT = re.compile(r"气泡|分行|换行|分段|分条|分开发|逐条|照抄|逐字|原样|格式|代码|排版|诗句")


def _join_run(run):
    """Join only boundaries inside a balanced quote, clock or punctuation run."""
    text = "".join(block["text"] for block in run)
    quotes = _quote_spans(text)
    if quotes is None or any(token in text for token in ("{", "}", "`", "://")):
        return run
    clocks = [m.span() for m in _CLOCK.finditer(text)]
    result = []
    start = offset = 0
    for block in run[:-1]:
        offset += len(block["text"])
        left, right = text[offset - 1], text[offset]
        # Do not accidentally turn two Latin words into one or fuse a pair
        # of unrelated numbers. A complete timestamp supplies its own bounds.
        clock = any(a < offset < b for a, b in clocks)
        quoted = any(a < offset < b for a, b in quotes)
        if quoted and left.isascii() and right.isascii() and left.isalnum() and right.isalnum() and not clock:
            return run
        if (clock or quoted or left in "、，；：" or right in "、，；："
                or left == right == "…" or (right in "。！？" and left not in "。！？")):
            continue
        result.append({"type": block["type"], "text": text[start:offset]})
        start = offset
    result.append({"type": run[-1]["type"], "text": text[start:]})
    return result


def join_fragments(blocks, message, *, published=0):
    """Final display only. Never cross a type, metadata or publication boundary."""
    if (not 0 <= published < len(blocks) - 1 or len(blocks) > 8 or len(message) > 2000
            or _KEEP_LAYOUT.search(message) or sum(len(b.get("text", "")) for b in blocks) > 1200):
        return blocks
    merged = blocks[:published]
    i = published
    while i < len(blocks):
        kind = blocks[i].get("type")
        end = i
        if kind in {"speech", "message"}:
            while (end < len(blocks) and set(blocks[end]) == {"type", "text"}
                   and blocks[end]["type"] == kind and blocks[end]["text"]):
                end += 1
        if end - i > 1:
            merged.extend(_join_run(blocks[i:end]))
            i = end
        else:
            merged.append(blocks[i])
            i += 1
    return merged if len(merged) != len(blocks) else blocks


# Optional acting notes for live and preview dialogue. Never new facts or a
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


# Small greeting fragments for failed generation only. They describe a
# reaction to this greeting, never a location, shared event or agreement.
_HELLO = {
    "里芙": "我在。陪你一会儿。", "芬妮": "哼，算你有眼光，来找我聊天。",
    "肴": "嗯哼，咱俩随便聊聊。", "安卡希雅": "嗯，双人时间。",
    "伊切尔": "嘿嘿，我喜欢你这样叫我。", "克罗瑞娜": "请说吧，我很乐意听。",
    "凯茜娅": "再叫我一声也行哦。", "卜卜": "来啦来啦！",
    "奈莉德": "嗯，我想听你慢慢讲。", "妮塔": "嘿，找我就对了！",
    "恩雅": "见你来打招呼，心情都好了。", "晴": "嗯，咱们聊会儿！",
    "猫汐尔": "嗯，耳朵竖起来了。", "琴诺": "嗯……能聊一会儿，我很高兴。",
    "瑟瑞斯": "有空。说点私事也可以。", "米娅": "我也想跟你多说几句呢。",
    "胧嫣": "难得清谈，随意些就好。", "芙提雅": "到！嘿嘿，答得够快吧。",
    "苔丝": "猜猜我有多高兴？", "茉莉安": "我很乐意奉陪。",
    "薇蒂雅": "这声招呼倒是很合我心意。", "辰星": "嗯，你说，我听着。",
}


def greeting_reply(context, opening):
    recent = {t.get("assistant") for t in (context.get("session_context") or {}).get("turns", [])[-3:]}
    name = getattr(context.get("character"), "display_name", "")
    tone = _HELLO.get(name, "")
    options = (opening + tone, opening, opening + "我在呢。", opening + "聊会儿吧。")
    return next((text for text in options if text not in recent), opening)


# Pick one instruction, even when several subjects are mentioned. An explicit
# request to stop questioning takes precedence over words like "为什么".
_TURN_CUES = (
    (re.compile(r"别(?:再)?(?:追)?问|别讲道理|不(?:用|要|想听|需要)(?:再)?(?:安慰|建议|支招|劝|分析|问|追问|多说)|"
                r"只想.{0,10}陪|(?:让我|想|就|陪我)(?:先)?(?:安静|静静|静一静)|不想(?:多)?(?:说|聊)|"
                r"安静一会|坐一会|不用说|先别说|不说话|沉默一会|^[…。.]+$"),
     "尊重想安静的意思。陪伴可以只是一句回应，不追问、不支招。"),
    (re.compile(r"(?:晚安|先走了|明天见|先不聊|回头见|先睡了)[呀啦哟吧啊~～。！!\s]*$"),
     "好好道别，别在结尾另开话题。"),
    (re.compile(r"我(?:不是这[个种]?意思|不同意|没(?:这么|那么)说|说过了)|别(?:再)?(?:替我|打断|自作主张)|"
                r"你(?:凭什么|误会|弄错|说错)|说好的|没听我|吵架|有分歧|生你的气"),
     "对准分歧说清自己的意思，听进更正。别替对方下结论，也别无端认错。"),
    (re.compile(r"怎么做|怎么样才能|为什么|教我|解释|详细|分析一下|什么意思|怎么说|帮我(?:写|找|想|看|解|改|列)"),
     "给出有用的细节，按问题需要展开。别先复述题目或表扬提问。"),
    (re.compile(r"开(?:个)?玩笑|逗(?:逗)?你|骗你的|说笑|闹着玩|哈哈|冷笑话|接梗|当真了"),
     "顺着玩笑里那个细节接半句，留点余味，不解释笑点。"),
    (re.compile(r"好久(?:不见|没|了)|久违|久别|隔了.{0,8}(?:天|年|周|月|久)|(?:又|终于|我)回来[啦了]|"
                r"很久没|一阵子没|这么久才"),
     "让人听出重逢时的第一反应。别盘问去向或编出上次的事。"),
    (re.compile(r"难过|难受|想哭|委屈|心烦|好累|累坏|有点累|沮丧|失落|失望|搞砸|没考好|没通过|"
                r"有点慌|安慰我|哄哄|很糟|挺糟|好烦|撑不住|睡不着|担心|害怕"),
     "回应让对方不好受的那件事，留点余地。别揣测心情，没求建议就不讲办法。"),
    (re.compile(r"你(?:更|最)?(?:喜欢|想吃|想喝|想听|想试|想看|想去|选|挑)|选哪|挑哪|还是.{1,16}[呀呢吗？?]|更爱|偏爱|口味"),
     "有偏好就先说选什么，想多说时再补个具体缘由。"),
)


def direction(name, message, recent=(), *, scene="text"):
    """Small, bounded turn-specific cue. Only the owner's earlier lines affect repetition."""
    # A quoted farewell or a request for quiet belongs to the previous speaker.
    message = _unquoted(str(message or "")[-2000:])
    # With no name, single-speaker dialogue already carries these static rules.
    notes = ["按本人资料和台词的语感接话，不照抄。以下表演提示与当前人格、语境冲突时舍弃。"] if name else []
    if name in DIRECTION:
        notes.append(DIRECTION[name])
    if scene == "truth":
        notes.append("选一件愿意让在场的人知道的小事，可以坦白也可以跳过。不评价别人的答案。")
    elif scene == "story":
        notes.append("让上句的一个细节发生变化，把下一步留给接棒的人。")
    else:
        notes.append(next((cue for pattern, cue in _TURN_CUES if pattern.search(message)),
                          "接上对方刚说的一个细节，讲自己的反应，别复述整段。"))
    if scene == "in_person":
        notes.append("动作和话各自传意，别为情绪配旁白或反复比较语气。")
    notes.append(repetition_hint(recent))
    return "".join(notes)
