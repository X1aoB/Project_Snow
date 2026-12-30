"""Bundle reviewed-source portraits and authoring drafts for a local, offline reading pass.

A note is not an approval receipt. This tool never writes back to the content pipeline.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import sys
from datetime import date
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(APP))

REVIEW = APP / "pipelines" / "review"
KNOWLEDGE = APP / "config" / "public_knowledge"
TEMPLATE = Path(__file__).with_name("content_review_210.html")


def read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def portrait_data(root: Path, row: dict) -> str:
    """Embed the reviewed bytes unchanged. Do not follow links outside this media version."""
    path = (root / row["stage_asset_path"]).resolve(strict=True)
    if not path.is_relative_to(root.resolve(strict=True)) or not path.is_file():
        raise ValueError("Invalid illustration source")
    source = path.read_bytes()
    if (
        source[:4] != b"RIFF"
        or source[8:12] != b"WEBP"
        or hashlib.sha256(source).hexdigest() != row["stage_asset_sha256"]
    ):
        raise ValueError("Illustration no longer matches the recorded WebP")
    return "data:image/webp;base64," + base64.b64encode(source).decode("ascii")


def collect(media: Path) -> dict:
    from backend.snow_app import character_appearance as appearance
    from backend.snow_app import occasion_calendar as calendar
    from backend.snow_app import occasion_stories as stories

    if media.name != appearance.MEDIA_VERSION:
        raise ValueError("Select the exact media version directory")
    observations = read(REVIEW / "character_appearance.v1.json")
    identities = read(KNOWLEDGE / "character_identity.v1.json")
    expected = set(stories.OWNERS)
    if (
        observations["media_version"] != appearance.MEDIA_VERSION
        or observations["schema_version"] != 1
        or identities["schema_version"] != 1
        or identities["release_status"] != "active"
    ):
        raise ValueError("Unknown authoring or identity data")
    for source in (observations, identities):
        entries = source["characters"]
        if len(entries) != len(expected) or {row["character_id"] for row in entries} != expected:
            raise ValueError("Incomplete or duplicate identity or appearance")
    by_id = {row["character_id"]: row for row in observations["characters"]}
    calendar.load_calendar(calendar.CALENDAR)
    years = read(calendar.CALENDAR)["years"]
    source = read(REVIEW / "occasion_stories.v1.json")
    stories.validated_rows(source, authoring=True)
    scenes = {(row["character_id"], row["theme"]): row for row in source["stories"]}
    topics = [*calendar.FESTIVALS, "生日"]
    people, photos = [], []
    for card in identities["characters"]:
        cid = card["character_id"]
        row = by_id[cid]
        if (
            card["display_name"] != stories.OWNERS[cid]
            or not appearance.valid_portrait(card, row, approved_only=False)
            or card["self_description"] != appearance.height_statement(card["height"])
        ):
            raise ValueError("Mismatched identity, illustration or source text")
        born = card["birthday"]
        birthday = date(2000, born["month"], born["day"]).strftime("%m-%d")
        profile = {k: card[k] for k in ("character_id", "display_name", "full_name", "self_description")}
        profile["birthday"] = birthday
        profile["appearance"] = {
            k: row[k]
            for k in ("hair", "pose", "outfit", "review_status", "stage_asset_path", "stage_asset_sha256")
        }
        profile["appearance"]["digest"] = appearance.fingerprint(row)
        profile["stories"] = []
        for topic in topics:
            scene = scenes[cid, topic]
            item = {k: scene[k] for k in ("theme", "scene", "line", "review_status")}
            item["digest"] = stories.review_digest(scene)
            profile["stories"].append(item)
        photos.append(portrait_data(media, row))
        people.append(profile)
    payload = {
        "media": appearance.MEDIA_VERSION,
        "people": people,
        "years": years,
        "themes": topics,
        "terms": calendar.SOLAR_TERMS,
    }
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    payload["edition"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    payload["photos"] = photos
    return payload


def render(payload: dict) -> str:
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    template = TEMPLATE.read_text(encoding="utf-8")
    if template.count("__CONTENT_JSON__") != 1:
        raise ValueError("Invalid template")
    return template.replace("__CONTENT_JSON__", text.replace("<", r"\u003c"))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--media", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    out = args.out.resolve()
    if out.suffix.lower() != ".html" or any(
        out.is_relative_to(p.resolve())
        for p in (args.media, APP.parent / "Data", APP / "public_frontend", REVIEW, KNOWLEDGE)
    ):
        parser.error("Choose a new standalone HTML file outside source, public and media directories")
    payload = collect(args.media)
    page = render(payload)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(page)
    print("Offline reading copy", len(payload["people"]), "people", payload["edition"])


if __name__ == "__main__":
    main()
