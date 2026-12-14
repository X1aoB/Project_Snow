"""Preserve an unsigned work package, exact bytes and LF-normalized SHA-256."""
import argparse
from datetime import UTC, datetime
import hashlib
import difflib
import json
from pathlib import Path
import subprocess
import zipfile


def main():
    parser = argparse.ArgumentParser(); parser.add_argument("package"); parser.add_argument("--root", type=Path)
    args = parser.parse_args()
    if not args.package.replace("-", "").isalnum(): raise SystemExit("invalid package")
    root = (args.root or Path(__file__).resolve().parents[2]).resolve()
    def git(*parts): return subprocess.check_output(["git", *parts], cwd=root).decode("utf-8").strip()
    names = set(git("diff", "--name-only", "HEAD").splitlines()) | set(git("ls-files", "--others", "--exclude-standard").splitlines())
    names = sorted(n for n in names if n and not n.endswith(("SHA256SUMS", "snapshot.json")))
    target = root / "App/runtime/group-chat-packages" / args.package / datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    target.mkdir(parents=True, exist_ok=False)
    records = []; additions=deletions=0
    with zipfile.ZipFile(target/"source.zip", "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name in names:
            path = (root/name).resolve()
            if not path.is_relative_to(root): raise RuntimeError("unsafe snapshot path")
            if not path.is_file(): raise RuntimeError("deleted files require an explicit snapshot policy")
            raw = path.read_bytes(); digest = hashlib.sha256(raw).hexdigest()
            prior=subprocess.run(['git','show','HEAD:'+name],cwd=root,capture_output=True)
            added=removed=0
            if b'\0' not in raw:
                for row in difflib.ndiff(prior.stdout.decode('utf-8',errors='replace').splitlines(),raw.decode('utf-8',errors='replace').splitlines()):
                    added+=row.startswith('+ ');removed+=row.startswith('- ')
            additions+=added;deletions+=removed
            records.append({"path": name, "sha256": digest, "lf_sha256": hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest(), "bytes":len(raw),
                'status':'modified' if prior.returncode==0 else 'added','insertions':added,'deletions':removed})
            archive.writestr(name, raw)
    sums = "".join(r["sha256"] + "  " + r["path"] + "\n" for r in records)
    evidence = root / "App/docs/2.0.0" / args.package
    evidence.mkdir(parents=True, exist_ok=True)
    (evidence/"SHA256SUMS").write_text(sums, encoding="utf-8", newline="\n")
    (target/"SHA256SUMS").write_text(sums, encoding="utf-8", newline="\n")
    manifest = {"package":args.package, "branch":git("branch", "--show-current"), "base":git("rev-parse", "HEAD"),
                "signed":False, "snapshot":target.relative_to(root).as_posix(), "files":records,
                'diff_stat':{'files':len(records),'insertions':additions,'deletions':deletions},
                "archive_sha256":hashlib.sha256((target/"source.zip").read_bytes()).hexdigest()}
    (evidence/"snapshot.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2)+"\n", encoding="utf-8", newline="\n")
    print(json.dumps({"package":args.package, "files":len(records), "snapshot":manifest["snapshot"], "sha256":manifest["archive_sha256"]}))


if __name__ == "__main__": main()
