"""Select only the immutable UI bytes of a locally rebuilt 2.1.0 preview."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from mobile.personal import pack
from scripts import prepare_candidate_210 as candidate
from scripts import prepare_public_frontend as ui
from scripts.prepare_candidate_210 import require


@dataclass(frozen=True)
class CandidateUI:
    provenance: dict
    files: dict[str, bytes]

    @property
    def entry(self) -> str:
        return self.provenance["entry"]


def asset_path(url: str) -> str:
    """Apply the same URL boundaries as the native shells, before looking up any path."""
    directory = url.rpartition("/")[0]
    if url.endswith((".js", ".mjs", ".css")):
        allowed = directory in {"", "/ui", "/privacy", "/modules", "/modules/character-stage", "/shared"}
    else:
        allowed = url.startswith(("/assets/", "/shared/brand/"))
    require(allowed and len(url) <= 378 and pack.HASHED.fullmatch(url), "invalid candidate UI URL")
    return ("frontend" if url.startswith(("/shared/", "/assets/immersive/")) else "public_frontend") + url


def load(folder: Path, revision: str) -> CandidateUI:
    """Rebuild from HEAD and run the isolated API probe. Never trust a supplied receipt alone."""
    require(re.fullmatch(r"[a-f0-9]{40}", revision), "supply the full candidate commit")
    expected = {"public-ui", "candidate.json", "ui-assets.json", "api.env"}
    require(folder.is_dir() and not folder.is_symlink() and not folder.is_junction()
            and {p.name for p in folder.iterdir()} == expected, "expected an isolated candidate directory")
    summary = candidate.build(folder, verify=True)
    frontend = summary["frontend"]
    require(summary["source_commit"] == revision, "candidate revision differs from HEAD")
    require(summary["schema_version"] == "project-snow-isolated-preview-1"
            and summary["app_version"] == frontend["version"] == "2.1.0"
            and frontend["track"] == "current", "expected the isolated 2.1.0 preview")

    # Bind the bytes we actually consume to the rebuild, even if an input is
    # replaced after verification. The URL fingerprint alone is only 16 hex digits.
    web = folder / "public-ui"
    raw = (folder / "ui-assets.json").read_bytes()
    require(pack.sha(raw) == summary["sha256"]["ui-assets.json"], "candidate asset list changed")
    manifest = ui._json(raw)
    records = ui._json((web / ui.MANIFEST_FILE).read_bytes())["files"]
    require(pack.sha(ui._canonical(records)) == frontend["bundle_sha256"], "candidate inventory changed")
    digests = {item["path"]: item["sha256"] for item in records}
    urls = [*manifest["assets"].values(), *manifest["scene_assets"].values()]
    paths = {url: asset_path(url) for url in urls}
    require(len(paths) == len(urls) == summary["asset_count"]
            and set(paths.values()) == set(manifest["files"].values()) | set(manifest["scene_files"].values())
            and [url for url in urls if pack.ENTRY.fullmatch(url)] == [summary["entry"]]
            and manifest["assets"].get("/app.js") == summary["entry"], "candidate UI inventory mismatch")
    files = {}
    for _, url, data in pack.ui_files(web, manifest):
        require(0 < len(data) <= 16 * 1024 * 1024 and pack.sha(data) == digests.get(paths[url]),
                "candidate UI bytes changed")
        files[url] = data
    require(files.keys() == paths.keys(), "incomplete candidate UI")
    provenance = {key: summary[key] for key in ("app_version", "source_commit", "entry", "asset_count")}
    provenance.update(bundle_sha256=frontend["bundle_sha256"], ui_assets_sha256=pack.sha(raw))
    return CandidateUI(provenance, files)
