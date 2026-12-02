"""Validation helpers for immutable production data releases."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

STORY_DATA_VERSION = "2026.12.01.1"
STORY_PARENT_SHA256 = "a081b62590be8dabaa7db0e0e5c0bdfe24c24398799a8b26088299fdd7db58d7"
STORY_PARENT_INVENTORY = "c669719eba9255bf3bd08296b655d6f118b5610d43e78384b8044b008f35acbb"
STORY_TABLES = ("story/annotations.v1.json", "story/retained_lines.v1.json")
STORY_TABLE_SHA256 = {
    "story/annotations.v1.json": "2fa6adb3f616d10c447c46b41f7e7bdbeeb0b59b18274032493e6ec10a3f998f",
    "story/retained_lines.v1.json": "40c890d43b7e2c5698f958c487bef9a716429a4422dfd713bb59f72f43a8f25a",
}
STORY_CHANGES = (
    "Added position and speaker labels based on comparison with client story structure",
    "Recorded fingerprints of selected BWiki lines for future source checks",
)


class DataReleaseError(RuntimeError):
    pass


def file_sha256(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            hasher.update(block)
    return hasher.hexdigest()


def iter_jsonl(path: Path) -> Iterator[dict[str, Any]]:
    with path.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                raise DataReleaseError(f"invalid JSONL in {path.name} at line {line_number}") from exc
            if not isinstance(row, dict):
                raise DataReleaseError(f"non-object JSONL row in {path.name} at line {line_number}")
            yield row


def require_public_document(row: dict[str, Any]) -> None:
    if str(row.get("source_type", "")).startswith("game_") or (
        row.get("source_origin") == "game" or (row.get("metadata") or {}).get("source_origin") == "game"
    ):
        raise DataReleaseError("game-source documents are outside the public data declaration")


def _verify_story_extension(root: Path, manifest: dict[str, Any], paths: set[str], licenses: dict[str, Any]) -> None:
    if not set(STORY_TABLES) <= paths or manifest.get("parent_manifest_sha256") != STORY_PARENT_SHA256:
        raise DataReleaseError("story release is missing its parent or side tables")
    replacements = {"ATTRIBUTION.jsonl", "LICENSES.json", *STORY_TABLES}
    table_hashes = {row["path"]: row["sha256"] for row in manifest["files"] if row["path"] in STORY_TABLES}
    if table_hashes != STORY_TABLE_SHA256:
        raise DataReleaseError("story side tables differ from the reviewed release")
    inherited = sorted(
        (row for row in manifest["files"] if row["path"] not in replacements), key=lambda r: r["path"]
    )
    payload = {"statistics": manifest.get("statistics"), "files": inherited}
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    if digest != STORY_PARENT_INVENTORY:
        raise DataReleaseError("story release does not preserve the approved parent corpus and indexes")
    if not set(STORY_CHANGES) <= set(licenses["content"].get("modifications", [])):
        raise DataReleaseError("story release modifications missing from licence declaration")
    credits = {
        row["source_local_path"]: set(row["modifications"])
        for row in iter_jsonl(root / "ATTRIBUTION.jsonl")
    }
    for table, change in zip(STORY_TABLES, STORY_CHANGES, strict=True):
        pages = json.loads((root / table).read_text(encoding="utf8"))["rows"]
        if any(change not in credits.get(row["local_path"], ()) for row in pages):
            raise DataReleaseError("story source page lacks its transformation credit")


def _release_file(root: Path, relative: str) -> Path:
    relative_path = Path(relative)
    if relative_path.is_absolute() or ".." in relative_path.parts:
        raise DataReleaseError(f"unsafe release path: {relative}")
    resolved = (root / relative_path).resolve()
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise DataReleaseError(f"release path escapes root: {relative}") from exc
    return resolved


def verify_data_release(root: Path, expected_version: str | None = None) -> dict[str, Any]:
    root = root.resolve()
    manifest_path = root / "manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise DataReleaseError("missing or invalid data release manifest") from exc
    if manifest.get("schema_version") != "project-snow-data-release-3":
        raise DataReleaseError("unsupported data release schema")
    if manifest.get("private_candidate") is not False:
        raise DataReleaseError("data release is not approved for public use")
    if manifest.get("public_release_status") != "verified_against_bwiki_source_declaration":
        raise DataReleaseError("data release licence review is incomplete")
    version = str(manifest.get("data_version") or "")
    if not version or (expected_version is not None and version != expected_version):
        raise DataReleaseError("data release version mismatch")
    files = manifest.get("files")
    if not isinstance(files, list) or not files:
        raise DataReleaseError("data release contains no files")
    seen: set[str] = set()
    for item in files:
        if not isinstance(item, dict):
            raise DataReleaseError("invalid data release file entry")
        relative = str(item.get("path") or "")
        if not relative or relative in seen:
            raise DataReleaseError("duplicate or empty data release path")
        seen.add(relative)
        path = _release_file(root, relative)
        if not path.is_file():
            raise DataReleaseError(f"missing data release file: {relative}")
        if path.stat().st_size != int(item.get("bytes") or -1):
            raise DataReleaseError(f"data release size mismatch: {relative}")
        if file_sha256(path) != str(item.get("sha256") or ""):
            raise DataReleaseError(f"data release digest mismatch: {relative}")
    if "ATTRIBUTION.jsonl" not in seen or "LICENSES.json" not in seen:
        raise DataReleaseError("data release lacks public attribution files")
    for row in iter_jsonl(root / "ATTRIBUTION.jsonl"):
        if not all(
            str(row.get(field) or "").strip()
            for field in (
                "canonical_url",
                "source_revision_id",
                "source_revision_timestamp",
                "source_license_url",
                "contributors_url",
            )
        ):
            raise DataReleaseError("data attribution contains an unverified source")
        if not isinstance(row.get("modifications"), list) or not row["modifications"]:
            raise DataReleaseError("data attribution lacks transformation details")
    try:
        licenses = json.loads((root / "LICENSES.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise DataReleaseError("invalid data licence manifest") from exc
    content_license = licenses.get("content") if isinstance(licenses, dict) else None
    if not isinstance(content_license, dict) or content_license.get("version") != "4.0":
        raise DataReleaseError("data content licence version is not verified")
    if version == STORY_DATA_VERSION:
        _verify_story_extension(root, manifest, seen, licenses)
    return manifest
