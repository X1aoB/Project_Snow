"""Freeze and replay the two rc.05 changes on the signed rc.04 commit.

The candidate contains the public source projection. The sibling local companion
holds both complete Git patches and the optional loopback implementation.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "App"))
from ops.verify_spine_release import verify as verify_spine
from scripts.build_output import finish_directory
from scripts.prepare_communicator_200 import fingerprint, git, oid, tree_entries, update
from scripts.prepare_group_candidate import extract_archive
from scripts.prepare_group_main_candidate import digest, dump, verify_source_tree

BASE_COMMIT = "6fd712e07daa97b755d12af218057f5b01e7c17b"
BASE_TREE = "00761aa1dfe4e0f7a5f886ea205078c7e8eb25ea"
RC04_ID = "e2e9f4d681819aaa99275763aa509d0c3755df139da94d837b92350369d80301"
RC04_SUMS = "b645113fb873bfc32090095dfe36d10778594ca76a6d3e9967de43d173148568"
PRIVATE = "App/scripts/local_communicator_voice"
BATCHES = (("C-N16", "修正通讯器预览、群操作与记忆"), ("C-N17", "接入本机语音与候选交付"))
SCHEMA = "communicator-local-review-rc.05"
OID = re.compile("[0-9a-f]{40}")
SHA = re.compile("[0-9a-f]{64}")


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def ordinary_file_or_directory(path):
    info = path.lstat()
    return ((stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode))
            and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def checked_inventory(directory, *, skip_manifest=False):
    """Reject symlinks and Windows reparse points before traversing any child."""
    if not ordinary_file_or_directory(directory) or not directory.is_dir():
        raise ValueError("expected an ordinary bundle directory")
    rows = {}
    for parent, dirs, files in os.walk(directory):
        for name in dirs + files:
            path = Path(parent) / name
            if not ordinary_file_or_directory(path):
                raise ValueError("links and non-regular entries are not bundle inputs")
        for name in files:
            path = Path(parent) / name
            if not skip_manifest or path != directory / "SHA256SUMS":
                rows[path.relative_to(directory).as_posix()] = sha(path)
    return rows


def checksum_bytes(rows):
    return "".join(f"{rows[n]}  {n}\n" for n in sorted(rows)).encode("utf-8")


def check_manifest(directory):
    rows = checked_inventory(directory, skip_manifest=True)
    if (directory / "SHA256SUMS").read_bytes() != checksum_bytes(rows):
        raise ValueError("bundle file set or content differs from its checksums")
    return rows


def scope_digest(rows, prefix):
    return digest([{"path": n[len(prefix):], "sha256": rows[n]} for n in sorted(rows) if n.startswith(prefix)])


def verify_signed_input(repo):
    git(repo, "verify-commit", BASE_COMMIT)
    if oid(repo, "rev-parse", BASE_COMMIT + "^{tree}") != BASE_TREE:
        raise ValueError("the signed rc.04 input tree differs")


def check_private_files(entries):
    # Only executable source belongs here. Generated maps, credentials, media
    # and budgets belong exclusively to the separate private runtime directory.
    paths = sorted(n for n in entries if n.startswith(PRIVATE + "/"))
    if not paths:
        raise ValueError("missing local companion implementation")
    for n in paths:
        p = PurePosixPath(n[len(PRIVATE) + 1:])
        if any(s.startswith(".") or s == "__pycache__" for s in p.parts) or p.suffix not in {".py", ".js", ".mjs", ".css"}:
            raise ValueError("local companion accepts source files only")
    return paths


def public_projection(repo, tree, scratch):
    entries = tree_entries(repo, tree)
    private = check_private_files(entries)
    implementation = {entries[n][1] for n in private if git(repo, "cat-file", "blob", entries[n][1]).strip()}
    if any(blob in implementation for name, (_, blob) in entries.items() if not name.startswith(PRIVATE + "/")):
        raise ValueError("private companion source was duplicated outside its directory")
    if any(mode not in {"100644", "100755"} for mode, blob in entries.values()):
        raise ValueError("candidate contains a non-regular Git file")
    env = {**os.environ, "GIT_INDEX_FILE": str(scratch / "projection.index")}
    git(repo, "read-tree", tree, env=env)
    update(repo, env, {name: None for name in private})
    return oid(repo, "write-tree", env=env)


def write_patches(repo, n16_tree, final_tree, companion):
    previous = BASE_TREE
    rows = []
    for (label, title), tree in zip(BATCHES, (n16_tree, final_tree), strict=True):
        if not OID.fullmatch(tree) or oid(repo, "cat-file", "-t", tree) != "tree" or tree == previous:
            raise ValueError("each work package needs its own exact Git tree")
        patch = git(repo, "diff", "--no-ext-diff", "--no-renames", "--full-index", "--binary", previous, tree)
        (companion / "patches" / (label + ".patch")).write_bytes(patch)
        rows.append(dict(label=label, description=title, base_tree=previous, expected_tree=tree,
                         additional_merge_parent=None, patch_sha256=hashlib.sha256(patch).hexdigest()))
        previous = tree
    return {"base_commit": BASE_COMMIT, "base_tree": BASE_TREE, "requires_user_phrase": "我在电脑前", "batches": rows}


def verify_plan(plan, receipt):
    if (plan.get("base_commit") != BASE_COMMIT or plan.get("base_tree") != BASE_TREE
            or plan.get("requires_user_phrase") != "我在电脑前" or [b["label"] for b in plan["batches"]] != [k for k, _ in BATCHES]):
        raise ValueError("unexpected rc.05 signing plan")
    previous = BASE_TREE
    for row in plan["batches"]:
        if (row["base_tree"] != previous or row["additional_merge_parent"] is not None
                or not OID.fullmatch(row["expected_tree"]) or not SHA.fullmatch(row["patch_sha256"])
                or row["expected_tree"] == previous):
            raise ValueError("invalid signing tree or patch")
        previous = row["expected_tree"]
    if previous != receipt["source_tree"]:
        raise ValueError("signed tree target differs from receipt")


def verify_review_bundle(candidate, expected_id=None):
    rows = check_manifest(candidate)
    receipt = json.loads((candidate / "candidate-receipt.json").read_bytes())
    rid = digest({k: v for k, v in receipt.items() if k != "receipt_id"})
    if (receipt.get("schema") != SCHEMA or rid != receipt["receipt_id"]
            or expected_id is not None and expected_id != rid or receipt["base"] != BASE_COMMIT
            or receipt["previous_receipt_id"] != RC04_ID or receipt["source_commit"] is not None
            or receipt["publishable"] is not False or receipt["human_approval"] is not False):
        raise ValueError("unexpected rc.05 receipt")
    roots = {n.split("/")[0] for n in rows}
    if roots != {"candidate-receipt.json", "signing-plan.json", "source", "frontend", "spine", "motion-review"}:
        raise ValueError("unexpected file in the candidate")
    if any("local_communicator_voice" in PurePosixPath(n).parts for n in rows):
        raise ValueError("private companion source in the candidate")
    plan = json.loads((candidate / "signing-plan.json").read_bytes())
    if rows["signing-plan.json"] != receipt["signing_plan_sha256"]:
        raise ValueError("signing plan checksum mismatch")
    verify_plan(plan, receipt)
    for prefix, field in (("source/", "source_sha256"), ("frontend/", "frontend_sha256"),
                          ("spine/", "spine_bundle_sha256"), ("motion-review/public/", "motion_sha256")):
        if scope_digest(rows, prefix) != receipt[field]:
            raise ValueError("candidate projection differs: " + prefix)
    if verify_spine((candidate / "spine").resolve(), receipt["spine"]["sha256"]) != receipt["spine"]:
        raise ValueError("unexpected Spine release")
    return plan, receipt


def verify_companion(companion, plan, receipt):
    rows = check_manifest(companion)
    if sha(companion / "SHA256SUMS") != receipt["sidecar_sha256"]:
        raise ValueError("local companion differs from the candidate receipt")
    files = {n[7:]: v for n, v in rows.items() if n.startswith("source/")}
    paths = check_private_files(files)
    expected = {"source/" + n for n in paths}
    for batch in plan["batches"]:
        name = "patches/" + batch["label"] + ".patch"
        expected.add(name)
        if rows.get(name) != batch["patch_sha256"]:
            raise ValueError("invalid companion patch for " + batch["label"])
    if set(rows) != expected:
        raise ValueError("unexpected local companion file")
    return companion / "source" / PRIVATE


def verify_sidecar(candidate, sidecar, expected_id=None):
    plan, receipt = verify_review_bundle(candidate, expected_id)
    return verify_companion(sidecar, plan, receipt).resolve()


def restore_patches(repo, plan, companion, scratch):
    env = {**os.environ, "GIT_INDEX_FILE": str(scratch / "replay.index")}
    git(repo, "read-tree", BASE_COMMIT, env=env)
    for batch in plan["batches"]:
        patch = (companion / "patches" / (batch["label"] + ".patch")).read_bytes()
        if hashlib.sha256(patch).hexdigest() != batch["patch_sha256"]:
            raise ValueError("replay patch checksum mismatch")
        git(repo, "apply", "--cached", "--binary", "--whitespace=nowarn", "-", env=env, data=patch)
        if oid(repo, "write-tree", env=env) != batch["expected_tree"]:
            raise ValueError("replayed tree differs at " + batch["label"])


def replay(repo, candidate, companion, target):
    plan, receipt = verify_review_bundle(candidate)
    local_source = verify_companion(companion, plan, receipt)
    verify_signed_input(repo)
    target.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(dir=target) as tmp:
        scratch = Path(tmp)
        restore_patches(repo, plan, companion, scratch)
        public = public_projection(repo, receipt["source_tree"], scratch)
        if public != receipt["public_source_tree"]:
            raise ValueError("rebuilt public tree differs")
    source = target / "source"
    extract_archive(repo, public, source)
    verify_source_tree(repo, public, source)
    if scope_digest(checked_inventory(source), "") != receipt["source_sha256"]:
        raise ValueError("rebuilt public source differs")
    if fingerprint(source, target / "frontend") != receipt["frontend_sha256"]:
        raise ValueError("rebuilt public frontend differs")
    rebuilt_local = target / "local-companion-source"
    extract_archive(repo, receipt["source_tree"], rebuilt_local, PRIVATE)
    if checked_inventory(rebuilt_local / PRIVATE) != checked_inventory(local_source):
        raise ValueError("rebuilt private tool differs")
    print("Reconstructed C-N16, C-N17, public frontend and local companion:", receipt["receipt_id"], flush=True)


def build(repo, previous, n16_tree, final_tree, candidate, companion):
    if (oid(repo, "symbolic-ref", "--short", "HEAD") != "codex/group-chat-main"
            or oid(repo, "rev-parse", "HEAD") != BASE_COMMIT):
        raise ValueError("build from the isolated branch at its signed rc.04 baseline")
    verify_signed_input(repo)
    old_receipt = json.loads((previous / "candidate-receipt.json").read_bytes())
    if (old_receipt["receipt_id"] != RC04_ID or old_receipt["source_tree"] != BASE_TREE
            or digest({k: v for k, v in old_receipt.items() if k != "receipt_id"}) != RC04_ID
            or sha(previous / "SHA256SUMS") != RC04_SUMS):
        raise ValueError("unexpected rc.04 source of approved assets")
    if candidate.exists() or companion.exists() or any(a.is_relative_to(b) for a,b in ((candidate,companion),(companion,candidate))):
        raise ValueError("choose two distinct new sibling bundle directories")
    candidate.parent.mkdir(parents=True, exist_ok=True)
    companion.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=candidate.parent) as temp, tempfile.TemporaryDirectory(dir=companion.parent) as aux:
        scratch = Path(temp)
        public, local = scratch / "candidate", Path(aux) / "companion"
        public.mkdir()
        (local / "patches").mkdir(parents=True)
        plan = write_patches(repo, n16_tree, final_tree, local)
        if any(n.startswith(PRIVATE + "/") for n in tree_entries(repo, n16_tree)):
            raise ValueError("C-N16 unexpectedly contains the voice companion")
        public_tree = public_projection(repo, final_tree, scratch)
        extract_archive(repo, public_tree, public / "source")
        verify_source_tree(repo, public_tree, public / "source")
        extract_archive(repo, final_tree, local / "source", PRIVATE)
        (local / "SHA256SUMS").write_bytes(checksum_bytes(checked_inventory(local)))
        dump(public / "signing-plan.json", plan)
        # Select only the two artwork directories from the reviewed rc.04 manifest.
        expected_art = {}
        for line in (previous / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
            value, name = line.split("  ", 1)
            if name.startswith(("spine/", "motion-review/")):
                expected_art[name] = value
        for folder in ("spine", "motion-review"):
            for name, value in checked_inventory(previous / folder).items():
                if expected_art.get(folder + "/" + name) != value:
                    raise ValueError("previous artwork directory changed")
            shutil.copytree(previous / folder, public / folder)
        front = fingerprint(public / "source", public / "frontend")
        rows = checked_inventory(public)
        if {n: v for n,v in rows.items() if n.startswith(("spine/","motion-review/"))} != expected_art:
            raise ValueError("rc.05 artwork does not exactly match rc.04")
        receipt = dict(schema=SCHEMA, base=BASE_COMMIT, previous_receipt_id=RC04_ID, source_tree=final_tree,
                       public_source_tree=public_tree, source_commit=None, human_approval=False, publishable=False,
                       source_sha256=scope_digest(rows, "source/"), frontend_sha256=front,
                       motion_sha256=old_receipt["motion_sha256"], external_inputs=old_receipt["external_inputs"],
                       spine=old_receipt["spine"], spine_bundle_sha256=scope_digest(rows, "spine/"),
                       signing_plan_sha256=rows["signing-plan.json"], sidecar_sha256=sha(local/"SHA256SUMS"))
        receipt["receipt_id"] = digest(receipt)
        dump(public / "candidate-receipt.json", receipt)
        rows["candidate-receipt.json"] = sha(public / "candidate-receipt.json")
        (public / "SHA256SUMS").write_bytes(checksum_bytes(rows))
        verify_review_bundle(public, receipt["receipt_id"])
        verify_companion(local, plan, receipt)
        finish_directory(local, companion)
        try:
            finish_directory(public, candidate)
        except OSError:
            finish_directory(companion, local)
            raise
    print("Local rc.05 candidate", receipt["receipt_id"], flush=True)
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="action", required=True)
    for name in ("build", "replay", "verify"):
        sub = subs.add_parser(name)
        sub.add_argument("--candidate", type=Path, required=True)
        sub.add_argument("--sidecar", type=Path, required=(name != "verify"))
        if name in {"build", "replay"}:
            sub.add_argument("--repo", type=Path, default=ROOT)
        if name == "build":
            sub.add_argument("--previous", type=Path, required=True)
            sub.add_argument("--n16-tree", required=True)
            sub.add_argument("--final-tree", required=True)
        elif name == "replay":
            sub.add_argument("--output", type=Path, required=True)
        else:
            sub.add_argument("--receipt-id")
    args = parser.parse_args()
    candidate = args.candidate.resolve()
    sidecar = args.sidecar.resolve() if args.sidecar else None
    if args.action == "build":
        build(args.repo.resolve(), args.previous.resolve(strict=True), args.n16_tree, args.final_tree, candidate, sidecar)
    elif args.action == "replay":
        replay(args.repo.resolve(), candidate, sidecar, args.output.resolve())
    else:
        plan, receipt = verify_review_bundle(candidate, args.receipt_id)
        if sidecar:
            verify_companion(sidecar, plan, receipt)
        print("Verified rc.05 candidate", receipt["receipt_id"])


if __name__ == "__main__":
    main()
