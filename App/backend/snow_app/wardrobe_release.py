"""2.0.0 wardrobe distribution. Only pinned, content-addressed objects are readable.

The checkout's host-side release checks use this same stdlib-only verifier.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re

VERSION = "2026.12.13.3"
CATALOG = "5aabe4253833a203194a74ca9cc640fa3d16ec747070951d9c5c497e9e45a835"
INVENTORY = "739de5a50e924e7946c108c0d4e55ceb3f09d0c265dd60e447a899176077def3"
BASE = f"/wardrobe/{VERSION}/"
OBJECT = re.compile(r"([a-f0-9]{64})\.(?:atlas|json|png|webp)")


class Wardrobe:
    def __init__(self, root: Path):
        self.root = root.absolute()
        folder = self.root / "objects"
        if (folder.resolve(strict=True) != folder or list(self.root.iterdir()) != [folder]
                or not folder.is_dir()):
            raise ValueError("Expected a single real wardrobe object directory")
        names = sorted(entry.name for entry in folder.iterdir())
        inventory = "".join("objects/" + name + "\n" for name in names).encode()
        if len(names) != 546 or hashlib.sha256(inventory).hexdigest() != INVENTORY:
            raise ValueError("Wardrobe inventory differs from release")
        for name in names:
            path = folder / name
            match = OBJECT.fullmatch(name)
            if (not match or path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1
                    or not 0 < path.stat().st_size <= 16 * 1024 * 1024
                    or hashlib.sha256(path.read_bytes()).hexdigest() != match[1]):
                raise ValueError("Invalid wardrobe object")
        self.files = frozenset(names)
        manifest = folder / (CATALOG + ".json")
        data = json.loads(manifest.read_bytes())
        if (data["schema"] != "snow.local-wardrobe/1" or data["version"] != VERSION
                or len(data["characters"]) != 22 or sum(map(len, data["characters"].values())) != 69):
            raise ValueError("Incomplete wardrobe")
        self.characters = frozenset(data["characters"])
        self.config = {"base": BASE, "manifest": {
            "path": "objects/" + manifest.name, "bytes": manifest.stat().st_size, "sha256": CATALOG}}

    def published(self, name: str) -> Path | None:
        if name not in self.files:
            return None
        path = self.root / "objects" / name
        return path if path.resolve() == path and path.is_file() else None
