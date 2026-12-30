"""Original occasion scenes from verified decisions or one explicitly adopted manuscript."""
from __future__ import annotations

import hashlib
import json
import re
from functools import lru_cache
from pathlib import Path

from .mvp_policy import MVP_CHARACTERS
from .occasion_calendar import FESTIVALS, KNOWLEDGE

RELEASE = KNOWLEDGE / "occasion_stories.v1.json"
SOURCE = "original_occasion_dialogue"
MANUSCRIPT = "pipelines/review/occasion_stories.v1.json"
# The 2.1.0 direct-use instruction applies only to this exact set of 22 x 11
# original drafts, including the source references and the empty decisions.
DIRECT_SOURCE_SHA256 = "abc61ec680ceedb7270ccfe7b0416915da7dd40e85710cddbc1e94ea52c7580e"
OWNERS = {c.character_id: c.display_name for c in MVP_CHARACTERS}
THEMES = frozenset([*FESTIVALS, "生日"])
FIELDS = {"character_id", "display_name", "theme", "scene", "line", "review_status", "decision"}


def read_bundle(path: Path) -> dict:
    def unique_fields(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError("Duplicate occasion field")
        return obj

    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_fields)


def _digest(body: dict) -> str:
    canonical = json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def review_digest(row: dict) -> str:
    return _digest({k: row[k] for k in FIELDS if k != "decision"})


def direct_adoption(source: object) -> dict | None:
    if not isinstance(source, dict) or _digest(source) != DIRECT_SOURCE_SHA256:
        return None
    return {"source_file": MANUSCRIPT, "source_sha256": DIRECT_SOURCE_SHA256, "manuscript": source}


def validated_rows(data: dict, *, authoring: bool = False) -> list[dict]:
    if (not isinstance(data, dict) or data.get("schema_version") != 1
            or not isinstance(data.get("stories"), list)):
        raise ValueError("Unsupported occasion schema")
    direct = "direct_adoption" in data
    if direct:
        # Older readers see only the original, receipt-backed stories array.
        # Never mix a direct batch with decisions or trust a file-supplied hash.
        entry = data["direct_adoption"]
        if (authoring or data["stories"] or data.get("source") != SOURCE
                or set(data) != {"schema_version", "source", "stories", "direct_adoption"}
                or not isinstance(entry, dict) or entry != direct_adoption(entry.get("manuscript"))):
            raise ValueError("Invalid direct occasion adoption")
        data = entry["manuscript"]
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
        if direct:
            if state != "draft" or decision is not None:
                raise ValueError("Direct occasion adoption cannot include review decisions")
            released.append(row)
            continue
        if authoring and state == "draft" and decision is None:
            continue
        if ((state != "approved" and not (authoring and state == "rejected"))
                or not isinstance(decision, dict) or set(decision) != {"receipt", "sha256"}
                or not isinstance(decision["receipt"], str) or not decision["receipt"].strip()
                or decision["sha256"] != review_digest(row)):
            raise ValueError("Missing or stale occasion decision")
        if state == "approved":
            released.append(row)
    if (authoring or direct) and len(seen) != len(OWNERS) * len(THEMES):
        raise ValueError("Incomplete occasion review roster")
    return released


@lru_cache(maxsize=1)
def released_stories(path: Path = RELEASE) -> dict:
    data = read_bundle(path)
    return {(r["character_id"], r["display_name"], r["theme"]): (r["scene"], r["line"])
            for r in validated_rows(data)}


def scene_for(character_id: str, name: str, theme: str) -> dict:
    story = released_stories().get((character_id, name, theme))
    return {"scene": story[0], "sample": story[1]} if story else {}
