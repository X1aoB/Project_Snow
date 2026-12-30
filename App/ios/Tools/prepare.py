"""Stage (or verify) a closed, deterministic set of resources for the Xcode build.

The default input is one public development icon. Release builds require an
explicitly reviewed pack with its own opaque RGB icon. Nothing is downloaded.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import stat
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = "project-snow-ios-resident-1"
URL = re.compile(r"/(?:assets|media|spine-stage|wardrobe|shared/brand)/(?:[A-Za-z0-9_-][A-Za-z0-9_.-]*/)*"
                 r"[A-Za-z0-9_-][A-Za-z0-9_.-]*\.(?:webp|png|json|atlas)")
DIGEST = re.compile(r"[a-f0-9]{64}")
ANDROID_200_INDEX = "ba78f4b717f1f3ede1652c13370d3abc8d6cdbc288916be3eaf0d3fdaf995ed5"
LIMIT = 16 * 1024 * 1024
CATALOG = {"info": {"author": "xcode", "version": 1}}
ICONSET = {**CATALOG, "images": [{"filename": "AppIcon.png", "idiom": "universal",
                                 "platform": "ios", "size": "1024x1024"}]}


def require(ok: object, message: str) -> None:
    if not ok:
        raise ValueError(message)


def encoded(obj: object) -> bytes:
    return (json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode()


def read(path: Path, limit: int = LIMIT) -> bytes:
    require(not path.is_symlink() and path.is_file() and 0 < path.stat().st_size <= limit,
            "missing or oversized resource")
    return path.read_bytes()


def development() -> tuple[Path, dict]:
    root = ROOT.parent / "frontend/shared/brand"
    return root, {
        "schema_version": SCHEMA, "pack_version": "development", "review_ref": "",
        "icon": {"source": "xiaoji-icon.png", "bytes": (root / "xiaoji-icon.png").stat().st_size,
                 "sha256": "1d1b97af9da1b7d76b042130cc98d96daaaf7f154608e824e9939a54286c8fb4"},
        "assets": [{"source": "xiaoji-icon-192.png", "public_url": "/shared/brand/xiaoji-icon-192.png",
                    "bytes": (root / "xiaoji-icon-192.png").stat().st_size,
                    "sha256": "ea68067c7e1e2c0ffb619c168478ba7020830b0a098cb44cb72ce152dcd17262"}],
    }


def candidate_210(folder: Path, revision: str) -> tuple[Path, dict]:
    """Use the preview's exact public images, never executable assets or a release review."""
    sys.path.insert(0, str(ROOT.parent))
    from scripts import candidate_assets_210

    preview = candidate_assets_210.load(folder, revision)
    assets = []
    icons = []
    for url, data in preview.files.items():
        if not URL.fullmatch(url) or not url.endswith((".png", ".webp")):
            continue
        item = {"source": candidate_assets_210.asset_path(url), "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest()}
        assets.append(dict(item, public_url=url))
        if re.fullmatch(r"/shared/brand/xiaoji-icon\.[0-9a-f]{16}\.png", url):
            icons.append(item)
    require(len(icons) == 1, "expected the fingerprinted candidate icon")
    return folder / "public-ui", {
        "schema_version": SCHEMA, "pack_version": "development", "review_ref": "",
        "candidate": preview.provenance, "icon": icons[0], "assets": assets,
    }


def valid_index(item: dict) -> None:
    require(type(item.get("bytes")) is int and 0 < item["bytes"] <= LIMIT, "invalid byte count")
    require(DIGEST.fullmatch(item["sha256"]), "invalid digest")


def allowed(path: str) -> bool:
    # SnowPolicy.mime and WebBridge.js use the same ASCII-only path bound.
    return len(path) <= 378 and ".." not in path and URL.fullmatch(path) is not None


def media_header(url: str, data: bytes) -> None:
    if url.endswith(".png"):
        valid = data.startswith(b"\x89PNG\r\n\x1a\n") and data[12:16] == b"IHDR"
    elif url.endswith(".webp"):
        valid = (data[:4] == b"RIFF" and data[8:12] == b"WEBP"
                 and int.from_bytes(data[4:8], "little") + 8 == len(data))
    elif url.endswith(".json"):
        valid = isinstance(json.loads(data.decode("utf-8")), dict)
    else:
        valid = re.match(rb"[\r\n]*[\w.-]+\.(?:webp|png)\r?\nsize: *\d+, *\d+", data) is not None
    require(valid, "unexpected Android media format")


def merge_android_200(root: Path, assets: list[dict], resident: Path | None) -> dict:
    """Stream the pinned subset into a private staging area, or re-hash it for --check."""
    from scripts.prepare_public_frontend import _json

    def directory(path: Path) -> None:
        info = path.lstat()
        require(stat.S_ISDIR(info.st_mode)
                and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
                "invalid Android pack directory")

    directory(root)
    require((root / "pack.json").lstat().st_nlink == 1, "linked Android index")
    raw = read(root / "pack.json", 4 * 1024 * 1024)
    require(hashlib.sha256(raw).hexdigest() == ANDROID_200_INDEX, "unexpected Android 2.0.0 index")
    index = _json(raw)
    require(re.fullmatch(r"[a-f0-9]{40}", index["source"]) and isinstance(index["files"], dict),
            "invalid Android index")
    known = {item["public_url"]: item for item in assets}
    added = shared = size = 0
    for url, digest in index["files"].items():
        # Never open Android scripts, styles, documents or API paths.
        if not allowed(url):
            continue
        source = root / "resident"
        directory(source)
        *parts, filename = url[1:].split("/")
        for part in parts:
            source /= part
            directory(source)
        source /= filename
        require(source.lstat().st_nlink == 1, "linked Android media")
        data = read(source)
        require(hashlib.sha256(data).hexdigest() == digest, "Android media mismatch")
        media_header(url, data)
        size += len(data)
        item = {"public_url": url, "bytes": len(data), "sha256": digest}
        if url in known:
            require(known[url] == item, "conflicting candidate and Android media")
            shared += 1
            continue
        assets.append(item)
        added += 1
        if resident is not None:
            (resident / digest).write_bytes(data)
    require(added, "no additional Android media")
    assets.sort(key=lambda item: item["public_url"])
    return {"index_sha256": ANDROID_200_INDEX, "source_commit": index["source"],
            "added": added, "shared": shared, "selected_bytes": size}


def validate(manifest: dict, release: bool) -> None:
    require(manifest["schema_version"] == SCHEMA, "invalid schema")
    require(re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", manifest["pack_version"]), "invalid pack version")
    if "candidate" in manifest:
        require(not release and manifest["pack_version"] == "development"
                and manifest["reviewed"] is False and manifest["review_ref"] == "", "preview is debug-only")
    if "android_200" in manifest:
        require("candidate" in manifest and manifest["android_200"]["index_sha256"] == ANDROID_200_INDEX,
                "Android media requires the pinned debug preview")
    if release:
        require(manifest.get("reviewed") is True and manifest["pack_version"] != "development" and
                re.fullmatch(r"[A-Za-z0-9_.-]{1,96}", manifest["review_ref"]),
                "reviewed release pack required")
    valid_index(manifest["icon"])
    seen = set()
    require(isinstance(manifest["assets"], list) and manifest["assets"], "empty pack")
    for entry in manifest["assets"]:
        path = entry["public_url"]
        require(allowed(path), "invalid asset path")
        require(path not in seen, "duplicate path")
        seen.add(path)
        valid_index(entry)


def verified(source: Path, item: dict) -> bytes:
    data = read(source)
    require(len(data) == item["bytes"] and hashlib.sha256(data).hexdigest() == item["sha256"],
            "resource mismatch")
    return data


def check_icon(data: bytes, release: bool) -> None:
    require(data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) > 32 and data[12:16] == b"IHDR" and
            struct.unpack(">II", data[16:24]) == (1024, 1024), "1024px PNG required")
    if release:
        require(data[25] == 2 and b"tRNS" not in data, "supply a reviewed RGB icon without transparency")


def source_file(base: Path, item: dict) -> Path:
    parts = item["source"].split("/")
    require(parts and all(re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*", segment) for segment in parts),
            "invalid resource source")
    source = base.joinpath(*parts)
    require(source.resolve().is_relative_to(base.resolve()), "source escapes pack")
    return source


def check(folder: Path, release: bool) -> None:
    resident = folder / "Resident"
    catalog = folder / "Assets.xcassets"
    icons = catalog / "AppIcon.appiconset"
    manifest_file = resident / "manifest.json"
    manifest = json.loads(read(manifest_file, 4 * 1024 * 1024))
    validate(manifest, release)
    require(not any(p.is_symlink() for p in [folder, *folder.rglob("*")]), "symlink in pack")
    require(read(catalog / "Contents.json") == encoded(CATALOG)
            and read(icons / "Contents.json") == encoded(ICONSET),
            "unexpected catalog")
    check_icon(verified(icons / "AppIcon.png", manifest["icon"]), release)
    expected = {manifest_file, catalog / "Contents.json", icons / "Contents.json", icons / "AppIcon.png"}
    for item in manifest["assets"]:
        file = resident / item["sha256"]
        verified(file, item)
        expected.add(file)
    require({p for p in folder.rglob("*") if p.is_file()} == expected, "unexpected file in pack")


def stage(base: Path, spec: dict, folder: Path, release: bool, *, check_only: bool = False,
          android_pack: Path | None = None) -> None:
    # Keep the original evidence pack immutable. Never clear another pack to
    # make room. Only publish a fully validated new resource directory.
    require("android_200" not in spec, "Android provenance must come from the pinned debug input")

    def entry(item: dict) -> dict:
        return {k: item[k] for k in ("sha256", "bytes")}
    manifest = {
        "schema_version": spec["schema_version"], "reviewed": release,
        "review_ref": spec["review_ref"], "pack_version": spec["pack_version"],
        "icon": entry(spec["icon"]),
        "assets": sorted([dict(entry(i), public_url=i["public_url"]) for i in spec["assets"]],
                         key=lambda i: i["public_url"]),
    }
    if "candidate" in spec:
        manifest["candidate"] = spec["candidate"]
    validate(manifest, release)

    if android_pack is not None:
        require(not release and "candidate" in manifest, "Android media is for the debug preview only")
        require(not folder.is_symlink() and not folder.is_junction()
                and not folder.resolve().is_relative_to(android_pack.resolve())
                and not android_pack.resolve().is_relative_to(folder.resolve()), "overlapping Android pack")

    def merge(resident: Path | None) -> None:
        if android_pack is not None:
            manifest["android_200"] = merge_android_200(android_pack, manifest["assets"], resident)
            validate(manifest, release)

    if check_only or folder.exists():
        merge(None)
        check(folder, release)
        require(encoded(manifest) == (folder / "Resident/manifest.json").read_bytes(),
                "different pack is present; preserve it separately before preparing another")
        return
    import tempfile
    with tempfile.TemporaryDirectory(dir=folder.parent) as temp:
        pending = Path(temp) / "Prepared"
        resident = pending / "Resident"
        icons = pending / "Assets.xcassets/AppIcon.appiconset"
        resident.mkdir(parents=True)
        icons.mkdir(parents=True)
        data = verified(source_file(base, spec["icon"]), spec["icon"])
        check_icon(data, release)
        (icons / "AppIcon.png").write_bytes(data)
        (icons / "Contents.json").write_bytes(encoded(ICONSET))
        (icons.parent / "Contents.json").write_bytes(encoded(CATALOG))
        for item in spec["assets"]:
            data = verified(source_file(base, item), item)
            (resident / item["sha256"]).write_bytes(data)
        merge(resident)
        (resident / "manifest.json").write_bytes(encoded(manifest))
        check(pending, release)
        pending.rename(folder)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reviewed", type=Path, help="reviewed manifest and sources for a release build")
    parser.add_argument("--candidate-210", type=Path, help="verify an isolated 2.1.0 preview for Debug")
    parser.add_argument("--android-pack-200", type=Path,
                        help="embed allowed Android 2.0.0 media in the Debug preview only")
    parser.add_argument("--revision", help="full candidate HEAD commit")
    parser.add_argument("--check", action="store_true", help="read-only preflight")
    parser.add_argument("--release", action="store_true", help="require a reviewed resource pack")
    args = parser.parse_args()
    output = ROOT / "Generated"
    if args.android_pack_200 is not None and args.candidate_210 is None:
        parser.error("--android-pack-200 requires --candidate-210")
    if args.candidate_210 is not None:
        if args.reviewed or args.release or not args.revision:
            parser.error("--candidate-210 requires --revision and cannot be reviewed or released")
        base, spec = candidate_210(args.candidate_210, args.revision)
        stage(base, spec, output, False, check_only=args.check, android_pack=args.android_pack_200)
        raw = (output / "Resident/manifest.json").read_bytes()
        manifest = json.loads(raw)
        report = {"candidate": spec["candidate"], "files": len(manifest["assets"]),
                  "index": hashlib.sha256(raw).hexdigest(), "reviewed": False}
        if args.android_pack_200 is not None:
            report["android_200"] = manifest["android_200"]
        print(json.dumps(report))
        return
    if args.revision is not None:
        parser.error("--revision requires --candidate-210")
    if args.check:
        check(output, args.release)
    elif args.reviewed:
        stage(args.reviewed.resolve().parent, json.loads(read(args.reviewed, 4 * 1024 * 1024)), output, True)
    else:
        require(not args.release, "pass --reviewed for release preparation")
        stage(*development(), output, False)
    print("iOS resource manifest and bytes verified")


if __name__ == "__main__":
    main()
