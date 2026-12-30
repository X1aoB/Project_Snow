"""Synthetic approval decisions exercise both edges of the publication boundary."""
from datetime import datetime
import json

import pytest

from backend.snow_app import occasion_stories
from backend.snow_app.occasion_stories import OWNERS, RELEASE, THEMES, released_stories, review_digest, validated_rows
from backend.snow_app.public_knowledge import CharacterIdentityCatalog
from pipelines.build_occasion_stories import REVIEW, project


def authored():
    return json.loads(REVIEW.read_text(encoding="utf-8"))


def test_every_speaker_has_eleven_distinct_review_pairs_and_only_approved_entries_can_ship():
    original = REVIEW.read_bytes()
    rows = authored()["stories"]
    assert len(rows) == len(OWNERS) * len(THEMES) == 242
    assert len({r["line"] for r in rows}) == len({r["scene"] for r in rows}) == len(rows)
    for theme in THEMES:
        group = [r for r in rows if r["theme"] == theme]
        assert len(group) == 22
        assert len({r["line"][:5] for r in group}) == len(group)
    runtime = project()
    assert runtime == json.loads(RELEASE.read_text(encoding="utf-8"))
    assert all(r["review_status"] == "approved" for r in runtime["stories"])
    assert REVIEW.read_bytes() == original


def test_drafts_rejections_and_review_receipts_do_not_leak_into_dialogue(tmp_path, monkeypatch):
    bundle = authored()
    selected, rejected = bundle["stories"][1:3]
    for row, status in ((selected, "approved"), (rejected, "rejected")):
        row.update(review_status=status, scene="合成审核情节。", line="一段合成台词。" if status == "approved" else "退回样例台词。")
        if status == "rejected":
            row["scene"] = "合成退回情节。"
        row["decision"] = {"receipt": "synthetic-receipt", "sha256": review_digest(row)}
    path = tmp_path / "source.json"
    path.write_text(json.dumps(bundle), encoding="utf-8")
    assert project(path)["stories"] == [selected]
    runtime = tmp_path / "released.json"
    runtime.write_text(json.dumps(project(path)), encoding="utf-8")
    lookup = released_stories(runtime)
    monkeypatch.setattr(occasion_stories, "released_stories", lambda: lookup)
    today = datetime(2027, 2, 5, 12)
    own = selected["character_id"]
    other = next(c for c in OWNERS if c != own)
    catalog = CharacterIdentityCatalog()
    expected = {"theme": "除夕", "scene": selected["scene"], "sample": selected["line"]}
    assert catalog.today(own, today, message="除夕快乐")["occasion"] == expected
    assert catalog.today(own, today, first_letter_day="2027-02-05")["occasion"] == expected
    assert catalog.today(other, today, message="除夕快乐")["occasion"] == {"theme": "除夕"}
    assert catalog.today(own, datetime(2027, 2, 6), message="春节好")["occasion"] == {"theme": "春节"}
    assert "occasion" not in catalog.today(own, today, message="先别聊除夕")
    assert "occasion" not in catalog.today(own, today, message="除夕快乐", turns=[{"assistant": "除夕快乐。"}])


@pytest.mark.parametrize("change", ["insert_draft", "receipt", "text", "decision", "wrong_owner", "theme", "duplicate"])
def test_release_fails_closed_on_stale_or_mutated_review(change):
    row = authored()["stories"][0]
    row["review_status"] = "approved"
    row["decision"] = {"receipt": "synthetic", "sha256": review_digest(row)}
    release = {"schema_version": 1, "stories": [row]}
    if change == "insert_draft":
        row.update(review_status="draft", decision=None)
    elif change == "receipt":
        row["decision"]["receipt"] = ""
    elif change == "text":
        row["line"] = "更改过的合成句子。"
    elif change == "decision":
        row["review_status"] = "rejected"
    elif change == "wrong_owner":
        row["display_name"] = "另一位"
    elif change == "theme":
        row["theme"] = "生日"
    elif change == "duplicate":
        release["stories"].append(row)
    with pytest.raises(ValueError):
        validated_rows(release)
