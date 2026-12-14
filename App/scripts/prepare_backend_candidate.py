"""Freeze unsigned work-package trees and reconstruct be.01 using only a signed input and patches."""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import zipfile

if __package__:
    from .build_output import finish_directory
else:
    from build_output import finish_directory

BASE = "44be9765a8dd747ce2714bb3da6c182162c6824d"
BASE_TREE = "7855b6c859459682ce46682b884d3832f532f643"
RC05 = "57c0d630bb0afc7db0e837d18c6fbc7d1bd92c62bf5773e7befa8f9f574bc910"
LABELS = [*(f"BE-{n}" for n in range(1, 6)), *(f"CI-{n}" for n in range(1, 7)), "BE-6"]


def git(repo, *args, env=None, data=None):
    return subprocess.check_output(["git", "-c", "core.autocrlf=false", *args], cwd=repo, env=env, input=data)


def oid(repo, *args, env=None):
    return git(repo, *args, env=env).decode("ascii").strip()


def sha(value):
    return hashlib.sha256(value).hexdigest()


def json_bytes(obj):
    return (json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode()


def inventory(folder):
    rows = []
    for path in sorted(folder.rglob("*"), key=lambda p: p.relative_to(folder).as_posix()):
        info = path.lstat()
        if path.is_symlink() or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("unexpected link in candidate")
        if path.is_dir() or path == folder / "SHA256SUMS":
            continue
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("unexpected candidate file type")
        rows.append(f"{sha(path.read_bytes())}  {path.relative_to(folder).as_posix()}\n")
    return "".join(rows).encode()


def check_base(repo):
    git(repo, "verify-commit", BASE)
    if oid(repo, "rev-parse", BASE + "^{tree}") != BASE_TREE:
        raise ValueError("signed rc.05 input differs")


def check_candidate(folder, expected):
    receipt = json.loads((folder / "candidate-receipt.json").read_bytes())
    actual = receipt.pop("receipt_id")
    if (actual != expected or actual != sha(json_bytes(receipt)) or receipt["base_commit"] != BASE
            or receipt["baseline_receipt"] != RC05 or receipt["name"] != "be.01"
            or receipt["human_approval"] or receipt["publishable"]):
        raise ValueError("unexpected be.01 receipt")
    if (folder / "SHA256SUMS").read_bytes() != inventory(folder):
        raise ValueError("candidate checksum mismatch")
    plan_bytes = (folder / "signing-plan.json").read_bytes()
    if sha(plan_bytes) != receipt["plan_sha256"] or sha((folder / "replay.py").read_bytes()) != receipt["replayer_sha256"]:
        raise ValueError("signing plan or replayer differs")
    plan = json.loads(plan_bytes)
    if (plan["base_commit"] != BASE or plan["base_tree"] != BASE_TREE or plan["requires_user_phrase"] != "我在电脑前"
            or [row["label"] for row in plan["batches"]] != LABELS):
        raise ValueError("signing plan does not match the requested packages")
    expected_files = {"signing-plan.json", "candidate-receipt.json", "SHA256SUMS", "replay.py"}
    expected_files.update(f"patches/{label}.patch" for label in LABELS)
    if expected_files != {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()}:
        raise ValueError("unexpected files in candidate")
    return receipt, plan


def restore(repo, folder, expected, scratch):
    check_base(repo)
    receipt, plan = check_candidate(folder, expected)
    previous = BASE_TREE
    env = {**os.environ, "GIT_INDEX_FILE": str(scratch / "be.index")}
    git(repo, "read-tree", BASE, env=env)
    for row in plan["batches"]:
        patch = (folder / "patches" / (row["label"] + ".patch")).read_bytes()
        if row["base_tree"] != previous or sha(patch) != row["patch_sha256"]:
            raise ValueError("unexpected package input " + row["label"])
        git(repo, "apply", "--cached", "--binary", "--whitespace=nowarn", "-", data=patch, env=env)
        previous = oid(repo, "write-tree", env=env)
        if previous != row["expected_tree"]:
            raise ValueError("package tree differs " + row["label"])
    if previous != receipt["source_tree"]:
        raise ValueError("replayed tree differs")
    return previous


def replay(repo, candidate, expected, output):
    if output.exists():
        raise FileExistsError(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        scratch = Path(tmp)
        final = restore(repo, candidate, expected, scratch)
        destination = scratch / "source"
        with zipfile.ZipFile(io.BytesIO(git(repo, "archive", "--format=zip", final))) as archive:
            for item in archive.infolist():
                target = destination / item.filename
                if not target.resolve().is_relative_to(destination.resolve()):
                    raise ValueError("unexpected archive path")
                if not item.is_dir():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(archive.read(item))
        finish_directory(destination, output)
    return final


def build(repo, trees, output):
    check_base(repo)
    if output.exists() or list(trees) != LABELS:
        raise ValueError("new destination and all ordered package trees required")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        scratch = Path(temp)
        folder = scratch / "candidate"
        (folder / "patches").mkdir(parents=True)
        previous, batches = BASE_TREE, []
        for label, tree in trees.items():
            if len(tree) != 40 or oid(repo, "cat-file", "-t", tree) != "tree" or previous == tree:
                raise ValueError("invalid tree for " + label)
            patch = git(repo, "diff", "--no-ext-diff", "--no-renames", "--full-index", "--binary", previous, tree)
            (folder / "patches" / (label + ".patch")).write_bytes(patch)
            batches.append(dict(label=label, base_tree=previous, expected_tree=tree, patch_sha256=sha(patch)))
            previous = tree
        plan = dict(base_commit=BASE, base_tree=BASE_TREE, requires_user_phrase="我在电脑前", batches=batches)
        (folder / "signing-plan.json").write_bytes(json_bytes(plan))
        (folder / "replay.py").write_bytes(git(repo, "show", previous + ":App/scripts/prepare_backend_candidate.py"))
        receipt = dict(name="be.01", base_commit=BASE, baseline_receipt=RC05, source_tree=previous,
                       human_approval=False, publishable=False, plan_sha256=sha(json_bytes(plan)),
                       replayer_sha256=sha((folder / "replay.py").read_bytes()))
        receipt["receipt_id"] = sha(json_bytes(receipt))
        (folder / "candidate-receipt.json").write_bytes(json_bytes(receipt))
        (folder / "SHA256SUMS").write_bytes(inventory(folder))
        restore(repo, folder, receipt["receipt_id"], scratch)
        finish_directory(folder, output)
    return receipt["receipt_id"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    freeze = commands.add_parser("build")
    freeze.add_argument("--trees", type=Path, required=True)
    redo = commands.add_parser("replay")
    redo.add_argument("--candidate", type=Path, required=True)
    redo.add_argument("--receipt-id", required=True)
    for cmd in (freeze, redo):
        cmd.add_argument("--repo", type=Path, required=True)
        cmd.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "build":
        print(build(args.repo.resolve(), json.loads(args.trees.read_bytes()), args.output.resolve()))
    else:
        print(replay(args.repo.resolve(), args.candidate.resolve(), args.receipt_id, args.output.resolve()))


if __name__ == "__main__":
    main()
