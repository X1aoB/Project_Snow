"""The client selects an entry or one character. It cannot name a player or supply a generation context."""
from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, StrictBool, model_validator

from ..mvp_policy import MVP_CHARACTER_BY_ID
from ..public_contracts import ReasoningEffort, StrictModel

Identifier = Annotated[str, Field(pattern=r"^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$")]
_PROSE = r"^[^\x00-\x08\x0b\x0c\x0e-\x1f\x7f]+$"
CommentText = Annotated[str, Field(min_length=1, max_length=400, pattern=_PROSE)]


class Page(StrictModel):
    before: int | None = Field(default=None, strict=True, ge=1, le=2**53 - 1)
    limit: int = Field(default=20, strict=True, ge=1, le=30)


class Timeline(Page):
    recent_comments: StrictBool = False
    favorites_only: StrictBool = False
    legacy_only: StrictBool = False

    @model_validator(mode="after")
    def check_list(self):
        if self.favorites_only and self.legacy_only:
            raise ValueError("choose one Heim list")
        return self


class Detail(StrictModel):
    post_id: Identifier


class Target(Detail):
    comment_id: Identifier | None = None


class Like(Target):
    liked: StrictBool


class Favorite(Detail):
    favorite: StrictBool


class Receipt(StrictModel):
    request_id: Identifier


class Post(Receipt):
    text: str = Field(min_length=1, max_length=1000, pattern=_PROSE)


class Comment(Receipt):
    post_id: Identifier
    reply_to: Identifier | None = None
    text: CommentText


class Read(StrictModel):
    notification_ids: list[Identifier] = Field(min_length=1, max_length=100)


class Generate(Receipt):
    character_id: str = Field(min_length=12, max_length=32)
    post_id: Identifier | None = None
    reply_to: Identifier | None = None
    provider: str = Field(min_length=1, max_length=24)
    model: str = Field(min_length=1, max_length=200, pattern=r"^[^\x00-\x1f\x7f]+$")
    credential: str = Field(min_length=20, max_length=8192, repr=False)
    reasoning_effort: ReasoningEffort | None = None
    accepted_cost_notice: StrictBool
    notice_version: str = Field(min_length=1, max_length=32)

    @model_validator(mode="after")
    def check_target(self):
        if self.character_id not in MVP_CHARACTER_BY_ID or (self.reply_to and not self.post_id):
            raise ValueError("invalid invitation")
        return self


class Contribution(StrictModel):
    """Even a provider may supply only one piece of prose and an optional reaction to the chosen entry."""
    text: CommentText
    like: StrictBool | None = None


class Empty(StrictModel):
    pass


class Clock(StrictModel):
    city: str = Field(default="", max_length=32)
    offset: int = Field(strict=True, ge=-720, le=840)
    quiet_start: int = Field(strict=True, ge=0, le=1439)
    quiet_end: int = Field(strict=True, ge=0, le=1439)


class Line(StrictModel):
    provider: str = Field(min_length=1, max_length=24)
    model: str = Field(min_length=1, max_length=200, pattern=r"^[^\x00-\x1f\x7f]+$")
    credential: str = Field(min_length=20, max_length=8192, repr=False)
    reasoning_effort: ReasoningEffort | None = None


class Budget(StrictModel):
    tier: Literal["economy", "standard", "active"]
    nonce: str = Field(min_length=1, max_length=1024, repr=False)
    accepted_cost_notice: StrictBool = False


class AutoConsent(Line, Clock):
    nonce: str = Field(min_length=1, max_length=1024)
    notice_version: str = Field(min_length=1, max_length=32)
    accepted_cost_notice: StrictBool
    background: StrictBool
