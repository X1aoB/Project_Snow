from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
from types import SimpleNamespace

import pytest

from scripts import verify_embedding_model_files as verify


def test_manifest_hashes_all_files_and_is_canonical(tmp_path, monkeypatch):
    payloads = {
        "model-00002-of-00002.safetensors": b"second shard",
        "model-00001-of-00002.safetensors": b"first shard" * 130000,
        "pool/config.json": b'{"mode":"mean"}',
        ".metadata": b"",
        "tokenizer/words.txt": "测试".encode(),
    }
    for name, value in payloads.items():
        path = tmp_path / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(value)
    monkeypatch.setattr(verify, "MODEL_PATH", str(tmp_path))
    monkeypatch.delenv("EMBEDDING_MODEL", raising=False)
    before = verify.manifest()
    assert before.isascii() and before.endswith(b"\n")
    expected = [{"path": k, "bytes": len(v), "sha256": hashlib.sha256(v).hexdigest()} for k, v in sorted(payloads.items())]
    assert json.loads(before) == {"schema_version": "project-snow-embedding-model-files-1",
                                  "model_path": str(tmp_path), "files": expected}
    path = tmp_path / "model-00001-of-00002.safetensors"
    os.utime(path, (10000, 10000))
    assert verify.manifest() == before
    path.write_bytes(path.read_bytes()[::-1])
    assert verify.manifest() != before


def test_same_size_replacement_before_open_is_rejected(tmp_path):
    path = tmp_path / "model.safetensors"
    path.write_bytes(b"first")
    before = path.lstat()
    replacement = tmp_path / "next"
    replacement.write_bytes(b"other")
    os.utime(replacement, ns=(before.st_atime_ns, before.st_mtime_ns))
    replacement.replace(path)
    with pytest.raises(ValueError, match="changed before"):
        verify.hash_file(path, before)


def test_metadata_change_on_open_descriptor_is_rejected(tmp_path, monkeypatch):
    path = tmp_path / "model.safetensors"
    path.write_bytes(b"model")
    initial = path.lstat()
    changed = SimpleNamespace(**{name: getattr(initial, name) for name in (
        "st_dev", "st_ino", "st_mode", "st_size", "st_mtime_ns")}, st_ctime_ns=initial.st_ctime_ns + 1)
    states = iter((initial, changed))
    local_os = SimpleNamespace(**vars(os))
    local_os.fstat = lambda fd: next(states)
    monkeypatch.setattr(verify, "os", local_os)
    with pytest.raises(ValueError, match="changed during"):
        verify.hash_file(path, initial)


@pytest.mark.parametrize("filename, value", [(None, None), ("config.json", b"{}"), ("model.safetensors", b"")])
def test_empty_or_weightless_directory_fails(tmp_path, filename, value):
    if filename:
        (tmp_path / filename).write_bytes(value)
    with pytest.raises(ValueError, match="nonempty"):
        verify.inventory(tmp_path)


def test_serving_directory_cannot_be_redirected(monkeypatch):
    monkeypatch.setenv("EMBEDDING_MODEL", "/other/model")
    with pytest.raises(ValueError, match="Serving model"):
        verify.manifest()


@pytest.mark.parametrize("directory", [True, False])
def test_links_fail_before_following(tmp_path, monkeypatch, directory):
    root = tmp_path / "model"
    root.mkdir()
    target = tmp_path / "target"
    if directory:
        target.mkdir()
    else:
        target.write_bytes(b"outside")
    link = root / "link"
    try:
        link.symlink_to(target, target_is_directory=directory)
    except OSError as error:
        if os.name != "nt" or not (isinstance(error, PermissionError) or error.winerror == 1314):
            raise
        # Unprivileged Windows runners cannot create links. Present the lstat
        # result of a junction (directory) or symlink (file) to the real walker.
        link.touch()
        original = Path.lstat
        stub = SimpleNamespace(st_mode=stat.S_IFDIR if directory else stat.S_IFLNK,
                               st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
        monkeypatch.setattr(Path, "lstat", lambda p: stub if p == link else original(p))
    with pytest.raises(ValueError, match="link"):
        verify.inventory(root)


def test_special_entries_are_never_opened(tmp_path, monkeypatch):
    path = tmp_path / "named-pipe"
    if hasattr(os, "mkfifo"):
        os.mkfifo(path)
    else:
        path.touch()
        inspect = verify.inspect_path
        monkeypatch.setattr(verify, "inspect_path", lambda p: SimpleNamespace(st_mode=stat.S_IFIFO) if p == path else inspect(p))
    with pytest.raises(ValueError, match="Special file"):
        verify.inventory(tmp_path)


def test_streamed_script_refuses_different_environment_without_output(tmp_path):
    command = [sys.executable, "-I", "-S", "-B", "-"]
    result = subprocess.run(command, input=Path(verify.__file__).read_bytes(), capture_output=True,
                            env={**os.environ, "EMBEDDING_MODEL": str(tmp_path)})
    assert result.returncode != 0 and not result.stdout and b"Serving model must use" in result.stderr


@pytest.fixture
def docker(monkeypatch):
    old_id, new_id = "sha256:" + "a"*64, "sha256:" + "b"*64
    refs = {"approved:fixture": old_id, "candidate:fixture": new_id}
    row = {"path": "model.safetensors", "bytes": 5, "sha256": hashlib.sha256(b"model").hexdigest()}
    record = {"schema_version": "project-snow-embedding-model-files-1", "model_path": verify.MODEL_PATH, "files": [row]}
    raw = (json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n").encode()
    settings = {"old": raw, "new": raw, "status": "installed", "version": verify.MIN_LIBZSTD1, "dpkg_exit": 0}
    invoked = []

    def fake_run(command, *, input=None, capture_output, check, timeout):
        assert command[0] == "docker" and capture_output and check and timeout > 0
        if command[1:3] == ["image", "inspect"]:
            assert command[-2] == "--"
            return SimpleNamespace(stdout=(refs[command[-1]] + " linux/amd64\n").encode())
        assert command[:8] == ["docker", "run", "--rm", "--pull=never", "--network", "none", "--read-only", "--entrypoint"]
        executable = command[8]
        invoked.append(executable)
        if executable == "python":
            assert input == Path(verify.__file__).read_bytes()
            assert command[9] == "-i" and command[11:] == ["-I", "-S", "-B", "-"]
            role = {old_id: "old", new_id: "new"}[command[10]]
            return SimpleNamespace(stdout=settings[role])
        assert command[9] == new_id and input is None
        if executable == "/usr/bin/dpkg-query":
            assert command[10:] == ["-W", "-f=${db:Status-Status}\t${Version}\n", "libzstd1"]
            return SimpleNamespace(stdout=f"{settings['status']}\t{settings['version']}\n".encode())
        assert executable == "/usr/bin/dpkg"
        assert command[10:] == ["--compare-versions", settings["version"], "ge", verify.MIN_LIBZSTD1]
        if settings["dpkg_exit"]:
            raise subprocess.CalledProcessError(settings["dpkg_exit"], command)
        return SimpleNamespace(stdout=b"")

    monkeypatch.setattr(subprocess, "run", fake_run)
    return refs, settings, invoked


def test_local_image_comparison_binds_model_and_installed_debian_version(docker):
    refs, settings, invoked = docker
    result = verify.compare_images(*refs)
    assert result["previous_image_id"] == refs[result["previous_ref"]]
    assert result["candidate_image_id"] == refs[result["candidate_ref"]]
    assert result["model_manifest_sha256"] == hashlib.sha256(settings["old"]).hexdigest()
    assert result["model_files"] == 1 and result["candidate_libzstd1"] == verify.MIN_LIBZSTD1
    assert invoked == ["python", "python", "/usr/bin/dpkg-query", "/usr/bin/dpkg"]


def test_model_mismatch_identifies_only_paths(docker):
    refs, settings, invoked = docker
    settings["new"] = settings["new"].replace(b"model.safetensors", b"another.safetensors")
    with pytest.raises(ValueError, match="another.safetensors.*model.safetensors"):
        verify.compare_images(*refs)
    assert invoked == ["python", "python"]


@pytest.mark.parametrize("change, reason", [({"status": "config-files"}, "installed"),
                                            ({"version": "1.5.7", "dpkg_exit": 1}, "below")])
def test_uninstalled_and_unpatched_candidate_fail(docker, change, reason):
    refs, settings, _ = docker
    settings.update(change)
    with pytest.raises(ValueError, match=reason):
        verify.compare_images(*refs)
