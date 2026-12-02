"""Exercise 1.4.1 release expansion using only a miniature synthetic corpus."""

import hashlib
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.snow_app import data_release
from backend.snow_app.data_release import (
    STORY_CHANGES,
    STORY_DATA_VERSION,
    STORY_TABLES,
    DataReleaseError,
    file_sha256,
    iter_jsonl,
    require_public_document,
    verify_data_release,
)
from pipelines.build_story_annotations import project_rows
from pipelines.common import clean_wikitext
from scripts import build_story_data_release as story
from scripts.build_data_release import build_release, file_record
from scripts.check_story_release_compat import check as check_readers
from tests.test_data_release import _build_fixture


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def inputs(root):
    base = _build_fixture(root, "2026.11.23.1")
    corpus = base / "lakehouse/documents.jsonl"
    docs = list(iter_jsonl(corpus))
    docs[0]["document_id"] = "doc_0000000000000001"
    raw = "{{人物对话|测试角色|对话=这是测试用的虚构事件。}}"
    docs[0]["text"] = clean_wikitext(raw)
    corpus.write_text("".join(json.dumps(row) + "\n" for row in docs), encoding="utf8")
    vectors = base / "vectors/local_vectors.jsonl"
    vector_rows = list(iter_jsonl(vectors))
    vector_rows[0]["document_id"] = docs[0]["document_id"]
    vectors.write_text("".join(json.dumps(row) + "\n" for row in vector_rows), encoding="utf8")
    # The common package fixture has only placeholder index bytes.
    # Supply a searchable SQLite file for the cross-version reader probe.
    sqlite_path = base / "indexes/lexical.sqlite3"
    sqlite_path.write_bytes(b"")
    with closing(sqlite3.connect(sqlite_path)) as db:
        db.execute("CREATE TABLE documents(document_id TEXT PRIMARY KEY)")
        db.execute("CREATE VIRTUAL TABLE documents_fts USING fts5(document_id UNINDEXED, terms)")
        db.execute("INSERT INTO documents VALUES (?)", (docs[0]["document_id"],))
        db.execute("INSERT INTO documents_fts VALUES (?,?)", (docs[0]["document_id"], "资料"))
        db.commit()
    meta = json.loads((base / "manifest.json").read_text(encoding="utf8"))
    meta["files"] = [file_record(base, base / f["path"]) for f in meta["files"]]
    story.write_json(base / "manifest.json", meta)
    tables = root / "tables"
    tables.mkdir()
    path = docs[0]["local_path"]
    source = root / path
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text("synthetic wiki line\n" + raw + "\n", encoding="utf8")
    retained = {"local_path": path, "line": 1, "sha256": sha("synthetic wiki line")}
    anchor = {"local_path": path, "line": 2, "end_line": 2}
    [annotation] = project_rows([(anchor, {"kind": "narration"})], root / "Data", {path: [docs[0]]})
    for name, row in zip(STORY_TABLES, (annotation, retained), strict=True):
        story.write_json(tables / Path(name).name, {"schema_version": 1, "rows": [row]})
    return base, file_sha256(base / "manifest.json"), tables, root / "Data"


def test_metadata_package_copies_only_verified_parent_files(tmp_path, monkeypatch):
    args = inputs(tmp_path)
    parent = verify_data_release(args[0])
    # This temporary package contains two synthetic documents.
    monkeypatch.setattr(
        story.shutil, "disk_usage", lambda _: SimpleNamespace(total=100 * 1024**3, free=80 * 1024**3)
    )
    package = story.build(*args, tmp_path / "child", "synthetic-1.4.1", "2026-12-01T00:00:00Z")
    child = verify_data_release(package)
    changed = {"ATTRIBUTION.jsonl", "LICENSES.json"}
    inherited = {r["path"]: r["sha256"] for r in parent["files"] if r["path"] not in changed}
    inventory = {r["path"]: r["sha256"] for r in child["files"]}
    assert set(inventory) == inherited.keys() | changed | set(STORY_TABLES)
    assert inherited.items() <= inventory.items()
    assert child["statistics"] == parent["statistics"] and child["parent_manifest_sha256"] == args[1]
    assert set(STORY_CHANGES) <= set(next(iter_jsonl(package / "ATTRIBUTION.jsonl"))["modifications"])
    with pytest.raises(DataReleaseError, match="production parent"):
        story.build(*args, tmp_path / "child", STORY_DATA_VERSION, "2026-12-01T00:00:00Z")
    source = args[3] / "Source/a.wikitext"
    changed_source = source.read_text(encoding="utf8").replace("synthetic wiki line", "synthetic replacement")
    source.write_text(changed_source, encoding="utf8")
    with pytest.raises(ValueError, match="changed or missing"):
        story.inspect_inputs(*args)


@pytest.mark.parametrize(("free", "total"), [(30, 100), (11, 24)])
def test_capacity_refusal_precedes_package_creation(tmp_path, monkeypatch, free, total):
    monkeypatch.setattr(
        story.shutil, "disk_usage", lambda _: SimpleNamespace(total=total * 1024**3, free=free * 1024**3)
    )
    out = tmp_path / "new"
    with pytest.raises(DataReleaseError, match="refusing data release"):
        story.build(tmp_path, "", tmp_path, tmp_path, out, "fixture", "")
    assert not out.exists()


@pytest.fixture
def story_cli(tmp_path, monkeypatch):
    base, digest, tables, data = inputs(tmp_path)
    output = tmp_path / "output"
    local_app = tmp_path / "app"
    pointer = local_app / "config/public_knowledge/data_release.json"
    pointer.parent.mkdir(parents=True)
    story.write_json(pointer, {"data_version": "previous"})
    contract = local_app / "config/public_release_artifacts.json"
    story.write_json(contract, {"artifacts": {"data": {"version": "previous"}}})
    version = "synthetic-capacity"
    monkeypatch.setattr(story, "APP", local_app)
    monkeypatch.setattr(story, "STORY_DATA_VERSION", version)
    monkeypatch.setattr(story, "STORY_PARENT_SHA256", digest)
    argv = ["--base", str(base), "--data", str(data), "--tables", str(tables), "--output", str(output)]
    return argv, output / version, pointer, contract


def test_full_builder_preserves_the_runtime_volume_guard(tmp_path, monkeypatch):
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    output = tmp_path / "other-volume"

    def usage(path):
        assert path == runtime
        return SimpleNamespace(total=100 * 1024**3, free=12 * 1024**3 - 1)

    monkeypatch.setattr(story.shutil, "disk_usage", usage)
    with pytest.raises(DataReleaseError, match="refusing data release"):
        build_release("fixture", runtime, output, tmp_path / "denylist.json", enforce_disk_guard=False)
    assert not output.exists()


@pytest.mark.parametrize("resume", (False, True))
@pytest.mark.parametrize(
    ("free", "allow_ratio", "accepted"),
    [(30 * 1024**3, False, False), (12 * 1024**3, True, True), (12 * 1024**3 - 1, True, False)],
)
def test_capacity_gate_for_build_and_resume(story_cli, monkeypatch, resume, free, allow_ratio, accepted):
    argv, package, pointer, contract = story_cli
    if resume:
        ample = SimpleNamespace(total=100 * 1024**3, free=80 * 1024**3)
        monkeypatch.setattr(story.shutil, "disk_usage", lambda _: ample)
        story.main(argv)

    def usage(path):
        assert path == (package if package.exists() else package.parent.parent)
        return SimpleNamespace(total=100 * 1024**3, free=free)

    monkeypatch.setattr(story.shutil, "disk_usage", usage)
    options = [*argv, "--pin"]
    if allow_ratio:
        options.append("--allow-high-used-ratio")
    if accepted:
        story.main(options)
        assert json.loads(pointer.read_text())["data_version"] == package.name
        assert json.loads(contract.read_text())["artifacts"]["data"]["manifest_sha256"] == file_sha256(
            package / "manifest.json"
        )
    else:
        with pytest.raises(DataReleaseError, match="refusing data release"):
            story.main(options)
        assert package.exists() == resume
        assert json.loads(pointer.read_text())["data_version"] == "previous"
        assert json.loads(contract.read_text())["artifacts"]["data"]["version"] == "previous"


def test_pin_rechecks_free_space_after_the_copy(story_cli, monkeypatch):
    argv, package, pointer, contract = story_cli
    space = iter((13 * 1024**3, 12 * 1024**3 - 1))
    monkeypatch.setattr(
        story.shutil, "disk_usage", lambda _: SimpleNamespace(total=100 * 1024**3, free=next(space))
    )
    with pytest.raises(DataReleaseError, match="refusing data release"):
        story.main([*argv, "--pin", "--allow-high-used-ratio"])
    assert package.is_dir()
    assert json.loads(pointer.read_text())["data_version"] == "previous"
    assert json.loads(contract.read_text())["artifacts"]["data"]["version"] == "previous"


@pytest.mark.parametrize(
    "row",
    [
        {"source_type": "game_dialogue"},
        {"metadata": {"source_origin": "game"}},
        {"source_origin": "game", "source_type": "main_story"},
    ],
)
def test_raw_game_sources_fail_closed(row):
    with pytest.raises(DataReleaseError, match="game-source"):
        require_public_document(row)


def test_versioned_verifier_rejects_rehashed_changes_to_reviewed_inputs(tmp_path, monkeypatch):
    args = inputs(tmp_path)
    parent = verify_data_release(args[0])
    ample = SimpleNamespace(total=100 * 1024**3, free=80 * 1024**3)
    monkeypatch.setattr(story.shutil, "disk_usage", lambda _: ample)
    version = "synthetic-reviewed"
    package = story.build(*args, tmp_path / "out", version, "2026-12-01T00:00:00Z")
    inherited = [r for r in parent["files"] if r["path"] not in {"ATTRIBUTION.jsonl", "LICENSES.json"}]
    inventory = {"statistics": parent["statistics"], "files": sorted(inherited, key=lambda r: r["path"])}
    monkeypatch.setattr(data_release, "STORY_DATA_VERSION", version)
    monkeypatch.setattr(data_release, "STORY_PARENT_SHA256", args[1])
    monkeypatch.setattr(data_release, "STORY_PARENT_INVENTORY", sha(json.dumps(inventory, sort_keys=True, separators=(",", ":"))))
    monkeypatch.setattr(data_release, "STORY_TABLE_SHA256", {name: file_sha256(package / name) for name in STORY_TABLES})
    manifest = verify_data_release(package, version)
    cases = (
        ("lakehouse/documents.jsonl", b"[]\n", "approved parent"),
        (STORY_TABLES[0], b'{"rows":[]}\n', "reviewed release"),
        ("ATTRIBUTION.jsonl", (args[0] / "ATTRIBUTION.jsonl").read_bytes(), "transformation credit"),
    )
    for filename, changed, error in cases:
        path = package / filename
        original = path.read_bytes()
        path.write_bytes(changed)
        updated = [file_record(package, path) if r["path"] == filename else r for r in manifest["files"]]
        story.write_json(package / "manifest.json", {**manifest, "files": updated})
        with pytest.raises(DataReleaseError, match=error):
            verify_data_release(package)
        path.write_bytes(original)
    story.write_json(package / "manifest.json", manifest)
    assert verify_data_release(package) == manifest


def test_legacy_and_candidate_read_synthetic_old_new_old(tmp_path, monkeypatch):
    legacy = os.getenv("SNOW_141_LEGACY_APP")
    if not legacy:
        pytest.skip("requires the local frozen 1.4.0 reader checkout")
    args = inputs(tmp_path)
    ample_disk = SimpleNamespace(total=100 * 1024**3, free=80 * 1024**3)
    monkeypatch.setattr(story.shutil, "disk_usage", lambda _: ample_disk)
    package = story.build(*args, tmp_path / "child", "synthetic-1.4.1", "2026-12-01T00:00:00Z")
    # Use a synthetic parent version. The production 1.4.0 index namespace
    # is reserved for the exact historical graph and inventory hashes.
    parent = args[0]
    manifest = verify_data_release(parent)
    manifest["data_version"] = "synthetic-parent"
    story.write_json(parent / "manifest.json", manifest)
    child_manifest = verify_data_release(package)
    child_manifest["parent_manifest_sha256"] = file_sha256(parent / "manifest.json")
    story.write_json(package / "manifest.json", child_manifest)
    record = check_readers(Path(legacy), story.APP, parent, package)
    assert record["tested_child_and_rollback"] is True
    assert record["readers"]["1.4.0"][1]["lexical_results"] == [["doc_0000000000000001", 1]]
