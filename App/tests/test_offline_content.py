"""The local reviewer cannot approve, change or fetch content."""

import base64
import hashlib
import json
import re

import pytest

from scripts import review_content_210 as review


def test_each_source_and_edition_are_bound_to_reviewed_bytes(monkeypatch, tmp_path):
    from backend.snow_app.character_appearance import MEDIA_VERSION

    calls = []

    def sample(root, row):
        calls.append((root, row["character_id"]))
        return "data:image/webp;base64,"

    monkeypatch.setattr(review, "portrait_data", sample)
    root = tmp_path / MEDIA_VERSION
    data = review.collect(root)
    assert len(calls) == len(set(calls)) == len(data["people"]) == 22
    assert len(data["themes"]) == 11 and "星祈节" in data["themes"]
    entries = [item for p in data["people"] for item in [p["appearance"], *p["stories"]]]
    assert len({item["digest"] for item in entries}) == len(entries) == 264
    assert all("decision" not in item for item in entries)
    assert all(len(row["solar_terms"]) == 24 for row in data["years"].values())
    assert data["edition"] == review.collect(root)["edition"]
    with pytest.raises(ValueError, match="version"):
        review.collect(tmp_path)


def test_modified_or_unrelated_illustration_stops_export(tmp_path):
    root = tmp_path / "media"
    root.mkdir()
    blob = b"RIFF\x04\x00\x00\x00WEBP"
    row = {"stage_asset_path": "neutral.webp", "stage_asset_sha256": hashlib.sha256(blob).hexdigest()}
    target = root / row["stage_asset_path"]
    target.write_bytes(blob)
    assert base64.b64decode(review.portrait_data(root, row).split(",")[1]) == blob
    target.write_bytes(blob + b"!")
    with pytest.raises(ValueError, match="no longer matches"):
        review.portrait_data(root, row)
    (tmp_path / "outside.webp").write_bytes(blob)
    with pytest.raises(ValueError, match="Invalid illustration"):
        review.portrait_data(root, dict(row, stage_asset_path="../outside.webp"))


def test_embedded_labels_cannot_end_the_json_or_request_documents():
    value = {"people": ["</script><div id=breakout>"]}
    html = review.render(value)
    assert "<div id=breakout>" not in html and "default-src 'none'" in html
    data = re.search(r'id="payload">(.*?)</script>', html)
    assert data and json.loads(data.group(1)) == value
    assert "innerHTML" not in html and "fetch(" not in html
