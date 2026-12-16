"""Synthetic objects exercise public costume binding without a private archive."""
import hashlib
import json

import pytest

from backend.snow_app import wardrobe_release as release


@pytest.fixture
def costumes(tmp_path, monkeypatch):
    folder = tmp_path / "objects"
    folder.mkdir()
    def put(raw):
        name = hashlib.sha256(raw).hexdigest()
        (folder / (name + ".json")).write_bytes(raw)
        return name
    # One synthetic small image can stand in for all three buckets.
    data = b"synthetic-thumbnail"
    digest = hashlib.sha256(data).hexdigest()
    (folder / (digest + ".webp")).write_bytes(data)
    image = dict(path="objects/" + digest + ".webp", sha256=digest, bytes=len(data))
    for i in range(release.OBJECT_COUNT - 2):
        put(str(i).encode())
    characters = {str(i): [None] * (4 if i < 3 else 3) for i in range(22)}
    previews = {k: dict.fromkeys(("face", "thumbnail", "portrait"), image) for k in characters}
    catalog = put(json.dumps(dict(schema="snow.local-wardrobe/1", version=release.VERSION,
                                  characters=characters, previews=previews)).encode())
    names = "".join("objects/" + x.name + "\n" for x in sorted(folder.iterdir()))
    monkeypatch.setattr(release, "INVENTORY", hashlib.sha256(names.encode()).hexdigest())
    monkeypatch.setattr(release, "CATALOG", catalog)
    return tmp_path


def test_catalog_cannot_reference_an_unpublished_portrait(costumes, monkeypatch):
    folder = costumes / "objects"
    manifest = folder / (release.CATALOG + ".json")
    data = json.loads(manifest.read_bytes())
    data["previews"]["0"]["portrait"]["path"] = "../original.webp"
    raw = json.dumps(data).encode()
    catalog = hashlib.sha256(raw).hexdigest()
    manifest.unlink()
    (folder / (catalog + ".json")).write_bytes(raw)
    names = "".join("objects/" + x.name + "\n" for x in sorted(folder.iterdir()))
    monkeypatch.setattr(release, "INVENTORY", hashlib.sha256(names.encode()).hexdigest())
    monkeypatch.setattr(release, "CATALOG", catalog)
    with pytest.raises(ValueError, match="Unbound"):
        release.Wardrobe(costumes)


def test_published_wardrobe_limits_objects_and_pins_names_and_content(costumes):
    wardrobe = release.Wardrobe(costumes)
    assert len(wardrobe.characters) == 22
    obj = wardrobe.published(release.CATALOG + ".json")
    assert obj == costumes / wardrobe.config["manifest"]["path"]
    assert not wardrobe.published("../inputs.json")
    extra = costumes / "objects" / "unknown.png"
    extra.write_bytes(b"fixture")
    with pytest.raises(ValueError, match="inventory"):
        release.Wardrobe(costumes)
    extra.unlink()
    obj.write_bytes(b"changed")
    with pytest.raises(ValueError, match="object"):
        release.Wardrobe(costumes)
