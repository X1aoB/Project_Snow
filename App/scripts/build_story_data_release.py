"""Build the 1.4.1 public story metadata extension from the immutable 1.4.0 package."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))

from backend.snow_app.data_release import (  # noqa: E402
    STORY_CHANGES,
    STORY_DATA_VERSION,
    STORY_PARENT_SHA256,
    STORY_TABLES,
    DataReleaseError,
    file_sha256,
    iter_jsonl,
    require_public_document,
    verify_data_release,
)
from scripts.build_data_release import check_build_capacity, file_record  # noqa: E402


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf8", newline="\n")


def inspect_inputs(base, parent_digest, tables, data):
    from pipelines.check_story_evidence import verify_tables

    if file_sha256(base / "manifest.json") != parent_digest:
        raise DataReleaseError("parent digest mismatch")
    parent = verify_data_release(base, "2026.11.23.1")
    if any(f["path"] in STORY_TABLES for f in parent["files"]):
        raise DataReleaseError("parent contains a conflicting story side table")
    source = base / "lakehouse/documents.jsonl"
    for row in iter_jsonl(source):
        require_public_document(row)
    verify_tables(tables, data_root=data, documents_path=source)
    pages = {}
    for filename, note in zip(STORY_TABLES, STORY_CHANGES, strict=True):
        doc = json.loads((tables / Path(filename).name).read_text(encoding="utf8"))
        for row in doc["rows"]:
            pages.setdefault(row["local_path"], set()).add(note)
    credited = list(iter_jsonl(base / "ATTRIBUTION.jsonl"))
    changes = set(pages)
    for row in credited:
        path = row["source_local_path"]
        if path in pages:
            row["modifications"] = list(dict.fromkeys([*row["modifications"], *sorted(pages[path])]))
            changes.discard(path)
    if changes:
        raise DataReleaseError(f"{len(changes)} story source paths lack a parent attribution")
    return parent, credited


def build(base, parent_digest, tables, data, output, version, timestamp, *, allow_high_used_ratio=False):
    check_build_capacity(output, allow_high_used_ratio=allow_high_used_ratio)
    if version == STORY_DATA_VERSION and parent_digest != STORY_PARENT_SHA256:
        raise DataReleaseError("unexpected production parent")
    parent, credited = inspect_inputs(base, parent_digest, tables, data)
    output.mkdir(parents=True, exist_ok=True)
    target = output / version
    if target.exists() or not version or Path(version).name != version or version in {".", ".."}:
        raise DataReleaseError("invalid or already existing output version")
    with tempfile.TemporaryDirectory(dir=output, prefix=".story-build-") as scratch:
        stage = Path(scratch) / "package"
        stage.mkdir()
        for entry in parent["files"]:
            name = entry["path"]
            if name in {"ATTRIBUTION.jsonl", "LICENSES.json"}:
                continue
            dest = stage / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(base / name, dest)
            if file_sha256(dest) != entry["sha256"]:
                raise DataReleaseError(f"parent payload changed: {name}")
        with (stage / "ATTRIBUTION.jsonl").open("w", encoding="utf8", newline="\n") as fh:
            for row in credited:
                fh.write(json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n")
        license_info = json.loads((base / "LICENSES.json").read_text(encoding="utf8"))
        license_info["content"]["modifications"].extend(STORY_CHANGES)
        write_json(stage / "LICENSES.json", license_info)
        (stage / "story").mkdir()
        for name in STORY_TABLES:
            shutil.copyfile(tables / Path(name).name, stage / name)
        manifest = dict(
            parent, data_version=version, generated_at=timestamp, parent_manifest_sha256=parent_digest
        )
        manifest["files"] = [file_record(stage, f) for f in sorted(stage.rglob("*")) if f.is_file()]
        manifest["files"].sort(key=lambda row: row["path"])
        write_json(stage / "manifest.json", manifest)
        verify_data_release(stage, version)
        os.rename(stage, target)
    return target


def pin(package, *, allow_high_used_ratio=False):
    manifest = verify_data_release(package, STORY_DATA_VERSION)
    check_build_capacity(package, allow_high_used_ratio=allow_high_used_ratio)
    digest = file_sha256(package / "manifest.json")
    pointer = APP / "config/public_knowledge/data_release.json"
    contract = APP / "config/public_release_artifacts.json"
    version = json.loads(pointer.read_text(encoding="utf8"))
    artifacts = json.loads(contract.read_text(encoding="utf8"))
    version["data_version"] = manifest["data_version"]
    artifacts["artifacts"]["data"] = {"version": manifest["data_version"], "manifest_sha256": digest}
    write_json(pointer, version)
    write_json(contract, artifacts)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True, type=Path)
    parser.add_argument("--data", required=True, type=Path)
    parser.add_argument("--tables", type=Path, default=APP / "config/story_evidence")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--check-inputs", action="store_true")
    parser.add_argument(
        "--allow-high-used-ratio", action="store_true",
        help="Allow at least 70%% disk use; at least 12 GiB free is still required.",
    )
    parser.add_argument(
        "--pin", action="store_true", help="Bind a successfully verified package in the checkout"
    )
    args = parser.parse_args(argv)
    if args.check_inputs:
        if args.pin:
            parser.error("--pin requires a successful build")
        _, entries = inspect_inputs(args.base, STORY_PARENT_SHA256, args.tables, args.data)
        print(json.dumps({"parent_attributions_checked": len(entries)}))
    else:
        if args.output is None:
            parser.error("--output is required to build")
        result = args.output / STORY_DATA_VERSION
        if result.exists():
            # A previous run can finish the immutable build before writing both checkout pointers.
            # Revalidate all the bound inputs and payloads before resuming this local pin.
            if not args.pin:
                parser.error("output version exists; use --pin to verify and resume binding it")
            check_build_capacity(result, allow_high_used_ratio=args.allow_high_used_ratio)
            inspect_inputs(args.base, STORY_PARENT_SHA256, args.tables, args.data)
        else:
            result = build(
                args.base,
                STORY_PARENT_SHA256,
                args.tables,
                args.data,
                args.output,
                STORY_DATA_VERSION,
                "2026-12-01T00:00:00Z",
                allow_high_used_ratio=args.allow_high_used_ratio,
            )
        if args.pin:
            pin(result, allow_high_used_ratio=args.allow_high_used_ratio)
        print(
            json.dumps(
                {"data_version": STORY_DATA_VERSION, "manifest_sha256": file_sha256(result / "manifest.json")}
            )
        )


if __name__ == "__main__":
    main()
