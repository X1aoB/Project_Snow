"""Build private, immutable Spine development assets without loading a runtime.

No public-release mode exists. Source hashes, original files and approval status
are retained. The 1024 atlas requires the exact-geometry sidecar during W2 loading
because Spine 3.8's text parser truncates half-pixel atlas values.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import gzip
import hashlib
import io
import json
import math
from pathlib import Path, PurePosixPath
import re
import stat
import sys
from typing import Any

import numpy as np
import PIL
from PIL import Image, features

try:
    import brotli
except ImportError:
    brotli = None

try:
    from scripts.build_output import finish_directory
    from scripts.character_webp_derivatives import ENCODING, THRESHOLDS, quality_metrics, _passes
except ImportError:
    from build_output import finish_directory
    from character_webp_derivatives import ENCODING, THRESHOLDS, quality_metrics, _passes

SCHEMA = "project-snow-spine-assets-dev-1"
SOURCE_SCHEMA = "reserve-snow-spine-gown-candidate-1"
GAME_IDS = ("001", "002", "003", "004", "005", "006", "007", "008", "010", "011", "012",
            "013", "014", "015", "016", "017", "018", "020", "021", "022", "023", "024")
MAX_FILE_BYTES = 64 * 1024 * 1024
HASH = re.compile(r"[0-9a-f]{64}")
VERSION = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,79}")


def require(condition: Any, message: str) -> None:
    if not condition:
        raise ValueError(message)


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def json_bytes(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                       allow_nan=False) + "\n").encode("utf-8")


def linked(path: Path) -> bool:
    return path.is_symlink() or bool(getattr(path, "is_junction", lambda: False)())


def safe_path(root: Path, relative: str) -> Path:
    require(isinstance(relative, str) and "\\" not in relative and ":" not in relative,
            "invalid relative path")
    parts = PurePosixPath(relative)
    require(not parts.is_absolute() and parts.parts and all(p not in (".", "..") for p in parts.parts)
            and str(parts) == relative, "invalid relative path")
    path = root.joinpath(*parts.parts)
    for item in (path, *path.parents):
        require(not linked(item), "linked paths are forbidden")
        if item == root:
            break
    require(path.resolve().is_relative_to(root.resolve()), "path escapes root")
    return path


def read_checked(path: Path, expected: str | None = None) -> bytes:
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and not linked(path) and info.st_nlink == 1
            and 0 < info.st_size <= MAX_FILE_BYTES, "input must be a bounded, unlinked regular file")
    raw = path.read_bytes()
    require(len(raw) == info.st_size, "input changed during read")
    if expected is not None:
        require(bool(HASH.fullmatch(expected)) and digest(raw) == expected, "source SHA-256 mismatch")
    return raw


def write_new(path: Path, raw: bytes) -> dict[str, Any]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write(raw)
    return {"sha256": digest(raw), "bytes": len(raw)}


def parse_atlas(text: str, *, expected_size: int = 2048, bootstrap: bool = False) -> dict[str, Any]:
    """Strict single-page Spine 3.8 atlas, as used by the 22 gown sources."""
    lines = [line for line in text.splitlines() if line.strip()]
    require(len(lines) >= 6 and ":" not in lines[0], "atlas page missing")
    page = lines[0].strip()
    require(PurePosixPath(page).name == page and page.endswith((".png", ".webp") if bootstrap else ".png"),
            "unsafe atlas page")
    properties: dict[str, Any] = {}
    regions: dict[str, Any] = {}
    current: dict[str, Any] | None = None
    for line in lines[1:]:
        if ":" not in line:
            require(not line[0].isspace(), "invalid atlas region name")
            name = line.strip()
            require(name not in regions, "duplicate atlas region")
            current = regions[name] = {}
            continue
        key, value = (s.strip() for s in line.split(":", 1))
        target = current if line[0].isspace() else properties
        require(target is not None and key not in target, "duplicate or misplaced atlas property")
        if key in {"size", "xy", "orig", "offset"}:
            pair = value.split(",")
            require(len(pair) == 2 and all(re.fullmatch(r"-?\d+", v.strip()) for v in pair),
                    "invalid atlas numeric pair")
            target[key] = [int(v) for v in pair]
        else:
            target[key] = value
    require(set(properties) == {"size", "format", "filter", "repeat"}, "unsupported atlas page fields")
    require(properties["size"] == [expected_size, expected_size] and properties["format"] == "RGBA8888"
            and properties["filter"] == "Linear,Linear" and properties["repeat"] == "none",
            "unsupported atlas page geometry or sampling")
    require(regions, "empty atlas")
    for region in regions.values():
        require(set(region) == {"rotate", "xy", "size", "orig", "offset", "index"},
                "unsupported atlas region fields")
        require(region["rotate"] in ("true", "false", "0", "90", "180", "270") and region["index"] == "-1",
                "unsupported rotation or index")
        require(all(v >= 0 for k in ("xy", "offset") for v in region[k])
                and all(v > 0 for k in ("size", "orig") for v in region[k]), "invalid region geometry")
        x, y = region["xy"]
        w, h = region["size"]
        packed_w, packed_h = (h, w) if region["rotate"] in ("true", "90", "270") else (w, h)
        if not bootstrap:
            require(x + packed_w <= expected_size and y + packed_h <= expected_size, "atlas region outside page")
            require(all(region["offset"][i] + region["size"][i] <= region["orig"][i] for i in (0, 1)),
                    "trimmed region outside original bounds")
    return {"page": page, "properties": properties, "regions": regions}


def derive_atlas(atlas: dict[str, Any], size: int, texture_name: str) -> tuple[bytes, dict[str, Any]]:
    require(size in (1024, 2048), "unsupported texture size")
    ratio = size / 2048
    # The text file is a parser bootstrap. Exact sidecar geometry is authoritative.
    geometry: dict[str, Any] = {
        "schema": "project-snow-spine-atlas-geometry-1", "page": texture_name,
        "page_size": [size, size], "source_page_size": [2048, 2048], "texture_scale": ratio,
        "skeleton_scale": 1, "required_before_attachment_loading": True,
        "required_geometry_adapter": "project-snow-spine-atlas-geometry-1", "regions": {},
    }
    for name, source in atlas["regions"].items():
        region = {key: [v * ratio for v in source[key]] for key in ("xy", "size", "orig", "offset")}
        degrees = {"true": 90, "false": 0}.get(source["rotate"])
        if degrees is None:
            degrees = int(source["rotate"])
        # Preserve Spine 3.8's distinct degrees and legacy rotate flag.
        region["degrees"] = degrees
        region["rotate"] = degrees == 90
        geometry["regions"][name] = region
    return atlas_bootstrap_bytes(geometry), geometry


def atlas_bootstrap_bytes(geometry: dict[str, Any]) -> bytes:
    width, height = geometry["page_size"]
    lines = [geometry["page"], f"size: {width},{height}", "format: RGBA8888", "filter: Linear,Linear", "repeat: none"]
    # Sorting matches canonical JSON sidecar ordering after reloading.
    for name, region in sorted(geometry["regions"].items()):
        lines.extend([name, f"  rotate: {region['degrees']}"])
        for key in ("xy", "size", "orig", "offset"):
            rounded = [int(np.floor(v + 0.5)) for v in region[key]]
            if key in ("size", "orig"):
                rounded = [max(1, v) for v in rounded]
            lines.append(f"  {key}: {rounded[0]}, {rounded[1]}")
        lines.append("  index: -1")
    return ("\n".join(lines) + "\n").encode("utf-8")


def validate_geometry(geometry: dict[str, Any]) -> None:
    size = geometry.get("page_size")
    require(geometry.get("schema") == "project-snow-spine-atlas-geometry-1"
            and size in ([1024, 1024], [2048, 2048])
            and geometry.get("source_page_size") == [2048, 2048]
            and geometry.get("texture_scale") == size[0] / 2048
            and geometry.get("skeleton_scale") == 1
            and geometry.get("required_before_attachment_loading") is True,
            "invalid geometry header")
    require(geometry.get("page") in ("texture.png", "texture.webp"), "invalid geometry page")
    regions = geometry.get("regions")
    require(isinstance(regions, dict) and regions, "empty geometry regions")
    for name, region in regions.items():
        require(isinstance(name, str) and bool(name.strip()) and name == name.strip()
                and isinstance(region, dict) and set(region) == {"xy", "size", "orig", "offset", "degrees", "rotate"},
                "invalid geometry region")
        require(type(region["degrees"]) is int and region["degrees"] in (0, 90, 180, 270)
                and type(region["rotate"]) is bool and region["rotate"] == (region["degrees"] == 90),
                "invalid geometry rotation")
        for key in ("xy", "size", "orig", "offset"):
            pair = region[key]
            require(isinstance(pair, list) and len(pair) == 2
                    and all(type(v) in (int, float) and math.isfinite(v) and v >= 0 for v in pair),
                    "non-finite or negative geometry coordinate")
        require(all(v > 0 for key in ("size", "orig") for v in region[key]), "empty geometry dimensions")
        width, height = region["size"]
        packed = (height, width) if region["degrees"] in (90, 270) else (width, height)
        require(all(region["xy"][i] + packed[i] <= size[i] for i in (0, 1)), "geometry UV outside page")
        require(all(region["offset"][i] + region["size"][i] <= region["orig"][i] for i in (0, 1)),
                "geometry trim outside original dimensions")


def validate_skeleton(skeleton: dict[str, Any], atlas: dict[str, Any]) -> int:
    require(str(skeleton.get("skeleton", {}).get("spine", "")).startswith("3.8."), "unsupported skeleton version")
    require(isinstance(skeleton.get("skins"), list) and skeleton.get("animations"), "invalid skeleton")
    checked = 0
    for skin in skeleton["skins"]:
        for attachments in skin.get("attachments", {}).values():
            for name, attachment in attachments.items():
                kind = attachment.get("type", "region")
                if kind in ("region", "mesh", "linkedmesh"):
                    region_name = str(attachment.get("path", name)).strip()
                    require(region_name in atlas["regions"], "attachment missing atlas region")
                    checked += 1
    require(checked > 0, "skeleton has no image attachments")
    return checked


def texture_derivative(raw: bytes, size: int) -> tuple[bytes, str, dict[str, Any]]:
    with Image.open(io.BytesIO(raw)) as source:
        require(source.format == "PNG" and source.size == (2048, 2048), "unexpected source texture")
        source.load()
        reference = source.convert("RGBA")
    if size == 1024:
        reference = reference.convert("RGBa").resize((size, size), Image.Resampling.LANCZOS).convert("RGBA")
    reference_array = np.asarray(reference, dtype=np.uint8)
    encoded = io.BytesIO()
    reference.save(encoded, **ENCODING)
    candidate = encoded.getvalue()
    with Image.open(io.BytesIO(candidate)) as decoded:
        metrics = quality_metrics(reference_array, np.asarray(decoded.convert("RGBA"), dtype=np.uint8))
    passed = _passes(metrics)
    report = {"webp_quality": 92, "webp_metrics": metrics, "webp_passed": passed,
              "thresholds": THRESHOLDS, "comparison": "pillow_decode_to_resolution_matched_reference",
              "browser_render_verified": False, "human_approval": False}
    if passed:
        return candidate, "webp", report
    if size == 2048:
        return raw, "png", report
    output = io.BytesIO()
    reference.save(output, format="PNG")
    return output.getvalue(), "png", report


def preflight(source_root: Path, source_manifest: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    source_root = source_root.absolute()
    require(source_root.is_dir() and not linked(source_root), "source root unavailable")
    raw = read_checked(source_manifest)
    manifest = json.loads(raw)
    require(manifest.get("schema") == SOURCE_SCHEMA, "unsupported source manifest")
    entries = manifest.get("entries", [])
    require(len(entries) == len(GAME_IDS) and {e.get("id") for e in entries} == set(GAME_IDS),
            "exact 22-character roster required")
    checked = []
    for entry in entries:
        gid = entry["id"]
        dirname = f"Girl{gid}_{'02' if gid == '007' else '01'}"
        base = f"sp_girl{gid}_{'02' if gid == '007' else '01'}"
        expected_paths = {"json": f"output/spine_data/Hero/{dirname}/{base}.json",
                          "atlas": f"output/spine_data/Hero/{dirname}/{base}.atlas",
                          "texture": f"output/art_spine/Hero/{dirname}/Textures/{base}.png"}
        buffers = {}
        for kind, relative in expected_paths.items():
            source = entry["files"][kind]
            require(source["path"] == relative, "source path is not the approved gown target")
            buffers[kind] = read_checked(safe_path(source_root, relative), source["sha256"])
        atlas = parse_atlas(buffers["atlas"].decode("utf-8-sig"))
        require(atlas["page"] == base + ".png", "atlas page does not match source texture")
        skeleton = json.loads(buffers["json"])
        checked.append({"entry": entry, "buffers": buffers, "atlas": atlas, "skeleton": skeleton,
                        "attachments_checked": validate_skeleton(skeleton, atlas)})
    return {"sha256": digest(raw), "schema": manifest["schema"]}, checked


def build(source_root: Path, source_manifest: Path, output_root: Path, version: str) -> Path:
    require(bool(VERSION.fullmatch(version)), "invalid version")
    output_root = output_root.absolute()
    source_root = source_root.absolute()
    for p in (output_root, *output_root.parents):
        require(not linked(p), "linked output ancestors forbidden")
    require(not output_root.resolve().is_relative_to(source_root.resolve())
            and not source_root.resolve().is_relative_to(output_root.resolve()), "output overlaps source tree")
    target = output_root / version
    staging = output_root / (version + ".incomplete")
    require(not any(p.exists() or linked(p) for p in (target, staging)), "version already exists; choose a new version")
    source_info, inputs = preflight(source_root, source_manifest)
    output_root.mkdir(parents=True, exist_ok=True)
    staging.mkdir()
    manifest = {"schema": SCHEMA, "version": version, "status": "development_only",
                "public_use_authorized": False, "human_approval": False, "runtime_included": False,
                "generated_at": datetime.now(timezone.utc).isoformat(), "source_manifest": source_info,
                "builder_sha256": digest(Path(__file__).read_bytes()),
                "quality_metrics_sha256": digest(Path(sys.modules[quality_metrics.__module__].__file__).read_bytes()),
                "engine_versions": {"python": sys.version.split()[0], "pillow": PIL.__version__,
                                    "numpy": np.__version__, "libwebp": features.version("webp"),
                                    "brotli": getattr(brotli, "__version__", None)},
                "requires_exact_atlas_geometry": True,
                "required_geometry_adapter": "project-snow-spine-atlas-geometry-1", "characters": []}
    try:
        for item in inputs:
            entry, buffers = item["entry"], item["buffers"]
            char_root = staging / "characters" / entry["id"]
            skeleton_raw = json_bytes(item["skeleton"])
            skeleton_files = {}
            for suffix, content in (("json", skeleton_raw), ("json.gz", gzip.compress(skeleton_raw, mtime=0))):
                path = char_root / ("skeleton." + suffix)
                skeleton_files[suffix] = {"path": path.relative_to(staging).as_posix(), **write_new(path, content)}
            if brotli is not None:
                path = char_root / "skeleton.json.br"
                skeleton_files["json.br"] = {"path": path.relative_to(staging).as_posix(),
                                            **write_new(path, brotli.compress(skeleton_raw, quality=9))}
            variants = []
            for size in (1024, 2048):
                image_bytes, extension, quality = texture_derivative(buffers["texture"], size)
                variant_root = char_root / str(size)
                texture_name = "texture." + extension
                atlas_bytes, geometry = derive_atlas(item["atlas"], size, texture_name)
                validate_geometry(geometry)
                assets = {}
                for name, content in ((texture_name, image_bytes), ("skeleton.atlas", atlas_bytes),
                                      ("atlas-geometry.json", json_bytes(geometry))):
                    path = variant_root / name
                    assets[name] = {"path": path.relative_to(staging).as_posix(), **write_new(path, content)}
                variants.append({"size": size, "texture_scale": size / 2048, "assets": assets, "quality": quality})
            manifest["characters"].append({"game_id": entry["id"], "display_name": entry["name"],
                "canonical_character_id": None, "source_files": {key: {"path": value["path"],
                    "sha256": value["sha256"]} for key, value in entry["files"].items() if key in buffers},
                "source_paks": entry["sourcePaks"], "source_approval": entry["review"],
                "skeleton_version": item["skeleton"]["skeleton"]["spine"],
                "attachments_checked": item["attachments_checked"], "skeleton": skeleton_files, "variants": variants})
            print(json.dumps({"character": entry["id"], "status": "built_private", "formats":
                              [next(n for n in v["assets"] if n.startswith("texture.")) for v in variants]}), flush=True)
        # A concurrent source change cannot produce a successful candidate.
        read_checked(source_manifest, source_info["sha256"])
        for item in inputs:
            for kind in item["buffers"]:
                spec = item["entry"]["files"][kind]
                read_checked(safe_path(source_root, spec["path"]), spec["sha256"])
        write_new(staging / "manifest.json", json_bytes(manifest))
        sums = []
        for path in sorted(staging.rglob("*")):
            if path.is_file():
                sums.append(f"{digest(path.read_bytes())}  {path.relative_to(staging).as_posix()}\n")
        write_new(staging / "SHA256SUMS", "".join(sums).encode("utf-8"))
        verify(staging)
        try:
            finish_directory(staging, target)
        except FileExistsError:
            raise ValueError("target appeared during build") from None
        return target
    except Exception as exc:
        write_new(staging / "BUILD_FAILED.json", json_bytes({"status": "failed_not_a_candidate",
            "exception_type": type(exc).__name__, "reason": str(exc)[:300]}))
        raise


def verify(root: Path) -> dict[str, Any]:
    require(root.is_dir() and not linked(root), "release root unavailable")
    raw = read_checked(root / "SHA256SUMS")
    seen: set[str] = set()
    for line in raw.decode("utf-8").splitlines():
        expected, relative = line.split("  ", 1)
        require(relative not in seen and relative != "SHA256SUMS", "duplicate or self-referential checksum")
        seen.add(relative)
        read_checked(safe_path(root, relative), expected)
    paths = list(root.rglob("*"))
    require(all(not linked(p) and (p.is_file() or p.is_dir()) for p in paths), "linked or special output path")
    actual = {p.relative_to(root).as_posix() for p in paths if p.is_file()}
    require(actual == seen | {"SHA256SUMS"}, "unlisted or missing output files")
    manifest = json.loads(read_checked(root / "manifest.json"))
    require(manifest.get("schema") == SCHEMA and manifest.get("status") == "development_only"
            and manifest.get("public_use_authorized") is False and manifest.get("human_approval") is False
            and manifest.get("runtime_included") is False
            and manifest.get("required_geometry_adapter") == "project-snow-spine-atlas-geometry-1",
            "invalid development-only manifest")
    require(len(manifest["characters"]) == 22
            and {c["game_id"] for c in manifest["characters"]} == set(GAME_IDS), "invalid release roster")
    referenced = {"manifest.json"}
    for char in manifest["characters"]:
        require(set(char["skeleton"]) in ({"json", "json.gz"}, {"json", "json.gz", "json.br"}),
                "invalid skeleton asset set")
        for suffix, asset in char["skeleton"].items():
            require(asset["path"] == f"characters/{char['game_id']}/skeleton.{suffix}", "unexpected skeleton path")
            referenced.add(asset["path"])
        for asset in char["skeleton"].values():
            content = read_checked(safe_path(root, asset["path"]), asset["sha256"])
            require(len(content) == asset["bytes"], "skeleton byte count mismatch")
        skeleton = read_checked(safe_path(root, char["skeleton"]["json"]["path"]), char["skeleton"]["json"]["sha256"])
        skeleton_data = json.loads(skeleton)
        require(gzip.decompress(read_checked(safe_path(root, char["skeleton"]["json.gz"]["path"]))) == skeleton,
                "gzip differs from skeleton JSON")
        if "json.br" in char["skeleton"]:
            require(brotli is not None, "brotli is needed to verify this artifact")
            require(brotli.decompress(read_checked(safe_path(root, char["skeleton"]["json.br"]["path"]))) == skeleton,
                    "brotli differs from skeleton JSON")
        require(len(char["variants"]) == 2 and {v["size"] for v in char["variants"]} == {1024, 2048},
                "missing or duplicate texture variant")
        geometries = {}
        for variant in char["variants"]:
            assets = variant["assets"]
            require(set(assets) in ({"texture.png", "skeleton.atlas", "atlas-geometry.json"},
                                    {"texture.webp", "skeleton.atlas", "atlas-geometry.json"}),
                    "invalid variant asset set")
            for name, asset in assets.items():
                require(asset["path"] == f"characters/{char['game_id']}/{variant['size']}/{name}",
                        "unexpected variant asset path")
                referenced.add(asset["path"])
            for asset in assets.values():
                content = read_checked(safe_path(root, asset["path"]), asset["sha256"])
                require(len(content) == asset["bytes"], "asset byte count mismatch")
            name = next(k for k in assets if k.startswith("texture."))
            with Image.open(safe_path(root, assets[name]["path"])) as image:
                require(image.size == (variant["size"], variant["size"])
                        and image.format == ("PNG" if name.endswith(".png") else "WEBP"),
                        "texture dimensions or format differ")
            require(name.endswith(".png") or variant["quality"]["webp_passed"]
                    and _passes(variant["quality"]["webp_metrics"]), "unqualified WebP")
            geom = json.loads(read_checked(safe_path(root, assets["atlas-geometry.json"]["path"])))
            validate_geometry(geom)
            require(geom["page"] == name, "geometry texture reference differs")
            atlas_raw = read_checked(safe_path(root, assets["skeleton.atlas"]["path"]))
            atlas = parse_atlas(atlas_raw.decode("utf-8"), expected_size=variant["size"], bootstrap=True)
            require(atlas["page"] == name and set(atlas["regions"]) == set(geom["regions"]),
                    "atlas page or region set differs")
            require(atlas_raw == atlas_bootstrap_bytes(geom), "atlas bootstrap differs from exact geometry")
            require(validate_skeleton(skeleton_data, atlas) == char["attachments_checked"],
                    "attachment coverage count differs")
            geometries[variant["size"]] = geom
            require(geom["texture_scale"] == variant["size"] / 2048 and geom["skeleton_scale"] == 1
                    and geom["page_size"] == [variant["size"], variant["size"]]
                    and geom["required_before_attachment_loading"] is True
                    and geom["required_geometry_adapter"] == manifest["required_geometry_adapter"],
                    "invalid atlas scale contract")
        small, full = geometries[1024]["regions"], geometries[2048]["regions"]
        require(set(small) == set(full), "variant region names differ")
        for name, region in full.items():
            require(all(small[name][key] == [v / 2 for v in region[key]]
                        for key in ("xy", "size", "orig", "offset"))
                    and small[name]["degrees"] == region["degrees"]
                    and small[name]["rotate"] == region["rotate"], "variant exact geometry differs")
    require(seen == referenced, "checksums contain unreferenced payloads")
    return {"schema": SCHEMA, "status": "development_only", "characters": 22, "variants": 44,
            "files_verified": len(seen), "manifest_sha256": digest(read_checked(root / "manifest.json")),
            "checksums_sha256": digest(raw), "human_approval": False}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    build_parser = sub.add_parser("build")
    build_parser.add_argument("--source-root", type=Path, required=True)
    build_parser.add_argument("--source-manifest", type=Path, required=True)
    build_parser.add_argument("--output-root", type=Path, required=True)
    build_parser.add_argument("--version", required=True)
    verify_parser = sub.add_parser("verify")
    verify_parser.add_argument("root", type=Path)
    args = parser.parse_args()
    if args.command == "build":
        root = build(args.source_root, args.source_manifest, args.output_root, args.version)
        print(json.dumps({"output": str(root), **verify(root)}, ensure_ascii=False))
    else:
        print(json.dumps(verify(args.root), ensure_ascii=False))


if __name__ == "__main__":
    main()
