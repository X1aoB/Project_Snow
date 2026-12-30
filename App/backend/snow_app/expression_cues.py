"""Context for the existing performance choice. Never infer a face from a keyword."""
from .public_media import EXPRESSION_STATES


def expression_direction(recent=()) -> str:
    # Even internal callers can be carrying old, unsanitized history. Only known
    # enum values may reach the instruction, never imported text or model prose.
    cues = [v for v in recent if isinstance(v, str) and v in EXPRESSION_STATES][-3:]
    previous = "刚才的表情（由早到晚）为 " + " → ".join(cues) + "。" if cues else ""
    return (
        previous + "看这一句给本人带来的情绪变化，按她一贯的分寸选最后停留的神态。"
        "动作只是一瞬，动作结束时留在脸上的神态仍要单独判断。"
        "比如受惊后发现是玩笑，可以从惊讶转成 amused，仍在担心则用 concerned。"
        "心情延续时可以保持，话题或情绪转折时重新判断，别固定沿用上一张脸，也不用轮流换。"
        "例如被说中心事、想藏起羞意可以用 embarrassed，故意逗人可以用 teasing，"
        "确实放下担忧才用 relieved。普通闲谈可以自然回到 neutral。"
        "结合语境和角色性格判断，别按字面套表情，也不必把表情写进台词。"
    )


def recent_expressions(turns, channel):
    if channel != "in_person":
        return []
    out = []
    for turn in reversed(turns[-3:]):
        value = turn.get("expression_state")
        if turn.get("communication_channel") != channel or not isinstance(value, str) or value not in EXPRESSION_STATES:
            break
        out.append(value)
    return out[::-1]
