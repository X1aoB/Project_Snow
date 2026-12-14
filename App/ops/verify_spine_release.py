"""Verify the exact public asset tree pinned by the release checkout."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re

APPROVALS = "44ff60d3297408c9480545a1db0b3bd3ecdc1020ecd218676677445e5631adfe"
HEX = re.compile(r"[a-f0-9]{64}")
REQUIRED = {"index.json", "SPINE-RUNTIMES-LICENSE-3.8.95.txt", "spine-webgl-3.8.95.mjs"}


def file_hash(path):
    digest = sha256()
    with path.open("rb") as source:
        while block := source.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def verify_reactions(index, files, checksums) -> int:
    """Optional bone reactions: one file per character and one approved face per combination."""
    def pinned(ref):
        name = ref["path"]
        if checksums.get(name) != ref["sha256"] or files[name].stat().st_size != ref["bytes"]:
            raise ValueError("Spine reaction file differs from its index")
        return json.loads(files[name].read_bytes())

    value = pinned(index["reactions"])
    rows = [row for motion in value["rules"].values() for row in motion.values()]
    if (value["schema"] != "snow.spine.reactions/1" or value["characters"].keys() != index["characters"].keys()
            or len(value["rules"]) != 4 or len(rows) != 72 or any(set(row) != {"standard"} for row in rows)):
        raise ValueError("Spine reaction index is incomplete")
    for cid, ref in value["characters"].items():
        actor = pinned(ref)
        donors = {row["standard"] for row in rows} - {None}
        if actor["characterId"] != cid or actor["motions"].keys() != value["rules"].keys() or not donors <= actor["faces"].keys():
            raise ValueError("Spine reaction character differs from its index")
    return len(rows) * len(value["characters"])


def verify_wardrobe(root: Path) -> str:
    # Load only the pure verifier from the trusted release checkout, never from media.
    import runpy
    verifier = Path(__file__).resolve().parents[1] / "backend/snow_app/wardrobe_release.py"
    module = runpy.run_path(str(verifier))
    wardrobe = module["Wardrobe"](root / "wardrobe")
    stage = json.loads((root / "public/index.json").read_bytes())
    if wardrobe.characters != set(stage["characters"]):
        raise ValueError("Wardrobe character IDs differ from stage")
    return module["INVENTORY"]


def verify(root: Path, expected: str) -> dict:
    root = root.absolute()
    manifest = root / "SHA256SUMS"
    public = root / "public"
    if (not HEX.fullmatch(expected) or root.resolve(strict=True) != root or public.is_symlink()
            or manifest.is_symlink() or not manifest.is_file() or file_hash(manifest) != expected):
        raise ValueError("Spine checksum manifest differs from release")
    checksums = {}
    for line in manifest.read_text(encoding="utf-8").splitlines():
        digest, name = line.split("  ", 1)
        if not HEX.fullmatch(digest) or name in checksums:
            raise ValueError("Invalid Spine checksum entry")
        checksums[name] = digest
    files = {}
    for path in public.rglob("*"):
        if path.is_symlink() or not (path.is_dir() or path.is_file()):
            raise ValueError("Spine distribution contains a link or non-regular entry")
        if path.is_file():
            files[path.relative_to(public).as_posix()] = path
    if files.keys() != checksums.keys() or not REQUIRED <= files.keys():
        raise ValueError("Spine distribution has missing or extra files")
    for name, path in files.items():
        if file_hash(path) != checksums[name]:
            raise ValueError("Spine asset checksum differs")
    index = json.loads(files["index.json"].read_bytes())
    characters = index.get("characters") or {}
    if index.get("schema") != "snow.spine.product/1" or index.get("approvals") != APPROVALS or len(characters) != 22:
        raise ValueError("Spine character index differs from approvals")
    state_count = 0
    for cid, entry in characters.items():
        name = entry["path"]
        if not re.fullmatch(r"[0-9a-f]{12}", cid) or name not in files or checksums[name] != entry["sha256"]:
            raise ValueError("Spine character manifest differs")
        states = json.loads(files[name].read_bytes())["states"]
        if len(states) != 17:
            raise ValueError("Incomplete Spine character states")
        state_count += len(states)
    reactions = verify_reactions(index, files, checksums) if "reactions" in index else 0
    return {"sha256": expected, "characters": len(characters), "states": state_count, "reactions": reactions,
            "files": len(files), "public_bytes": sum(path.stat().st_size for path in files.values())}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("release", type=Path)
    parser.add_argument("pin", type=Path)
    parser.add_argument("--with-wardrobe", action="store_true")
    args = parser.parse_args()
    result = verify(args.release, args.pin.read_text(encoding="ascii").strip())
    if args.with_wardrobe:
        result["wardrobe_sha256"] = verify_wardrobe(args.release)
    print(json.dumps(result, sort_keys=True))
