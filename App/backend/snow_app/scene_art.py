"""Painted scene backgrounds: one folder, one manifest, up to six times of day for each place.

The folder is release media like avatars and stickers. Nothing is served that the manifest does not name.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

PERIODS = ("dawn", "morning", "afternoon", "dusk", "night", "late")
URL = "/assets/scene-art"
_KEY, _VERSION, _FOCUS = r"[a-z_]{1,24}", r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", r"(?:100|[0-9]{1,2})% (?:100|[0-9]{1,2})%"


class SceneArt:
    """Verified once at start. A missing or altered picture stops the release instead of showing a hole."""

    def __init__(self, root: Path):
        self.root = root.resolve(strict=True)
        manifest = json.loads((self.root / "manifest.json").read_text(encoding="utf-8"))
        self.version = str(manifest.get("version", ""))
        if manifest.get("schema") != "scene-art-1" or not re.fullmatch(_VERSION, self.version):
            raise ValueError("unsupported scene art manifest")
        self.places: dict[str, dict] = {}
        self.files: set[str] = set()
        for key, place in manifest["places"].items():
            focus, files = str(place.get("focus", "50% 50%")), place["files"]
            # "any" is one picture for the whole day; the page tints it.
            if not re.fullmatch(_KEY, key) or not re.fullmatch(_FOCUS, focus) or not files or set(files) - {*PERIODS, "any"}:
                raise ValueError("invalid scene art entry: " + key)
            for period, digest in files.items():
                name = f"{key}/{period}.webp"
                if hashlib.sha256((self.root / name).read_bytes()).hexdigest() != digest:
                    raise ValueError("scene art differs from its manifest: " + name)
                self.files.add(name)
            self.places[key] = {"focus": focus, "periods": [name for name in (*PERIODS, "any") if name in files]}

    def config(self) -> dict:
        return {"base": f"{URL}/{self.version}", "places": self.places}
