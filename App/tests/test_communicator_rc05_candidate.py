"""The local candidate and private companion preserve two independently replayable Git trees."""
import json
from pathlib import Path
import shutil
import subprocess

import pytest

from scripts import prepare_communicator_205 as pack


def git(repo, *args, data=None):
    return subprocess.check_output(["git", "-c", "core.autocrlf=false", *args], cwd=repo, input=data)


@pytest.fixture
def frozen(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "codex/group-chat-main")
    path = repo / "public.txt"
    path.write_bytes(b"original\n")
    git(repo, "add", "public.txt")
    git(repo, "-c", "commit.gpgsign=false", "-c", "user.name=Test", "-c", "user.email=t@example.invalid",
        "commit", "-qm", "synthetic base")
    base = git(repo, "rev-parse", "HEAD").decode().strip()
    base_tree = git(repo, "rev-parse", "HEAD^{tree}").decode().strip()
    monkeypatch.setattr(pack, "BASE_COMMIT", base)
    monkeypatch.setattr(pack, "BASE_TREE", base_tree)
    # The fixture uses a local test commit. Real builds verify the pinned
    # 6fd712e0 GPG signature before accepting the base.
    monkeypatch.setattr(pack, "verify_signed_input", lambda _: None)
    previous = tmp_path / "rc.04"
    art = previous / "spine/public"
    art.mkdir(parents=True)
    (art / "pose.bin").write_bytes(b"approved synthetic art")
    (art.parent / "SHA256SUMS").write_bytes(b"approved synthetic list\n")
    motions = previous / "motion-review/public"
    motions.mkdir(parents=True)
    (motions / "index.html").write_bytes(b"comparison")
    old = {"source_tree":base_tree, "motion_sha256":pack.scope_digest(pack.checked_inventory(motions), ""),
           "external_inputs":{"data_manifest":"0"*64}, "spine":{"sha256":"1"*64}}
    old["receipt_id"] = pack.digest(old)
    pack.dump(previous / "candidate-receipt.json", old)
    (previous / "SHA256SUMS").write_bytes(pack.checksum_bytes(pack.checked_inventory(previous)))
    monkeypatch.setattr(pack, "RC04_ID", old["receipt_id"])
    monkeypatch.setattr(pack, "RC04_SUMS", pack.sha(previous / "SHA256SUMS"))
    monkeypatch.setattr(pack, "verify_spine", lambda root, pin: {"sha256":pin})
    def fingerprint(source, dest):
        dest.mkdir()
        shutil.copyfile(source / "public.txt", dest / "app.js")
        return pack.scope_digest(pack.checked_inventory(dest), "")
    monkeypatch.setattr(pack, "fingerprint", fingerprint)
    path.write_bytes(b"reviewed C-N16\n")
    git(repo, "add", "public.txt")
    first = git(repo, "write-tree").decode().strip()
    private = repo / pack.PRIVATE
    private.mkdir(parents=True)
    (private / "bridge.py").write_text("def local_fixture(): return 'synthetic-only'\n", encoding="utf-8")
    (private / "player.mjs").write_text("export const sample = 1;\n", encoding="utf-8")
    git(repo,"add","--",pack.PRIVATE)
    final = git(repo, "write-tree").decode().strip()
    return repo, previous, first, final, tmp_path/"rc.05", tmp_path/"rc.05-local"


def test_candidate_is_public_only_and_full_trees_replay(frozen, tmp_path):
    repo, old, first, final, candidate, local = frozen
    index_before = git(repo, "ls-files", "--stage", "-z")
    receipt = pack.build(repo, old, first, final, candidate, local)
    assert receipt["source_tree"] == final and receipt["public_source_tree"] == first
    plan, _ = pack.verify_review_bundle(candidate, receipt["receipt_id"])
    tool = pack.verify_sidecar(candidate, local, receipt["receipt_id"])
    assert (tool / "bridge.py").is_file()
    assert not (candidate / "source" / pack.PRIVATE).exists()
    assert not list(candidate.rglob("*.patch"))
    assert not any(b"def local_fixture" in p.read_bytes() for p in candidate.rglob("*") if p.is_file())
    assert (candidate / "spine/public/pose.bin").read_bytes() == (old / "spine/public/pose.bin").read_bytes()
    assert [b["expected_tree"] for b in plan["batches"]] == [first, final]
    fresh = tmp_path / "input.git"
    fresh.mkdir()
    git(fresh, "init", "--bare", "-q")
    git(fresh, "-c", "protocol.file.allow=always", "fetch", "--no-tags", "--depth=1", str(repo), pack.BASE_COMMIT)
    # The final tree is not reachable from the signed input. Only the two
    # patches can recreate it in this independent object database.
    assert subprocess.run(["git","cat-file","-e",final], cwd=fresh, capture_output=True).returncode != 0
    rebuilt = tmp_path / "replayed"
    pack.replay(fresh, candidate, local, rebuilt)
    assert pack.checked_inventory(rebuilt/"source") == pack.checked_inventory(candidate/"source")
    assert pack.checked_inventory(rebuilt/"local-companion-source"/pack.PRIVATE) == pack.checked_inventory(tool)
    assert git(repo, "ls-files", "--stage", "-z") == index_before
    assert git(repo, "rev-parse", "HEAD").decode().strip() == pack.BASE_COMMIT


@pytest.mark.parametrize("fault", ["private-source", "patch", "extra-public", "extra-local", "altered-plan"])
def test_candidate_and_companion_detect_mutations(frozen, fault):
    repo, old, first, final, candidate, local = frozen
    receipt = pack.build(repo, old, first, final, candidate, local)
    if fault == "altered-plan":
        plan = json.loads((candidate/"signing-plan.json").read_bytes())
        plan["batches"][1]["base_tree"] = pack.BASE_TREE
        with pytest.raises(ValueError, match="signing tree"):
            pack.verify_plan(plan, receipt)
        return
    if fault == "extra-public":
        output = candidate/"source"/pack.PRIVATE/"x.py"
        output.parent.mkdir(parents=True)
        output.write_text("synthetic", encoding="utf8")
        (candidate/"SHA256SUMS").write_bytes(pack.checksum_bytes(pack.checked_inventory(candidate,skip_manifest=True)))
        with pytest.raises(ValueError, match="private companion"):
            pack.verify_review_bundle(candidate, receipt["receipt_id"])
        return
    if fault == "private-source":
        target = local/"source"/pack.PRIVATE/"bridge.py"
    elif fault == "patch":
        target = local/"patches/C-N16.patch"
    else:
        target = local/"source"/pack.PRIVATE/"map.json"
    target.write_bytes(b"synthetic tampering")
    # Even an updated checksum manifest is pinned by the public receipt.
    (local/"SHA256SUMS").write_bytes(pack.checksum_bytes(pack.checked_inventory(local,skip_manifest=True)))
    with pytest.raises(ValueError, match="differs from the candidate"):
        pack.verify_sidecar(candidate, local, receipt["receipt_id"])


@pytest.mark.parametrize("fault", ["misplaced-implementation", "runtime-map"])
def test_frozen_tree_rejects_private_payload_outside_tool_or_runtime_data_in_source(frozen, tmp_path, fault):
    repo, _, _, _, _, _ = frozen
    source = repo/pack.PRIVATE/"bridge.py"
    target = repo/"public.py" if fault == "misplaced-implementation" else repo/pack.PRIVATE/"map.json"
    target.write_bytes(source.read_bytes())
    git(repo, "add", "--", str(target.relative_to(repo)))
    final = git(repo, "write-tree").decode().strip()
    with pytest.raises(ValueError, match="duplicated|source files only"):
        pack.public_projection(repo, final, tmp_path)


def test_public_entry_point_and_container_exclude_private_audio():
    from dataclasses import replace
    from fastapi.testclient import TestClient
    from backend.snow_app.public_main import create_app
    from tests.test_public_api import _settings

    origin = "https://product.example.test"
    settings = replace(_settings(), public_origin=origin, development_origins=(), allow_insecure_dev=False)
    app = create_app(settings)
    with TestClient(app, base_url=origin) as client:
        home = client.get("/")
        assert home.status_code == 200 and "/local/voice/ui.mjs" not in home.text
        for path in ("status", "ui.mjs"):
            assert client.get("/local/voice/" + path).status_code == 404
        render = client.post("/local/voice/render", headers={"Origin":origin}, json={})
        assert 400 <= render.status_code < 500 and render.headers.get("content-type") != "audio/wav"
    app_root = Path(__file__).resolve().parents[1]
    assert "/scripts/local_communicator_voice/" in (app_root / ".dockerignore").read_text().splitlines()
    assert "local_communicator_voice" not in (app_root / "ops/candidate-flags/2.0.0.env").read_text()
