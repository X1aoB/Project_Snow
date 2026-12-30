"""Separate reviewed height from observations about one specific illustration."""
from __future__ import annotations

import hashlib
import json
import re


MEDIA_VERSION = "2026.09.09.character.1"
_FIELDS = {"character_id", "display_name", "stage_asset_path", "stage_asset_sha256", "hair", "pose", "outfit"}


def height_statement(height: str) -> str:
    if height == "158cm（自称160cm）":
        return "我的身高写的是158cm，我自己说是160cm。"
    return f"我身高{height}。" if height else ""


def fingerprint(row: dict) -> str:
    """A changed paraphrase, subject or source invalidates an old review."""
    public = {key: row[key] for key in _FIELDS}
    data = json.dumps([MEDIA_VERSION, row["review_status"], public], ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"))
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def valid_portrait(card: dict, row: dict, *, approved_only: bool = True) -> bool:
    if not isinstance(row, dict) or set(row) != _FIELDS | {"review_status", "decision"}:
        return False
    cid, name = card["character_id"], card["display_name"]
    digest = row["stage_asset_sha256"]
    if (cid != row["character_id"] or name != row["display_name"]
            or not isinstance(digest, str) or not re.fullmatch("[a-f0-9]{64}", digest)
            or row["stage_asset_path"] != f"expressions/{cid}/stage/neutral.stage.{digest[:16]}.webp"):
        return False
    for key in ("hair", "pose", "outfit"):
        text = row[key]
        if not isinstance(text, str) or not re.fullmatch(r"我[\u3400-\u9fff，、]{3,59}。", text):
            return False
    if row["review_status"] == "draft":
        return not approved_only and row["decision"] is None
    if row["review_status"] not in ({"approved"} if approved_only else {"approved", "rejected"}):
        return False
    decision = row["decision"]
    return (isinstance(decision, dict) and set(decision) == {"receipt", "sha256"}
            and isinstance(decision["receipt"], str) and bool(decision["receipt"].strip())
            and decision["sha256"] == fingerprint(row))
