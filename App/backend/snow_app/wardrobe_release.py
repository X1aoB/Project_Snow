"""2.0.0 wardrobe distribution. Only pinned, content-addressed objects are readable.

The checkout's host-side release checks use this same stdlib-only verifier.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
from types import MappingProxyType
from typing import NamedTuple

VERSION = "2026.12.13.3"
# The URL namespace is content-addressed. The 546 previous objects remain
# available to older tabs alongside 66 UI-size images and the new catalog.
CATALOG = "1dbc1e86cd73196c9d310cd5a615e2e9ee8005f04bf55592274b45aa267fb4c8"
INVENTORY = "1e7611ed05ea73089bf5716c7f02f16a2dc80a9472f9baad96099fc947152ecf"
OBJECT_COUNT = 613
BASE = f"/wardrobe/{VERSION}/"
OBJECT = re.compile(r"([a-f0-9]{64})\.(?:atlas|json|png|webp)")
LOOK_ID = r"^look-[a-z0-9-]{1,36}$"


class WornLook(NamedTuple):
    character_id: str
    title: str
    armor: str

    def note(self) -> str:
        outfit = f"装甲「{self.armor}」"
        if self.title != self.armor:
            outfit += f"的时装「{self.title}」"
        return (f"\n你此刻穿着{outfit}。话题相关时才自然提起。"
                "只依据已知资料谈外观，不从名字推断颜色、材质、配件或经历。保持你本来的身份、称呼和性格。")


class UnknownLook(ValueError):
    """A syntactically valid reference lacks a current, owner-matched release."""


def resolve(wardrobe: Wardrobe | None, character_id: str, look_id: str | None) -> WornLook | None:
    if look_id is None:
        return None
    look = wardrobe.looks.get(look_id) if isinstance(wardrobe, Wardrobe) else None
    if not look or look.character_id != character_id:
        raise UnknownLook("invalid_look")
    return look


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
        raw = manifest.read_bytes()
        if hashlib.sha256(raw).hexdigest() != CATALOG:
            raise ValueError("Wardrobe catalog changed during verification")
        data = json.loads(raw)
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
        # Bind prompt data once, from the bytes authenticated above. The
        # request cannot supply labels, asset URLs or another person's outfit.
        looks = {}
        for character_id, items in data["characters"].items():
            if not isinstance(items, list) or not items:
                raise ValueError("Missing wardrobe looks")
            for item in items:
                if (not isinstance(item, dict) or not isinstance(item.get("id"), str)
                        or not re.fullmatch(LOOK_ID, item["id"]) or item["id"] in looks
                        or any(not isinstance(item.get(field), str) or not item[field].strip()
                               or not item[field].isprintable() or len(item[field]) > 26
                               for field in ("title", "armor"))):
                    raise ValueError("Invalid wardrobe look")
                looks[item["id"]] = WornLook(character_id, item["title"], item["armor"])
        self.looks = MappingProxyType(looks)
        self.config = {"base": BASE, "worn_looks": True, "manifest": {
            "path": "objects/" + manifest.name, "bytes": manifest.stat().st_size, "sha256": CATALOG}}

    def published(self, name: str) -> Path | None:
        if name not in self.files:
            return None
        path = self.root / "objects" / name
        return path if path.resolve() == path and path.is_file() else None
