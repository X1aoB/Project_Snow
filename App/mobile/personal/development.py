"""Build a disposable Android test pack from two immutable inputs.

Keep all accepted 2.0 assets. Add only fingerprinted URLs exported from an
exact public web commit. No signing, release metadata, device or networking.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from mobile.personal import pack, release
from scripts import candidate_assets_210
from scripts.build_output import finish_directory

BASE_DIGEST = pack.BASE_DIGEST
write_asset = pack.write_asset


def build(base: Path, revision: str, destination: Path, reference: Path | None = None,
          *, candidate_210: Path | None = None):
    if not re.fullmatch("[0-9a-f]{40}", revision):
        raise ValueError("use the full public web commit")
    if destination.exists() or reference is not None and reference.exists():
        raise FileExistsError("choose fresh output directories")
    if candidate_210 is not None:
        for output in (destination, reference):
            if output and any(output.resolve().is_relative_to(p.resolve()) for p in (candidate_210, base)):
                raise ValueError("keep candidate and baseline inputs read-only")
        if reference and (destination.resolve().is_relative_to(reference.resolve())
                          or reference.resolve().is_relative_to(destination.resolve())):
            raise ValueError("keep the reference outside the pack")
        if base.is_symlink() or base.is_junction() or (base / "pack.json").is_symlink():
            raise ValueError("unexpected baseline path")
    raw = (base / "pack.json").read_bytes()
    if pack.sha(raw) != BASE_DIGEST:
        raise ValueError("unexpected baseline index")
    index = json.loads(raw)
    preview = candidate_assets_210.load(candidate_210, revision) if candidate_210 is not None else None
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as work:
        root = Path(work) / "pack"
        site = reference or Path(work) / "site"
        if preview is None:
            manifest = pack.export_site(site, revision=revision, reference=reference is not None)
            additions = ((url, data) for _, url, data in pack.ui_files(site, manifest))
        else:
            # Optional lab files live only in the separate reference directory.
            if reference is not None:
                manifest = pack.export_site(site, revision=revision, reference=True)
                if {url: data for _, url, data in pack.ui_files(site, manifest)} != preview.files:
                    raise ValueError("reference differs from candidate UI")
            additions = preview.files.items()
            index["candidate"] = preview.provenance
        index = pack.overlay(base, index, revision, additions, root)
        entry = index["entry"]
        if preview is None or reference is not None:
            if f'src="{entry}"' not in (site / "public_frontend/index.html").read_text("utf8"):
                raise ValueError("expected one new web entry")
        raw = json.dumps(index, sort_keys=True, separators=(",", ":")).encode()
        (root / "pack.json").write_bytes(raw)
        finish_directory(root, destination)
    result = {"source": revision, "index": pack.sha(raw), "entry": entry, "files": len(index["files"])}
    if preview is not None:
        result["candidate"] = preview.provenance
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="op", required=True)
    bundle = sub.add_parser("pack")
    bundle.add_argument("destination", type=Path)
    bundle.add_argument("--base", type=Path, required=True)
    bundle.add_argument("--revision", required=True)
    bundle.add_argument("--reference", type=Path)
    bundle.add_argument("--candidate-210", type=Path, help="verify and use a prepare_candidate_210 output")
    verify = sub.add_parser("verify")
    verify.add_argument("apk", type=Path)
    verify.add_argument("--index", required=True)
    verify.add_argument("--tools", type=Path, required=True)
    args = parser.parse_args()
    if args.op == "pack":
        result = build(args.base, args.revision, args.destination, args.reference,
                       candidate_210=args.candidate_210)
    else:
        if not re.fullmatch("[0-9a-f]{64}", args.index):
            parser.error("supply the expected development pack digest")
        release.verify_apk(args.apk, args.tools, development_digest=args.index)
        result = {"apk_sha256": release.digest(args.apk), "index": args.index, "code": release.CODE,
                  "version": release.VERSION, "apk_bytes": args.apk.stat().st_size}
    print(json.dumps(result))


if __name__ == "__main__":
    main()
