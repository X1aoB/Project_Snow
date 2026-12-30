"""A bounded projection of already synced messages. Only return room identifiers and times."""
from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

from .records import newer
from .store import SyncStore

PAGE_LIMIT = 3
ROOM_LIMIT = 96
_CURSOR = re.compile(r"[0-9a-f]{12}\.(0|[1-9][0-9]{0,18})")
_SESSION = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
_SENDER = re.compile(r"[a-zA-Z0-9_-]{1,96}")
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def valid_cursor(cursor: str) -> bool:
    match = _CURSOR.fullmatch(cursor)
    return match is not None and int(match[1]) < 2**63


def _timestamp(value) -> int:
    if type(value) is int:
        return value
    if not isinstance(value, str) or len(value) > 40:
        return 0
    if value.isascii() and value.isdecimal():
        return int(value)
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo and "T" in value:
            return (parsed - _EPOCH) // timedelta(milliseconds=1)
    except (ValueError, OverflowError):
        pass
    return 0


def _arrival(stream: str, key: str, data: dict) -> int:
    # Older records may omit the channel or source. Every explicit marker
    # must agree. Account letters already have their own notification event.
    sender = data.get("characterId")
    if (not isinstance(sender, str) or not _SENDER.fullmatch(sender) or data.get("id") != key[2:]
            or data.get("source", "chat") not in ("chat", "proactive_reminder")
            or (key.startswith("m:proactive:") and data.get("source") != "proactive_reminder")
            or data.get("imported") or data.get("partial") or data.get("createdAtEstimated")
            or data.get("communicationChannel", "text") != "text" or data.get("channel", "text") != "text"):
        return 0
    if stream.startswith("thread:"):
        if stream != f"thread:{sender}" or data.get("role") != "assistant" or data.get("status") != "sent":
            return 0
    elif (data.get("groupId") != stream[6:] or data.get("role") != "character"
          or data.get("status") != "final"):
        return 0
    elif "requestId" in data or "utteranceIndex" in data:
        request, index = data.get("requestId"), data.get("utteranceIndex")
        if (not isinstance(request, str) or not request or type(index) is not int
                or index < 0 or data["id"] != f"{request}:{index}"):
            return 0
    blocks = data.get("contentBlocks")
    if not isinstance(blocks, list) or not any(
        isinstance(block, dict) and block.get("type") in ("message", "sticker") for block in blocks
    ):
        return 0
    return _timestamp(data.get("createdAt"))


class NotificationWindow:
    """Reduce versions across pages without holding any message body between reads."""

    def __init__(self, cursor: str, session_id: str):
        self.cursor = cursor
        self.session_id = session_id
        self._latest: dict[str, dict[str, dict]] = {}
        self._cleared: dict[str, int] = {}

    def read(self, store: SyncStore, account_id: str) -> tuple[bool, bool]:
        page = store.pull(account_id, self.cursor, require_known=True)
        if page["reset"]:
            return True, False
        for clear in page["clears"]:
            stream = clear["stream_id"]
            self._latest.pop(stream, None)
            self._cleared[stream] = clear["cleared_ms"]
        for block in page["blocks"]:
            stream = block["stream_id"]
            if not stream.startswith(("thread:", "group:")):
                continue
            origin = block["origin"]
            remote = isinstance(origin, str) and origin != self.session_id and _SESSION.fullmatch(origin)
            entries = self._latest.setdefault(stream, {})
            for row in block["records"]:
                key = row["id"]
                if not key.startswith("m:") or len(key) <= 2 or not newer(entries.get(key), row):
                    continue
                # Use the ordinary merge rule. Null is a final deletion. A
                # zero suppresses a superseded version, even from a prior page.
                data = row["data"]
                at = None if data is None else (_arrival(stream, key, data) if remote else 0)
                entries[key] = {"v": row["v"], "data": at}
        self.cursor = page["cursor"]
        return False, page["more"]

    def items(self, now_ms: int) -> list[dict] | None:
        rooms = []
        for stream, entries in self._latest.items():
            minimum = max(self._cleared.get(stream, 0) + 1, now_ms - 6 * 3_600_000)
            times = (entry["data"] for entry in entries.values())
            at = max((t for t in times if t and minimum <= t <= now_ms + 120_000), default=0)
            if at:
                kind, room = stream.split(":", 1)
                rooms.append({"kind": kind, "room": room, "created_ms": at})
                if len(rooms) > ROOM_LIMIT:
                    return None  # Never publish a partial projection.
        return sorted(rooms, key=lambda item: (-item["created_ms"], item["kind"], item["room"]))
