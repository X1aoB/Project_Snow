"""Only committed first-party assets may be used for the personal release."""

import hashlib
import io
import json
import zipfile
from pathlib import Path

import pytest

from mobile.personal import development, pack, release


def test_development_pack_requires_the_pinned_baseline_and_exact_commit(tmp_path, monkeypatch):
    base = tmp_path / "base"
    previous = b"old"
    old_entry = "/app." + pack.sha(previous)[:16] + ".js"
    files = {}
    development.write_asset(base, files, old_entry, previous)
    baseline = {"entry": old_entry, "source": "a" * 40, "sets": {"ui": {"count": 1}}, "files": files}
    raw = json.dumps(baseline).encode()
    (base / "pack.json").write_bytes(raw)
    target = tmp_path / "result"
    commit = "b" * 40
    with pytest.raises(ValueError):
        development.build(base, "HEAD", target)
    with pytest.raises(ValueError):
        development.build(base, commit, target)
    monkeypatch.setattr(development, "BASE_DIGEST", pack.sha(raw))
    current = b"new"
    entry = "/app." + pack.sha(current)[:16] + ".js"

    def export(folder, *, revision, reference):
        assert revision == commit and not reference
        page = folder / "public_frontend"
        page.mkdir(parents=True)
        (page / "index.html").write_text(f'<script src="{entry}"></script>', "utf8")
        (page / entry[1:]).write_bytes(current)
        return {"assets": {"app": entry}, "scene_assets": {}}

    monkeypatch.setattr(pack, "export_site", export)
    report = development.build(base, commit, target)
    assert report["files"] == 2 and report["entry"] == entry
    receipt = json.loads((target / "pack.json").read_bytes())
    assert receipt["public200"]["entry"] == old_entry
    assert receipt["files"][old_entry] == pack.sha(previous)
    with pytest.raises(FileExistsError):
        development.build(base, commit, target)
    with pytest.raises(ValueError):
        development.write_asset(base, files, old_entry, current)
    (base / "resident" / old_entry[1:]).write_bytes(b"altered")
    with pytest.raises(ValueError):
        development.build(base, commit, tmp_path / "invalid")


def test_fingerprinted_files_use_the_digest_in_the_url(tmp_path):
    module = b"export const value=1"
    name = "/app." + pack.sha(module)[:16] + ".js"
    file = tmp_path / "public_frontend" / name[1:]
    file.parent.mkdir()
    file.write_bytes(module)
    manifest = {"assets": {"app": name}, "scene_assets": {}}
    assert list(pack.ui_files(tmp_path, manifest)) == [("ui", name, module)]
    file.write_bytes(b"changed")
    with pytest.raises(ValueError):
        list(pack.ui_files(tmp_path, manifest))


@pytest.mark.parametrize(
    "name", ["/index.html", "/app.js", "/ui/x.js?retry=1", "/../private.txt", "/public/v2/account"]
)
def test_pack_never_accepts_document_or_dynamic_urls(tmp_path, name):
    with pytest.raises(ValueError):
        list(pack.ui_files(tmp_path, {"assets": {"entry": name}, "scene_assets": {}}))


def test_release_pack_rejects_replaced_missing_or_added_assets(monkeypatch):
    fixture = b"fixture"
    path = "/media/v1/fixture.webp"
    receipt = json.dumps({"files": {path: hashlib.sha256(fixture).hexdigest()}}).encode()
    monkeypatch.setattr(release, "PACK_SHA256", pack.sha(receipt))

    def check(extra=None, data=fixture, index=receipt, bridge=None):
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as out:
            out.writestr("assets/pack.json", index)
            for name in release.BRIDGE:
                raw = (release.ANDROID / "src/release/assets" / name).read_bytes()
                out.writestr("assets/" + name, raw if name != bridge else b"stale")
            if data is not None:
                out.writestr("assets/resident" + path, data)
            if extra:
                out.writestr("assets/" + extra, b"extra")
        with zipfile.ZipFile(stream) as apk:
            return release.verify_pack(apk)

    assert check() == json.loads(receipt)
    for change in [
        {"data": b"wrong"},
        {"data": None},
        {"index": receipt + b" "},
        {"extra": "resident/public/v2/account"},
        {"extra": "notes.txt"},
        {"bridge": "phone.js"},
    ]:
        with pytest.raises(ValueError):
            check(**change)


def test_release_navigation_and_device_script_are_versioned_together():
    folder = Path(release.ANDROID) / "src/release"
    script = (folder / "assets/phone.js").read_text("utf8")
    paths = (folder / "java/com/projectsnow/mobile/ResidentAssets.kt").read_text("utf8")
    expected = f"/__snow_android/{release.CODE}/phone.css"
    assert expected in script and expected in paths
    assert f"it.versionCode.set({release.CODE})" in (release.ANDROID / "build.gradle").read_text("utf8")


def test_six_exact_entries_share_identical_modules_only(tmp_path, monkeypatch):
    current, previous, legacy = tmp_path / "new", tmp_path / "old", tmp_path / "legacy"
    public146 = tmp_path / "public146"
    prior = tmp_path / "prior"
    deployed = tmp_path / "deployed"
    entries = {
        current: pack.FRONT_ENTRY,
        public146: pack.PUBLIC_146_ENTRY,
        prior: pack.PRIOR_ENTRY,
        deployed: pack.DEPLOYED_ENTRY,
        previous: pack.ROLLBACK_ENTRY,
        legacy: pack.LEGACY_ENTRY,
    }
    common = "/ui/common.0123456789abcdef.js"
    dependency = {folder: b"identical" for folder in entries}

    def export(folder, *, revision, reference):
        assert (
            revision
            == {
                current: pack.FRONTEND,
                public146: pack.PUBLIC_146,
                prior: pack.PRIOR,
                deployed: pack.DEPLOYED,
                previous: pack.ROLLBACK,
                legacy: pack.LEGACY,
            }[folder]
        )
        assert not reference
        page = folder / "public_frontend/index.html"
        page.parent.mkdir(parents=True, exist_ok=True)
        page.write_text(f'<script src="{entries[folder]}"></script>', "utf8")

    def files(folder, _):
        yield "ui", entries[folder], b"entry"
        yield "ui", common, dependency[folder]

    monkeypatch.setattr(pack, "export_site", export)
    monkeypatch.setattr(pack, "ui_files", files)
    result = list(pack.frontends(current, public146, prior, deployed, previous, legacy, reference=False))
    assert [(kind, name) for kind, name, _ in result] == [
        ("ui", pack.FRONT_ENTRY),
        ("ui", common),
        ("public146", pack.PUBLIC_146_ENTRY),
        ("prior", pack.PRIOR_ENTRY),
        ("deployed", pack.DEPLOYED_ENTRY),
        ("rollback", pack.ROLLBACK_ENTRY),
        ("legacy", pack.LEGACY_ENTRY),
    ]
    dependency[previous] = b"incompatible"
    with pytest.raises(ValueError, match="conflicting"):
        list(pack.frontends(current, public146, prior, deployed, previous, legacy, reference=False))
    dependency[previous] = dependency[current]
    entries[previous] = "/app.aaaaaaaaaaaaaaaa.js"
    with pytest.raises(ValueError, match="unexpected Android entry"):
        list(pack.frontends(current, public146, prior, deployed, previous, legacy, reference=False))
