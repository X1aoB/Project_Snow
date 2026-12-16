"""Visual labels for verified images and a small, contextual reaction shortlist.

The digest indexes a single inspected image, never a display name or an upload.
A new or replaced image keeps the source package's own labels until reviewed.
"""
from __future__ import annotations

from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
import re


@lru_cache(maxsize=1)
def visual_labels() -> dict[str, str]:
    return json.loads(Path(__file__).with_name("sticker_vision.json").read_text(encoding="utf-8"))


def labelled(item: dict) -> dict:
    label = visual_labels().get(item.get("sha256"))
    if not label:
        return item
    caption, *tags = label.split()
    original = item.get("caption") or ""
    # Keep searchable armour and character names without a second line in the button.
    extra = original.partition("\n")[2].strip().replace("凯西娅", "凯茜娅")
    if extra:
        tags += re.split("[·・]", extra) + [extra]
    old = [tag for tag in item.get("emotion_tags", []) if tag != "neutral"]
    if {"开心", "俏皮", "调皮", "大笑", "得意", "调侃", "卖萌"}.intersection(tags):
        old.append("playful")
    if {"庆祝", "新年", "祝福", "恭喜"}.intersection(tags):
        old.append("celebration")
    return {**item, "source_caption": original, "caption": caption,
            "emotion_tags": list(dict.fromkeys([*tags, *old, "emotion"]))}


# Terms describe what the image should convey in reply. A short verbal cue
# (e.g. "我失败了") need not be the literal caption printed on a sticker.
_REACTIONS = (
    ("晚安|睡了|好困|睡觉|早点睡|做个好梦", "晚安 睡觉 困倦"),
    ("早安|早上好|起床", "早安 起床 打招呼"),
    ("你好|在吗|在不在|好久不见", "打招呼 问候 挥手"),
    ("回头见|再见|拜拜|先走了", "告别 再见 挥手"),
    ("厉害|好棒|干得好|赞|谢谢|辛苦啦", "点赞 表扬 认可 感动"),
    ("恭喜|庆祝|成了|成功|通过了|赢了|太好了|太棒", "庆祝 开心 欢呼 祝福"),
    ("好难|失败|好累|难过|想哭|抱抱|不开心|不高兴|委屈", "安慰 拥抱 陪伴 鼓励 摸头"),
    ("加油|坚持|努力", "加油 鼓励 欢呼"),
    ("哈哈|笑死|好笑|逗你|开玩笑", "大笑 偷笑 俏皮 调侃"),
    ("爱你|喜欢你|亲亲|想你|好可爱", "心动 亲吻 爱心 害羞"),
    ("怎么回事|什么情况|真的吗|真的假的", "惊讶 问号 疑惑"),
    ("好饿|吃饭|开饭|吃什么", "吃饭 期待 甜品"),
    ("加班|下班|摸鱼|开工|上班", "上班 下班 摸鱼 电脑"),
)
_CUES = tuple((re.compile(pattern), set(tags.split())) for pattern, tags in _REACTIONS)
_DECLINE = re.compile(r"(?:不[用要想]?|别|禁止|拒绝).{0,5}(?:表情|贴图|贴纸)|只(?:发|用)文字")
_SERIOUS = re.compile(r"去世|葬礼|重病|急救|自杀|自残|严肃点|认真回答|别开玩笑")


def declined(message: str, explicit: bool) -> bool:
    return bool(_DECLINE.search(message) or (not explicit and _SERIOUS.search(message)))


def shortlist(items, character_id: str, message: str, digest: bytes, recent: set[str], explicit: bool):
    """One shared catalogue; a skin on an image never determines who is speaking."""
    cue = next((tags for pattern, tags in _CUES if pattern.search(message)), set())
    ranked = []
    for item in items:
        asset = item.get("asset_id")
        if not asset:
            continue
        tags = [str(tag) for tag in item.get("emotion_tags") or () if not str(tag).isascii()]
        title = str(item.get("caption") or "")
        exact = max((len(tag) for tag in (title, *tags) if len(tag) >= 2 and tag in message), default=0)
        score = min(2, len(cue.intersection(tags))) * 4 + min(exact, 8) * (4 if explicit else 1)
        # A soft tie-break favours her own stickers while leaving room for other sets.
        jitter = sha256(digest + asset.encode()).digest()[:4]
        score += int.from_bytes(jitter, "big") / 2**32
        if character_id in (item.get("character_ids") or []):
            score += .2
        ranked.append((asset in recent, -score, asset, item))
    ranked.sort(key=lambda row: row[:3])
    fresh = [item for used, _, _, item in ranked if not used]
    return (fresh or [row[3] for row in ranked])[:4]
