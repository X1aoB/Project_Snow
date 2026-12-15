"""Independent public-group wire validation; never rewrites a recovery snapshot."""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
from datetime import datetime
import hashlib
import json
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError, field_validator

CharacterId = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{12}$")]
Identifier = Annotated[str, StringConstraints(min_length=36, max_length=36)]
Channel = Literal["text", "in_person"]
Reasoning = Literal["none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra", "persistent"]
EXPRESSIONS = frozenset(("neutral gentle_smile happy amused teasing relieved serious focused thinking confused "
                        "skeptical concerned surprised embarrassed sad disappointed annoyed angry").split())
MOTIONS = frozenset(("none", "lean_in", "tremble", "recoil", "startle"))


GROUP_V2_MAX_BYTES = 2 * 1024 * 1024
GROUP_PATHS = {"/public/v2/group/chat/stream", "/public/v2/group/chat/summarize", "/public/v2/group/chat/stop"}


class GroupError(ValueError):
    def __init__(self, code: str, status: int = 422, stage: str = "content_validation"):
        super().__init__(code)
        self.code, self.status, self.stage = code, status, stage


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Block(Strict):
    type: Literal["message", "speech", "action"]
    text: str = Field(min_length=1, max_length=2000)


class HistoryUser(Strict):
    content_blocks: list[Block] = Field(min_length=1, max_length=8)
    created_at: str

    @field_validator("created_at")
    @classmethod
    def timestamp(cls, value):
        if datetime.fromisoformat(value.replace("Z", "+00:00")).tzinfo is None:
            raise ValueError("timezone required")
        return value


class HistoryUtterance(HistoryUser):
    speaker: CharacterId
    content_blocks: list[Block] = Field(min_length=1, max_length=2)


class HistoryRound(Strict):
    round_id: Identifier
    round_seq: int = Field(ge=1)
    communication_channel: Channel
    status: Literal["complete", "partial"]
    user: HistoryUser
    utterances: list[HistoryUtterance] = Field(min_length=1, max_length=3)


class CommonRequest(Strict):
    request_id: Identifier
    provider: str = Field(min_length=1, max_length=24)
    model: str = Field(min_length=1, max_length=200)
    reasoning_effort: Reasoning | None = None
    group_id: Identifier
    members: list[CharacterId] = Field(min_length=2)
    former_members: list[CharacterId]
    history_summary: str = Field(max_length=6000)
    summary_through_seq: int = Field(ge=0)
    credential: str = Field(default="", max_length=8192)


class Chat(CommonRequest):
    round_seq: int = Field(ge=1)
    communication_channel: Channel
    mention: str = Field(pattern=r"^(?:[0-9a-f]{12})?$")
    content_blocks: list[Block] = Field(min_length=1, max_length=8)
    recent_history: list[HistoryRound] = Field(max_length=12)
    state_package: str = Field(max_length=32768)
    local_day_key: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    gathering_id: Identifier | None = None
    participants: list[CharacterId] | None = Field(default=None, min_length=2)


class Summary(CommonRequest):
    target_through_seq: int = Field(ge=1)
    recent_history: list[HistoryRound] = Field(min_length=1, max_length=12)


class ChatEnvelope(Strict):
    protocol: Literal["public-group-chat-v1"]
    chat: Chat


class SummaryEnvelope(Strict):
    protocol: Literal["public-group-summary-v1"]
    summary: Summary


def business_body(envelope: dict) -> dict:
    body = deepcopy(envelope)
    inner = body["chat" if "chat" in body else "summary"]
    inner.pop("credential", None)
    if body["protocol"].endswith("-v2") and inner.get("continuity_nonce"):
        # validate_envelope verified that request_id commits these four values.
        # Preserve the digest the signed rc.05 worker computes on recovery.
        for field in ("continuity_nonce", "expected_site_day", "continuity_decision", "previous_segment_id"):
            inner.pop(field, None)
    if inner.get("reasoning_effort") is None:
        inner.pop("reasoning_effort", None)
    return body


def request_hash(envelope: dict) -> str:
    return hashlib.sha256(json.dumps(business_body(envelope), ensure_ascii=False,
                                     sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _blocks(blocks: list[dict], channel: str, maximum: int, code: str):
    stickers = [i for i, b in enumerate(blocks) if b["type"] == "sticker"]
    if stickers and (channel != "text" or stickers != [len(blocks) - 1]):
        raise GroupError(code)
    blocks = [b for b in blocks if b["type"] != "sticker"]
    allowed = {"message"} if channel == "text" else {"speech", "action"}
    if any(b["type"] not in allowed or not b["text"].strip() for b in blocks) or sum(len(b["text"]) for b in blocks) > maximum:
        raise GroupError(code)


def validate_envelope(envelope: dict, operation: str, *, wire_bytes: int | None = None) -> dict:
    """Structural/set semantics are also checked for recovery, without current registry/state/credentials."""
    if wire_bytes is None:
        wire_bytes = len(json.dumps(envelope, ensure_ascii=False, separators=(",", ":")).encode())
    v2 = isinstance(envelope, dict) and envelope.get("protocol") == "public-group-" + operation + "-v2"
    if wire_bytes > (GROUP_V2_MAX_BYTES if v2 else 65536):
        raise GroupError("request_too_large", 413)
    raw = envelope.get(operation, {}) if isinstance(envelope, dict) else {}
    state = raw.get("state_package") if isinstance(raw, dict) else None
    if isinstance(state, str) and len(state.encode()) > 32768:
        raise GroupError("request_too_large", 413)
    try:
        schema = ChatEnvelope if operation == "chat" else SummaryEnvelope
        if v2:
            from .group_protocol_v2 import ChatEnvelopeV2, SummaryEnvelopeV2, validate_v2
            schema = ChatEnvelopeV2 if operation == "chat" else SummaryEnvelopeV2
        schema.model_validate(envelope)
        if v2:
            validate_v2(raw, operation)
    except ValidationError as exc:
        locations = {str(part) for e in exc.errors(include_input=False) for part in e["loc"]}
        code = "invalid_request"
        for fields, candidate in [({"members", "former_members", "memories"}, "invalid_group_members"),
                                  ({"participants", "gathering_id"}, "invalid_group_participants"),
                                  ({"mention"}, "invalid_group_mention"),
                                  ({"recent_history"}, "invalid_group_history")]:
            if locations & fields:
                code = candidate
                break
        raise GroupError(code) from None
    data = envelope[operation]
    for key in ("request_id", "group_id"):
        try:
            UUID(data[key])
        except ValueError:
            raise GroupError("invalid_request") from None
    members, former = data["members"], data["former_members"]
    if len(set(members)) != len(members) or len(set(former)) != len(former) or set(members) & set(former):
        raise GroupError("invalid_group_members")
    known = set(members + former)
    if v2 and len(known)>22:
        raise GroupError("invalid_group_members")
    previous, rounds = 0, set()
    for turn in data["recent_history"]:
        try:
            UUID(turn["round_id"])
        except ValueError:
            raise GroupError("invalid_group_history") from None
        if turn["round_seq"] <= previous or turn["round_id"] in rounds:
            raise GroupError("invalid_group_history")
        previous = turn["round_seq"]; rounds.add(turn["round_id"])
        _blocks(turn["user"]["content_blocks"], turn["communication_channel"], 2000, "invalid_group_history")
        counts = Counter()
        for utterance in turn["utterances"]:
            if utterance["speaker"] not in known:
                raise GroupError("invalid_group_history")
            counts[utterance["speaker"]] += 1
            _blocks(utterance["content_blocks"], turn["communication_channel"], 200 if turn["communication_channel"] == "text" else 2000, "invalid_group_history")
            kinds = [b["type"] for b in utterance["content_blocks"]]
            if len(set(kinds)) != len(kinds):
                raise GroupError("invalid_group_history")
        # rc.03 snapshots can contain two lines from one speaker in a legacy three-line round.
        if max(counts.values(), default=0) > 2 or (len(turn["utterances"])>3 and len(counts)!=len(turn["utterances"])):
            raise GroupError("invalid_group_history")
    if operation == "summary":
        if data["target_through_seq"] != previous or data["recent_history"][0]["round_seq"] <= data["summary_through_seq"]:
            raise GroupError("invalid_group_summary")
        return data
    if len(data["state_package"].encode()) > 32768:
        raise GroupError("request_too_large", 413)
    if previous >= data["round_seq"] or data["summary_through_seq"] >= data["round_seq"]:
        raise GroupError("invalid_group_history")
    channel = data["communication_channel"]
    if channel == "text":
        if "participants" in data or "gathering_id" in data:
            raise GroupError("invalid_group_participants")
        scope = members
    else:
        scope = data.get("participants") or []
        try:
            UUID(data.get("gathering_id", ""))
        except (ValueError, TypeError):
            raise GroupError("invalid_group_participants") from None
        if len(scope) < 2 or len(set(scope)) != len(scope) or not set(scope) <= set(members) or not data["state_package"]:
            raise GroupError("invalid_group_participants")
    if data["mention"] and data["mention"] not in scope:
        raise GroupError("invalid_group_mention")
    _blocks(data["content_blocks"], channel, 2000, "invalid_request")
    return data
