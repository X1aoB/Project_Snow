"""Inventory the served model or compare two local embedding images and verify the candidate OS fix."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys


MODEL_PATH = "/models/bge-small-zh-v1.5"
MIN_LIBZSTD1 = "1.5.7+dfsg-1+deb13u1"


def stamp(item: os.stat_result, *, cross_api: bool = False) -> tuple[int, ...]:
    # On Windows lstat can report creation time as ctime while fstat reports
    # the metadata change time. Only compare birth times across those APIs.
    change = item.st_ctime_ns
    if cross_api and os.name == "nt":
        change = getattr(item, "st_birthtime_ns", change)
    return (item.st_dev, item.st_ino, item.st_mode, item.st_size, item.st_mtime_ns, change)


def inspect_path(path: Path) -> os.stat_result:
    item = path.lstat()
    if stat.S_ISLNK(item.st_mode) or getattr(item, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0):
        raise ValueError(f"Model path contains a link: {path!s}")
    return item


def hash_file(path: Path, before: os.stat_result) -> str:
    # Do not follow a replacement link or block on a replacement named pipe.
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        opened = os.fstat(stream.fileno())
        if stamp(opened, cross_api=True) != stamp(before, cross_api=True):
            raise ValueError(f"Model file changed before reading: {path!s}")
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if stamp(os.fstat(stream.fileno())) != stamp(opened) or stamp(inspect_path(path)) != stamp(before):
            raise ValueError(f"Model file changed during reading: {path!s}")
    return digest


def inventory(root: Path) -> list[dict]:
    for parent in reversed(root.parents):
        if not stat.S_ISDIR(inspect_path(parent).st_mode):
            raise ValueError(f"Model ancestor is not a directory: {parent!s}")
    files = []
    has_weights = False

    def visit(directory: Path) -> None:
        nonlocal has_weights
        before = inspect_path(directory)
        if not stat.S_ISDIR(before.st_mode):
            raise ValueError(f"Model directory required: {directory!s}")
        for path in directory.iterdir():
            item = inspect_path(path)
            if stat.S_ISDIR(item.st_mode):
                visit(path)
            elif stat.S_ISREG(item.st_mode):
                files.append({"path": path.relative_to(root).as_posix(), "bytes": item.st_size, "sha256": hash_file(path, item)})
                if item.st_size and (path.suffix == ".safetensors" or path.match("pytorch_model*.bin")):
                    has_weights = True
            else:
                raise ValueError(f"Special file in model directory: {path!s}")
        if stamp(inspect_path(directory)) != stamp(before):
            raise ValueError(f"Model directory changed during reading: {directory!s}")

    visit(root)
    if not has_weights:
        raise ValueError("Model directory contains no nonempty Sentence Transformer weight file")
    return sorted(files, key=lambda row: row["path"])


def manifest() -> bytes:
    # embedding_service.py uses the same default when the variable is absent.
    if os.environ.get("EMBEDDING_MODEL", MODEL_PATH) != MODEL_PATH:
        raise ValueError(f"Serving model must use {MODEL_PATH}")
    record = {"schema_version": "project-snow-embedding-model-files-1", "model_path": MODEL_PATH,
              "files": inventory(Path(MODEL_PATH))}
    return (json.dumps(record, ensure_ascii=True, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")


def local_image_id(reference: str) -> str:
    if not reference or reference.startswith("-") or any(char.isspace() for char in reference):
        raise ValueError("A local Docker image reference is required")
    result = subprocess.run(
        ["docker", "image", "inspect", "--format", "{{.Id}} {{.Os}}/{{.Architecture}}", "--", reference],
        check=True, capture_output=True, timeout=30,
    )
    identity = result.stdout.decode("ascii").strip()
    if not re.fullmatch(r"sha256:[0-9a-f]{64} linux/amd64", identity):
        raise ValueError(f"Expected one local linux/amd64 image for {reference}")
    return identity.split()[0]


def image_command(image_id: str, executable: str, arguments: list[str], *, stdin: bytes | None = None) -> bytes:
    options = ["docker", "run", "--rm", "--pull=never", "--network", "none", "--read-only", "--entrypoint", executable]
    if stdin is not None:
        options.append("-i")
    return subprocess.run([*options, image_id, *arguments], input=stdin, capture_output=True, check=True, timeout=180).stdout


def compare_images(previous: str, candidate: str) -> dict:
    previous_id = local_image_id(previous)
    candidate_id = local_image_id(candidate)
    script = Path(__file__).read_bytes()
    arguments = ["-I", "-S", "-B", "-"]
    old = image_command(previous_id, "python", arguments, stdin=script)
    new = image_command(candidate_id, "python", arguments, stdin=script)
    expected = json.loads(old)
    actual = json.loads(new)
    if old != new:
        left = {row["path"]: row for row in expected["files"]}
        right = {row["path"]: row for row in actual["files"]}
        differences = sorted(path for path in left.keys() | right.keys() if left.get(path) != right.get(path))
        names = json.dumps(differences[:10], ensure_ascii=True)
        raise ValueError(f"Model inventories differ ({len(differences)} differing files); paths: {names}")
    if (expected.get("schema_version") != "project-snow-embedding-model-files-1"
            or expected.get("model_path") != MODEL_PATH or not expected.get("files")):
        raise ValueError("Unexpected model inventory")

    package = image_command(candidate_id, "/usr/bin/dpkg-query", [
        "-W", "-f=${db:Status-Status}\t${Version}\n", "libzstd1",
    ]).decode("ascii").strip()
    match = re.fullmatch(r"installed\t([0-9][A-Za-z0-9.+:~-]*)", package)
    if not match:
        raise ValueError("Candidate libzstd1 is not installed with a readable Debian version")
    version = match.group(1)
    try:
        image_command(candidate_id, "/usr/bin/dpkg", ["--compare-versions", version, "ge", MIN_LIBZSTD1])
    except subprocess.CalledProcessError as error:
        if error.returncode == 1:
            raise ValueError(f"Candidate libzstd1 {version} is below {MIN_LIBZSTD1}") from error
        raise
    return {
        "previous_ref": previous, "previous_image_id": previous_id,
        "candidate_ref": candidate, "candidate_image_id": candidate_id,
        "model_path": MODEL_PATH, "model_files": len(expected["files"]),
        "model_manifest_sha256": hashlib.sha256(old).hexdigest(), "candidate_libzstd1": version,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compare-images", nargs=2, metavar=("PREVIOUS", "CANDIDATE"))
    options = parser.parse_args()
    try:
        if options.compare_images:
            print(json.dumps(compare_images(*options.compare_images), sort_keys=True))
        else:
            sys.stdout.buffer.write(manifest())
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
