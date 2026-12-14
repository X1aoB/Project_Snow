"""The host-side check of the painted backgrounds: exactly the pinned files, nothing more, nothing changed."""
import json
from pathlib import Path

import pytest

from ops.verify_scene_art_release import PERIODS, file_hash, verify

APP = Path(__file__).resolve().parents[1]


def sealed_fixture(root: Path) -> str:
    places = {}
    for number in range(18):
        place = f"place{number}"
        (root / place).mkdir()
        files = {}
        for period in sorted(PERIODS):
            path = root / place / f"{period}.webp"
            path.write_bytes(f"synthetic {place} {period}".encode())
            files[period] = file_hash(path)
        places[place] = {"focus": "50% 50%", "files": files}
    (root / "manifest.json").write_text(json.dumps({"schema": "scene-art-1", "version": "fixture.1", "places": places}),
                                        encoding="utf-8")
    return file_hash(root / "manifest.json")


def test_only_the_pinned_backgrounds_pass(tmp_path):
    pin = sealed_fixture(tmp_path)
    assert verify(tmp_path, pin) == {"sha256": pin, "version": "fixture.1", "places": 18, "files": 108,
                                     "bytes": sum(p.stat().st_size for p in tmp_path.rglob("*.webp"))}
    with pytest.raises(ValueError, match="manifest differs"):
        verify(tmp_path, "1" * 64)
    extra = tmp_path / "place0" / "notes.txt"
    extra.write_text("synthetic", encoding="utf-8")
    with pytest.raises(ValueError, match="extra"):
        verify(tmp_path, pin)
    extra.unlink()
    (tmp_path / "place3" / "dusk.webp").write_bytes(b"repainted")
    with pytest.raises(ValueError, match="checksum"):
        verify(tmp_path, pin)
    (tmp_path / "place3" / "dusk.webp").unlink()
    with pytest.raises(ValueError, match="missing"):
        verify(tmp_path, pin)


def test_an_incomplete_manifest_fails_even_when_its_hash_is_pinned(tmp_path):
    sealed_fixture(tmp_path)
    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    del manifest["places"]["place5"]["files"]["late"]
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="place5"):
        verify(tmp_path, file_hash(tmp_path / "manifest.json"))


def test_the_release_pins_one_manifest():
    pin = (APP / "ops/candidate-flags/2.0.0-scene-art.sha256").read_text(encoding="ascii")
    assert pin.endswith("\n") and len(pin.strip()) == 64 and int(pin, 16) >= 0
