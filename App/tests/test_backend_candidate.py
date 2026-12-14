"""The bundle alone carries every unsigned group of changes back to the pinned input."""
import shutil
import subprocess

import pytest

from scripts import prepare_backend_candidate as pack


def test_independent_replay_and_tamper_detection(tmp_path, monkeypatch):
    repo = tmp_path / "scratch-repo"
    repo.mkdir()
    pack.git(repo, "init", "-q")
    target = repo / "App/scripts/prepare_backend_candidate.py"
    target.parent.mkdir(parents=True)
    shutil.copyfile(pack.__file__, target)
    pack.git(repo, "add", ".")
    pack.git(repo, "-c", "commit.gpgsign=false", "-c", "user.name=fixture",
             "-c", "user.email=fixture@example.invalid", "commit", "-qm", "test input")
    base = pack.oid(repo, "rev-parse", "HEAD")
    tree = pack.oid(repo, "rev-parse", "HEAD^{tree}")
    monkeypatch.setattr(pack, "BASE", base)
    monkeypatch.setattr(pack, "BASE_TREE", tree)
    # Synthetic fixture only; normal builds and replays verify the pinned signature.
    monkeypatch.setattr(pack, "check_base", lambda repo: None)
    trees = {}
    for label in pack.LABELS:
        (repo / "package.txt").write_text(label)
        pack.git(repo, "add", "package.txt")
        trees[label] = pack.oid(repo, "write-tree")
    bundle = tmp_path / "be.01"
    receipt = pack.build(repo, trees, bundle)
    isolated = tmp_path / "isolated.git"
    isolated.mkdir()
    pack.git(isolated, "init", "--bare", "-q")
    pack.git(isolated, "-c", "protocol.file.allow=always", "fetch", "-q", "--no-tags", "--depth=1", str(repo), base)
    final = trees["BE-6"]
    assert subprocess.run(["git", "cat-file", "-e", final], cwd=isolated, capture_output=True).returncode
    assert pack.replay(isolated, bundle, receipt, tmp_path / "rebuilt") == final
    assert (tmp_path / "rebuilt/package.txt").read_text() == "BE-6"
    with pytest.raises(ValueError):
        pack.replay(isolated, bundle, "0"*64, tmp_path / "wrong-anchor")
    patch = bundle / "patches/BE-4.patch"
    patch.write_bytes((bundle / "patches/BE-5.patch").read_bytes())
    (bundle / "SHA256SUMS").write_bytes(pack.inventory(bundle))
    with pytest.raises(ValueError, match="package input"):
        pack.replay(isolated, bundle, receipt, tmp_path / "tampered")
    assert not (tmp_path / "tampered").exists()
