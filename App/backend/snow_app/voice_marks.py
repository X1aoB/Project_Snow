"""A mark on every line she says, so that only her own words are ever read out in her voice.

The voice belongs to the visitor's own provider account.

The mark binds the visitor, the character, the reply and the exact text. Nothing is stored: whoever asks for speech
sends the text and the mark back. It does not expire, because what was said stays said.
"""
from __future__ import annotations

from contextvars import ContextVar
import hashlib
import hmac
import json

_DOMAIN = b"project-snow-spoken-line-1\x00"
MARK_LENGTH = 40
# Scoped to one administrator request. A mark alone never authorizes playback.
owner_lines = ContextVar("owner_voice_marks", default=False)


def speaking(settings) -> bool:
    """Whether any way of hearing her is switched on."""
    return owner_lines.get() or bool(getattr(settings, "voice_draw_v1", False))


def spoken(blocks) -> str:
    """What is read out: speech and messages, never the description of a gesture."""
    return "\n".join(text for block in blocks or () if block.get("type") in {"message", "speech"}
                     and (text := str(block.get("text") or "").strip()))


def _mark(key: bytes, subject: str, character_id: str, request_id: str, index: int, text: str) -> str:
    claims = [subject, character_id, str(request_id), index, hashlib.sha256(text.encode()).hexdigest()]
    return hmac.new(key, _DOMAIN + json.dumps(claims).encode(), hashlib.sha256).hexdigest()[:MARK_LENGTH]


def mark(settings, subject: str, character_id: str, request_id, blocks, index: int = 0) -> str:
    text = spoken(blocks)
    if not speaking(settings) or not settings.state_hmac_key or not text:
        return ""
    return _mark(settings.state_hmac_key, subject, character_id, request_id, index, text)


def is_hers(settings, subject: str, character_id: str, request_id, index: int, text: str, given: str) -> bool:
    keys = [key for key in (settings.state_hmac_key, settings.state_hmac_previous_key) if key]
    return any([hmac.compare_digest(_mark(key, subject, character_id, request_id, index, text), given) for key in keys])


async def verified_speech(settings, store, subject: str, payload) -> bool:
    """Only the exact signed line or the server's own projection of its cached original."""
    character, request_id, index = payload.character_id, payload.request_id, payload.utterance_index
    if is_hers(settings, subject, character, request_id, index, payload.text, payload.proof):
        return True
    # Older single replies were signed before normalization (e.g. …… became
    # ......). Do not guess punctuation, trust a client-supplied original, or
    # retry a provider. A missing, expired or foreign request cannot be repaired.
    if index != 0:
        return False
    cached = await store.call("request_result", request_id, subject)
    if not cached or cached.get("terminal_error") or cached.get("voice_proof") != payload.proof:
        return False
    blocks = cached.get("content_blocks")
    if not isinstance(blocks, list) or not all(isinstance(b, dict) for b in blocks):
        return False
    original = spoken(blocks)
    if not original or not is_hers(settings, subject, character, request_id, 0, original, payload.proof):
        return False
    from .public_service import _public_content_blocks_payload

    return spoken(_public_content_blocks_payload(blocks)) == payload.text


def mark_reply(settings, subject: str, character_id: str, request_id, reply: dict | None) -> None:
    """For one finished reply. Does nothing while speech is switched off."""
    if reply and (value := mark(settings, subject, character_id, request_id, reply.get("content_blocks"))):
        reply["voice_proof"] = value


def mark_round(settings, subject: str, request_id, result: dict) -> None:
    if speaking(settings) and result.get("utterances"):
        result["voice_proofs"] = [mark(settings, subject, line["character_id"], request_id, line["content_blocks"], index)
                                  for index, line in enumerate(result["utterances"])]
