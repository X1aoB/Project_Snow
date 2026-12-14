"""A browser keeps the selected message. The server attests its origin and signs the memory on demand."""
from __future__ import annotations

import hashlib
import json
import re
from typing import Literal

from fastapi import HTTPException, Request
from pydantic import Field

from .dialogue_turn import parse_turn_frame
from .public_contracts import SessionMemory, StrictModel
from .public_security import PublicSecurityError, input_safety_category, normalized_text, redact_sensitive_text
from .session_context import _sign, _verify, sign_session_memory

_DOMAIN = b"project-snow-manual-memory-source-1\x00"
_SOURCE_LIMIT = 2048
_PRIVATE = re.compile(
    r"秘密|保密|只告诉|不要告诉|别告诉|私密|私下|密码|密钥|验证码|身份证|住址|地址|手机号|电话号码|银行卡"
    r"|[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}|(?<!\d)\+?\d[\d -]{5,}\d(?!\d)"
)


class RememberRequest(StrictModel):
    character_id: str = Field(min_length=1, max_length=64)
    kind: Literal["user_statement", "assistant_commitment", "shared_scene_event"]
    text: str = Field(min_length=1, max_length=2000)
    paired_text: str = Field(default="", max_length=2000)
    source_proof: str = Field(min_length=1, max_length=_SOURCE_LIMIT)


def _value(kind, text, paired=""):
    from .dialogue_v2_service import DialogueV2Service
    from .group_memory import _eligible_statement

    value = f"{paired}；{text}" if paired else text
    normalized = normalized_text(value, 161)
    if (not value.strip() or len(value) > 160 or _PRIVATE.search(normalized)
            or redact_sensitive_text(value, 161) != normalized or input_safety_category(value)):
        return None
    if kind == "shared_scene_event":
        return value if paired and DialogueV2Service.ordinary_action_pair(paired, text) else None
    if paired:
        return None
    if kind == "assistant_commitment":
        return value if _eligible_statement(text, commitment=True) else None
    frame = parse_turn_frame(text)
    if (not DialogueV2Service._TOPIC_BLOCK.search(text) and frame.clauses
            and all(c.ordinary_memory_scope and c.time_scope == "now" for c in frame.clauses)
            and (_eligible_statement(text) or DialogueV2Service.communicator_topic_value(frame))):
        return value
    return None


def _digest(text, paired):
    return hashlib.sha256(json.dumps([text, paired], ensure_ascii=False).encode()).hexdigest()


def source_options(settings, subject, *, request_id, segment_id, day, channel, audience,
                   user_blocks, utterances, group_tag="", co_located=True):
    """Only eligible lines get a locator. No plaintext enters the portable origin token."""
    if not settings.session_memory_v2:
        return []
    options = []
    def add(kind, text, index, owners, speaker="", pair=None):
        paired = user_blocks[pair]["text"] if pair is not None else ""
        value = _value(kind, text, paired)
        if not value:
            return False
        location = {"kind": kind, "block_index": index, "speaker": speaker}
        if pair is not None:
            location["user_block_index"] = pair
        claims = dict(subject=subject, owners=list(owners), request=str(request_id), segment=str(segment_id),
                      day=day, channel=channel, group_tag=group_tag, **location,
                      digest=_digest(text, paired))
        options.append({**location, "source_proof": _sign(settings, claims, _DOMAIN, _SOURCE_LIMIT)})
        return True

    for index, block in enumerate(user_blocks):
        if block["type"] in {"speech", "message"}:
            add("user_statement", block["text"], index, audience)
    for row in utterances:
        owner = row["character_id"]
        if owner not in audience:
            continue
        for index, block in enumerate(row["content_blocks"]):
            if block["type"] in {"speech", "message"}:
                add("assistant_commitment", block["text"], index, [owner], owner)
            elif block["type"] == "action" and channel == "in_person" and co_located:
                for pair, user in enumerate(user_blocks):
                    if user["type"] == "action" and add("shared_scene_event", block["text"], index,
                                                        [owner], owner, pair):
                        break
    return options


def remember(settings, subject, payload):
    try:
        source = _verify(settings, payload.source_proof, _DOMAIN, _SOURCE_LIMIT)
    except PublicSecurityError:
        raise HTTPException(422, detail={"code": "memory_source_invalid"}) from None
    if (source["subject"] != subject or payload.character_id not in source["owners"]
            or source["kind"] != payload.kind):
        raise HTTPException(422, detail={"code": "memory_source_invalid"})
    if len(payload.text) + len(payload.paired_text) + bool(payload.paired_text) > 160:
        raise HTTPException(422, detail={"code": "memory_too_long"})
    value = _value(payload.kind, payload.text, payload.paired_text)
    if value is None:
        raise HTTPException(422, detail={"code": "memory_content_rejected"})
    if source["digest"] != _digest(payload.text, payload.paired_text):
        raise HTTPException(422, detail={"code": "memory_source_invalid"})
    tag = source["group_tag"]
    origin = tag or "solo:" + source["channel"]
    identity = f'{origin}|{source["request"]}|{source["kind"]}|{payload.character_id}|{source["digest"]}'
    memory = SessionMemory(memory_id=("g:manual:" if tag else "manual:") + hashlib.sha256(identity.encode()).hexdigest()[:32],
        kind=payload.kind, value=value, source_request_id=source["request"], segment_id=source["segment"],
        occurred_at=source["day"], source_message_ids=[origin, f'{source["speaker"] or "user"}:{source["block_index"]}'])
    try:
        proof = sign_session_memory(settings, memory, subject_hash=subject, character_id=payload.character_id)
    except PublicSecurityError:
        raise HTTPException(422, detail={"code": "memory_proof_too_large"}) from None
    return {"memory": memory.model_dump(mode="json"), "proof": proof}


def install_manual_memory(app, settings, store):
    @app.post("/public/v2/memory/remember")
    async def remember_message(request: Request, payload: RememberRequest):
        if not settings.session_memory_v2:
            raise HTTPException(503, detail={"code": "session_memory_disabled"})
        subject = request.state.subject_hash
        await store.call("consume_limits", subject, [("remember_hour", "hour", 60), ("remember_day", "day", 200)])
        return remember(settings, subject, payload)
