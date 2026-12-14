"""Prepare private W6 review materials; has no publishing or approval mode."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import re

APP = Path(__file__).resolve().parents[1]
RUNTIME_HASH = "91ec70eca4973bb944622a24e9a64b37af7f48467fac960218c78909051bce0f"
LICENSE_HASH = "6142ee6cc2c03d3a918793e4750ae772bd3755c534d4a35e559e301acf51ec39"
WRAPPER = b"\nexport default spine;\n"
RUNTIME = "modules/vendor/spine-webgl-3.8.95.mjs"
NOTICE = "modules/vendor/SPINE-RUNTIMES-LICENSE-3.8.95.txt"

def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()

def verify_package(package: Path) -> dict[str, bytes]:
    files = {}
    for line in (package / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
        digest, name = line.split("  ", 1)
        path = PurePosixPath(name)
        if not re.fullmatch(r"[a-f0-9]{64}", digest) or "\\" in name or path.is_absolute() or any(p in ("", ".", "..") for p in name.split("/")) or name in files:
            raise ValueError("invalid package path/hash")
        target = package / name
        if target.is_symlink() or not target.resolve().is_relative_to(package) or not target.is_file():
            raise ValueError("package file escapes or is missing")
        data = target.read_bytes()
        if sha(data) != digest:
            raise ValueError("package hash mismatch")
        files[name] = data
    actual = {p.relative_to(package).as_posix() for p in package.rglob("*") if p.is_file()} - {"SHA256SUMS"}
    if set(files) != actual:
        raise ValueError("unmanifested package files")
    return files

def prepare(package: Path, output: Path) -> dict:
    package, output = package.resolve(), output.resolve()
    if not package.is_relative_to(APP / "runtime/spine-stage-preview/versions"):
        raise ValueError("input must be a private preview version")
    if not output.is_relative_to(APP / "runtime/spine-stage-distribution") or output.exists():
        raise ValueError("use a new private review directory")
    files = verify_package(package)
    runtime, notice = files[RUNTIME], files[NOTICE]
    if not runtime.endswith(WRAPPER) or sha(runtime[:-len(WRAPPER)]) != RUNTIME_HASH or sha(notice) != LICENSE_HASH:
        raise ValueError("pinned upstream runtime/license mismatch")
    manifest = json.loads(files["preview.json"])
    if manifest.get("developmentOnly") is not True or manifest.get("humanApproval") is not False or manifest.get("publicUseAuthorized") is not False:
        raise ValueError("this tool accepts only unapproved local previews")
    gpl = (APP.parent / "LICENSE").read_bytes().replace(b"\r\n", b"\n")
    draft = (APP / "docs/spine-stage-w6-notices.md").read_bytes().replace(b"\r\n", b"\n")
    report = {
        "schema": "project-snow-spine-distribution-review-1", "status": "pending",
        "developmentOnly": True, "humanApproval": False, "publicUseAuthorized": False,
        "candidateVersion": manifest["version"], "candidateSHA256SUMS": sha((package / "SHA256SUMS").read_bytes()),
        "components": [
            {"id": "spine-webgl-3.8.95", "upstreamSHA256": RUNTIME_HASH, "wrappedSHA256": sha(runtime),
             "change": "Original bytes plus ESM export only; player is not included", "noticeSHA256": sha(notice)},
            {"id": "project-snow", "license": "GPL-3.0 text from repository", "noticeSHA256": sha(gpl), "normalization": "LF"},
        ],
        "draftSHA256": sha(draft), "copiedArtAssets": 0,
        "pending": ["GPL-3.0 and Spine distribution arrangement", "A final approved 22-character assets and provenance",
                    "human visual acceptance", "physical-device K-S3", "product K-S4/K-S5 and exact candidate receipt"],
        "rightsConclusion": None, "deploymentEnabled": False,
    }
    # All verification completes before creating the new immutable materials directory.
    output.mkdir(parents=True)
    artifacts = {"SPINE-RUNTIMES-LICENSE-3.8.95.txt": notice, "PROJECT-SNOW-GPL-3.0.txt": gpl,
                 "NOTICES-DRAFT.md": draft, "distribution-review.json": (json.dumps(report, ensure_ascii=False, indent=2) + "\n").encode()}
    for name, data in artifacts.items():
        with (output / name).open("xb") as file:
            file.write(data)
    (output / "SHA256SUMS").write_bytes("".join(f"{sha(data)}  {name}\n" for name, data in sorted(artifacts.items())).encode())
    return report

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    result = prepare(args.package, args.output)
    print(json.dumps({"status": result["status"], "publicUseAuthorized": result["publicUseAuthorized"],
                      "candidateSHA256SUMS": result["candidateSHA256SUMS"]}, indent=2))
