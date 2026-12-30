"""Only reviewed original occasion scenes. Never read the authoring tree at runtime."""
from __future__ import annotations

from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re

from .mvp_policy import MVP_CHARACTERS
from .occasion_calendar import FESTIVALS, KNOWLEDGE


RELEASE = KNOWLEDGE / "occasion_stories.v1.json"
OWNERS = {c.character_id: c.display_name for c in MVP_CHARACTERS}
THEMES = frozenset([*FESTIVALS, "生日"])
FIELDS = {"character_id", "display_name", "theme", "scene", "line", "review_status", "decision"}


def review_digest(row: dict) -> str:
    body = {k: row[k] for k in FIELDS if k != "decision"}
    canonical = json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def validated_rows(data: dict, *, authoring: bool = False) -> list[dict]:
    if data.get("schema_version") != 1 or not isinstance(data.get("stories"), list):
        raise ValueError("Unsupported occasion schema")
    seen, scenes, lines, released = set(), set(), set(), []
    for row in data["stories"]:
        if not isinstance(row, dict) or set(row) != FIELDS:
            raise ValueError("Invalid occasion record")
        cid, theme, state = row["character_id"], row["theme"], row["review_status"]
        if (not isinstance(cid, str) or cid not in OWNERS or row["display_name"] != OWNERS[cid]
                or not isinstance(theme, str) or theme not in THEMES or (cid, theme) in seen):
            raise ValueError("Invalid or duplicate owner/theme")
        seen.add((cid, theme))
        if any(not isinstance(row[k], str) or not 4 <= len(row[k]) <= 60
               or row[k] != row[k].strip() or re.search(r"[\r\n<>{}\[\]]|圣诞", row[k])
               for k in ("scene", "line")):
            raise ValueError("Invalid occasion length, markup or name")
        if row["scene"] in scenes or row["line"] in lines:
            raise ValueError("Repeated scene or line")
        scenes.add(row["scene"])
        lines.add(row["line"])
        decision = row["decision"]
        if authoring and state == "draft" and decision is None:
            continue
        if ((state != "approved" and not (authoring and state == "rejected"))
                or not isinstance(decision, dict) or set(decision) != {"receipt", "sha256"}
                or not isinstance(decision["receipt"], str) or not decision["receipt"].strip()
                or decision["sha256"] != review_digest(row)):
            raise ValueError("Missing or stale occasion decision")
        if state == "approved":
            released.append(row)
    if authoring and len(seen) != len(OWNERS) * len(THEMES):
        raise ValueError("Incomplete occasion review roster")
    return released


@lru_cache(maxsize=1)
def released_stories(path: Path = RELEASE) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    return {(r["character_id"], r["display_name"], r["theme"]): (r["scene"], r["line"])
            for r in validated_rows(data)}


def scene_for(character_id: str, name: str, theme: str) -> dict:
    story = released_stories().get((character_id, name, theme))
    return {"scene": story[0], "sample": story[1]} if story else {}
