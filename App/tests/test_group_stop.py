"""Stop the real v2 stream from a second worker at individual HTTP boundaries."""
import asyncio
from copy import deepcopy
from datetime import UTC, datetime, timedelta
import json
import os

import pytest
from sqlalchemy import text

from backend.snow_app.group_contracts import validate_envelope
from backend.snow_app.public_store import PublicStore
from backend.snow_app.public_store import PublicStoreUnavailable
from tests.group_fixtures import Harness, IDS, events, utterance
from tests.test_group_postgres import database, migrate
from tests.test_group_prefix_delivery import participants

STOP = "/public/v2/group/chat/stop"


async def stop_and_recover(owner, *, before_first=False, crash=False):
    reader = Harness(store=PublicStore("",engine=owner.store.engine))
    request = participants(owner)
    stop_snapshot = deepcopy(request)
    stop_snapshot["chat"]["credential"] = ""
    gate, entered = asyncio.Event(), asyncio.Event()
    sender = owner.provider.post
    pending = 0 if before_first else 1

    async def hold(*args, **kwargs):
        index = len(owner.provider.calls)
        response = await sender(*args, **kwargs)
        if index == pending:
            entered.set()
            await gate.wait()
        return response
    owner.provider.post = hold
    owner.provider.responses = [json.dumps(utterance(cid)) for cid in IDS[:3]]
    original = asyncio.create_task(owner.post(request))
    try:
        await asyncio.wait_for(entered.wait(), 6)
        active = events(await reader.post(stop_snapshot,recovery=True))[-1][1]
        assert active["in_progress"] and len(active["utterances"]) == pending
        foreign = await reader.client.post(STOP,json=stop_snapshot,headers={"X-Test-Subject":"other"})
        altered = deepcopy(stop_snapshot)
        altered["chat"]["round_seq"] += 1
        assert foreign.status_code == (await reader.client.post(STOP,json=altered)).status_code == 409
        stopped = (await reader.client.post(STOP,json=stop_snapshot)).json()
        assert stopped["disposition"] == "stopped" and stopped["in_progress"]
        assert stopped["utterances"] == active["utterances"]
        assert stopped["usage"] == active["usage"] and stopped["usage"]["calls"][-1]["accounting_status"]=="unknown"
        assert events(await reader.post(stop_snapshot,recovery=True))[-1][1] == stopped
        if crash:
            with owner.store.engine.begin() as conn:
                conn.execute(text("UPDATE public_request_leases SET lease_expires_at=:past WHERE request_id=:id"),
                    {"past":datetime.now(UTC)-timedelta(seconds=10),"id":"group-chat:"+request["chat"]["request_id"]})
            assert reader.store.recover_expired_requests() == 1
        gate.set()
        finished = events(await asyncio.wait_for(original,6))[-1][1]
        replay = events(await reader.post(stop_snapshot,recovery=True))[-1][1]
        assert replay == {**finished, "idempotent_replay":True}
        assert replay["disposition"] == "stopped" and not replay.get("in_progress")
        assert replay["utterances"] == active["utterances"] and replay["usage"]["provider_calls"] == pending + 1
        assert replay["usage"]["calls"][-1]["accounting_status"] == ("unknown" if crash else "confirmed")
        assert (await reader.client.post(STOP,json=stop_snapshot)).json() == replay
        assert len(owner.provider.calls) == pending + 1 and not reader.provider.calls
        with owner.store.engine.connect() as conn:
            count = conn.execute(text("SELECT count FROM public_rate_limit WHERE scope='chat_day' AND subject_hash='synthetic-subject'")).scalar_one()
        assert count == pending + 1
    finally:
        gate.set()
        await asyncio.gather(original,return_exceptions=True)
        await reader.close()
        await owner.close()


@pytest.mark.parametrize("before_first,crash",[(True,False),(False,False),(True,True),(False,True)])
def test_stop_across_workers_keeps_prefix_and_actual_charges(before_first,crash):
    asyncio.run(stop_and_recover(Harness(),before_first=before_first,crash=crash))


@pytest.mark.skipif(not os.getenv("TEST_POSTGRES_URL"), reason="real TEST_POSTGRES_URL required")
@pytest.mark.parametrize("before_first,crash",[(True,False),(False,False),(True,True),(False,True)])
def test_postgres_stop_across_workers(database,before_first,crash):
    migrate(database)
    asyncio.run(stop_and_recover(Harness(store=PublicStore("",engine=database)),before_first=before_first,crash=crash))


def test_stop_arrives_before_stream_with_no_charge_and_completed_wins():
    async def check():
        h = Harness()
        try:
            request = participants(h,2)
            stopped = (await h.client.post(STOP,json=request)).json()
            assert stopped["disposition"]=="stopped" and stopped["usage"]["provider_calls"]==0 and stopped["utterances"]==[]
            assert events(await h.post(request))[-1][1]==stopped
            assert events(await h.post(request,recovery=True))[-1][1]==stopped
            assert not h.provider.calls and not h.opened
            assert h.store.consume_limits("synthetic-subject",[("chat_day","day",600)])["chat_day"]==1
            request["chat"]["request_id"]="12345678-4321-4321-9999-123456789123"
            h.provider.responses=[json.dumps(utterance(cid)) for cid in IDS[:2]]
            original=events(await h.post(request))[-1][1]
            assert original["disposition"]=="complete"
            assert (await h.client.post(STOP,json=request)).json()=={**original,"idempotent_replay":True}
        finally:
            await h.close()
    asyncio.run(check())


def test_stopped_empty_round_in_the_next_snapshot_is_valid():
    h=Harness()
    try:
        req=participants(h,2)
        req["chat"].update(round_seq=2,recent_history=[{"round_seq":1,"round_id":req["chat"]["request_id"],
            "status":"stopped","communication_channel":"text","user":{"content_blocks":req["chat"]["content_blocks"],
            "created_at":"2026-12-04T01:02:03Z"},"utterances":[]}])
        assert validate_envelope(req,"chat")["recent_history"][0]["status"]=="stopped"
        for invalid in ("partial","complete"):
            req["chat"]["recent_history"][0]["status"]=invalid
            with pytest.raises(ValueError):
                validate_envelope(req,"chat")
    finally:
        asyncio.run(h.close())


def test_stop_between_speakers_reserves_no_next_http_and_replays_same_result():
    async def check():
        h=Harness()
        reader=Harness(store=PublicStore("",engine=h.store.engine))
        request=participants(h)
        h.provider.responses=[json.dumps(utterance(cid)) for cid in IDS[:3]]
        first_published=asyncio.Event()
        resume=asyncio.Event()
        invoke=h.async_store.call
        async def delayed(method,*args,**kw):
            result=await invoke(method,*args,**kw)
            if method=="checkpoint_group" and len(args[3]["utterances"])==1 and not first_published.is_set():
                first_published.set()
                await resume.wait()
            return result
        h.async_store.call=delayed
        work=asyncio.create_task(h.post(request))
        try:
            await asyncio.wait_for(first_published.wait(),6)
            stopped=(await reader.client.post(STOP,json=request)).json()
            assert stopped["usage"]["provider_calls"]==1 and stopped["utterances"][0]["character_id"]==IDS[0]
            resume.set()
            final=events(await work)[-1][1]
            assert final["disposition"]=="stopped" and len(final["utterances"])==len(h.provider.calls)==1
            assert final["usage"]==stopped["usage"]
            with h.store.engine.connect() as conn:
                assert conn.execute(text("SELECT count FROM public_rate_limit WHERE scope='chat_day'")).scalar_one()==1
        finally:
            resume.set()
            await asyncio.gather(work,return_exceptions=True)
            await reader.close()
            await h.close()
    asyncio.run(check())


def test_stop_while_queued_before_any_http_completes_zero_call_round():
    async def check():
        h=Harness()
        reader=Harness(store=PublicStore("",engine=h.store.engine))
        request=participants(h)
        entered,resume=asyncio.Event(),asyncio.Event()
        acquire=h.public.gate.acquire
        async def hold():
            entered.set()
            await resume.wait()
            return await acquire()
        h.public.gate.acquire=hold
        work=asyncio.create_task(h.post(request))
        try:
            await asyncio.wait_for(entered.wait(),6)
            queued=events(await reader.post(request,recovery=True))[-1][1]
            assert queued["in_progress"] and queued["utterances"]==[] and queued["usage"]["provider_calls"]==0
            stopped=(await reader.client.post(STOP,json=request)).json()
            assert stopped["disposition"]=="stopped" and stopped["usage"]["provider_calls"]==0
            resume.set()
            final=events(await work)[-1][1]
            assert final["disposition"]=="stopped" and final["utterances"]==[] and not h.provider.calls
            assert events(await reader.post(request,recovery=True))[-1][1]=={**final,"idempotent_replay":True}
        finally:
            resume.set()
            await asyncio.gather(work,return_exceptions=True)
            await reader.close()
            await h.close()
    asyncio.run(check())


@pytest.mark.parametrize("previous",[0,1])
def test_stop_during_lost_reservation_ack_refunds_only_unsent_http(previous):
    async def check():
        h=Harness()
        reader=Harness(store=PublicStore("",engine=h.store.engine))
        request=participants(h)
        invoke=h.async_store.call
        lost=False
        async def interrupted(method,*args,**kwargs):
            nonlocal lost
            result=await invoke(method,*args,**kwargs)
            if not lost and method=="checkpoint_group" and kwargs.get("charge") and len(h.provider.calls)==previous:
                lost=True
                await reader.client.post(STOP,json=request)
                raise PublicStoreUnavailable("synthetic lost ACK")
            return result
        h.async_store.call=interrupted
        try:
            final=events(await h.post(request))[-1][1]
            assert final["disposition"]=="stopped" and len(final["utterances"])==previous
            assert len(h.provider.calls)==final["usage"]["provider_calls"]==previous
            assert all(c["accounting_status"]=="confirmed" for c in final["usage"]["calls"])
            with h.store.engine.connect() as conn:
                assert conn.execute(text("SELECT SUM(count) FROM public_rate_limit WHERE scope='chat_day'")).scalar()==previous
            assert events(await reader.post(request,recovery=True))[-1][1]=={**final,"idempotent_replay":True}
        finally:
            await reader.close()
            await h.close()
    asyncio.run(check())
