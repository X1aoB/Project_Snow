"""Build the always-on character identity card from wiki pages and sourced facts.

Every selectable character has armor pages under ``Data/Source/character_armors``;
only some have a ``character_profiles`` page.  Facts a character must always know
about herself therefore come from the armor info-box, and a field is published
only when all of that character's pages that state it agree.  ``Data/`` is never
written; the reviewed output lives in ``config/public_knowledge``.

    python pipelines/build_character_identity.py --data-root ../Data --check
    python pipelines/build_character_identity.py --data-root ../Data --write
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import sys
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(APP_ROOT))

from backend.snow_app.character_appearance import MEDIA_VERSION, height_statement, valid_portrait

REGISTRY_PATH = APP_ROOT / "backend/snow_app/mvp_character_registry.json"
OUTPUT_PATH = APP_ROOT / "config/public_knowledge/character_identity.v1.json"
SUPPLEMENT_PATH = OUTPUT_PATH.with_name("character_identity_supplement.v1.json")
APPEARANCE_PATH = APP_ROOT / "pipelines/review/character_appearance.v1.json"
KNOWLEDGE_VERSION = "snow-identity-2026-12-26.1"
_TAGS = re.compile(r"<[^>]+>")
_ROW = re.compile(r"<th[^>]*>((?:(?!</?th\b).)*?)</th>\s*<td[^>]*>(.*?)</td>", re.S)


def _text(markup: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(_TAGS.sub("", markup))).strip()


def page_facts(page: str) -> dict[str, object]:
    cells: dict[str, str] = {}
    for label, value in _ROW.findall(page):
        cells.setdefault(_text(label), _text(value))
    facts: dict[str, object] = {}
    full_name = cells.get("全名") or cells.get("全名/本名")
    if full_name:
        facts["full_name"] = full_name
    birthday = re.fullmatch(r"(\d{1,2})月(\d{1,2})日", cells.get("生日", ""))
    if birthday:
        facts["birthday"] = (int(birthday.group(1)), int(birthday.group(2)))
    # Kept as written: 芙提雅's "158cm（自称160cm）" is itself something she knows.
    height = cells.get("身高", "").replace("厘米", "cm").replace(" ", "")
    measured = re.match(r"(\d{2,3}(?:\.\d)?cm)(.*)", height)
    if measured:
        facts["height"] = measured.group(1) + (f"（{measured.group(2)}）" if measured.group(2) else "")
    return facts


def character_card(character: dict, armor_root: Path, data_root: Path) -> tuple[dict, list[str]]:
    """Return one card and any disagreement between that character's pages."""
    values: dict[str, dict[object, list[str]]] = {"full_name": {}, "birthday": {}, "height": {}}
    paths = sorted((armor_root / character["source_name"]).glob("*.html"))
    armors = [path.stem.rsplit("__", 1)[0] for path in paths]
    # Some pages fill 全名 with the page title "name·armor", which is not a name.
    page_titles = {f"{character['display_name']}·{armor}" for armor in armors}
    for path in paths:
        relative = path.relative_to(data_root.parent).as_posix()
        for field, value in page_facts(path.read_text(encoding="utf-8")).items():
            if field == "full_name" and value in page_titles:
                continue
            values[field].setdefault(value, []).append(relative)
    problems = [f"{character['display_name']}: {field} disagrees: {sorted(map(str, found))}"
                for field, found in values.items() if len(found) > 1]
    card: dict[str, object] = {"character_id": character["character_id"], "display_name": character["display_name"]}
    evidence: dict[str, list[str]] = {}
    for field, found in values.items():
        if len(found) == 1:
            value, paths = next(iter(found.items()))
            card[field] = {"month": value[0], "day": value[1]} if field == "birthday" else value
            evidence[field] = paths
    card["armors"] = armors
    card["evidence"] = evidence
    return card, problems


def apply_supplement(cards: list[dict], supplement: dict) -> list[str]:
    """Merge individually sourced heights and armor names without replacing a wiki fact."""
    if supplement.get("schema_version") != 1 or not isinstance(supplement.get("facts"), list):
        return ["unsupported character identity supplement"]
    by_id = {card["character_id"]: card for card in cards}
    seen = set()
    problems = []
    for fact in supplement["facts"]:
        if not isinstance(fact, dict):
            problems.append("invalid supplement record")
            continue
        character_id, field, value = (fact.get(key) for key in ("character_id", "field", "value"))
        refs = fact.get("evidence")
        if (not isinstance(character_id, str) or character_id not in by_id
                or field not in ("height", "armor") or not isinstance(value, str) or not value.strip()
                or not isinstance(refs, list) or not refs or not all(isinstance(ref, str) and ref.strip() for ref in refs)):
            problems.append(f"invalid supplement for {character_id} / {field}")
            continue
        card = by_id[character_id]
        evidence_key = f"armor:{value}" if field == "armor" else field
        key = (character_id, evidence_key)
        if key in seen:
            problems.append(f"duplicate supplement for {character_id} / {evidence_key}")
            continue
        seen.add(key)
        if field == "height":
            if not re.fullmatch(r"[1-9]\d{1,2}(?:\.\d+)?cm", value) or card.get(field, value) != value:
                problems.append(f"invalid or conflicting height for {character_id}")
                continue
            card[field] = value
        elif value not in card["armors"]:
            card["armors"].append(value)
        existing = card["evidence"].get(evidence_key, [])
        card["evidence"][evidence_key] = list(dict.fromkeys([*existing, *refs]))
    return problems


def _verify_portrait(root: Path, row: dict) -> bool:
    """Read only the versioned neutral asset and its own approved U4 manifest."""
    cid = row["character_id"]
    try:
        manifest = root / "expressions" / cid / "manifest.json"
        card = json.loads(manifest.read_text(encoding="utf-8"))
        neutral = card["expressions"]["neutral"]
        return (
            root.name == MEDIA_VERSION and card["character_id"] == cid
            and card["display_name"] == row["display_name"]
            and card["rights"]["public_use_authorized"] is True
            and neutral["approved_variant"] == "U4" and neutral["approved_round"] == 4
            and neutral["stage_asset_path"] == row["stage_asset_path"]
            and neutral["stage_asset_sha256"] == row["stage_asset_sha256"]
            and hashlib.sha256((root / row["stage_asset_path"]).read_bytes()).hexdigest() == row["stage_asset_sha256"]
        )
    except (KeyError, OSError, ValueError, TypeError):
        return False


def apply_descriptions(cards: list[dict], observations: dict, media_root: Path | None) -> list[str]:
    """Only accepted observations with rechecked artwork can enter the runtime."""
    if (observations.get("schema_version") != 1 or observations.get("media_version") != MEDIA_VERSION
            or not isinstance(observations.get("characters"), list)):
        return ["unsupported portrait review"]
    by_id = {card["character_id"]: card for card in cards}
    seen, problems = set(), []
    for row in observations["characters"]:
        cid = row.get("character_id") if isinstance(row, dict) else None
        if (not isinstance(cid, str) or cid not in by_id or cid in seen
                or not valid_portrait(by_id[cid], row, approved_only=False)):
            problems.append("invalid or duplicate portrait observation")
            continue
        seen.add(cid)
        if media_root is not None and not _verify_portrait(media_root, row):
            problems.append(f"{cid}: neutral U4 image or approval mismatch")
            continue
        if row["review_status"] == "approved":
            if not media_root:
                problems.append(f"{cid}: --review-media-root required to publish a reviewed description")
                continue
            by_id[cid]["portrait"] = row
            by_id[cid]["evidence"]["portrait"] = [f"{MEDIA_VERSION}/{row['stage_asset_path']}"]
    if seen != set(by_id):
        problems.append("incomplete portrait review roster")
    for card in cards:
        if card.get("height") and card["evidence"].get("height"):
            card["self_description"] = height_statement(card["height"])
    return problems


def build(data_root: Path, supplement_path: Path = SUPPLEMENT_PATH, *,
          media_root: Path | None = None, appearance_path: Path = APPEARANCE_PATH) -> tuple[dict, list[str]]:
    registry = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))["characters"]
    armor_root = data_root / "Source/character_armors"
    cards, problems = [], []
    for character in registry:
        card, found = character_card(character, armor_root, data_root)
        cards.append(card)
        problems.extend(found)
        problems.extend(f"{character['display_name']}: missing {field}"
                        for field in ("birthday",) if field not in card)
    supplement = json.loads(supplement_path.read_text(encoding="utf-8"))
    problems.extend(apply_supplement(cards, supplement))
    observations = json.loads(appearance_path.read_text(encoding="utf-8"))
    problems.extend(apply_descriptions(cards, observations, media_root))
    payload = {
        "schema_version": 1,
        "knowledge_version": KNOWLEDGE_VERSION,
        "release_status": "active",
        "policy": {
            "source": "read_only_wiki_armor_infobox_and_sourced_identity_supplement",
            "scope": "facts_a_character_always_knows_about_herself",
            "birthday_timezone": "Asia/Shanghai",
            "self_description": "height_evidence_only",
            "portrait": "individually_reviewed_neutral_U4_only",
            "user_chat_can_modify": False,
        },
        "characters": cards,
    }
    return payload, problems


def render(payload: dict) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--review-media-root", type=Path, help="read-only root named " + MEDIA_VERSION)
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--check", action="store_true", help="fail when the committed card differs from the sources")
    args = parser.parse_args()
    payload, problems = build(args.data_root.resolve(), media_root=args.review_media_root)
    for problem in problems:
        print(problem, file=sys.stderr)
    if problems:
        return 1
    text = render(payload)
    if args.write:
        OUTPUT_PATH.write_text(text, encoding="utf-8", newline="\n")
    if args.check and OUTPUT_PATH.read_text(encoding="utf-8") != text:
        print("character_identity.v1.json differs from the sources", file=sys.stderr)
        return 1
    if not args.write and not args.check:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
