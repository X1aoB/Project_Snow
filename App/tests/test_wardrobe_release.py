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
    for i in range(545):
        put(str(i).encode())
    characters = {str(i): [None] * (4 if i < 3 else 3) for i in range(22)}
    catalog = put(json.dumps(dict(schema="snow.local-wardrobe/1", version=release.VERSION, characters=characters)).encode())
    names = "".join("objects/" + x.name + "\n" for x in sorted(folder.iterdir()))
    monkeypatch.setattr(release, "INVENTORY", hashlib.sha256(names.encode()).hexdigest())
    monkeypatch.setattr(release, "CATALOG", catalog)
    return tmp_path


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
