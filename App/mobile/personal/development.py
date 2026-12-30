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

BASE_DIGEST = "ba78f4b717f1f3ede1652c13370d3abc8d6cdbc288916be3eaf0d3fdaf995ed5"


def write_asset(root: Path, files: dict, url: str, data: bytes, expected: str | None = None):
    if (not url.startswith("/") or not all(map(pack.PART.fullmatch, url[1:].split("/")))
            or ".." in url or not 0 < len(data) <= 16 * 1024 * 1024):
        raise ValueError("unexpected asset")
    digest = pack.sha(data)
    if expected is not None and digest != expected or url in files and files[url] != digest:
        raise ValueError("altered or conflicting asset")
    if url in files:
        return False
    target = root / "resident" / url[1:]
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("xb") as out:
        out.write(data)
    files[url] = digest
    return True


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
        files, entries = {}, []
        for url, expected in index["files"].items():
            source = base / "resident" / url[1:]
            if source.is_symlink() or not source.resolve().is_relative_to(base.resolve()):
                raise ValueError("unexpected baseline path")
            write_asset(root, files, url, source.read_bytes(), expected)
        added = {"count": 0, "bytes": 0}
        for url, data in additions:
            if pack.ENTRY.fullmatch(url):
                entries.append(url)
            if write_asset(root, files, url, data):
                added["count"] += 1
                added["bytes"] += len(data)
        if len(entries) != 1 or entries[0] in index["files"]:
            raise ValueError("expected one new web entry")
        if preview is None or reference is not None:
            if f'src="{entries[0]}"' not in (site / "public_frontend/index.html").read_text("utf8"):
                raise ValueError("expected one new web entry")
        index["public200"] = {"source": index["source"], "entry": index["entry"], "index": BASE_DIGEST}
        index["sets"]["public200"] = index["sets"]["ui"]
        index["sets"]["ui"] = added
        index.update(entry=entries[0], source=revision, files=files)
        raw = json.dumps(index, sort_keys=True, separators=(",", ":")).encode()
        (root / "pack.json").write_bytes(raw)
        finish_directory(root, destination)
    result = {"source": revision, "index": pack.sha(raw), "entry": entries[0], "files": len(files)}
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
