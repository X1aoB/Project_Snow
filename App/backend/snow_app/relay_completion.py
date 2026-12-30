"""Decode a bounded, already received relay completion without a second call."""

from __future__ import annotations

import re
from contextvars import Context
from typing import Any

import httpx

from .cache_usage import cache_counts
from .generation_stream import GenerationStreamError, read_completion_stream


class RelayReplyError(ValueError):
    """Only a controlled public code may cross the upstream boundary."""

    def __init__(self, code: str, *, counts: dict[str, int] | None = None):
        super().__init__(code)
        self.counts = counts or {}


_ESCAPE = re.compile(r'\\(?:u([0-9a-fA-F]{4})|(["\\/bfnrt]))')
_SIMPLE = dict(zip('"\\/bfnrt', '"\\/\b\f\n\r\t'))


def _unescape(match: re.Match[str]) -> str:
    return chr(int(match[1], 16)) if match[1] else _SIMPLE[match[2]]


def echoes_credential(text: str, api_key: str) -> bool:
    """Inspect the projected text, including escaped strings inside the dialogue JSON.

    HTTP JSON / SSE is already decoded. Two bounded passes cover a nested
    quoted envelope without guessing a key prefix or rejecting short replies.
    No decoded text is ever returned, persisted, logged or used for display.
    """
    if not api_key or len(text) < len(api_key):
        return False
    if api_key in text:
        return True
    for _ in range(2):
        if "\\" not in text:
            break
        text, changes = _ESCAPE.subn(_unescape, text)
        if not changes:
            break
        if api_key in text:
            return True
    return False


def relay_counts(usage: Any, api_key: str) -> dict[str, int]:
    """Physical requests are counted by our budget, never by the gateway."""
    usage = usage if isinstance(usage, dict) else {}
    counts = {key: usage[key] for key in ("prompt_tokens", "completion_tokens", "input_tokens",
                                          "output_tokens", "total_tokens")
              if type(usage.get(key)) is int and 0 <= usage[key] <= 2**53 - 1}
    counts.update(cache_counts(usage))
    if api_key.isdecimal():
        counts = {field: n for field, n in counts.items() if api_key not in str(n)}
    return counts


def relay_observation(response: httpx.Response, api_key: str) -> httpx.Response:
    """Give the budget observer no reference to the request or upstream headers."""
    if response.is_success:
        # Already normalized. The group budget checks the shape of the choices
        # as well as the safe counters before marking a response confirmed.
        return httpx.Response(response.status_code, content=response.content, headers={
            "Content-Type": "application/json",
        })
    try:
        payload = response.json()
    except (ValueError, RecursionError):
        payload = None
    usage = payload.get("usage") if isinstance(payload, dict) else None
    return httpx.Response(response.status_code, json={"usage": relay_counts(usage, api_key)})


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content.strip()
    if not isinstance(content, list):
        raise RelayReplyError("provider_invalid_response")
    # A relay can mix visible text with reasoning, tool or media parts.
    # Never stringify a part or use reasoning as a substitute for a reply.
    return "".join(
        part["text"] for part in content
        if isinstance(part, dict) and part.get("type") in ("text", "output_text")
        and isinstance(part.get("text"), str)
    ).strip()


def normalise_relay_completion(response: httpx.Response, *, api_key: str) -> httpx.Response:
    """Present the same completed JSON and receipt to chat and group callers.

    Some gateways emit SSE even without a streaming request. Parse the one
    bounded body in a detached context so it cannot publish early blocks or
    change the live generation observer before ordinary validation.
    """
    if not response.is_success:
        return response
    media = response.headers.get("content-type", "").partition(";")[0].strip().lower()
    stream = media == "text/event-stream" or response.content.lstrip().startswith(b"data:")
    if stream:
        try:
            content, usage = Context().run(read_completion_stream, response)
            content = content.strip()
        except (GenerationStreamError, TypeError, ValueError, RecursionError):
            raise RelayReplyError("provider_stream_incomplete") from None
    else:
        try:
            payload = response.json()
        except (ValueError, RecursionError):
            raise RelayReplyError("provider_invalid_response") from None
        choices = payload.get("choices") if isinstance(payload, dict) else None
        if not isinstance(choices, list) or not choices or payload.get("error"):
            raise RelayReplyError("provider_invalid_response")
        choice = choices[0]
        message = choice.get("message") if isinstance(choice, dict) else None
        if not isinstance(message, dict) or choice.get("finish_reason") not in (None, "stop"):
            raise RelayReplyError("provider_invalid_response")
        content = _text(message.get("content"))
        usage = payload.get("usage")
    if not content:
        raise RelayReplyError("provider_invalid_response")
    counts = relay_counts(usage, api_key)
    if echoes_credential(content, api_key):
        raise RelayReplyError("provider_invalid_response", counts=counts)
    try:
        return httpx.Response(response.status_code, request=response.request, json={
            "choices": [{"message": {"content": content}, "finish_reason": "stop"}],
            "usage": counts,
        })
    except UnicodeError:
        raise RelayReplyError("provider_invalid_response") from None
