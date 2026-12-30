"""Keep the native resource selectors bound to the verified preview, including on failure."""

import base64
import json

import pytest

from client.tools import export_ui
from mobile.personal import development, pack
from scripts import candidate_assets_210 as assets
from scripts import prepare_public_frontend as ui

REVISION = "b" * 40


@pytest.fixture
def preview(tmp_path, monkeypatch):
    # The generator's own suite covers the Git rebuild and offline API probe.
    # Emulate its trusted return value separately from the mutable files on disk.
    root = tmp_path / "preview"
    web = root / "public-ui"
    manifest = {"assets": {}, "files": {}, "scene_assets": {}, "scene_files": {}}
    files = {}
    records = []
    for original, data, relative in (
        ("/app.js", b"entry", "public_frontend/app.js"),
        ("/shared/theme.css", b"theme", "frontend/shared/theme.css"),
        ("/assets/immersive/scenes/s.svg", b"scene", "frontend/assets/immersive/scenes/s.svg"),
    ):
        digest = pack.sha(data)
        url = original.replace(".", f".{digest[:16]}.")
        path = relative.replace(".", f".{digest[:16]}.")
        (web / path).parent.mkdir(parents=True, exist_ok=True)
        (web / path).write_bytes(data)
        files[url] = data
        records.append({"path": path, "size": len(data), "sha256": digest})
        if original.endswith(".svg"):
            manifest["scene_assets"]["s"] = url
            manifest["scene_files"]["s"] = path
        else:
            manifest["assets"][original] = url
            manifest["files"][relative] = path
    raw = ui._canonical(manifest) + b"\n"
    (root / "ui-assets.json").write_bytes(raw)
    (web / ui.MANIFEST_FILE).write_bytes(ui._canonical({"files": records}))
    (web / "public_frontend/index.html").write_bytes(b"document")
    (root / "api.env").write_bytes(b"fixture")
    receipt = {
        "schema_version": "project-snow-isolated-preview-1", "source_commit": REVISION,
        "app_version": "2.1.0", "entry": manifest["assets"]["/app.js"], "asset_count": len(files),
        "frontend": {"track": "current", "version": "2.1.0",
                     "bundle_sha256": pack.sha(ui._canonical(records))},
        "sha256": {"ui-assets.json": pack.sha(raw)},
    }
    (root / "candidate.json").write_bytes(ui._canonical(receipt) + b"\n")

    def rebuild(folder, *, verify):
        assert verify is True and folder == root
        return receipt

    monkeypatch.setattr(assets.candidate, "build", rebuild)
    return root, receipt, files


def test_all_and_only_candidate_ui_files_reach_both_packs(preview, tmp_path, monkeypatch):
    root, receipt, expected = preview
    base, output = tmp_path / "base", tmp_path / "pack"
    previous = b"old"
    old_entry = "/app." + pack.sha(previous)[:16] + ".js"
    files = {}
    development.write_asset(base, files, old_entry, previous)
    raw = json.dumps({"entry": old_entry, "source": "a" * 40, "sets": {"ui": {}}, "files": files}).encode()
    (base / "pack.json").write_bytes(raw)
    monkeypatch.setattr(development, "BASE_DIGEST", pack.sha(raw))
    monkeypatch.setattr(pack, "export_site", lambda *a, **k: pytest.fail("unexpected fallback"))
    phone = development.build(base, REVISION, output, candidate_210=root)
    desktop = export_ui.export(REVISION, candidate_210=root)
    index = json.loads((output / "pack.json").read_bytes())
    assert index["candidate"] == phone["candidate"] == desktop["candidate"]
    assert index["entry"] == phone["entry"] == desktop["entry"] == receipt["entry"]
    assert {url: base64.b64decode(data) for url, data in desktop["files"].items()} == expected
    resident = output / "resident"
    actual = {"/" + p.relative_to(resident).as_posix(): p.read_bytes()
              for p in resident.rglob("*") if p.is_file()}
    assert actual == {old_entry: previous, **expected}
    assert index["files"] == {url: pack.sha(data) for url, data in actual.items()}
    with pytest.raises(ValueError, match="read-only"):
        development.build(base, REVISION, root / "out", candidate_210=root)
    monkeypatch.setattr(pack, "export_site", lambda *a, **k: {"assets": {}, "scene_assets": {}})
    with pytest.raises(ValueError, match="reference differs"):
        development.build(base, REVISION, tmp_path / "bad", tmp_path / "reference", candidate_210=root)
    assert not (tmp_path / "bad").exists()


@pytest.mark.parametrize(("field", "value"), [
    ("source_commit", "c" * 40), ("entry", "/app.0000000000000000.js"), ("asset_count", 1),
    ("app_version", "2.0.0"), ("schema_version", "future"),
])
def test_candidate_source_version_and_inventory_must_agree(preview, field, value):
    root, receipt, _ = preview
    receipt[field] = value
    with pytest.raises(ValueError):
        export_ui.export(REVISION, candidate_210=root)


def test_candidate_rejects_drift_after_rebuild(preview, monkeypatch):
    root, receipt, _ = preview
    for path, replacement in (
        (root / "ui-assets.json", b"{}"),
        (root / "public-ui" / ui.MANIFEST_FILE, b'{"files":[]}'),
        (root / "public-ui/public_frontend" / receipt["entry"][1:], b"changed"),
    ):
        saved = path.read_bytes()
        path.write_bytes(replacement)
        with pytest.raises(ValueError):
            assets.load(root, REVISION)
        path.write_bytes(saved)
    monkeypatch.setattr(pack, "ui_files", lambda *a: [("ui", receipt["entry"], b"wrong bytes")])
    with pytest.raises(ValueError, match="UI bytes changed"):
        assets.load(root, REVISION)


def test_no_fallback_on_unverified_or_mixed_input(preview, monkeypatch):
    root, _, _ = preview
    (root / "unexpected").mkdir()
    with pytest.raises(ValueError, match="isolated candidate directory"):
        export_ui.export(REVISION, candidate_210=root)
    (root / "unexpected").rmdir()

    def reject(*args, **kwargs):
        raise ValueError("failed offline preview verification")

    monkeypatch.setattr(assets.candidate, "build", reject)
    with pytest.raises(ValueError, match="failed offline preview verification"):
        export_ui.export(REVISION, candidate_210=root)


@pytest.mark.parametrize("url", [
    "/api/secret.0123456789abcdef.js", "/public/v1/data.0123456789abcdef.png",
    "/assets/exec.0123456789abcdef.js", "/ui/../outside.0123456789abcdef.js", "/shared/file.js",
    "/ui/x.0123456789abcdef.js?x", "/ui/x.0123456789abcdef.js:stream", "/index.html", "/api.env",
])
def test_candidate_rejects_non_ui_and_ambiguous_paths(url):
    with pytest.raises(ValueError, match="UI URL"):
        assets.asset_path(url)
