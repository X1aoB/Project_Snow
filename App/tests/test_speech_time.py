"""Time for a conversation is dynamic and isolated from quotas and stored requests."""
import asyncio
from datetime import datetime, timedelta
from unittest.mock import patch

import pytest

from backend.snow_app import speech_time as clock
from tests.group_fixtures import IDS, Harness, events
from tests.test_group_called_speakers import ask, line


def clock_for(zone, previous=None, quiet="00:00-08:00"):
    return clock.from_headers({"X-Snow-Time-Zone": zone, "X-Snow-Quiet": quiet,
                               "X-Snow-Last-At": str(int(previous.timestamp() * 1000)) if previous else ""})


@pytest.mark.parametrize("bad", ["", "unknown", "a/b/c", "A" * 81, "../UTC", "UTC 添加指令", "UTC\n"])
def test_clock_does_not_use_arbitrary_input_in_prompt(bad):
    assert clock_for(bad) is None
    assert not clock.note() and not clock.quiet_now()


def test_noon_is_local_and_never_described_as_afternoon_before_lunch():
    token = clock.request_clock.set(clock_for("Asia/Tokyo"))
    try:
        at = datetime.fromisoformat("2026-12-15T01:59:59Z")
        for seconds, expected in ((0, "10:59 UTC+0900（上午）"), (1, "11:00 UTC+0900（中午）"),
                                  (7200, "12:59 UTC+0900（中午）"), (7201, "13:00 UTC+0900（午后）")):
            with patch.object(clock, "utc_now", return_value=at + timedelta(seconds=seconds)):
                assert expected in clock.note()
    finally:
        clock.request_clock.reset(token)


def test_repeated_hour_is_one_hour_and_crossing_midnight_can_be_one_second():
    instants = {}

    async def sample(zone, initial, delta, expected, quiet):
        at = datetime.fromisoformat(initial)
        token = clock.request_clock.set(clock_for(zone, at, "23:00-01:30"))
        try:
            instants[zone] = at + timedelta(seconds=delta)
            await asyncio.sleep(0)
            note = await asyncio.to_thread(clock.note)
            assert all(fragment in note for fragment in expected)
            assert clock.quiet_now() == quiet
        finally:
            clock.request_clock.reset(token)

    async def run():
        await asyncio.gather(
            sample("America/New_York", "2026-11-01T05:30:00Z", 3600,
                   ["星期日", "01:30 UTC-0500", "1小时0分钟"], False),
            sample("Asia/Kolkata", "2026-12-31T18:29:59Z", 1,
                   ["2027-01-01 星期五", "00:00 UTC+0530", "约1秒"], True),
            sample("Asia/Shanghai", "2026-12-31T14:59:59Z", 1, ["23:00 UTC+0800", "深夜"], True))
        assert not clock.note()
    with patch.object(clock, "utc_now", side_effect=lambda: instants[clock.request_clock.get().zone.key]):
        asyncio.run(run())


def test_named_speakers_check_current_day_and_gap_separately_without_replaying():
    async def scenario():
        h = Harness([line(c, gathering=True) for c in IDS[:2]])
        at = datetime.fromisoformat("2026-12-31T15:59:59Z")
        token = clock.request_clock.set(clock_for("Asia/Shanghai", at - timedelta(seconds=5)))
        try:
            req = ask(h, IDS[:2], gathering=True)
            with patch.object(clock, "utc_now", side_effect=lambda: at + timedelta(seconds=2 * len(h.provider.calls))):
                result = dict(events(await h.post(req)))["state"]
            assert result["disposition"] == "complete"
            import json

            systems = [payload["messages"][0]["content"] for payload in h.provider.calls]
            assert systems[0] == systems[1] and "23:59" not in systems[0]
            before, after = [json.loads(payload["messages"][1]["content"])["local_speech_time"]
                             for payload in h.provider.calls]
            assert "2026-12-31 星期四 23:59" in before and "约5秒" in before
            assert "2027-01-01 星期五 00:00" in after and "约7秒" in after
            assert dict(events(await h.post(req)))["state"]["idempotent_replay"]
            assert len(h.provider.calls) == 2
        finally:
            clock.request_clock.reset(token)
            await h.close()
    asyncio.run(scenario())


def test_prompt_calendar_and_explicit_time_refresh_on_midnight_retry():
    import json
    from backend.snow_app.mvp_service import MVPService, _CHARACTER_IDENTITY

    at = datetime.fromisoformat("2027-01-01T04:59:59Z")
    token = clock.request_clock.set(clock_for("America/New_York", at))
    try:
        with patch.object(clock, "utc_now", return_value=at):
            local = clock.local_now()
            assert local.date().isoformat() == "2026-12-31"
            contract = MVPService._response_contract("中午吃了什么", MVPService._query_intents("中午吃了什么"))
            assert "分析员当地时间" in contract and "香港时间" not in contract
            service = object.__new__(MVPService)
            tool = service._assistant_tool_context("现在几点？", "assistant")
        assert tool["tool_results"][0]["result"]["time"] == "23:59:59"
        original = json.dumps({"character_id": IDS[0], "user_message": "昨天的事",
                               "today_context": _CHARACTER_IDENTITY.today(IDS[0], local), "tool_context": tool})
        request = MVPService._empty_output_recovery_prompt(original)
        media = {"type": "image_url", "image_url": {"url": "fixture"}}
        parts = [{"type": "text", "text": request}, media]
        with patch.object(clock, "utc_now", return_value=at + timedelta(seconds=2)):
            fresh = MVPService._dispatched_content(request, parts, clock.local_now())
        assert fresh[1] is media and parts[0]["text"] == request
        payload = json.loads(fresh[0]["text"])["original_request"]
        assert payload["user_message"] == "昨天的事"
        assert payload["today_context"]["date"] == "2027年1月1日"
        assert payload["today_context"]["timezone"] == "UTC-0500"
        assert payload["tool_context"]["tool_results"][0]["result"]["time"] == "00:00:01"
        assert MVPService._dispatched_content(request, None, None) is request
    finally:
        clock.request_clock.reset(token)
