"""Untrusted paths, incomplete builds, and a tiny artificial spine for the private display."""
import hashlib
import json

import pytest

from scripts import build_local_wardrobe as builder
from scripts.preview_wardrobe import PREFIX, PreviewWardrobe

VERSION = "2026.12.12.17"


def test_only_a_complete_version_and_digest_are_opened(tmp_path):
    preview = PreviewWardrobe(tmp_path)
    assert preview.describe() is None
    active = tmp_path / "active.json"
    raw = b'{"schema":"fixture"}'
    folder = tmp_path / VERSION / "public"
    ref = builder.put(folder, raw)
    assert ref == builder.put(folder, raw) and ref["sha256"] == hashlib.sha256(raw).hexdigest()
    scope = {"method": "GET", "path": PREFIX + VERSION + "/" + ref["path"]}
    assert preview.response(scope).status_code == 404
    metadata = {"version": VERSION, "manifest": ref}
    active.write_text(json.dumps(metadata), "utf-8")
    assert preview.describe() == {"base": PREFIX + VERSION + "/", "manifest": ref}
    for method in ("GET", "HEAD"):
        result = preview.response({**scope, "method": method})
        assert result.status_code == 200
        assert result.headers["Cross-Origin-Resource-Policy"] == "same-origin"
        assert result.headers["X-Content-Type-Options"] == "nosniff"
    assert preview.response({**scope, "method": "POST"}).status_code == 404
    for path in ("../private.json", "objects/../../inputs.json", "catalog.json", "frames/raw.json",
                 ref["path"] + ".mjs", ref["path"].replace("/", "\\"), "objects/" + "z"*64 + ".json"):
        assert preview.response({"method": "GET", "path": PREFIX + VERSION + "/" + path}).status_code == 404
    active.write_text(json.dumps({**metadata, "version": VERSION + ".incomplete"}), "utf-8")
    assert preview.describe() is None
    assert preview.response(scope).status_code == 200  # pages already open may continue reading
    active.write_text(json.dumps(metadata), "utf-8")
    (folder / ref["path"]).write_bytes(b"x" * len(raw))
    fresh = PreviewWardrobe(tmp_path)
    assert fresh.describe() is None
    assert fresh.response(scope).status_code == 404
    with pytest.raises(ValueError, match="SHA-256"):
        builder.read(folder, ref)


@pytest.mark.parametrize("content", ["null", '{"version":123}', '{"version":"../"}', '{"manifest": []}',
                                     "{", "{}", "[true]", "z"*1025])
def test_invalid_pointer_never_enables_wardrobe(tmp_path, content):
    (tmp_path / "active.json").write_text(content, "utf-8")
    store = PreviewWardrobe(tmp_path)
    assert store.describe() is None and not store.opened


def test_a_valid_base_pose_never_needs_faces_or_audio_from_a_different_outfit():
    neutral = "sp_girl010_stand"
    smile = neutral + "_weixiao"
    rig = {"bones": [{"name": "root"}, {"name": "talk", "parent": "root"}, {"name": "lip", "parent": "talk"}],
           "slots": [{"name": "mouth", "bone": "lip"}],
           "animations": {neutral: {}, smile: {"events": [{"name": "debug"}]}, "summon": {}, "sp_girl010_cry": {}},
           "skeleton": {"spine": "3.8.86", "images": "private", "audio": "private"}, "events": {}}
    result, speech = builder.map_expressions(rig, neutral, "010")
    assert speech and len(result) == 18
    assert result["happy"]["loop"] == smile and result["sad"]["loop"] == neutral
    assert rig["animations"] == {neutral: {}, smile: {}} and "events" not in rig
    assert rig["skeleton"] == {"spine": "3.8.86"}
    assert not builder.map_expressions(rig, neutral, "007")[1]
    assert not builder.map_expressions({**rig, "slots": []}, neutral, "010")[1]
    with pytest.raises(ValueError, match="idle"):
        builder.map_expressions(rig, "missing", "010")


def test_additive_motion_retargets_the_chain_and_refuses_a_disconnected_bone():
    names = ["center", "hips", "waist", "neck", "head"]
    remap = {"hips": "pelvis", "head": "face"}
    reference = {"gameId": "010", "characterId": "synthetic", "timing": {}, "faces": {"other": "private"},
                 "motions": {name: {"bones": {n: {"rotate": [{"angle": i}]} for i, n in enumerate(names)}}
                             for name in builder.CUES}}
    rig = {"bones": [{"name": "center"}, {"name": "pelvis", "parent": "center"},
                     {"name": "waist", "parent": "pelvis"}, {"name": "neck", "parent": "waist"},
                     {"name": "face", "parent": "neck"}, {"name": "sleeve", "parent": "waist"}]}
    mapped = builder.map_cues(reference, rig, remap)
    assert set(mapped["rules"]) == builder.CUES
    assert "faces" not in mapped["entry"]
    assert mapped["entry"]["motions"]["lean_in"]["bones"]["face"] == {"rotate": [{"angle": 4}]}
    assert "head" in reference["motions"]["lean_in"]["bones"]
    with pytest.raises(ValueError, match="hierarchy"):
        builder.map_cues(reference, rig, {**remap, "head": "sleeve"})
    with pytest.raises(ValueError, match="missing motion bone"):
        builder.map_cues(reference, rig, {})


@pytest.mark.parametrize("model", ["sp_girl001_01", "sp_girl007_02", "sp_girl999", "sp_girl001_gacha",
                                   "sp_girl001_01_q", "sp_girl001a_a", "../sp_girl001"])
def test_wardrobe_does_not_rebuild_the_base_or_take_an_unrelated_model(tmp_path, model):
    with pytest.raises(ValueError):
        builder.load_inputs(tmp_path, {"model": model, "gameId": "007" if "007" in model else "001"})


def test_verification_is_read_only_and_an_extra_file_blocks_activation(tmp_path, monkeypatch):
    monkeypatch.setattr(builder, "ROOT", tmp_path)
    active = tmp_path / "active.json"
    active.write_bytes(b"previous")
    public = tmp_path / VERSION / "public"
    manifest = builder.put_json(public, {"version": VERSION, "characters": {"person": [{"title": "test"}]}})
    receipt = {"version": VERSION, "manifest": manifest, "scope": "loopback", "lookCount": 1, "verifiedObjects": 1}
    (public.parent / "receipt.json").write_text(json.dumps(receipt), encoding="utf-8")
    monkeypatch.setattr(builder, "verify_objects", lambda path, catalog: set())
    assert builder.verify_release(VERSION) == receipt
    assert active.read_bytes() == b"previous"
    (public / "extra.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="unexpected files"):
        builder.activate(VERSION)
    assert active.read_bytes() == b"previous"


def test_costume_face_requires_matching_weighted_geometry_and_attachment():
    from scripts import wardrobe_face as face

    # A mesh is allowed to renumber the same bones. A reused name on a
    # different attachment (including a hat) is never a mouth.
    vertices = [1, 0, 3, 10, 1, 1, 0, 4, 11, 1, 1, 0, 4, 10, 1]
    mesh = {"type": "mesh", "vertices": vertices, "uvs": [0, 0, 1, 0, 0, 1], "triangles": [0, 1, 2]}
    bones = [{"name": "lip"}]
    a = face._shape(mesh, bones, {})
    moved = list(vertices)
    moved[1::5] = [1, 1, 1]
    other = {**mesh, "vertices": moved, "triangles": [2, 0, 1]}
    assert face._compatible(a, face._shape(other, [{"name": "hat"}, *bones], {}))
    assert not face._compatible(a, face._shape(other, [*bones, {"name": "hat"}], {}))
    for key, value in (("vertices", [1, 0, 3, 10, .5] + vertices[5:]), ("uvs", [0, 0, 1, 1, 0, 1]),
                       ("vertices", vertices[:-1]), ("vertices", [1, 0, 3, 40, 1] + vertices[5:])):
        assert not face._compatible(a, face._shape({**mesh, key: value}, bones, {}))
    with pytest.raises(ValueError, match="identity"):
        face.references({"gameId": "008"}, "001", lambda row: None)


def test_native_legacy_lip_cycle_does_not_borrow_slots_or_deforms():
    from scripts.wardrobe_face import add_lip_cycle

    rig = {"slots": [{"bone": "fenni_58", "name": n, "attachment": n}
                     for n in ["fenni_58", "fenni_58_4", "fenni_58_3", "fenni_58_2"]],
           "animations": {"idle": {}}}
    mapping = {"neutral": {"loop": "idle"}, "serious": {"loop": "idle"}}
    assert not add_lip_cycle(rig, "007", mapping)
    assert not add_lip_cycle({**rig, "slots": rig["slots"][:3]}, "008", mapping)
    assert add_lip_cycle(rig, "008", mapping)
    for spec in mapping.values():
        clip = rig["animations"][spec["lip_cycle"]]
        assert list(clip) == ["slots"]
        slots = clip["slots"]
        assert set(slots) == {s["name"] for s in rig["slots"]}
        for frames in zip(*(v["color"] for v in slots.values())):
            assert sum(f["color"].endswith("ff") for f in frames) == 1
