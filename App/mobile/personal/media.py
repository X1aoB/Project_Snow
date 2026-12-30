"""First-party runtime derivatives required by the Android pack and its tests."""

import hashlib
import json
from pathlib import Path, PurePosixPath

MEDIA_VERSIONS = {
    "spine": "2026.12.08.01",
    "scenes": "2026.12.09.1",
    "portraits": "2026.09.09.character.1",
    "stickers": "2026.08.19.sticker.1",
}
PINNED_LISTS = {
    "portraits": "d229a818f24347859b9c00c878451ea55e6825de86c770244263c0c821d8643f",
    "stickers": "5f3cfc032396883853932768bfef5d6a43851fcc1d650abe387a66e90d5947e5",
}
SCENE_PIN = "f34a675fa5418af64c6d59a73d524417ce0b249b1229a2687db2586409719324"


def pinned(folder: Path, name: str, expected: str) -> bytes:
    path = folder / name
    if (
        not name
        or "\\" in name
        or ":" in name
        or PurePosixPath(name).is_absolute()
        or ".." in name.split("/")
        or path.is_symlink()
        or not path.resolve(strict=True).is_relative_to(folder.resolve(strict=True))
    ):
        raise ValueError("invalid package path")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f"checksum mismatch in {name}")
    return data


def media(folder: Path, spine_pin: str):
    for key, version in MEDIA_VERSIONS.items():
        source = folder / version
        if key == "scenes":
            manifest = pinned(source, "manifest.json", SCENE_PIN)
            yield f"{version}/manifest.json", manifest
            for place, item in json.loads(manifest)["places"].items():
                for period, digest in item["files"].items():
                    name = f"{place}/{period}.webp"
                    yield f"{version}/{name}", pinned(source, name, digest)
        else:
            checks = pinned(source, "SHA256SUMS", spine_pin if key == "spine" else PINNED_LISTS[key])
            yield f"{version}/SHA256SUMS", checks
            for row in checks.decode().splitlines():
                digest, name = row.split("  ", 1)
                if key == "spine":
                    name = "public/" + name
                yield f"{version}/{name}", pinned(source, name, digest)
