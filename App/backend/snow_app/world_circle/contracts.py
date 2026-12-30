"""Wire IDs are disjoint from every private UUID, including notification references."""
from __future__ import annotations

import re
import unicodedata
from typing import Annotated, Literal

from pydantic import Field, StrictBool

from ..accounts.routes import problem
from ..content_filter import Filter, compact
from ..public_contracts import StrictModel

PlayerID = Annotated[str, Field(pattern=r"^wp_[0-9a-f]{12}$")]
PostID = Annotated[str, Field(pattern=r"^wo_[0-9a-f]{32}$")]
CommentID = Annotated[str, Field(pattern=r"^wc_[0-9a-f]{32}$")]
NoticeID = Annotated[str, Field(pattern=r"^wn_[0-9a-f]{32}$")]
CaseID = Annotated[str, Field(pattern=r"^wr_[0-9a-f]{32}$")]
RequestID = Annotated[str, Field(pattern=r"^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$")]
_PLAIN = r"^[^\x00-\x08\x0b\x0c\x0e-\x1f\x7f]+$"
ShortText = Annotated[str, Field(min_length=1, max_length=400, pattern=_PLAIN)]


class Page(StrictModel):
    before: int | None = Field(default=None, strict=True, ge=1, le=2**53 - 1)
    limit: int = Field(default=20, strict=True, ge=1, le=30)


class Rules(StrictModel):
    pass


class Accept(StrictModel):
    version: str = Field(min_length=1, max_length=48)
    accepted: StrictBool


class Profile(StrictModel):
    nickname: str = Field(min_length=1, max_length=20)


class Detail(StrictModel):
    post_id: PostID


class Target(Detail):
    comment_id: CommentID | None = None


class Post(StrictModel):
    request_id: RequestID
    text: str = Field(min_length=1, max_length=1000, pattern=_PLAIN)
    title: str | None = Field(default=None, min_length=1, max_length=80,
                              pattern=r"^[^\x00-\x1f\x7f\u2028\u2029]+$")


class Comment(Detail):
    request_id: RequestID
    text: ShortText
    reply_to: CommentID | None = None


class Like(Target):
    liked: StrictBool


class Read(StrictModel):
    notification_ids: list[NoticeID] = Field(min_length=1, max_length=100)


class Block(StrictModel):
    player_id: PlayerID
    blocked: StrictBool


Reason = Literal["spam", "abuse", "privacy", "other", "politics", "sexual", "illegal"]


class Report(Target):
    reason: Reason
    text: ShortText | None = None


class OwnerPage(Page):
    kind: Literal["post", "comment"]


class Mode(StrictModel):
    read_only: StrictBool
    revision: int = Field(strict=True, ge=0, le=2**53 - 1)


class Cleanup(Target):
    reason: Reason
    text: ShortText


class Appeal(StrictModel):
    case_id: CaseID
    text: ShortText


class Queue(Page):
    status: Literal["pending", "dismissed", "removed", "appealing", "upheld", "restored"] | None = None


class ReportPage(StrictModel):
    case_id: CaseID
    offset: int = Field(default=0, strict=True, ge=0, le=2**31 - 1)
    limit: int = Field(default=20, strict=True, ge=1, le=100)


class Decision(StrictModel):
    case_id: CaseID
    action: Literal["dismiss", "remove", "uphold", "restore", "warn", "mute_7d",
                    "mute_30d", "mute_forever", "unmute"]
    text: ShortText
    reason: Reason | None = None


_LINK = re.compile(r"(?:https?[:/]|www\.|data:|javascript:|<[/!]?[a-z]|[a-z0-9-]+\.(?:com|cn|net|org|io)\b)")
_CONTACT = re.compile(r"[\w.+-]+@[\w.-]+\.[a-z]{2,}")
_PRIVATE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)|(?:加我|私聊|扫码)(?:微信|qq)|开盒曝光")
_SPAM = re.compile(r"(?:加我|私聊|扫码)(?:领钱|返现)|刷单返利")
_RESERVED = re.compile(r"(?:官方|管理[员員]|客服|系[统統]通知|^admin$|^moderator$|^wp[0-9a-f]{12}$)")
_LABELS = {"politics": "涉政内容", "sexual": "色情低俗", "illegal": "暴力或违法",
           "spam": "广告或外部链接", "privacy": "个人信息", "abuse": "辱骂或骚扰", "other": "不适宜内容"}


def _reject(category: str):
    if category == "self_harm":
        raise problem("world_support", message=(
            "这条消息没有公开。你不必独自承受。如果你现在可能伤害自己，请立即联系当地急救中心，"
            "请信任的人陪在身边。也可以向医生或心理健康专业人员寻求帮助。"))
    raise problem("world_content_rejected", category=_LABELS[category])


def checked(value: str, words: Filter, *, nickname: bool = False) -> str:
    category = words.category(value)
    if category:
        _reject(category)
    check = unicodedata.normalize("NFKC", value)
    joined = "".join(check.casefold().split())
    plain = compact(check)
    if _CONTACT.search(joined) or _PRIVATE.search(plain):
        _reject("privacy")
    if _LINK.search(joined) or _SPAM.search(plain):
        _reject("spam")
    return plain_text(value, nickname=nickname)


def plain_text(value: str, *, nickname: bool = False) -> str:
    """Wire format and reserved identity checks only. The body is rendered as text."""
    check = unicodedata.normalize("NFKC", value)
    if not check.strip() or any(
        unicodedata.category(c) in {"Cf", "Cc", "Cs"} and c not in "\n\r\t" for c in check
    ):
        _reject("other")
    if nickname:
        plain = compact(check)
        name = " ".join(check.split())
        if not re.fullmatch(r"[\w\-·・. ]{1,20}", name) or not plain or _RESERVED.search(plain):
            raise problem("world_content_rejected", category="昵称格式或冒充身份")
        return name
    return value
