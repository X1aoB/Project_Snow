"""Opt-in group wire extensions. The frozen v1 snapshots keep their own schema."""
from datetime import datetime
import hashlib
from typing import Annotated, Literal
from uuid import UUID, uuid5
from zoneinfo import ZoneInfo

from pydantic import Field

from .group_contracts import (
    Block, CharacterId, Chat, GroupError, HistoryRound, HistoryUser, HistoryUtterance, Strict, Summary,
)
from .public_contracts import LookId, SessionMemoryCandidate


def site_now():
    return datetime.now(ZoneInfo("Asia/Hong_Kong"))


Continuity = Literal["start_today", "continue_previous", ""] | None


def round_segment(data, now):
    today = now.astimezone(ZoneInfo("Asia/Hong_Kong")).date().isoformat()
    previous = data.get("previous_segment_id")
    segment = (UUID(previous) if previous and data.get("continuity_decision") != "start_today"
               else uuid5(UUID(data["group_id"]), today if data.get("continuity_decision") == "start_today" else "legacy"))
    return {"site_day": today, "segment_id": str(segment)}


def apply_continuity(data, operation, now):
    metadata = round_segment(data, now)
    if data.get("expected_site_day") and data["expected_site_day"] != metadata["site_day"]:
        raise GroupError("group_day_changed", 409)
    if data.get("continuity_decision") == "start_today":
        zone = ZoneInfo("Asia/Hong_Kong")
        data["history_summary"] = ""
        data["recent_history"] = [r for r in data["recent_history"] if
            datetime.fromisoformat(r["user"]["created_at"].replace("Z", "+00:00"))
            .astimezone(zone).date().isoformat() == metadata["site_day"]]
        if operation == "summary" and (not data["recent_history"]
                or data["recent_history"][-1]["round_seq"] != data["target_through_seq"]):
            raise GroupError("invalid_group_summary")
    return metadata


class Sticker(Strict):
    type: Literal["sticker"]
    asset_id: str = Field(min_length=1, max_length=160)
    caption: str = Field(default="", max_length=120)


class UserV2(HistoryUser):
    content_blocks: list[Block | Sticker] = Field(max_length=8)


class UtteranceV2(HistoryUtterance):
    content_blocks: list[Block | Sticker] = Field(min_length=1, max_length=2)


class RoundV2(HistoryRound):
    user: UserV2
    status: Literal["complete", "partial", "stopped"]
    utterances: list[UtteranceV2] = Field(max_length=22)
    trigger: Literal["user", "proactive", "continue"] = "user"


class QuotedLine(Strict):
    character_id: CharacterId | None
    text: str = Field(min_length=1, max_length=200)


class ChatV2(Chat):
    worn_looks: dict[CharacterId, LookId] = Field(default_factory=dict, min_length=1, max_length=22,
                                                exclude_if=lambda value: not value)
    group_name: str | None = Field(default=None, min_length=1, max_length=80, exclude_if=lambda value: value is None)
    speaker_links: dict[CharacterId, Annotated[list[Annotated[str, Field(max_length=768)]],
                                              Field(max_length=2)]] = Field(default_factory=dict, max_length=22, exclude_if=lambda v: not v)
    turn_style: Literal["natural"] | None = None
    continuity_nonce: str | None = Field(default=None, pattern=r"^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$")
    expected_site_day: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    continuity_decision: Continuity = None
    previous_segment_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$")
    members: list[CharacterId] = Field(min_length=2, max_length=22)
    former_members: list[CharacterId] = Field(max_length=22)
    participants: list[CharacterId] | None = Field(default=None, min_length=2, max_length=22)
    mentions: list[CharacterId] = Field(default_factory=list, max_length=22)
    quote: QuotedLine | None = None
    topic: str = Field(default="", max_length=100)
    location: str = Field(default="", max_length=64)
    content_blocks: list[Block | Sticker] = Field(max_length=8)
    recent_history: list[RoundV2] = Field(max_length=12)
    trigger: Literal["user", "proactive", "continue"] = "user"
    memories: dict[CharacterId, Annotated[list[SessionMemoryCandidate], Field(max_length=12)]] = Field(default_factory=dict, max_length=22)


class SummaryV2(Summary):
    continuity_nonce: str | None = Field(default=None, pattern=r"^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$")
    expected_site_day: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    continuity_decision: Continuity = None
    previous_segment_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$")
    members: list[CharacterId] = Field(min_length=2, max_length=22)
    former_members: list[CharacterId] = Field(max_length=22)
    recent_history: list[RoundV2] = Field(min_length=1, max_length=12)


class ChatEnvelopeV2(Strict):
    protocol: Literal["public-group-chat-v2"]
    chat: ChatV2


class SummaryEnvelopeV2(Strict):
    protocol: Literal["public-group-summary-v2"]
    summary: SummaryV2


def priority_speakers(data):
    quote = (data.get("quote") or {}).get("character_id")
    return list(dict.fromkeys(cid for cid in [*data.get("mentions", []), data["mention"], quote] if cid))


def validate_v2(data, operation):
    if data.get("continuity_nonce") is not None:
        name = "\n".join(data.get(k) or "" for k in
                         ("continuity_nonce", "expected_site_day", "continuity_decision", "previous_segment_id"))
        # A UUIDv8 commits this random nonce and the optional day fields. Its
        # legacy wire body can therefore recover exactly this request on rc.05.
        raw = bytearray(hashlib.sha256(name.encode("ascii")).digest()[:16])
        raw[6] = (raw[6] & 0x0f) | 0x80
        raw[8] = (raw[8] & 0x3f) | 0x80
        if str(UUID(bytes=bytes(raw))) != data["request_id"]:
            raise GroupError("invalid_group_snapshot")
    for turn in data["recent_history"]:
        if not turn["utterances"] and turn["status"] != "stopped":
            raise GroupError("invalid_group_history")
        if (turn["communication_channel"] == "in_person" or turn.get("trigger") == "proactive") and len(turn["utterances"]) > 3:
            raise GroupError("invalid_group_history")
        if not turn["user"]["content_blocks"] and turn.get("trigger", "user") == "user":
            raise GroupError("invalid_group_history")
    if operation == "summary":
        return
    if not data["content_blocks"] and data.get("trigger", "user") == "user":
        raise GroupError("invalid_request")
    if data.get("trigger") == "proactive" and data["communication_channel"] != "text":
        raise GroupError("invalid_request")
    scope = data.get("participants") or data["members"]
    if not set(data.get("worn_looks", {})) <= set(scope):
        raise GroupError("invalid_look")
    mentions = data.get("mentions", [])
    priority = priority_speakers(data)
    if (len(set(mentions)) != len(mentions) or not set(priority) <= set(scope)
            or (mentions and data["mention"] and data["mention"] not in {mentions[0], (data.get("quote") or {}).get("character_id")})):
        raise GroupError("invalid_group_mention")
    if data.get("quote") and not data["quote"]["text"].strip():
        raise GroupError("invalid_request")
    if data.get("location") and data["communication_channel"] != "in_person":
        raise GroupError("invalid_group_participants")
    memories = data.get("memories", {})
    if not (set(memories) | set(data.get("speaker_links", {}))) <= set(scope):
        raise GroupError("invalid_group_members")


def required_features(data):
    if data.get("trigger") == "proactive":
        yield "proactive"
    if data.get("trigger") == "continue":
        yield "continue_chat"
    if data.get("quote"):
        yield "quote"
    if len(data.get("mentions", [])) > 1:
        yield "mentions"
    if data.get("topic"):
        yield "topic"
    if data.get("memories") or data.get("speaker_links"):
        yield "shared_memory"
    if any(block["type"] == "sticker" for block in data["content_blocks"]):
        yield "stickers"


def normalize_sticker(blocks, speaker, catalog, previous):
    """Return a canonical sticker or None. Captions are always server-owned."""
    if len(blocks) != 1 or not isinstance(blocks[0], dict) or set(blocks[0]) - {"type", "asset_id", "caption"}:
        return None
    block = blocks[0]
    if block.get("type") != "sticker" or not isinstance(block.get("asset_id"), str):
        return None
    if any(b["type"] == "sticker" for row in previous for b in row["content_blocks"]):
        return None
    item = next((item for item in catalog.get(speaker, []) if item["asset_id"] == block["asset_id"]), None)
    if item:
        return {"type": "sticker", "asset_id": item["asset_id"], "caption": item["caption"]}
    return None
