"""2.0.0 wardrobe distribution. Only pinned, content-addressed objects are readable.

The checkout's host-side release checks use this same stdlib-only verifier.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re

VERSION = "2026.12.13.3"
# The URL namespace is content-addressed. The 546 previous objects remain
# available to older tabs alongside 66 UI-size images and the new catalog.
CATALOG = "1dbc1e86cd73196c9d310cd5a615e2e9ee8005f04bf55592274b45aa267fb4c8"
INVENTORY = "1e7611ed05ea73089bf5716c7f02f16a2dc80a9472f9baad96099fc947152ecf"
OBJECT_COUNT = 613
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
        if len(names) != OBJECT_COUNT or hashlib.sha256(inventory).hexdigest() != INVENTORY:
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
        previews = data.get("previews")
        if not isinstance(previews, dict) or self.characters != previews.keys():
            raise ValueError("Missing wardrobe previews")
        for variants in previews.values():
            if not isinstance(variants, dict) or variants.keys() != {"thumbnail", "portrait", "face"}:
                raise ValueError("Invalid wardrobe previews")
            for asset in variants.values():
                if not isinstance(asset, dict):
                    raise ValueError("Invalid wardrobe preview")
                name = str(asset.get("sha256")) + ".webp"
                if (name not in self.files or asset.get("path") != "objects/" + name
                        or asset.get("bytes") != (folder / name).stat().st_size):
                    raise ValueError("Unbound wardrobe preview")
        self.config = {"base": BASE, "manifest": {
            "path": "objects/" + manifest.name, "bytes": manifest.stat().st_size, "sha256": CATALOG}}

    def published(self, name: str) -> Path | None:
        if name not in self.files:
            return None
        path = self.root / "objects" / name
        return path if path.resolve() == path and path.is_file() else None
