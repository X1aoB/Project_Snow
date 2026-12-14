"""Verify the exact painted backgrounds pinned by the release checkout.

The host runs this with its own python3, so it uses the standard library only. The release folder holds
``manifest.json`` (schema ``scene-art-1``) and one WebP per place and time of day, nothing else.
"""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re

HEX = re.compile(r"[a-f0-9]{64}")
PLACE = re.compile(r"[a-z][a-z0-9_]{0,31}")
PERIODS = frozenset(("dawn", "morning", "afternoon", "dusk", "night", "late"))
PLACES = 18


def file_hash(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as source:
        while block := source.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def verify(root: Path, expected: str) -> dict:
    root = root.absolute()
    manifest = root / "manifest.json"
    if (not HEX.fullmatch(expected) or root.resolve(strict=True) != root or manifest.is_symlink()
            or not manifest.is_file() or file_hash(manifest) != expected):
        raise ValueError("Scene art manifest differs from release")
    value = json.loads(manifest.read_bytes())
    places = value.get("places") if isinstance(value, dict) else None
    if (value.get("schema") != "scene-art-1" or not isinstance(value.get("version"), str)
            or not isinstance(places, dict) or len(places) != PLACES):
        raise ValueError("Scene art manifest is incomplete")
    pinned = {}
    for place, entry in places.items():
        files = entry.get("files") if isinstance(entry, dict) else None
        if not PLACE.fullmatch(place) or not isinstance(files, dict) or set(files) != PERIODS:
            raise ValueError("Scene art place is incomplete: " + str(place)[:32])
        for period, digest in files.items():
            if not isinstance(digest, str) or not HEX.fullmatch(digest):
                raise ValueError("Scene art entry has no checksum")
            pinned[f"{place}/{period}.webp"] = digest
    found = {}
    for path in root.rglob("*"):
        if path.is_symlink() or not (path.is_dir() or path.is_file()):
            raise ValueError("Scene art contains a link or non-regular entry")
        if path.is_file() and path != manifest:
            found[path.relative_to(root).as_posix()] = path
    if found.keys() != pinned.keys():
        raise ValueError("Scene art has missing or extra files")
    for name, path in found.items():
        if file_hash(path) != pinned[name]:
            raise ValueError("Scene art checksum differs")
    return {"sha256": expected, "version": value["version"], "places": len(places), "files": len(found),
            "bytes": sum(path.stat().st_size for path in found.values())}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("release", type=Path)
    parser.add_argument("pin", type=Path)
    args = parser.parse_args()
    print(json.dumps(verify(args.release, args.pin.read_text(encoding="ascii").strip()), sort_keys=True))
