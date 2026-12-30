"""Both the pinned manuscript and individual human decisions retain their own publication rules."""
import asyncio
import hashlib
import json
from datetime import datetime
from unittest.mock import AsyncMock, Mock

import pytest

from backend.snow_app import occasion_stories
from backend.snow_app.occasion_calendar import BEIJING, CALENDAR, load_calendar
from backend.snow_app.occasion_stories import (
    OWNERS,
    RELEASE,
    THEMES,
    released_stories,
    review_digest,
    validated_rows,
)
from backend.snow_app.public_knowledge import CharacterIdentityCatalog
from pipelines.build_occasion_stories import REVIEW, project


def authored():
    return json.loads(REVIEW.read_text(encoding="utf-8"))


def digest(source):
    canonical = json.dumps(source, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def test_only_the_pinned_manuscript_is_adopted_without_inventing_review_decisions():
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
    assert runtime["stories"] == validated_rows(authored(), authoring=True) == []
    assert runtime["direct_adoption"] == {
        "source_file": "pipelines/review/occasion_stories.v1.json",
        "source_sha256": digest(authored()),
        "manuscript": authored(),
    }
    assert all(r["review_status"] == "draft" and r["decision"] is None for r in rows)
    assert validated_rows(runtime) == rows
    assert REVIEW.read_bytes() == original
    with pytest.raises(ValueError):
        validated_rows(authored())  # A plain source file has no publication authority.


def test_all_242_scenes_reach_their_owner_on_their_beijing_date():
    catalog = CharacterIdentityCatalog()
    calendar = load_calendar(CALENDAR)
    assert len(released_stories()) == 242
    for row in authored()["stories"]:
        cid, theme = row["character_id"], row["theme"]
        born = catalog.card(cid)["birthday"]
        birthday = (born["month"], born["day"])
        if theme == "生日":
            now = datetime(2027, *birthday, tzinfo=BEIJING)
        else:
            # A birthday takes precedence. Pick a year without that collision.
            day = next(year[theme] for year in calendar.values()
                       if (year[theme].month, year[theme].day) != birthday)
            now = datetime(day.year, day.month, day.day, tzinfo=BEIJING)
        expected = {"theme": theme, "scene": row["scene"], "sample": row["line"]}
        assert catalog.today(cid, now, message="你好")["occasion"] == expected
        assert catalog.today(cid, now, first_letter_day=now.date().isoformat())["occasion"] == expected
        assert not occasion_stories.scene_for(cid, "另一位", theme)


def test_first_letter_uses_one_existing_request_for_the_occasion(monkeypatch):
    from backend.snow_app import proactive_message as letters
    from backend.snow_app.public_contracts import LetterRequest

    row = next(r for r in authored()["stories"] if r["theme"] == "元旦")
    payload = LetterRequest.model_construct(character_id=row["character_id"], model="synthetic")
    now = datetime(2027, 1, 1, 12, tzinfo=BEIJING)
    monkeypatch.setattr(letters.speech_time, "local_now", lambda: now)
    monkeypatch.setattr(letters.speech_time, "quiet_now", lambda: False)
    completion = AsyncMock(return_value=("元旦快乐。", {"total_tokens": 8}))
    monkeypatch.setattr(letters, "simple_completion", completion)
    chat, publication = Mock(), Mock()
    chat._public_generation_content.return_value = ([{"type": "message"}], "", False, None)
    service = letters.ProactiveMessageService(None, chat, None, None)
    monkeypatch.setattr(service, "_tone_reference", lambda cid: "")
    result = asyncio.run(service.generate(
        payload, ("", "", "synthetic"), None, None, on_publication=publication,
        first_letter_day=now.date().isoformat(),
    ))
    publication.assert_called_once_with()
    completion.assert_awaited_once()
    prompt = completion.await_args.kwargs
    assert prompt["max_provider_http_calls"] == result["usage"]["provider_calls"] == 1
    assert row["scene"] in prompt["user_prompt"] and row["line"] in prompt["user_prompt"]
    assert "direct_adoption" not in prompt["user_prompt"] and "decision" not in prompt["user_prompt"]


@pytest.mark.parametrize("change", ["text", "calendar", "order", "rejected", "new_metadata"])
def test_new_or_rejected_sources_cannot_inherit_direct_adoption_even_with_a_new_hash(tmp_path, change):
    runtime = project()
    entry = runtime["direct_adoption"]
    source = entry["manuscript"]
    row = source["stories"][0]
    if change == "text":
        row["line"] = "后来另写的一句话。"
    elif change == "calendar":
        source["calendar"] = "another-calendar.json"
    elif change == "order":
        source["stories"].reverse()
    elif change == "rejected":
        row["review_status"] = "rejected"
        row["decision"] = {"receipt": "synthetic-rejection", "sha256": review_digest(row)}
    elif change == "new_metadata":
        source["notes"] = "synthetic-review-note"
    path = tmp_path / "source.json"
    path.write_text(json.dumps(source), encoding="utf-8")
    assert project(path) == {"schema_version": 1, "source": "original_occasion_dialogue", "stories": []}
    entry["source_sha256"] = digest(source)
    path.write_text(json.dumps(runtime), encoding="utf-8")
    with pytest.raises(ValueError, match="direct occasion"):
        released_stories(path)


@pytest.mark.parametrize("change", ["digest", "origin", "missing", "mix", "truncated"])
def test_invalid_direct_bundle_is_rejected(change):
    runtime = project()
    entry = runtime["direct_adoption"]
    if change == "digest":
        entry["source_sha256"] = "0" * 64
    elif change == "origin":
        entry["source_file"] = "other.json"
    elif change == "missing":
        del entry["manuscript"]
    elif change == "mix":
        row = dict(authored()["stories"][0], review_status="approved")
        row["decision"] = {"receipt": "synthetic", "sha256": review_digest(row)}
        runtime["stories"] = [row]
    elif change == "truncated":
        entry["manuscript"]["stories"].pop()
    with pytest.raises(ValueError, match="direct occasion"):
        validated_rows(runtime)


def test_duplicate_json_fields_cannot_hide_a_rejection(tmp_path):
    path = tmp_path / "ambiguous.json"
    path.write_text(json.dumps(project()).replace(
        '"review_status": "draft"', '"review_status": "rejected", "review_status": "draft"', 1
    ), encoding="utf-8")
    with pytest.raises(ValueError, match="Duplicate occasion field"):
        released_stories(path)


def test_drafts_rejections_and_review_receipts_do_not_leak_into_dialogue(tmp_path, monkeypatch):
    bundle = authored()
    selected, rejected = bundle["stories"][1:3]
    for row, status in ((selected, "approved"), (rejected, "rejected")):
        row.update(review_status=status, scene="合成审核情节。",
                   line="一段合成台词。" if status == "approved" else "退回样例台词。")
        if status == "rejected":
            row["scene"] = "合成退回情节。"
        row["decision"] = {"receipt": "synthetic-receipt", "sha256": review_digest(row)}
    path = tmp_path / "source.json"
    path.write_text(json.dumps(bundle), encoding="utf-8")
    assert project(path) == {
        "schema_version": 1, "source": "original_occasion_dialogue", "stories": [selected],
    }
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
    prior = [{"assistant": "除夕快乐。"}]
    assert "occasion" not in catalog.today(own, today, message="除夕快乐", turns=prior)


@pytest.mark.parametrize("change", [
    "insert_draft", "receipt", "text", "decision", "wrong_owner", "theme", "duplicate",
])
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
