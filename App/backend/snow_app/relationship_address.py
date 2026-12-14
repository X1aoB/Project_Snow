"""The public profile controls vocatives. Never substitute the login name."""
from __future__ import annotations

from functools import lru_cache
import re

from .public_knowledge import PublicKnowledge


@lru_cache(maxsize=1)
def addresses():
    return PublicKnowledge().preferred_addresses()


QUOTED = re.compile(r'“[^”]*”|「[^」]*」|『[^』]*』|"[^"]*"|《[^》]*》|‘[^’]*’')
_VOCATIVE = re.compile(
    r"(?P<before>^|[。！？!?；;，,、：:\s~～……—]|早上好|晚上好|早安|晚安|你好|欢迎回来|辛苦了|谢谢你|谢谢|想你了|喂|嗨)"
    r"分析员(?=[，,、：:。！？!?；;\s~～…—呀啊呢哦哟喂嘛啦]|你(?:好|也|要|在|能|先|想|今天|怎么|别|还)|$)")
_ROLE = re.compile(r"(?:担任|任职|所谓|那位|有位|称为|叫作|职位|称呼|原话|原文|名叫|身份|岗位|作为|身为|提到)[，,：:\s]*$")


def direct_address(text: str, preferred: str) -> str:
    if not preferred or preferred == "分析员" or "分析员" not in text:
        return text
    spans = [m.span() for m in QUOTED.finditer(text)]

    def replace(match):
        start = match.end()-3
        if any(a <= start < b for a, b in spans) or _ROLE.search(text[:start]):
            return match[0]
        if re.match(r"^[，,、\s]*(?:这个(?:职务|身份|称呼|词)|是指|负责|需要负责|和其他|以及|指的是|通常|这一职务)", text[match.end():]):
            return match[0]
        return match["before"]+preferred

    return _VOCATIVE.sub(replace, text)


def spoken_block(cid, text):
    return direct_address(text, addresses().get(cid, ""))
