"""Server-side synthetic group opt-out and daily quota checks."""
import asyncio
from datetime import datetime, timedelta
import json
from unittest.mock import patch
from uuid import uuid4
from zoneinfo import ZoneInfo

from tests.group_fixtures import Harness, IDS, events, utterance
from tests.test_group_extended_protocol import extended


MIDNIGHT = datetime(2026, 12, 6, tzinfo=ZoneInfo("Asia/Hong_Kong"))


def test_group_server_quota_and_preference_are_independent_of_the_client_ledger():
    async def scenario():
        h = Harness([json.dumps(utterance(IDS[0]))])
        try:
            req = extended(h,"proactive")
            req["chat"].update(trigger="proactive",mention=IDS[0],content_blocks=[])
            subject = "synthetic-subject"
            h.store.set_proactive_preference(subject,"group",False)
            assert (await h.post(req)).json()["detail"]["code"] == "proactive_messages_disabled"
            assert not h.provider.calls and h.store.proactive_allowed(subject,"single")
            h.store.set_proactive_preference(subject,"group",True)
            with patch("backend.snow_app.group_routes.site_now", return_value=MIDNIGHT):
                assert "state" in dict(events(await h.post(req)))
                calls = len(h.provider.calls)
                assert 1 <= calls <= 4
                req["chat"]["request_id"] = str(uuid4())
                assert (await h.post(req)).status_code == 429 and len(h.provider.calls) == calls
                req["chat"].update(group_id=str(uuid4()), request_id=str(uuid4()))
                assert (await h.post(req)).status_code == 429
            with patch("backend.snow_app.group_routes.site_now", return_value=MIDNIGHT+timedelta(minutes=30)):
                assert "state" in dict(events(await h.post(req)))
                req["chat"].update(group_id=str(uuid4()), request_id=str(uuid4()))
                assert (await h.post(req)).status_code == 429
            with patch("backend.snow_app.group_routes.site_now", return_value=MIDNIGHT+timedelta(days=1)):
                assert "state" in dict(events(await h.post(req)))
        finally:
            await h.close()
    asyncio.run(scenario())


def test_turns_recheck_consent_before_the_next_paid_speaker():
    async def scenario():
        h = Harness([json.dumps(utterance(cid)) for cid in IDS[:3]])
        try:
            req = extended(h, "proactive")
            req["chat"].update(trigger="proactive", mention=IDS[0], content_blocks=[])
            h.provider.wait = asyncio.Event()
            task = asyncio.create_task(h.post(req))
            await asyncio.wait_for(h.provider.entered.wait(), 4)
            h.store.set_proactive_preference("synthetic-subject", "group", False)
            h.provider.wait.set()
            response = await asyncio.wait_for(task, 4)
            assert len(h.provider.calls) == 1
            assert len(dict(events(response))["state"]["utterances"]) == 1
        finally:
            await h.close()
    asyncio.run(scenario())


def test_shared_interval_blocks_replays_across_midnight_and_keeps_the_remaining_slot():
    from backend.snow_app.public_store import PublicStore, RateLimitExceeded
    import pytest

    store = PublicStore("sqlite+pysqlite:///:memory:")
    store.create_schema()
    room = str(uuid4())
    try:
        start = MIDNIGHT - timedelta(minutes=5)
        store.reserve_group_round("a", room, 120, now=start)
        store.reserve_group_round("b", room, 120, now=start)
        for elapsed in (6, 29, 30, 119):
            with pytest.raises(RateLimitExceeded):
                store.reserve_group_round("a", room, 120, now=start + timedelta(minutes=elapsed))
        for elapsed in (120, 240):
            store.reserve_group_round("a", room, 120, now=start + timedelta(minutes=elapsed))
        with pytest.raises(RateLimitExceeded):
            store.reserve_group_round("a", str(uuid4()), 120, now=start + timedelta(minutes=400))
    finally:
        store.engine.dispose()
