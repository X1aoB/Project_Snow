"""Synthetic ASGI rounds at the Hong Kong day boundary, including recovery."""
import asyncio
from copy import deepcopy
from datetime import UTC, datetime, timedelta
import json
from unittest.mock import patch
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest

from backend.snow_app import speech_time
from backend.snow_app.group_contracts import GroupError, request_hash, validate_envelope
from backend.snow_app.group_protocol_v2 import apply_continuity
from tests.group_fixtures import Harness, IDS, envelope, events, utterance
from tests.test_group_backend import summary_envelope, turn
from tests.test_group_called_speakers import ask, line
from tests.test_group_extended_protocol import extended


MIDNIGHT = datetime(2026, 12, 6, tzinfo=ZoneInfo("Asia/Hong_Kong"))


@pytest.mark.parametrize("zone", ["Asia/Hong_Kong", "Asia/Kolkata", "America/New_York"])
@pytest.mark.parametrize("wall_time", ["23:59", "00:01", "02:37", "07:09", "07:59", "08:00"])
@pytest.mark.parametrize("mode", ["text", "in_person", "proactive"])
def test_quiet_hours_apply_to_invitations_only_and_the_site_day_stays_in_hong_kong(zone, wall_time, mode):
    async def scenario():
        meeting = mode == "in_person"
        h = Harness([json.dumps(utterance(IDS[0])) if mode == "proactive" else line(IDS[0], gathering=meeting)])
        clock = speech_time.from_headers({"X-Snow-Time-Zone": zone, "X-Snow-Quiet": "00:00-08:00"})
        token = speech_time.request_clock.set(clock)
        try:
            local = datetime.fromisoformat("2026-12-06T" + wall_time).replace(tzinfo=ZoneInfo(zone))
            hk = local.astimezone(MIDNIGHT.tzinfo)
            if mode == "proactive":
                req = extended(h, "proactive")
                req["chat"].update(trigger="proactive", mention=IDS[0], content_blocks=[])
                h.sources.available_ids = {IDS[0]}
            else:
                req = ask(h, IDS[:1], gathering=meeting)
            req["chat"].update(expected_site_day=hk.date().isoformat(), local_day_key=hk.date().isoformat())
            with patch("backend.snow_app.group_routes.site_now", return_value=hk), \
                    patch.object(speech_time, "utc_now", return_value=local.astimezone(UTC)):
                response = await h.post(req)
            if mode == "proactive" and wall_time < "08:00":
                assert response.status_code == 409 and response.json()["detail"]["code"] == "proactive_quiet"
                assert not h.provider.calls
                return
            state = dict(events(response))["state"]
            assert state["site_day"] == hk.date().isoformat()
            assert len(h.provider.calls) == 1
            prompt = json.loads(h.provider.calls[0]["messages"][-1]["content"])
            assert wall_time in prompt["local_speech_time"]
            with patch("backend.snow_app.group_routes.site_now", return_value=hk + timedelta(days=1)):
                replay = dict(events(await h.post(req, recovery=True)))["state"]
            assert replay == {**state, "idempotent_replay": True}
            assert len(h.provider.calls) == 1
        finally:
            speech_time.request_clock.reset(token)
            await h.close()
    asyncio.run(scenario())


@pytest.mark.parametrize("boundary", ["queue", "preparation"])
@pytest.mark.parametrize("meeting", [False, True])
def test_crossing_midnight_before_the_first_provider_call_preserves_the_allowance(boundary, meeting):
    async def scenario():
        h = Harness([line(IDS[0], gathering=meeting)])
        now = MIDNIGHT - timedelta(seconds=1)
        try:
            request = ask(h, IDS[:1], gathering=meeting)
            request["chat"].update(expected_site_day=now.date().isoformat(), local_day_key=now.date().isoformat())
            owner, method = (h.public.gate, "acquire") if boundary == "queue" else (h.service, "generate")
            original = getattr(owner, method)

            async def delayed(*args, **kwargs):
                nonlocal now
                now = MIDNIGHT
                return await original(*args, **kwargs)

            with patch("backend.snow_app.group_routes.site_now", side_effect=lambda: now), \
                    patch.object(owner, method, delayed):
                response = await h.post(request)
                error = response.json()["detail"] if response.status_code != 200 else dict(events(response))["error"]
                assert error["code"] == "group_day_changed"
                assert not h.provider.calls
                assert not h.owners
                request["chat"].update(request_id=str(uuid4()), expected_site_day=now.date().isoformat(),
                                       local_day_key=now.date().isoformat())
                assert dict(events(await h.post(request)))["state"]["site_day"] == now.date().isoformat()
                assert len(h.provider.calls) == 1
        finally:
            await h.close()
    asyncio.run(scenario())


def test_already_started_round_finishes_and_replays_the_original_site_day():
    async def scenario():
        h = Harness([line(cid) for cid in IDS[:2]])
        now = MIDNIGHT - timedelta(seconds=1)
        before = now.date().isoformat()
        try:
            request = ask(h, IDS[:2])
            request["chat"].update(expected_site_day=before, local_day_key=before)
            post = h.provider.post

            async def first_call(*args, **kwargs):
                nonlocal now
                now = MIDNIGHT
                return await post(*args, **kwargs)

            with patch("backend.snow_app.group_routes.site_now", side_effect=lambda: now), \
                    patch.object(h.provider, "post", first_call):
                result = dict(events(await h.post(request)))["state"]
                assert result["site_day"] == before and len(result["utterances"]) == 2
                assert dict(events(await h.post(request, recovery=True)))["state"] == {
                    **result, "idempotent_replay": True}
                assert len(h.provider.calls) == 2
        finally:
            await h.close()
    asyncio.run(scenario())


def two_rounds():
    rounds = [turn(1), turn(2)]
    for row, moment, marker in zip(rounds, [MIDNIGHT - timedelta(seconds=1), MIDNIGHT],
                                   ["synthetic-previous-day", "synthetic-current-day"]):
        row["user"].update(created_at=moment.isoformat(), content_blocks=[{"type":"message","text":marker}])
    return rounds


@pytest.mark.parametrize("operation", ["chat", "summary"])
@pytest.mark.parametrize("choice", [None, "", "start_today", "continue_previous"])
def test_hong_kong_boundary_and_existing_snapshot(operation, choice):
    source = (envelope()["chat"] if operation == "chat" else summary_envelope()["summary"])
    source.update(history_summary="synthetic-prior-summary", recent_history=two_rounds())
    if operation == "summary":
        source.update(target_through_seq=2)
    else:
        source.update(round_seq=3)
    if choice is not None:
        source["continuity_decision"] = choice
    snapshot = {"protocol": f"public-group-{operation}-v2", operation: source}
    digest = request_hash(snapshot)
    validated = deepcopy(validate_envelope(snapshot, operation))
    metadata = apply_continuity(validated, operation, MIDNIGHT)
    assert metadata["site_day"] == "2026-12-06"
    assert [row["round_seq"] for row in validated["recent_history"]] == ([2] if choice == "start_today" else [1, 2])
    assert validated["history_summary"] == ("" if choice == "start_today" else "synthetic-prior-summary")
    assert request_hash(snapshot) == digest
    following = {**source, "previous_segment_id":metadata["segment_id"], "continuity_decision":"continue_previous"}
    assert apply_continuity(following, operation, MIDNIGHT + timedelta(days=1))["segment_id"] == metadata["segment_id"]


def test_all_stale_summary_and_wrong_day_abort_before_generation():
    source = dict(summary_envelope()["summary"], continuity_decision="start_today")
    with pytest.raises(GroupError, match="invalid_group_summary"):
        apply_continuity(source, "summary", MIDNIGHT)
    with pytest.raises(GroupError, match="group_day_changed"):
        apply_continuity(dict(envelope()["chat"], expected_site_day="2026-12-05"), "chat", MIDNIGHT)


@pytest.mark.parametrize("mode", ["text", "in_person", "proactive"])
def test_day_boundary_in_real_group_routes_and_recovery(mode):
    async def scenario():
        h = Harness([json.dumps(utterance(IDS[0], gathering=mode=="in_person"))])
        try:
            req = extended(h, "proactive")
            if mode == "in_person":
                req["chat"] = envelope(True)["chat"]
            req["chat"].update(mention=IDS[0], round_seq=3, recent_history=two_rounds(),
                               history_summary="synthetic-prior-summary", continuity_decision="start_today")
            if mode == "proactive":
                req["chat"].update(trigger="proactive",content_blocks=[])
            with patch("backend.snow_app.group_routes.site_now", return_value=MIDNIGHT):
                response = await h.post(req)
            state = dict(events(response))["state"]
            assert state["site_day"] == "2026-12-06"
            prompts = json.dumps(h.provider.calls)
            assert "synthetic-prior-summary" not in prompts and "synthetic-previous-day" not in prompts
            assert "synthetic-current-day" in prompts
            with patch("backend.snow_app.group_routes.site_now", return_value=MIDNIGHT+timedelta(days=1)):
                assert dict(events(await h.post(req,recovery=True)))["state"] == {**state, "idempotent_replay": True}
        finally:
            await h.close()
    asyncio.run(scenario())


def test_v8_client_snapshot_recovers_through_rc05_shape_and_rejects_changed_decision():
    async def scenario():
        h = Harness([json.dumps(utterance(IDS[0]))])
        try:
            modern = extended(h,"mentions")
            modern["chat"].update(request_id="279d7421-a847-875b-a595-719c107a3d31",continuity_nonce="2c541699-f02d-4918-95b3-a4ea966f8688",
                expected_site_day="2026-12-06",continuity_decision="start_today",mention=IDS[0])
            prior = deepcopy(modern)
            for field in ("continuity_nonce","expected_site_day","continuity_decision"):
                prior["chat"].pop(field)
            validate_envelope(modern, "chat")
            validate_envelope(prior, "chat")
            assert request_hash(modern) == request_hash(prior)
            with patch("backend.snow_app.group_routes.site_now", return_value=MIDNIGHT):
                generated = dict(events(await h.post(modern)))["state"]
            count = len(h.provider.calls)
            prior["chat"].pop("credential")
            assert dict(events(await h.post(prior,recovery=True)))["state"] == {**generated,"idempotent_replay":True}
            altered = deepcopy(modern)
            altered["chat"]["continuity_decision"] = "continue_previous"
            assert (await h.post(altered,recovery=True)).json()["detail"]["code"] == "invalid_group_snapshot"
            assert len(h.provider.calls) == count
        finally:
            await h.close()
    asyncio.run(scenario())
