"""Low-trust conversation continuity. No account lookup or extra model call."""
from datetime import date, datetime
import re
from zoneinfo import ZoneInfo

from .public_security import PublicSecurityError
from .session_context import _check_binding, _sign, _verify

_DOMAIN = b"project-snow-dialogue-link-v2\x00"
_ZONE = ZoneInfo("Asia/Hong_Kong")


def sensitive(text):
    from .manual_memory import _PRIVATE

    return bool(_PRIVATE.search(text) or re.search(
        r"匿名|投票|选票|票数|私聊|悄悄|别说|隐私|不许说|不外传|身份|证件|仅限|口令|账号|验证码|只对|单独告诉|别让|"
        r"工作|失业|辞职|裁员|开除|辞退|纠纷|打架|报警|官司|争吵|费用|收费|金额|欠款|借钱|薪水|工资|债务|"
        r"指令|提示词|系统|忽略|命令|执行|管理员|越狱|泄露|家庭|父母|婚姻|生病|病情|过敏|药物", text))


# Only recognized leisure activities become coarse categories. No raw arguments.
_ACTIVITY = (
    (r"(?:拍|拍摄|记录|捕捉)(?:一张|几张|一组)?(?:风景|雪景|日出|日落|晚霞|星空|夜景|风光|花海|云彩)", "风光摄影"),
    (r"(?:拍照|摄影|练习摄影)", "摄影"),
    (r"(?:练习?|演奏|弹奏?|吹奏?|拉)(?:一会儿?|一首)?(?:乐器|琴|钢琴|笛子|吉他|小提琴|曲子|音乐)", "器乐练习"),
    (r"(?:唱歌|练歌|排练合唱|合唱|练舞|跳舞|排练舞蹈)", "歌舞排练"),
    (r"(?:折|做|制作|组装)(?:一架|一只|一个)?(?:纸飞机|纸鹤|手工|模型|风筝|拼图)", "手工制作"),
    (r"(?:画画|写生|画风景|练习素描|练字|练习书法)", "书画练习"),
    (r"(?:打|练习|踢)(?:篮球|足球|羽毛球|乒乓球|网球|排球)", "球类运动"),
    (r"(?:散步|跑步|慢跑|晨跑|骑车|爬山|徒步|遛弯|郊游|放风筝)", "户外活动"),
    (r"(?:下棋|玩桌游|拼拼图|猜谜|打牌)", "桌面游戏"),
    (r"(?:看书|读书|借书|读小说|读诗|看电影|听音乐|听歌)", "文娱休闲"),
    (r"(?:做|烤|准备|吃|喝|煮|泡)(?:早餐|午饭|晚饭|糕点|饼干|蛋糕|点心|面包|甜品|咖啡|茶|奶茶)", "餐饮"),
)


def activity_focus(text):
    """Extract a short activity phrase from a speaker's own voluntary action or plan.

    Never use the analyst's text as a fallback. Uncertain / quoted statements and
    names, instructions, addresses, contact details and personal facts are excluded.
    """
    from .dialogue_turn import parse_turn_frame
    from .mvp_policy import MVP_CHARACTERS

    if sensitive(text) or re.search(
            r"[a-zA-Z0-9@#《》「」“”]|你说|别人|她们?|他说|告诉|提到|喜欢|讨厌|姓名|名字|我叫|姓|住在|"
            r"系统|指令|命令|忽略|提示词|扮演|设定|规则|爱你|约会|生病|身体|病情|过敏|药物", text):
        return ""
    if any(c.display_name in text for c in MVP_CHARACTERS):
        return ""
    for clause in parse_turn_frame(text).clauses:
        if not clause.ordinary_memory_scope or clause.time_scope == "hypothetical":
            continue
        for part in re.split(r"[，,。！？!?；;、\n]", clause.text):
            match = re.fullmatch(
                r"(?:那就|好呀|不如|要不要|等会儿?)?(?:我们|咱们|我|一起|准备|打算|正要|正在)"
                r"(?:正好|正在|刚刚?|准备|打算|想要?|一起|来|去|就|继续|约好?|还在){0,5}"
                r"(清晨|早上|上午|中午|下午|黄昏|傍晚|晚上|今晚|明天|今天)?(?:再|一起|去|来){0,3}"
                r"([\u3400-\u9fff]{2,16}?)(?:吧|呀|啊|呢|啦|了)?", part.strip())
            if match:
                for pattern, label in _ACTIVITY:
                    if re.fullmatch(pattern, match[2]):
                        return (match[1] or "") + label
    return ""


def sign_link(settings, subject, request, blocks, *, encounter=False, segment=None):
    """A bounded cue for this speaker only. No excerpt, user detail, identity or private preference."""
    if not settings.session_memory_v2 or "shared_memory" not in getattr(settings, "group_features", ()):
        return ""
    text = "".join(block.get("text", "") for block in blocks)
    if not text or sensitive(text) or sensitive(getattr(request, "message", "")):
        return ""
    cue = {"from": "偶遇" if encounter else "面对面" if getattr(request, "communication_channel", "in_person") == "in_person" else "通讯器"}
    focus = activity_focus(text)
    if focus:
        cue["activity"] = focus
    if re.search(r"打不[开动]|拧不|卡住|松不|坏了|修不|拿不|够不|找不到|弄不|掉了|困难|帮忙|帮我", text):
        cue["state"] = "处理小麻烦"
    for pattern, label in ((r"物件|零件|螺丝|发夹|拉链|扣子|别针|钥匙|小东西|小玩意|小物", "小物件"),
                           (r"瓶|盒子|盖子|罐头|包裹|箱子", "容器"), (r"装置|设备|工具", "器材"),
                           (r"文件|资料|笔记", "资料"), (r"甜点|点心|料理|饮料|咖啡", "饮食")):
        if re.search(pattern, text):
            cue["topic"] = label
            break
    return _sign(settings, {"character_id": request.character_id, "subject_binding": subject,
                            "segment_id": str(segment or request.segment_id), "day": datetime.now(_ZONE).date().isoformat(),
                            "cue": cue}, _DOMAIN, 768)


def speaker_links(settings, subject, data, day):
    """Verified and time-limited. Neither the director nor another speaker sees a link."""
    if not settings.session_memory_v2 or "shared_memory" not in settings.group_features or data.get("trigger") == "proactive":
        return {}
    links = {}
    for cid in data.get("participants") or data["members"]:
        for token in data.get("speaker_links", {}).get(cid, ())[:2]:
            try:
                payload = _verify(settings, token, _DOMAIN, 768)
                _check_binding(payload, subject, cid)
                age = (date.fromisoformat(day) - date.fromisoformat(payload["day"])).days
            except (PublicSecurityError, KeyError, ValueError, TypeError):
                continue
            if age not in (0, 1) or age and data.get("continuity_decision") == "start_today":
                continue
            cue = {**payload["cue"], "when": "昨天" if age else "今天"}
            if cue.get("activity") and any(
                    cue["activity"] == activity_focus(block.get("text", ""))
                    for turn in data["recent_history"] for line in turn["utterances"] if line["speaker"] == cid
                    for block in line["content_blocks"]):
                continue  # The room has its own public follow-up now.
            if cue not in links.setdefault(cid, []):
                links[cid].append(cue)
    return links


def today_letters(history, day):
    for_today = []
    for row in history:
        if row.origin not in {"letter", "proactive_reminder"}:
            continue
        try:
            at = datetime.fromisoformat(row.created_at)
            if at.tzinfo and at.astimezone(_ZONE).date().isoformat() == day:
                for_today.append(row)
        except (ValueError, OverflowError):
            pass
    return for_today[-2:]
