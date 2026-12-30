"""Reproduce the exact archived API package for unpublished intermediate schema tests."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCE = "App/backend/snow_app"
BASE = "fc74895023d46093d51fa695264dbb482815ef33"
FIXTURES = Path(__file__).with_name("fixtures") / "legacy-210"
TREES = json.loads((FIXTURES / "trees.json").read_bytes())


def archive(ref: str) -> bytes:
    for step in TREES:
        if ref in (step["source"], step["source"][:8]):
            return _reconstruct(step["tree"])
    return subprocess.check_output(["git", "archive", ref, SOURCE], cwd=ROOT)


@lru_cache(maxsize=len(TREES))
def _reconstruct(wanted: str) -> bytes:
    # No writes to the working copy, its index, refs or object store. Use only
    # the project's existing objects as a read-only alternate for the base tree.
    objects = subprocess.check_output(
        ["git", "rev-parse", "--path-format=absolute", "--git-path", "objects"],
        cwd=ROOT, encoding="utf8",
    ).strip()
    env = dict(os.environ)
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_COMMON_DIR"):
        env.pop(key, None)
    with tempfile.TemporaryDirectory(prefix="snow-legacy-") as folder:
        def git(*args: str, data: bytes | None = None) -> bytes:
            return subprocess.run(["git", "-c", "core.autocrlf=false", *args],
                                  env=env, cwd=folder, input=data, capture_output=True, check=True).stdout

        git("init", "--bare", "-q")
        env["GIT_ALTERNATE_OBJECT_DIRECTORIES"] = objects
        git("read-tree", f"{BASE}:{SOURCE}")
        for step in TREES:
            if "patch" in step:
                name = step["source"][:8] + ".patch"
                delta = (FIXTURES / name).read_bytes()
                if name != step["patch"] or hashlib.sha256(delta).hexdigest() != step["sha256"]:
                    raise ValueError("Changed legacy backend fixture")
                git("apply", "--cached", "--unidiff-zero", "-", data=delta)
            tree = git("write-tree").decode().strip()
            if tree != step["tree"]:
                raise ValueError("Legacy backend source differs from the historical Git tree")
            if tree == wanted:
                return git("archive", "--prefix=" + SOURCE + "/", tree)
    raise ValueError("Unknown historical backend")
