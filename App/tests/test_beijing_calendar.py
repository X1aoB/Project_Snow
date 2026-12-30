"""Offline facts and request-local occasion selection. All conversation data is synthetic."""
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
import json
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

import pytest

from backend.snow_app.mvp_service import MVPService
from backend.snow_app.occasion_calendar import BEIJING, CALENDAR, SOLAR_TERMS, calendar_facts, load_calendar
from backend.snow_app.public_knowledge import CharacterIdentityCatalog
from backend.snow_app.public_store import PublicStore
from pipelines.build_beijing_calendar import annual


def at(iso):
    return datetime.fromisoformat(iso).replace(tzinfo=BEIJING)


def test_all_years_are_anchored_to_the_official_files_including_leap_month():
    tables = load_calendar(CALENDAR)
    assert set(range(2026, 2031)) <= tables.keys()
    for year, row in tables.items():
        assert len({row[k] for k in SOLAR_TERMS}) == 24
        assert row["除夕"] + timedelta(days=1) == row["春节"]
        assert row["清明节"] == row["清明"]
        assert row["星祈节"] == date(year, 12, 25)
    assert [tables[2026][name].isoformat() for name in ("春节", "元宵节", "端午节", "七夕", "中秋节", "重阳节")] == [
        "2026-02-17", "2026-03-03", "2026-06-19", "2026-08-19", "2026-09-25", "2026-10-18"]
    assert [tables[2027][name].isoformat() for name in ("立春", "除夕", "春节", "元宵节", "端午节", "七夕", "中秋节", "重阳节")] == [
        "2027-02-04", "2027-02-05", "2027-02-06", "2027-02-20", "2027-06-09", "2027-08-08", "2027-09-15", "2027-10-08"]
    assert calendar_facts(date(2028, 5, 28)) == {"festival": "端午节"}
    assert "festival" not in calendar_facts(date(2028, 6, 27))
    assert calendar_facts(date(2027, 8, 8)) == {"festival": "七夕", "solar_term": "立秋"}
    assert calendar_facts(date(2027, 10, 8)) == {"festival": "重阳节", "solar_term": "寒露"}


def test_calendar_never_estimates_missing_days_or_uses_untrusted_names(tmp_path):
    assert calendar_facts(date(2089, 2, 6)) == {}
    assert calendar_facts(date(2089, 1, 1)) == {"festival": "元旦"}
    assert calendar_facts(date(2026, 12, 2), "明年春节和除夕是几号？")["dates_requested"] == {
        "除夕": "2027-02-05", "春节": "2027-02-06"}
    assert calendar_facts(date(2026, 1, 8), "2089年中秋节几号")["dates_requested"] == {"中秋节": "该年度待核"}
    assert calendar_facts(date(2027, 12, 25), "圣诞节几号？") == {
        "festival": "星祈节", "dates_requested": {"星祈节": "2027-12-25"}}
    payload = json.loads(CALENDAR.read_text(encoding="utf-8"))
    payload["years"]["2027"]["solar_terms"]["立春"] = "2027-02-06"
    payload["years"]["2027"]["festivals"]["除夕"] = "2027-02-04"
    path = tmp_path / "broken.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError):
        load_calendar(path)
    with pytest.raises(ValueError):
        annual(2027, b"header\ncolumns\n2027/1/2  25 Saturday")


def test_local_date_is_independent_of_the_beijing_occasion_and_receipt():
    catalog = CharacterIdentityCatalog()
    local = at("2027-02-06T00:00:00").astimezone(ZoneInfo("America/New_York"))
    cid = "25b23cb64398"
    today = catalog.today(cid, local, message="早上好")
    assert today["date"] == "2027年2月5日" and today["timezone"] == "UTC-0500"
    assert today["beijing_date"] == "2027-02-06" and today["occasion"]["theme"] == "春节"
    assert catalog.today(cid, local - timedelta(microseconds=1), message="你好")["occasion"]["theme"] == "除夕"
    assert "occasion" not in catalog.today(cid, local, first_letter_day="2027-02-05")
    assert catalog.today(cid, local, first_letter_day="2027-02-06")["occasion"]["theme"] == "春节"
    for timestamp in ("", "9999-12-31T23:59:59Z"):
        turns = [{"assistant": "春节快乐。", "created_at": timestamp}]
        assert "occasion" not in catalog.today(cid, local, message="春节好", turns=turns)
    assert "occasion" not in catalog.today(cid, local)
    assert "occasion" not in catalog.today("missing", local, message="你好")
    for text in ("今天吃什么", "别提春节", "不想聊天", "晚安", "「春节快乐」", "明年春节是几号"):
        assert "occasion" not in catalog.today(cid, local, message=text)


def test_birthday_has_one_cue_even_when_it_coincides_with_a_solar_term():
    # 2027-03-21 is both the spring equinox and 里芙's birthday.
    now = at("2027-03-21T00:00:01").astimezone(ZoneInfo("America/New_York"))
    catalog = CharacterIdentityCatalog()
    own = catalog.today("ca0144ccd81b", now, message="今天是什么日子")
    assert own["solar_term"] == "春分" and own["own_birthday_today"]
    assert own["occasion"]["theme"] == "生日"
    other = catalog.today("25b23cb64398", now, message="你好")
    assert other["birthdays_today"] == ["里芙"] and other["occasion"]["theme"] == "春分"
    prior = [{"created_at": now.isoformat(), "assistant": "谢谢你来陪我过生日。"}]
    assert "occasion" not in catalog.today("ca0144ccd81b", now, message="今天是什么日子", turns=prior)
    prior[0]["created_at"] = (now - timedelta(days=1)).isoformat()
    assert catalog.today("ca0144ccd81b", now, message="生日快乐", turns=prior)["occasion"]["theme"] == "生日"


def test_user_chat_opportunity_crosses_midnight_without_resending_a_request():
    instance = object.__new__(MVPService)
    instance.repository = Mock()
    instance.repository.documents_by_id.return_value = {}
    from backend.snow_app.mvp_policy import MVP_CHARACTERS
    context = {"hits": [], "provisional_relations": [], "local_now": at("2027-02-05T23:59:59")}
    original = instance._prompt(MVP_CHARACTERS[0], "今天什么节日？", context)
    assert json.loads(original)["today_context"]["occasion"]["theme"] == "除夕"
    retry = instance._empty_output_recovery_prompt(original)
    refreshed = instance._dispatched_content(retry, None, at("2027-02-06T00:00:00"))
    assert json.loads(refreshed)["original_request"]["today_context"]["occasion"]["theme"] == "春节"
    assert MVPService._question_focus("今天是什么节气") == "date_or_occasion"


def test_letter_theme_claim_is_one_per_character_day_across_background_and_live_requests():
    store = PublicStore("sqlite+pysqlite:///:memory:")
    store.create_schema()
    now = datetime(2027, 2, 6, 1, tzinfo=UTC)
    try:
        def claim(index, day, who="a", requester="subject", kind="proactive"):
            key = f"{kind}:{index}"
            with patch("backend.snow_app.proactive_store._now", return_value=now + timedelta(hours=index * 3)):
                status, opportunity = store.claim_letter(key, requester, "digest", day=day, character_id=who,
                    expires=now + timedelta(days=3), owner_token="worker")
                assert status == "claimed"
                store.complete_proactive(key, {"status": "unknown" if not index else "completed"}, owner_token="worker")
                return opportunity
        assert claim(0, "2027-02-06", kind="bg-letter") == "2027-02-06"
        assert claim(1, "2027-02-06") is None
        assert claim(2, "2027-02-06", who="b") == "2027-02-06"
        assert claim(3, "2027-02-06", requester="another") == "2027-02-06"
        assert claim(4, "2027-02-07") == "2027-02-07"
    finally:
        store.engine.dispose()
