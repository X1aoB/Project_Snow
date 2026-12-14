"""Synced records: what is accepted, how versions merge, and how a block is sealed.

A record is ``{"id", "v", "data"}``: ``v`` is when the device last changed it (epoch milliseconds) and
``data`` is null once it has been deleted on every device.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import zlib
from collections.abc import Iterable, Sequence

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

MAX_RECORDS = 500
MAX_BLOCK_BYTES = 1_000_000
CLOCK_SLACK_MS = 86_400_000
_STREAM = re.compile(r"shared|(?:thread|group):[A-Za-z0-9_-]{1,56}")
_RECORD_ID = re.compile(r"[A-Za-z0-9_.:-]{1,160}")
# Keys, pairings and consents stay on the device that holds them. The client never sends these fields;
# refusing them here keeps a client mistake out of storage.
_PRIVATE_FIELD = re.compile(r"credential|api_?key|authorization|cookie|password|consent_?token|pairing_?code", re.I)
_MAGIC = b"SNB1"


class SyncError(ValueError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def check_stream(value: str) -> str:
    if not isinstance(value, str) or not _STREAM.fullmatch(value):
        raise SyncError("stream_invalid")
    return value


def _has_private_field(value) -> bool:
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            if any(_PRIVATE_FIELD.fullmatch(str(key)) for key in item):
                return True
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
    return False


def encode_records(records: Sequence[dict]) -> bytes:
    return json.dumps(list(records), ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def check_records(records, now_ms: int) -> bytes:
    """Validate one uploaded block and return its canonical bytes."""
    if not isinstance(records, list) or not 1 <= len(records) <= MAX_RECORDS:
        raise SyncError("record_count")
    seen = set()
    for record in records:
        if not isinstance(record, dict) or set(record) != {"id", "v", "data"}:
            raise SyncError("record_invalid")
        record_id, version, data = record["id"], record["v"], record["data"]
        if (not isinstance(record_id, str) or not _RECORD_ID.fullmatch(record_id) or record_id in seen
                or type(version) is not int or version <= 0 or not (data is None or isinstance(data, dict))):
            raise SyncError("record_invalid")
        if version > now_ms + CLOCK_SLACK_MS:
            raise SyncError("device_clock_ahead")
        if _has_private_field(data):
            raise SyncError("private_field")
        seen.add(record_id)
    try:
        raw = encode_records(records)
    except (TypeError, ValueError) as exc:
        raise SyncError("record_invalid") from exc
    if len(raw) > MAX_BLOCK_BYTES:
        raise SyncError("block_too_large")
    return raw


def newer(old: dict | None, new: dict) -> bool:
    """Whether ``new``, read later in server order, replaces ``old``.

    A deletion is final: message IDs are never reused, so a device that was offline when its owner
    deleted something everywhere cannot bring it back.
    """
    if old is None or new["data"] is None:
        return True
    return old["data"] is not None and new["v"] >= old["v"]


def surviving(blocks: Iterable[Sequence[dict]]) -> list[list[dict]]:
    """Drop superseded versions, leaving every surviving record in the block that introduced it."""
    blocks = [list(block) for block in blocks]
    home: dict[str, tuple[int, dict]] = {}
    for index, block in enumerate(blocks):
        for record in block:
            current = home.get(record["id"])
            if newer(current[1] if current else None, record):
                home[record["id"]] = (index, record)
    return [[record for record in block if home[record["id"]][1] is record] for block in blocks]


class SpaceKey:
    """One random key per account; sealing and retry detection use separate derived keys."""

    def __init__(self, data_key: bytes):
        self._seal = hmac.new(data_key, b"project-snow-sync-seal-1", hashlib.sha256).digest()
        self._mark = hmac.new(data_key, b"project-snow-sync-mark-1", hashlib.sha256).digest()

    def fingerprint(self, stream_id: str, raw: bytes) -> str:
        return hmac.new(self._mark, stream_id.encode() + b"\x1f" + raw, hashlib.sha256).hexdigest()

    @staticmethod
    def _context(account_id: str, stream_id: str, object_key: str) -> bytes:
        return "\x1f".join(("project-snow-sync-block-1", account_id, stream_id, object_key)).encode()

    def seal(self, account_id: str, stream_id: str, object_key: str, raw: bytes) -> bytes:
        nonce = secrets.token_bytes(12)
        body = AESGCM(self._seal).encrypt(nonce, zlib.compress(raw, 6), self._context(account_id, stream_id, object_key))
        return _MAGIC + nonce + body

    def open(self, account_id: str, stream_id: str, object_key: str, sealed: bytes) -> list[dict]:
        if sealed[:4] != _MAGIC:
            raise SyncError("block_damaged")
        try:
            raw = AESGCM(self._seal).decrypt(sealed[4:16], sealed[16:], self._context(account_id, stream_id, object_key))
        except InvalidTag as exc:
            raise SyncError("block_damaged") from exc
        return json.loads(zlib.decompress(raw))
