"""Build a scene-art release folder from the painted backgrounds: 18 places, six times of day each.

Use the reviewed 1920 x 1280 WebP derivatives.


The output is what ``PUBLIC_SCENE_ART_ROOT`` points at: ``<place>/<period>.webp`` and a ``manifest.json``
with each file's SHA-256 (``backend/snow_app/scene_art.py`` checks them at start). The source folder is
read only; a folder that already exists is never overwritten.

    python scripts/build_scene_art.py --source <web folder> --version 2026.12.09.1
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))
from backend.snow_app.scene_art import PERIODS, SceneArt  # noqa: E402

SOURCE = Path.home() / "Desktop/Myprojects/Reserve_Snow/prototype/art/scenes-2.0.0/web"
PLACES = ("quarters", "analyst", "lounge", "canteen", "training", "archive", "observation", "medical", "corridor",
          "beach", "hot_spring", "arcade", "bar", "healing", "park", "street", "mall", "generic")
SIZE, LIMIT = (1920, 1280), 400_000


def build(source: Path, out: Path, version: str) -> dict:
    from PIL import Image

    if out.exists():
        raise SystemExit(f"{out} already exists; pick a new version")
    missing = [f"{place}/{period}" for place in PLACES for period in PERIODS if not (source / place / f"{period}.webp").is_file()]
    if missing:
        raise SystemExit("missing pictures: " + ", ".join(missing))
    staging = out.with_name(out.name + ".partial")
    shutil.rmtree(staging, ignore_errors=True)
    manifest = {"schema": "scene-art-1", "version": version, "places": {}}
    for place in PLACES:
        files = {}
        (staging / place).mkdir(parents=True)
        for period in PERIODS:
            picture = source / place / f"{period}.webp"
            with Image.open(picture) as image:
                if image.format != "WEBP" or image.size != SIZE:
                    raise SystemExit(f"{place}/{period}: {image.format} {image.size}, expected WEBP {SIZE}")
            if picture.stat().st_size > LIMIT:
                raise SystemExit(f"{place}/{period}: {picture.stat().st_size} bytes, more than {LIMIT}")
            target = staging / place / f"{period}.webp"
            shutil.copyfile(picture, target)
            files[period] = hashlib.sha256(target.read_bytes()).hexdigest()
        # Every picture keeps people in the middle (task book section 6), so the centre is the point to keep.
        manifest["places"][place] = {"focus": "50% 50%", "files": files}
    (staging / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    SceneArt(staging)  # the same check the server runs before it serves anything
    staging.rename(out)
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--source", type=Path, default=SOURCE)
    parser.add_argument("--version", required=True, help="for example 2026.12.09.1")
    parser.add_argument("--out", type=Path, help="defaults to runtime/scene-art/<version>")
    args = parser.parse_args()
    out = (args.out or APP / "runtime/scene-art" / args.version).resolve()
    manifest = build(args.source.resolve(), out, args.version)
    count = sum(len(place["files"]) for place in manifest["places"].values())
    size = sum(path.stat().st_size for path in out.rglob("*.webp"))
    print(f"{out}: {len(manifest['places'])} places, {count} pictures, {size / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
