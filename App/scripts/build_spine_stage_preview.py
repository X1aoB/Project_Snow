"""Rebuild the private W2 preview using pinned local inputs; never downloads anything."""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from build_spine_stage_assets import digest, json_bytes, read_checked, safe_path, verify, write_new

APP = Path(__file__).resolve().parents[1]
RUNTIME_HASH = "91ec70eca4973bb944622a24e9a64b37af7f48467fac960218c78909051bce0f"
LICENSE_HASH = "6142ee6cc2c03d3a918793e4750ae772bd3755c534d4a35e559e301acf51ec39"
INDEX_HASH = "4d7a56840ec3fb7bd210ab2e6cd12dd70c69d03a26d4e44b50c26ffae778b8e2"
W1_HASH = "a2007e091145b6635d5d8af063950f3c351709526cd1e84ae206c38de1ef6e95"
MAPPING_HASH = "f646b9ed1f9d065148c8cfd2dac553b8767cd2f48f330dda67aaf69aa42630b7"


def build(w1: Path, reference_index: Path, vendor: Path, output_root: Path, version: str, mapping_draft: Path, mix_profile: Path | None = None) -> Path:
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,79}", version):
        raise ValueError("invalid version")
    w1, reference_index, vendor, output_root = [p.resolve() for p in (w1, reference_index, vendor, output_root)]
    # Preview packages cannot be placed into public_frontend or the read-only source directories.
    if not output_root.is_relative_to(APP / "runtime"):
        raise ValueError("preview output must be below this worktree's App/runtime")
    target = output_root / version
    incomplete = output_root / (version + ".incomplete")
    if target.exists() or incomplete.exists():
        raise ValueError("version already exists; preserve it and choose a new version")
    manifest_raw = read_checked(w1 / "manifest.json", W1_HASH)
    verify(w1)
    manifest = json.loads(manifest_raw)
    index_raw = read_checked(reference_index, INDEX_HASH)
    index = json.loads(index_raw)
    mapping = json.loads(read_checked(mapping_draft.resolve(), MAPPING_HASH))["mapping"]
    registry_path = APP / "backend/snow_app/mvp_character_registry.json"
    registry_raw = read_checked(registry_path).replace(b"\r", b"")
    if digest(registry_raw) != "b9b953c60f67ad83ad01a7dd03fb594a0223ec85f89fb5eb8f63378c4519c471":
        raise ValueError("normalized registry hash mismatch")
    profile_raw = read_checked(mix_profile) if mix_profile else None
    profile = json.loads(profile_raw) if profile_raw else None
    if profile and (profile["mappingSha256"] != MAPPING_HASH or profile["schema"] != "project-snow-spine-mix-profile-1"):
        raise ValueError("mix profile identity mismatch")
    if profile and (profile["scriptSha256"] != digest(read_checked(APP / "scripts/measure_spine_stage.mjs"))
                    or profile["adapterSha256"] != digest(read_checked(APP / "public_frontend/modules/character-stage/animation.mjs"))):
        raise ValueError("mix profile must be remeasured after adapter changes")
    registry = {c["character_id"] for c in json.loads(registry_raw)["characters"]}
    entries = {e["game_id"]: e for e in index["entries"]}
    if len(entries) != 22 or {e["character_id"] for e in entries.values()} != registry:
        raise ValueError("registry binding mismatch")
    runtime = read_checked(vendor / "spine-webgl-3.8.95.js", RUNTIME_HASH)
    license_text = read_checked(vendor / "SPINE-RUNTIMES-LICENSE-3.8.95.txt", LICENSE_HASH)
    reference_root = Path(index["reference_root"]).resolve()
    incomplete.mkdir(parents=True)
    try:
        def copy_asset(file: dict, root: Path, prefix: str = "assets/") -> dict:
            raw = read_checked(safe_path(root, file["path"]), file["sha256"])
            path = prefix + file["path"]
            dest = incomplete / path
            if not dest.exists():
                write_new(dest, raw)
            elif read_checked(dest) != raw:
                raise ValueError("asset path collision")
            return {"path": path, "sha256": digest(raw), "bytes": len(raw)}

        characters = []
        for character in manifest["characters"]:
            entry = entries[character["game_id"]]
            for kind in ("json", "atlas", "texture"):
                if character["source_files"][kind]["sha256"] != entry["source_draft_files"][kind]["sha256"]:
                    raise ValueError("reference source identity mismatch")
            skeleton = copy_asset(character["skeleton"]["json"], w1)
            data = json.loads(read_checked(w1 / character["skeleton"]["json"]["path"]))
            # Local raw-animation preview only. Draft neutral is not an approved 18-state mapping.
            idle = mapping[character["game_id"]]["neutral"]["loop"]
            if idle not in data["animations"]:
                raise ValueError("draft neutral is not in this skeleton")
            variants = {}
            for variant in character["variants"]:
                assets = variant["assets"]
                texture_name = next(name for name in assets if name in ("texture.webp", "texture.png"))
                texture = copy_asset(assets[texture_name], w1)
                texture["mediaType"] = "image/webp" if texture_name.endswith("webp") else "image/png"
                variants[str(variant["size"])] = {"atlas": copy_asset(assets["skeleton.atlas"], w1),
                    "geometry": copy_asset(assets["atlas-geometry.json"], w1), "texture": texture}
            neutral = copy_asset(entry["expressions"]["neutral"]["stage"], reference_root, "static/")
            expressions = {}
            for state, item in mapping[character["game_id"]].items():
                # No A hold animation exists yet: real-source oneshots remain neutral in this draft.
                # The adapter's enter/hold path is exercised with synthetic fixtures instead.
                expressions[state] = {**item, "enter": None, "approved": False, "tier": "draft",
                    "deferred_enter": item["enter"], "mix": (profile or {}).get("profiles", {}).get(character["game_id"], {}).get(item["loop"], {})}
            mapping_raw = json_bytes({"developmentOnly": True, "approved": False, "expressions": expressions})
            mapping_path = f"assets/mappings/{character['game_id']}.json"
            write_new(incomplete / mapping_path, mapping_raw)
            mapping_file = {"path": mapping_path, "sha256": digest(mapping_raw), "bytes": len(mapping_raw)}
            characters.append({"characterId": entry["character_id"], "gameId": character["game_id"],
                "label": entry["canonical_name"], "animation": idle, "animations": list(data["animations"]),
                "skeleton": skeleton, "variants": variants, "neutral": neutral, "mapping": mapping_file})
        source_root = APP / "public_frontend/modules/character-stage"
        for file in sorted(source_root.glob("*.mjs")):
            write_new(incomplete / "modules" / file.name, read_checked(file))
        # Preserve upstream bytes and license; only an ESM export is appended in the private copy.
        write_new(incomplete / "modules/vendor/spine-webgl-3.8.95.mjs", runtime + b"\nexport default spine;\n")
        write_new(incomplete / "modules/vendor/SPINE-RUNTIMES-LICENSE-3.8.95.txt", license_text)
        for file in sorted((APP / "public_frontend_src/spine-stage/preview").iterdir()):
            if file.is_file():
                write_new(incomplete / file.name, read_checked(file))
        # Inert product DOM/CSS fixture: no app.js, preloads, backend calls or persistence.
        product_html = (APP / "public_frontend/index.html").read_text(encoding="utf-8")
        product_html = re.sub(r"<script\b[^>]*>.*?</script>", "", product_html, flags=re.S | re.I)
        product_html = re.sub(r"<link\b[^>]*>", "", product_html, flags=re.I)
        product_html = re.sub(r"<img\b[^>]*>", "", product_html, flags=re.I)
        product_html = product_html.replace('data-snow-hold="1"', 'data-ui="snow-adv"')
        product_html = product_html.replace('data-channel="text"', 'data-channel="in_person"')
        product_html = product_html.replace('id="in-person-surface" class="in-person-surface" data-scene="generic" aria-label="面对面场景" hidden',
                                            'id="in-person-surface" class="in-person-surface" data-scene="generic" aria-label="面对面场景"')
        product_html = product_html.replace('id="text-surface"', 'hidden id="text-surface"')
        sheets = [(APP / "frontend/shared/immersive.css", "layout-immersive.css"),
                  (APP / "public_frontend/app.css", "layout-app.css"), (APP / "public_frontend/snow-adv.css", "layout-adv.css")]
        for path, name in sheets:
            write_new(incomplete / name, read_checked(path).replace(b"\r\n", b"\n"))
        product_html = product_html.replace('</head>', ''.join(f'<link rel="stylesheet" href="{name}">' for _, name in sheets) + '</head>')
        product_html = product_html.replace('</body>', '<script type="module" src="layout-probe.mjs"></script></body>')
        write_new(incomplete / "product-layout.html", product_html.encode("utf-8"))
        preview = {"schema": "project-snow-spine-preview-1", "version": version, "developmentOnly": True,
            "publicUseAuthorized": False, "humanApproval": False, "runtime": "spine-webgl-3.8.95",
            "characters": characters, "inputs": {"w1_manifest": W1_HASH, "reference_index": INDEX_HASH,
            "registry": digest(registry_raw), "runtime": RUNTIME_HASH, "license": LICENSE_HASH, "neutral_preview_draft": MAPPING_HASH,
            "mix_profile": digest(profile_raw) if profile_raw else None, "builder": digest(read_checked(Path(__file__)))}}
        raw = json_bytes(preview)
        write_new(incomplete / "preview.json", raw)
        # Fixed manifest URL/hash/size is compiled into the local entry, not supplied by URL parameters.
        write_new(incomplete / "preview-config.mjs", ("export default " + json.dumps({"path": "preview.json", "bytes": len(raw), "sha256": digest(raw)}) + ";\n").encode())
        # Verify copied outputs and inputs again; no mutable symlinks or links to private source files.
        for character in characters:
            files = [character["skeleton"], character["neutral"], character["mapping"]]
            files += [f for variant in character["variants"].values() for f in variant.values()]
            for file in files:
                read_checked(incomplete / file["path"], file["sha256"])
        read_checked(reference_index, INDEX_HASH)
        read_checked(w1 / "manifest.json", W1_HASH)
        sums = "".join(f"{digest(read_checked(p))}  {p.relative_to(incomplete).as_posix()}\n"
                       for p in sorted(incomplete.rglob("*")) if p.is_file())
        write_new(incomplete / "SHA256SUMS", sums.encode())
        incomplete.rename(target)
        return target
    except Exception:
        write_new(incomplete / "BUILD_FAILED.json", json_bytes({"status": "incomplete", "next": "preserve this directory; use a new version"}))
        raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--w1", required=True, type=Path)
    parser.add_argument("--reference-index", required=True, type=Path)
    parser.add_argument("--vendor", required=True, type=Path)
    parser.add_argument("--mapping-draft", required=True, type=Path)
    parser.add_argument("--mix-profile", type=Path)
    parser.add_argument("--output-root", type=Path, default=APP / "runtime/spine-stage-preview/versions")
    parser.add_argument("--version", required=True)
    args = parser.parse_args()
    print(build(args.w1, args.reference_index, args.vendor, args.output_root, args.version, args.mapping_draft, args.mix_profile))
