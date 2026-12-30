"""Synthetic media and candidate only. No device, production data or vendor access."""
import hashlib
import json
import sys

import pytest

from ios.Tools import prepare
from mobile.personal.development import BASE_DIGEST
from scripts import candidate_assets_210

ICON = "/shared/brand/xiaoji-icon.1d1b97af9da1b7d7.png"
FACE = "/media/2026.09.09.character.1/avatars/example-96.webp"
RIG = "/spine-stage/objects/rig.json"
ATLAS = "/wardrobe/2026.12.13.3/objects/look.atlas"
REV = "b" * 40


def sha(data):
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def preview(tmp_path, monkeypatch):
    brand, dev = prepare.development()
    icon = (brand / dev["icon"]["source"]).read_bytes()
    root = tmp_path / "ios"
    root.mkdir()
    monkeypatch.setattr(prepare, "ROOT", root)
    monkeypatch.setattr(sys, "path", sys.path.copy())
    folder = tmp_path / "candidate"
    target = folder / "public-ui" / candidate_assets_210.asset_path(ICON)
    target.parent.mkdir(parents=True)
    target.write_bytes(icon)

    def load(path, revision):
        assert path == folder and revision == REV
        return candidate_assets_210.CandidateUI(
            {"source_commit": REV, "app_version": "2.1.0"}, {ICON: icon, "/app.0000000000000000.js": b"js"}
        )

    monkeypatch.setattr(candidate_assets_210, "load", load)
    return prepare.candidate_210(folder, REV)


def baseline(tmp_path, monkeypatch, files, *, ignored=()):
    folder = tmp_path / "android"
    for url, data in files.items():
        target = folder / "resident" / url[1:]
        target.parent.mkdir(exist_ok=True, parents=True)
        target.write_bytes(data)
    # No source bytes for excluded URLs. Even attempting to open one fails.
    digests = {url: sha(data) for url, data in files.items()}
    digests.update({url: "c" * 64 for url in ignored})
    raw = prepare.encoded({"source": "a" * 40, "files": digests})
    (folder / "pack.json").write_bytes(raw)
    monkeypatch.setattr(prepare, "ANDROID_200_INDEX", sha(raw))
    return folder


def test_ios_pins_the_same_public_android_release():
    assert prepare.ANDROID_200_INDEX == BASE_DIGEST


def test_debug_combines_only_allowed_material_and_rechecks_both_inputs(tmp_path, monkeypatch, preview):
    base, spec = preview
    icon = (base / spec["icon"]["source"]).read_bytes()
    files = {ICON: icon, FACE: b"RIFF\x08\0\0\0WEBPVP8L", RIG: b'{"rig":1}',
             ATLAS: b"texture.webp\nsize: 1,1\n", "/assets/copy.json": b'{"rig":1}'}
    ignored = ("/index.html", "/assets/page.html", "/ui/app.js", "/spine-stage/controllers/render.mjs",
               "/assets/a.css", "/assets/a.svg", "/public/v2/letters.json", "/media/a.json?x=1",
               "/media/%2e%2e/private.png", "/media/../private.png", "/media/" + "a" * 368 + ".png")
    android = baseline(tmp_path, monkeypatch, files, ignored=ignored)
    output = tmp_path / "ios/Generated"
    prepare.stage(*preview, output, False, android_pack=android)
    resident = output / "Resident"
    raw = (resident / "manifest.json").read_bytes()
    manifest = json.loads(raw)
    assert manifest["android_200"] == {
        "index_sha256": sha((android / "pack.json").read_bytes()), "source_commit": "a" * 40,
        "added": 4, "shared": 1, "selected_bytes": sum(map(len, files.values())),
    }
    assert manifest["candidate"] == spec["candidate"] and manifest["reviewed"] is False
    assert manifest["review_ref"] == "" and manifest["pack_version"] == "development"
    assert [item["public_url"] for item in manifest["assets"]] == sorted(files)
    assert {path.name for path in resident.iterdir()} == {"manifest.json", *map(sha, files.values())}
    prepare.stage(*preview, output, False, check_only=True, android_pack=android)
    with pytest.raises(ValueError, match="debug-only"):
        prepare.check(output, True)
    forged = dict(manifest, reviewed=True, pack_version="release", review_ref="fake")
    forged.pop("candidate")
    with pytest.raises(ValueError, match="pinned debug"):
        prepare.validate(forged, True)
    with pytest.raises(ValueError, match="pinned debug"):
        prepare.stage(base, forged, output, True)
    with pytest.raises(ValueError, match="different pack"):
        prepare.stage(*preview, output, False, check_only=True)
    source = android / "resident" / FACE[1:]
    source.write_bytes(files[FACE][:-1] + b"A")
    with pytest.raises(ValueError, match="media mismatch"):
        prepare.stage(*preview, output, False, check_only=True, android_pack=android)
    assert (resident / "manifest.json").read_bytes() == raw
    source.write_bytes(files[FACE])
    (resident / sha(files[RIG])).write_bytes(b'{"rig":2}')
    with pytest.raises(ValueError, match="resource mismatch"):
        prepare.stage(*preview, output, False, check_only=True, android_pack=android)


@pytest.mark.parametrize("fault", ["index", "link", "conflict", "html", "wrong-type", "too-big", "missing"])
def test_bad_source_never_publishes_a_partial_debug_pack(tmp_path, monkeypatch, preview, fault):
    files = {RIG: b"{}"}
    if fault == "conflict":
        base, spec = preview
        files[ICON] = (base / spec["icon"]["source"]).read_bytes() + b"altered"
    if fault == "html":
        files[RIG] = b"<html>no</html>"
    if fault == "wrong-type":
        files[ATLAS] = b"alert(1)"
    android = baseline(tmp_path, monkeypatch, files)
    source = android / "resident" / RIG[1:]
    if fault == "index":
        path = android / "pack.json"
        path.write_bytes(path.read_bytes() + b" ")
    if fault == "link":
        (tmp_path / "linked").hardlink_to(source)
    if fault == "too-big":
        with source.open("r+b") as stream:
            stream.truncate(prepare.LIMIT + 1)
    if fault == "missing":
        source.unlink()
    output = tmp_path / "ios/Generated"
    with pytest.raises((ValueError, FileNotFoundError)):
        prepare.stage(*preview, output, False, android_pack=android)
    assert not output.exists()


def test_refuses_overlapping_output_before_writing_inside_baseline(tmp_path, monkeypatch, preview):
    android = baseline(tmp_path, monkeypatch, {RIG: b"{}"})
    with pytest.raises(ValueError, match="overlapping"):
        prepare.stage(*preview, android / "Generated", False, android_pack=android)
    assert sorted(p.name for p in android.iterdir()) == ["pack.json", "resident"]


@pytest.mark.parametrize("extra", [[], ["--release"], ["--candidate-210", "unused"],
                                   ["--candidate-210", "unused", "--revision", REV, "--release"],
                                   ["--candidate-210", "unused", "--revision", REV, "--reviewed", "fake"]])
def test_cli_refuses_android_media_outside_debug_candidate(monkeypatch, extra):
    monkeypatch.setattr(sys, "argv", ["prepare.py", "--android-pack-200", "unused", *extra])
    with pytest.raises(SystemExit) as exc:
        prepare.main()
    assert exc.value.code == 2
