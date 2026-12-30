"""Rebuild the release-only Android inventory from the committed public selector and 2.0 pin."""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path

from mobile.personal import pack
from scripts import prepare_public_frontend as ui
from scripts.build_output import finish_directory
from scripts.candidate_assets_210 import asset_path

VERSION = "2.1.0"
CODE = 13
REPO = pack.REPO


def check_source(revision: str) -> None:
    if (not re.fullmatch("[0-9a-f]{40}", revision)
            or ui._git(REPO, "rev-parse", "--verify", "HEAD^{commit}").decode().strip() != revision):
        raise ValueError("supply the full checked-out release commit")
    if ui._git(REPO, "status", "--porcelain", "--untracked-files=all", "--",
               "App/mobile", "App/scripts", "App/" + ui.SELECTOR, *("App/" + p for p in ui.STATIC_ROOTS)):
        raise ValueError("commit the mobile and public release inputs before packaging")


def new_output(path: Path, *inputs: Path) -> None:
    if os.path.lexists(path):
        raise FileExistsError("choose a fresh output path")
    if any(path.resolve().is_relative_to(p.resolve()) for p in inputs):
        raise ValueError("keep release inputs read-only")


def public_ui(work: Path, revision: str) -> tuple[dict, dict[str, bytes]]:
    selector = ui._blob(REPO, revision, "App/" + ui.SELECTOR)
    config = ui._json(selector)
    if config.get("edition") != "current" or config.get("current_version") != VERSION:
        raise ValueError("the committed public selector must be current 2.1.0")
    # Use the exact public builder, including its fingerprint map. Never accept
    # a supplied UI directory, selector override or isolated preview receipt.
    identity, raw = ui._prepare(REPO / "App", work, candidate_210=False)
    manifest = ui._json((work / ui.MANIFEST_FILE).read_bytes())
    if (identity != ui.verify_bundle(work, expected_source_commit=revision)
            or identity["track"] != "current" or identity["version"] != VERSION
            or manifest["inputs"] != {"static_commit": revision, "selector_sha256": pack.sha(selector)}):
        raise ValueError("release frontend provenance mismatch")
    fingerprints = ui._json(raw)
    urls = [*fingerprints["assets"].values(), *fingerprints["scene_assets"].values()]
    paths = {url: asset_path(url) for url in urls}
    entry = fingerprints["assets"]["/app.js"]
    expected = set(fingerprints["files"].values()) | set(fingerprints["scene_files"].values())
    if (len(paths) != len(urls) or set(paths.values()) != expected
            or [url for url in urls if pack.ENTRY.fullmatch(url)] != [entry]
            or f'src="{entry}"' not in (work / "public_frontend/index.html").read_text("utf-8")):
        raise ValueError("ambiguous release frontend assets")
    digests = {record["path"]: record["sha256"] for record in manifest["files"]}
    files = {url: data for _, url, data in pack.ui_files(work, fingerprints)}
    if files.keys() != paths.keys() or any(
        pack.sha(data) != digests.get(paths[url]) for url, data in files.items()
    ):
        raise ValueError("release assets differ from the public bundle")
    provenance = {
        "app_version": VERSION,
        "source_commit": revision,
        "entry": entry,
        "asset_count": len(files),
        "bundle_sha256": identity["bundle_sha256"],
        "selector_sha256": pack.sha(selector),
        "ui_assets_sha256": pack.sha(ui._canonical(fingerprints) + b"\n"),
    }
    return provenance, files


def rebuild(base: Path, revision: str, destination: Path | None = None,
            reference: Path | None = None) -> dict:
    """Without a destination, independently derive the expected index for APK verification."""
    check_source(revision)
    if (base.is_symlink() or getattr(base, "is_junction", lambda: False)()
            or (base / "pack.json").is_symlink()):
        raise ValueError("unexpected baseline path")
    baseline = (base / "pack.json").read_bytes()
    if pack.sha(baseline) != pack.BASE_DIGEST:
        raise ValueError("unexpected baseline index")
    if destination is not None:
        new_output(destination, base)
        if reference is not None:
            new_output(reference, base, destination)
            new_output(destination, reference)
        destination.parent.mkdir(parents=True, exist_ok=True)
    elif reference is not None:
        raise ValueError("only the pack step may export a reference")

    with tempfile.TemporaryDirectory(dir=destination.parent if destination else None) as scratch:
        work = Path(scratch)
        provenance, files = public_ui(work / "ui", revision)
        if reference is not None:
            manifest = pack.export_site(reference, revision=revision, reference=True)
            if {url: data for _, url, data in pack.ui_files(reference, manifest)} != files:
                raise ValueError("reference differs from the release UI")
        root = work / "pack" if destination else None
        index = pack.overlay(base, ui._json(baseline), revision, files.items(), root)
        index["release"] = provenance
        raw = ui._canonical(index)
        check_source(revision)
        if root is not None:
            (root / "pack.json").write_bytes(raw)
            finish_directory(root, destination)
    return {"source": revision, "index": pack.sha(raw), "entry": index["entry"], "files": len(index["files"]),
            "base_sha256": pack.BASE_DIGEST, "release": provenance}
