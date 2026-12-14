"""Painted backgrounds: only what the manifest names is served, and an altered picture stops the start."""
import hashlib
import json
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from backend.snow_app.public_main import create_app
from backend.snow_app.scene_art import SceneArt
from tests.test_public_api import _settings


@pytest.fixture
def art(tmp_path):
    def build(**manifest):
        files = {}
        for period in ("morning", "any"):
            picture = tmp_path / "lounge" / f"{period}.webp"
            picture.parent.mkdir(exist_ok=True)
            picture.write_bytes(b"RIFF synthetic " + period.encode())
            files[period] = hashlib.sha256(picture.read_bytes()).hexdigest()
        (tmp_path / "lounge/not-listed.webp").write_bytes(b"private")
        (tmp_path / "manifest.json").write_text(json.dumps({"schema": "scene-art-1", "version": "2026.12.1", "places": {"lounge": {"focus": "48% 50%", "files": files}}, **manifest}))
        return tmp_path
    return build


def test_listed_pictures_are_served_for_a_year_and_nothing_else(art):
    with TestClient(create_app(replace(_settings(), scene_art_root=art()))) as client:
        shown = client.get("/public/v1/config").json()["scene_art"]
        assert shown == {"base": "/assets/scene-art/2026.12.1", "places": {"lounge": {"focus": "48% 50%", "periods": ["morning", "any"]}}}
        picture = client.get(shown["base"] + "/lounge/morning.webp")
        assert (picture.status_code, picture.headers["content-type"]) == (200, "image/webp") and "immutable" in picture.headers["cache-control"]
        for path in ("/lounge/not-listed.webp", "/lounge/dawn.webp", "/lounge/..%2Fmanifest.json", "/../manifest.json", "/manifest.json"):
            assert client.get(shown["base"] + path).status_code == 404, path


def test_without_the_folder_every_place_uses_its_drawn_scene():
    with TestClient(create_app(_settings())) as client:
        assert "scene_art" not in client.get("/public/v1/config").json()


@pytest.mark.parametrize("wrong", [{"schema": "scene-art-9"}, {"version": "../up"}, {"places": {"../lounge": {"files": {"any": "0" * 64}}}},
                                   {"places": {"lounge": {"focus": "url(x)", "files": {"any": "0" * 64}}}}, {"places": {"lounge": {"files": {"noon": "0" * 64}}}},
                                   {"places": {"lounge": {"files": {}}}}, {"places": {"lounge": {"files": {"any": "0" * 64}}}}])
def test_a_wrong_manifest_or_picture_stops_the_start(art, wrong):
    with pytest.raises(ValueError):
        SceneArt(art(**wrong))


def test_the_painted_backgrounds_become_a_folder_the_server_accepts(tmp_path, monkeypatch):
    # 12-09 「图片已画好，填充即可」: every place has all six times of day, or nothing is built.
    from PIL import Image

    from scripts import build_scene_art as builder

    monkeypatch.setattr(builder, "PLACES", ("lounge", "bar"))
    monkeypatch.setattr(builder, "SIZE", (12, 8))
    source = tmp_path / "web"
    for place in builder.PLACES:
        for number, period in enumerate(("dawn", "morning", "afternoon", "dusk", "night", "late")):
            (source / place).mkdir(parents=True, exist_ok=True)
            Image.new("RGB", (12, 8), (number * 30, 60, 90)).save(source / place / f"{period}.webp", "WEBP")
    built = builder.build(source, tmp_path / "out", "2026.12.09.1")
    assert set(built["places"]) == {"lounge", "bar"} and all(len(place["files"]) == 6 for place in built["places"].values())
    assert SceneArt(tmp_path / "out").config()["places"]["bar"]["periods"] == ["dawn", "morning", "afternoon", "dusk", "night", "late"]
    with pytest.raises(SystemExit, match="already exists"):
        builder.build(source, tmp_path / "out", "2026.12.09.1")
    (source / "bar" / "late.webp").unlink()
    with pytest.raises(SystemExit, match="bar/late"):
        builder.build(source, tmp_path / "again", "2026.12.09.2")
    Image.new("RGB", (16, 8)).save(source / "bar" / "late.webp", "WEBP")
    with pytest.raises(SystemExit, match="expected WEBP"):
        builder.build(source, tmp_path / "again", "2026.12.09.2")
    assert not (tmp_path / "again").exists()
