"""Identify explicit story recall questions and rank their textual clues."""

from __future__ import annotations

import os
import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache

STORY_SOURCES = frozenset({"main_story", "affinity_story", "character_story", "random_event", "event_lore"})
QUOTED = re.compile(r'「([^」]{1,300})」|“([^”]{1,300})”|『([^』]{1,300})』|"([^"\n]{1,300})"')
TITLE = re.compile(r"《([^》]{1,100})》")
RECALL = re.compile(
    r"谁.{0,5}说|说.{0,3}谁|说过|那句|这句|台词|哪一?段|哪一?章|"
    r"之后.{0,12}(?:发生|怎样|怎么)|接下来|后来呢|在场|还有谁|当时.{0,6}说|发生在哪|哪天来着"
)
PROTECTED = re.compile(
    r"刚才|刚刚|刚聊|上次.{0,8}(?:聊|说|跟我|跟你|我们)|"
    r"我(?:们|和你).{0,8}(?:聊过|说过|刚|上次)|这次聊天|聊天记录|此刻|现在|今天|"
    r"时装|皮肤|装甲|语音|生日|身高|年龄|全名|后勤|近况|现状|关系|"
    r"(?:别|不要|不想|并非|不是).{0,8}(?:问|提|说|聊|剧情|原作)"
)
PUNCTUATION = re.compile(r"[\W_]+")


def enabled():
    return os.getenv("PUBLIC_STORY_RECALL_RANK_V1", "off").strip().lower() in {"1", "true", "yes", "on"}


def compact(value):
    return PUNCTUATION.sub("", unicodedata.normalize("NFKC", value).casefold())


@lru_cache(maxsize=8192)
def passage_text(value):
    # Cached keys are immutable corpus strings. User messages are never cached.
    return compact(value)


@dataclass(frozen=True)
class Clue:
    phrase: str
    title: str

    def match(self, document):
        if document.get("source_type") not in STORY_SOURCES:
            return 0
        in_title = bool(self.title and self.title in compact(str(document.get("title") or "")))
        body = passage_text(str(document.get("text") or ""))
        if self.phrase in body:
            return 3 if in_title else 2
        # When a markup insertion interrupts the user's quotation, corroborate
        # both ends of a long phrase in order in a short span on the named page.
        if in_title and len(self.phrase) >= 12:
            width = min(9, len(self.phrase) // 2)
            pos = body.find(self.phrase[:width])
            if pos >= 0 and self.phrase[-width:] in body[pos + width : pos + len(self.phrase) + 64]:
                return 1
        return 0


def question_clue(message):
    if not message or len(message) > 4096:
        return None
    mask = TITLE.sub("", QUOTED.sub("", message))
    if PROTECTED.search(mask) or not RECALL.search(mask):
        return None
    found = QUOTED.search(message)
    title = TITLE.search(message)
    if found:
        fragment = next(s for s in found.groups() if s is not None)
    elif title:
        tail = message[title.end() :].strip()
        fragment = re.sub(r"^[中里，,：:\s]*", "", tail)
        fragment = re.split(r"之后|以后|那次|接下来|后来", fragment, maxsplit=1)[0]
        if fragment == tail and not re.search(r"之后|以后|那次|接下来|后来", tail):
            return None
    else:
        found = re.search(r"(?:当时说的|那句台词)[：:\s]*(.{6,150}?)(?:是什么意思|是在哪|谁说)", message)
        if not found:
            return None
        fragment = found[1]
    phrase = compact(fragment)
    if not 5 <= len(phrase) <= 200:
        return None
    return Clue(phrase, compact(title[1]) if title else "")
