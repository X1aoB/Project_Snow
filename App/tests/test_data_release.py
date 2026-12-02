from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest

from backend.snow_app import data_loader
from backend.snow_app.config import Settings
from backend.snow_app.public_repository import PublicRuntimeRepository
from backend.snow_app.data_loader import (
    _neo4j_edge,
    _neo4j_node,
    load_neo4j,
    load_qdrant,
    qdrant_point_id,
    serving_index_version,
    versioned_collection_name,
)
from backend.snow_app.data_release import DataReleaseError, verify_data_release
from backend.snow_app.mvp_policy import MVP_CHARACTERS
from scripts.build_data_release import PUBLIC_CONTENT_LICENSE, build_release

GIB = 1024**3
AMPLE_DISK = SimpleNamespace(total=100 * GIB, used=1 * GIB, free=99 * GIB)


@pytest.mark.skipif(not os.getenv("TEST_NEO4J_URI"), reason="Explicit isolated Neo4j required")
@pytest.mark.parametrize("corruption", ["node", "edge", "endpoint", "ghost_label"])
def test_real_neo4j_reuse_rejects_same_count_corruption(tmp_path, corruption):
    from neo4j import GraphDatabase

    uri = os.environ["TEST_NEO4J_URI"]
    assert uri.startswith(("bolt://127.0.0.1:", "bolt://localhost:")), "Use an isolated loopback database"
    version = "ci-" + uuid4().hex
    release = _build_fixture(tmp_path, version)
    driver = GraphDatabase.driver(uri, auth=("neo4j", os.environ["TEST_NEO4J_PASSWORD"]))
    try:
        first = load_neo4j(release, version, uri, "neo4j", "unused", driver=driver)
        assert first["nodes"] == 2 and not first["reused"]
        assert load_neo4j(release, version, uri, "neo4j", "unused", driver=driver)["reused"]
        with driver.session() as session:
            if corruption == "node":
                query = "MATCH (n:SnowEntity {dataset_version:$version}) SET n.name='tampered'"
            elif corruption == "edge":
                query = (
                    "MATCH ()-[e:SNOW_RELATION {dataset_version:$version}]->() SET e.relation_type='tampered'"
                )
            else:
                # Same edge count and properties; deliberately change only the
                # endpoint identity or attach a same-key node outside the label.
                query = (
                    "MATCH (a:SnowEntity)-[e:SNOW_RELATION {dataset_version:$version}]->(b:SnowEntity) "
                    "CREATE (ghost:SnowTestGhost {dataset_version:$version}) "
                    "SET ghost.dataset_key = "
                    + ("a.dataset_key " if corruption == "ghost_label" else "'wrong' ")
                    + "CREATE (ghost)-[replacement:SNOW_RELATION]->(b) "
                    "SET replacement = properties(e) DELETE e"
                )
            session.run(query, version=version).consume()
        with pytest.raises(DataReleaseError, match="differs"):
            load_neo4j(release, version, uri, "neo4j", "unused", driver=driver)
        with driver.session() as session:
            assert (
                session.run(
                    "MATCH (n:SnowEntity {dataset_version:$version}) RETURN count(n) AS count",
                    version=version,
                ).single()["count"]
                == 2
            )
    finally:
        with driver.session() as session:
            session.run(
                "MATCH (n) WHERE n.dataset_version=$version DETACH DELETE n", version=version
            ).consume()
        driver.close()


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
        encoding="utf-8",
    )


def _build_fixture(root: Path, version: str = "2026.08.14.1") -> Path:
    runtime = root / "runtime"
    output_root = root / "releases"
    (runtime / "indexes").mkdir(parents=True)
    (runtime / "indexes" / "lexical.sqlite3").write_bytes(b"sqlite-fixture")
    documents = [
        {
            "document_id": "doc_a",
            "page_id": "page-a",
            "source_type": "story",
            "title": "标题 A",
            "text": "内容 A",
            "canonical_url": "https://example.test/a",
            "attribution": "Example Wiki",
            "source_license": "CC BY-NC-SA 4.0 unless page-specific notice applies",
            "source_manifest": "stories.jsonl",
            "source_content_hash": "hash-a",
            "source_revision_id": "101",
            "source_revision_timestamp": "2026-08-19T00:00:00Z",
            "local_path": "Data/Source/a.wikitext",
            "metadata": {"source_priority": 1.0},
        },
        {
            "document_id": "doc_b",
            "page_id": "page-b",
            "source_type": "story",
            "title": "标题 B",
            "text": "内容 B",
            "canonical_url": "https://example.test/b",
            "attribution": "Example Wiki",
            "source_license": "CC BY-NC-SA 4.0 unless page-specific notice applies",
            "source_manifest": "stories.jsonl",
            "source_content_hash": "hash-b",
            "source_revision_id": "102",
            "source_revision_timestamp": "2026-08-19T00:01:00Z",
            "local_path": "Data/Source/b.wikitext",
            "metadata": {"source_priority": 1.0},
        },
    ]
    _write_jsonl(runtime / "lakehouse" / "documents.jsonl", documents)
    _write_jsonl(
        runtime / "vectors" / "local_vectors.jsonl",
        [
            {"document_id": "doc_a", "vector": [0.1, 0.2]},
            {"document_id": "doc_b", "vector": [0.3, 0.4]},
        ],
    )
    _write_jsonl(
        runtime / "release" / "graph" / "nodes.jsonl",
        [
            {"node_id": "character:a", "node_type": "character", "name": "A", "attributes": {}},
            {"node_id": "event:b", "node_type": "event", "name": "B", "attributes": {}},
        ],
    )
    _write_jsonl(
        runtime / "release" / "graph" / "edges.jsonl",
        [
            {
                "edge_id": "edge-a-b",
                "from_id": "character:a",
                "to_id": "event:b",
                "relation_type": "PARTICIPATES_IN_EVENT",
                "evidence_page_ids": ["page-a"],
                "source_manifests": ["stories.jsonl"],
                "review_status": "verified",
            }
        ],
    )
    _write_jsonl(
        runtime / "personas" / "persona_profiles.jsonl",
        [{"character_id": "a", "character_name": "A"}],
    )
    _write_jsonl(
        runtime / "personas" / "dialogue_style_profiles.jsonl",
        [
            {"character_id": character.character_id, "character_name": character.display_name}
            for character in MVP_CHARACTERS
        ],
    )
    _write_jsonl(
        runtime / "mvp" / "character_views.jsonl",
        [
            {"character_id": character.character_id, "character_name": character.display_name}
            for character in MVP_CHARACTERS
        ],
    )
    (runtime / "mvp" / "question_bank.json").write_text(
        json.dumps(
            {
                "questions": [
                    {"character_id": character.character_id, "question": "测试问题"}
                    for character in MVP_CHARACTERS
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    denylist = root / "denylist.json"
    denylist.write_text("{}", encoding="utf-8")
    # These tests check release contents, not the host. The 12 GiB free-space floor stays on even with
    # enforce_disk_guard=False, and CI runners now mount /tmp with about 8 GiB, so report ample space here;
    # the floor itself is covered by test_free_space_floor_applies_without_the_ratio_guard.
    fixture_data = root / "corpus-fixture" / "Data"
    wiki_page = fixture_data / "Source/a.wikitext"
    wiki_page.parent.mkdir(parents=True)
    wiki_page.write_text("synthetic retained wording", encoding="utf-8")
    locks = root / "fixture-retained.json"
    locks.write_text(json.dumps({"schema_version": 1, "rows": [{
        "local_path": documents[0]["local_path"], "line": 1,
        "sha256": hashlib.sha256(wiki_page.read_bytes()).hexdigest(),
    }]}), encoding="utf-8")
    with (patch("scripts.build_data_release.shutil.disk_usage", return_value=AMPLE_DISK),
          patch("scripts.build_data_release.RETAINED_WIKI_LINES", locks)):
        build_release(version, runtime, output_root, denylist, enforce_disk_guard=False, data_root=fixture_data)
    return output_root / version


class FakeResponse:
    def __init__(self, status_code: int = 200, payload: dict | None = None):
        self.status_code = status_code
        self._payload = payload or {}

    def json(self) -> dict:
        return self._payload

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class FakeQdrantClient:
    def __init__(self, alias: str):
        self.alias = alias
        self.alias_target = f"{alias}__previous"
        self.collections = {self.alias_target: 2, f"{alias}__stale": 1}
        self.alias_actions: list[dict] = []
        self.deleted: list[str] = []
        self.points = {}
        self.dimension = 2

    def get(self, path: str) -> FakeResponse:
        if path == "/healthz":
            return FakeResponse()
        if path == "/aliases":
            aliases = (
                [{"alias_name": self.alias, "collection_name": self.alias_target}]
                if self.alias_target
                else []
            )
            return FakeResponse(payload={"result": {"aliases": aliases}})
        if path == "/collections":
            return FakeResponse(
                payload={"result": {"collections": [{"name": name} for name in self.collections]}}
            )
        if path.startswith("/collections/"):
            name = path.rsplit("/", 1)[-1]
            if name not in self.collections:
                return FakeResponse(404)
            return FakeResponse(
                payload={
                    "result": {
                        "points_count": self.collections[name],
                        "config": {"params": {"vectors": {"size": self.dimension, "distance": "Cosine"}}},
                    }
                }
            )
        raise AssertionError(path)

    def put(self, path: str, *, json: dict, params: dict | None = None) -> FakeResponse:
        parts = path.split("/")
        name = parts[2]
        if path.endswith("/points"):
            self.collections[name] += len(json["points"])
            for point in json["points"]:
                norm = math.sqrt(sum(value**2 for value in point["vector"]))
                self.points[point["id"]] = {**point, "vector": [value / norm for value in point["vector"]]}
        else:
            self.collections[name] = 0
        return FakeResponse()

    def post(self, path: str, *, json: dict) -> FakeResponse:
        if path.endswith("/points"):
            return FakeResponse(
                payload={"result": [self.points[key] for key in json["ids"] if key in self.points]}
            )
        self.alias_actions = list(json["actions"])
        for action in self.alias_actions:
            if "delete_alias" in action:
                self.alias_target = ""
            if "create_alias" in action:
                self.alias_target = action["create_alias"]["collection_name"]
        return FakeResponse()

    def delete(self, path: str) -> FakeResponse:
        name = path.rsplit("/", 1)[-1]
        if name not in self.collections:
            return FakeResponse(404)
        self.deleted.append(name)
        del self.collections[name]
        return FakeResponse()


@pytest.fixture
def style_overlay_fixture(tmp_path, monkeypatch):
    """Same bytes and index identities in the baseline and its overlay."""
    baseline = _build_fixture(tmp_path, "synthetic-parent")
    parent = verify_data_release(baseline)
    digest = sha256((baseline / "manifest.json").read_bytes()).hexdigest()
    inventory = {"statistics": parent["statistics"], "files": sorted(parent["files"], key=lambda f: f["path"])}
    fingerprint = sha256(json.dumps(inventory, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    monkeypatch.setattr(data_loader, "_STYLE_PARENT_MANIFEST", digest)
    monkeypatch.setattr(data_loader, "_STYLE_PARENT_INVENTORY", fingerprint)
    monkeypatch.setattr(data_loader, "_STYLE_INDEX_SOURCE", "synthetic-parent")
    overlay = baseline.parent / "synthetic-overlay"
    shutil.copytree(baseline, overlay)
    style = overlay / "style" / "1.4.0" / "signature_terms.jsonl"
    style.parent.mkdir(parents=True)
    style.write_bytes(b'{"review_status":"pending"}\n')
    child = {**parent, "data_version": overlay.name, "parent_manifest_sha256": digest,
             "files": [*parent["files"], {"path": "style/1.4.0/signature_terms.jsonl", "bytes": style.stat().st_size,
                                         "sha256": sha256(style.read_bytes()).hexdigest()}]}
    (overlay / "manifest.json").write_text(json.dumps(child), encoding="utf8")
    monkeypatch.setattr(data_loader, "_STYLE_OVERLAY_VERSION", overlay.name)
    return baseline, overlay


def test_style_overlay_uses_old_verified_indexes_without_shared_mutations(style_overlay_fixture, monkeypatch):
    baseline, overlay = style_overlay_fixture
    client = FakeQdrantClient("synthetic_alias")
    original = load_qdrant(baseline, baseline.name, "", client.alias, "", client=client)
    for root in (baseline, overlay, baseline):
        # No point upload, collection creation or destructive fallback.
        with patch.object(client, "put", side_effect=AssertionError("index write")):
            result = load_qdrant(root, root.name, "", client.alias, "", client=client)
        assert result["reused"] and result["collection"] == original["collection"]
        monkeypatch.setenv("PUBLIC_DATA_ROOT", str(root))
        repo = PublicRuntimeRepository(Settings(root, root, False, "", []),
                                       SimpleNamespace(qdrant_collection=client.alias, data_version=root.name))
        try:
            assert repo.index_version == baseline.name and repo.qdrant_collection == original["collection"]
            assert repo.data_manifest["data_version"] == root.name
        finally:
            repo.close()
    assert not client.alias_actions and not client.deleted
    del client.collections[original["collection"]]
    with pytest.raises(DataReleaseError, match="restore the parent"), patch.object(client, "put", side_effect=AssertionError):
        load_qdrant(overlay, overlay.name, "", client.alias, "", client=client)


def test_style_overlay_rejects_unverified_parent_or_changed_inventory(style_overlay_fixture):
    baseline, overlay = style_overlay_fixture
    manifest = verify_data_release(overlay)
    assert serving_index_version(manifest) == baseline.name
    for changed in ({**manifest, "parent_manifest_sha256": "0"*64},
                    {**manifest, "statistics": {**manifest["statistics"], "vectors": 0}},
                    {**manifest, "files": manifest["files"][1:]}):
        with pytest.raises(DataReleaseError, match="differs"):
            serving_index_version(changed)
    assert serving_index_version({**manifest, "data_version": "another-release"}) == "another-release"


def test_style_overlay_checks_neo4j_contents_without_ddl_or_reload(style_overlay_fixture):
    baseline, overlay = style_overlay_fixture
    driver = MagicMock()
    session = driver.session.return_value.__enter__.return_value
    nodes = [_neo4j_node(baseline.name, row) for row in data_loader.iter_jsonl(overlay / "graph/nodes.jsonl")]
    edges = [_neo4j_edge(baseline.name, row) for row in data_loader.iter_jsonl(overlay / "graph/edges.jsonl")]
    def read(query, **params):
        assert query.startswith("MATCH ") and not any(s in query for s in (" SET ", "CREATE", "DELETE", "MERGE"))
        if "SnowDatasetPointer" in query:
            return SimpleNamespace(single=lambda: {"version": baseline.name})
        assert params["version"] == baseline.name
        if "count(node)" in query:
            return SimpleNamespace(single=lambda: {"count": len(nodes)})
        if "count(edge)" in query:
            return SimpleNamespace(single=lambda: {"count": len(edges)})
        if "properties(node)" in query:
            return [{"row": row} for row in nodes]
        assert "from_key: source.dataset_key" in query
        return [{"row": row} for row in edges]
    session.run.side_effect = read
    result = load_neo4j(overlay, overlay.name, "", "", "", driver=driver)
    assert result["dataset_version"] == baseline.name and result["reused"]
    nodes[0]["name"] = "changed"
    with pytest.raises(DataReleaseError, match="differs"):
        load_neo4j(overlay, overlay.name, "", "", "", driver=driver)
    nodes.clear()
    with pytest.raises(DataReleaseError, match="restore the parent"):
        load_neo4j(overlay, overlay.name, "", "", "", driver=driver)


class DataReleaseTests(TestCase):
    def test_reused_qdrant_rejects_same_count_payload_vector_and_dimension_corruption(self):
        with TemporaryDirectory() as directory:
            version = "2026.08.14.1"
            release = _build_fixture(Path(directory), version)
            for corruption in ("payload", "vector", "dimension"):
                with self.subTest(corruption=corruption):
                    client = FakeQdrantClient("project_snow_documents")
                    load_qdrant(release, version, "http://qdrant", client.alias, "test", client=client)
                    if corruption == "payload":
                        client.points[qdrant_point_id("doc_a")]["payload"]["title"] = "tampered"
                    elif corruption == "vector":
                        client.points[qdrant_point_id("doc_a")]["vector"] = [1.0, 0.0]
                    else:
                        client.dimension = 3
                    with self.assertRaisesRegex(DataReleaseError, "differs"):
                        load_qdrant(
                            release,
                            version,
                            "http://qdrant",
                            client.alias,
                            "test",
                            client=client,
                            activate=True,
                        )
                    self.assertEqual(client.deleted, [])
                    self.assertEqual(client.alias_target, client.alias + "__previous")

    def test_builds_exact_serving_layout_and_verified_licence(self) -> None:
        with TemporaryDirectory() as directory:
            release = _build_fixture(Path(directory))
            manifest = verify_data_release(release, "2026.08.14.1")
            self.assertEqual(manifest["statistics"]["documents"], 2)
            self.assertEqual(manifest["statistics"]["vector_dimension"], 2)
            self.assertEqual(manifest["statistics"]["character_views"], 22)
            self.assertEqual(manifest["statistics"]["dialogue_profiles"], 22)
            for relative in (
                "indexes/lexical.sqlite3",
                "lakehouse/documents.jsonl",
                "vectors/local_vectors.jsonl",
                "graph/nodes.jsonl",
                "graph/edges.jsonl",
                "personas/persona_profiles.jsonl",
                "personas/dialogue_style_profiles.jsonl",
                "mvp/character_views.jsonl",
                "mvp/question_bank.json",
                "ATTRIBUTION.jsonl",
                "LICENSES.json",
            ):
                self.assertTrue((release / relative).is_file(), relative)
            published_document = json.loads(
                (release / "lakehouse" / "documents.jsonl").read_text(encoding="utf-8").splitlines()[0]
            )
            self.assertEqual(published_document["source_license"], PUBLIC_CONTENT_LICENSE)
            licences = json.loads((release / "LICENSES.json").read_text(encoding="utf-8"))
            self.assertEqual(licences["content"]["version"], "4.0")
            self.assertEqual(
                manifest["public_release_status"],
                "verified_against_bwiki_source_declaration",
            )
            attribution = json.loads(
                (release / "ATTRIBUTION.jsonl").read_text(encoding="utf-8").splitlines()[0]
            )
            self.assertTrue(attribution["source_revision_id"])
            self.assertTrue(attribution["modifications"])

    def test_free_space_floor_applies_without_the_ratio_guard(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            low = SimpleNamespace(total=100 * GIB, used=1 * GIB, free=11 * GIB)
            with patch("scripts.build_data_release.shutil.disk_usage", return_value=low), \
                    self.assertRaisesRegex(RuntimeError, "refusing data release"):
                build_release("2026.08.14.1", root / "runtime", root / "releases", root / "denylist.json",
                              enforce_disk_guard=False)
            self.assertFalse((root / "releases").exists())

    def test_verifier_rejects_tampering(self) -> None:
        with TemporaryDirectory() as directory:
            release = _build_fixture(Path(directory))
            (release / "graph" / "nodes.jsonl").write_text("tampered", encoding="utf-8")
            with self.assertRaisesRegex(DataReleaseError, "mismatch"):
                verify_data_release(release)

    def test_qdrant_load_stages_without_switch_then_explicitly_activates(self) -> None:
        with TemporaryDirectory() as directory:
            version = "2026.08.14.1"
            release = _build_fixture(Path(directory), version)
            client = FakeQdrantClient("project_snow_documents")
            result = load_qdrant(
                release,
                version,
                "http://qdrant",
                "project_snow_documents",
                "test-key",
                client=client,
            )
            self.assertEqual(result["points"], 2)
            self.assertFalse(result["activated"])
            self.assertEqual(client.alias_target, "project_snow_documents__previous")
            self.assertNotIn("project_snow_documents__stale", client.deleted)
            self.assertIn("project_snow_documents__previous", client.collections)
            activated = load_qdrant(
                release,
                version,
                "http://qdrant",
                "project_snow_documents",
                "test-key",
                client=client,
                activate=True,
            )
            self.assertTrue(activated["reused"])
            self.assertTrue(activated["activated"])
            self.assertEqual(client.alias_target, activated["collection"])
            self.assertEqual(client.deleted, [])
            self.assertIn("project_snow_documents__stale", client.collections)

    def test_corrupt_inactive_release_is_not_deleted_or_overwritten(self) -> None:
        with TemporaryDirectory() as directory:
            version = "2026.08.14.1"
            release = _build_fixture(Path(directory), version)
            client = FakeQdrantClient("project_snow_documents")
            collection = versioned_collection_name("project_snow_documents", version)
            client.collections[collection] = 1
            with self.assertRaisesRegex(RuntimeError, "restore it explicitly"):
                load_qdrant(
                    release, version, "http://qdrant", "project_snow_documents", "test-key", client=client
                )
            self.assertEqual(client.deleted, [])
            self.assertEqual(client.collections[collection], 1)

    def test_versioned_ids_and_neo4j_rows_are_stable(self) -> None:
        self.assertEqual(qdrant_point_id("doc_a"), qdrant_point_id("doc_a"))
        collection = versioned_collection_name("project_snow_documents", "2026.08.14.1")
        self.assertTrue(collection.startswith("project_snow_documents__2026-08-14-1-"))
        node = _neo4j_node("v1", {"node_id": "character:a", "node_type": "character"})
        edge = _neo4j_edge("v1", {"edge_id": "edge", "from_id": "character:a", "to_id": "event:b"})
        self.assertEqual(node["dataset_key"], "v1\x1fcharacter:a")
        self.assertEqual(edge["from_key"], "v1\x1fcharacter:a")
