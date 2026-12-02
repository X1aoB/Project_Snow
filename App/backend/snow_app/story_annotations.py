"""Present reviewed structural labels only in the model's retrieved evidence."""
from __future__ import annotations

import hashlib
import json
import os
from collections import defaultdict
from functools import lru_cache
from pathlib import Path


def enabled() -> bool:
    return os.getenv("PUBLIC_STORY_ANNOTATIONS_V1", "off").strip().lower() in {"1", "true", "on", "yes"}


def label(row: dict) -> str:
    kind = row["kind"]
    if kind == "narration":
        return "（旁白）"
    if kind in ("speech", "speaker"):
        return f"【{row['speaker']}的台词】"
    if kind == "option":
        return f"【分析员的互斥选项 {row['group']}/{row['choice']}，本组只会发生一项】"
    if kind == "branch":
        return f"【仅在选择 {row['group']}/{row['choice']} 后发生】"
    raise ValueError("unknown story annotation")


@lru_cache(maxsize=4)
def release_index(root: Path) -> dict:
    # Production release directories are immutable. Old packages have no sidecar.
    try:
        with (root / "story/annotations.v1.json").open(encoding="utf-8") as f:
            table = json.load(f)
    except FileNotFoundError:
        return {}
    if table["schema_version"] != 1:
        raise ValueError("unsupported story annotation table")
    index = defaultdict(list)
    for row in table["rows"]:
        tag = label(row)
        for position in row["locations"]:
            index[position["document_id"]].append((position, tag))
    for spans in index.values():
        spans.sort(key=lambda pair: pair[0]["start"])
    return dict(index)


def render(index: dict, document_id: str, text: str) -> str:
    spans = index.get(document_id)
    if not spans:
        return text
    fingerprint = hashlib.sha256(text.encode("utf-8")).hexdigest()
    result = []
    cursor = 0
    for span, tag in spans:
        if (span["document_sha256"] != fingerprint or
                not cursor <= span["start"] <= span["body_start"] < span["end"] <= len(text)):
            return text
        result.extend((text[cursor:span["start"]], tag, text[span["body_start"]:span["end"]]))
        cursor = span["end"]
    result.append(text[cursor:])
    return "".join(result)
