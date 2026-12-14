"""Real v2 ASGI stream, transaction boundaries and recovery with a synthetic provider."""
import asyncio
from datetime import UTC,datetime,timedelta
import json
import os

import pytest
from pydantic import TypeAdapter
from sqlalchemy import text

from backend.snow_app.group_contracts import GroupError, request_hash, validate_envelope
from backend.snow_app.group_protocol_v2 import ChatEnvelopeV2, SummaryEnvelopeV2
from backend.snow_app.public_store import PublicStore, PublicStoreUnavailable
from tests.group_fixtures import Harness, IDS, events, utterance
from tests.test_group_extended_protocol import extended
from tests.test_group_postgres import database, migrate


async def live_stream(h,payload):
    """Read ASGI body frames directly. httpx.ASGITransport buffers until EOF."""
    body=json.dumps(payload).encode()
    incoming=asyncio.Queue()
    await incoming.put({"type":"http.request","body":body,"more_body":False})
    chunks=asyncio.Queue()
    async def send(message):
        if message["type"]=="http.response.start":
            assert message["status"]==200
        elif message.get("body"):
            for event in message["body"].decode().strip().split("\n\n"):
                lines=event.splitlines()
                await chunks.put((lines[0][7:],json.loads(lines[1][6:])))
    path="/public/v2/group/chat/stream"
    scope={"type":"http","asgi":{"version":"3.0","spec_version":"2.3"},"http_version":"1.1",
           "method":"POST","scheme":"http","path":path,"raw_path":path.encode(),"query_string":b"",
           "server":("test",80),"client":("127.0.0.1",1),"headers":[(b"content-type",b"application/json")]}
    task=asyncio.create_task(h.app(scope,incoming.get,send))
    async def block():
        while True:
            kind,row=await asyncio.wait_for(chunks.get(),5)
            if kind=="committed_block":return row
            assert kind=="progress",(kind,row)
    return task,incoming,block


def participants(h,n=3):
    value=extended(h,"mentions")
    value["chat"].update(members=IDS[:n],mentions=IDS[:n],mention=IDS[0])
    return value


async def verified_prefix_case(h,engine,*,expire=False):
    value=participants(h)
    sender=h.provider
    sender.responses=[json.dumps(utterance(cid),ensure_ascii=False) for cid in IDS[:3]]
    post=sender.post
    entered=[asyncio.Event() for _ in range(3)]
    gates=[asyncio.Event() for _ in range(3)]
    gates[0].set()
    async def pausing_post(*args,**kwargs):
        index=len(sender.calls)
        response=await post(*args,**kwargs)
        entered[index].set()
        await gates[index].wait()
        return response
    sender.post=pausing_post
    socket,incoming,block=await live_stream(h,value)
    request_id="group-chat:"+value["chat"]["request_id"]
    try:
        first=await block()
        await asyncio.wait_for(entered[1].wait(),5)
        assert first["character_id"]==IDS[0] and first["utterance_index"]==0 and first["block_count"]==1
        assert h.store.lookup_request(request_id,"synthetic-subject",request_hash(value))[1]["utterances"][0]["character_id"]==IDS[0]
        gates[1].set()
        second=await block()
        assert second["sequence"]==1 and second["character_id"]==IDS[1]
        await asyncio.wait_for(entered[2].wait(),5)
        await incoming.put({"type":"http.disconnect"})
        await asyncio.wait_for(socket,5)
        # A separate app/store adapter models recovery on another worker.
        reader=Harness(store=PublicStore("",engine=engine))
        try:
            leaked=await reader.client.post("/public/v2/group/chat/stream",json=value,
                       headers={"X-Snow-Recovery-Only":"1","X-Test-Subject":"another-subject"})
            assert leaked.status_code==409 and "utterances" not in leaked.text and "合成角色发言" not in leaked.text
            other={**value,"chat":{**value["chat"],"round_seq":value["chat"]["round_seq"]+1}}
            assert (await reader.post(other,recovery=True)).status_code==409
            progress=reader.store.lookup_request(request_id,"synthetic-subject",request_hash(value))[1]
            with pytest.raises(PublicStoreUnavailable):
                reader.store.checkpoint_group(request_id,"synthetic-subject",request_hash(value),progress,
                                              owner_token=reader.async_store.owner_token)
            if expire:
                with engine.begin() as connection:
                    connection.execute(text("UPDATE public_request_leases SET lease_expires_at=:past WHERE request_id=:rid"),
                                       {"past":datetime.now(UTC)-timedelta(seconds=5),"rid":request_id})
                assert reader.store.recover_expired_requests()==1
            replay=events(await reader.post(value,recovery=True))
            assert [r for k,r in replay if k=="committed_block"]==[first,second]
            state=replay[-1][1]
            assert state["idempotent_replay"] and state.get("in_progress",False)==(not expire)
            assert state["disposition"]=="partial" and [u["character_id"] for u in state["utterances"]]==IDS[:2]
            assert [r["accounting_status"] for r in state["usage"]["calls"]]==["confirmed","confirmed","unknown"]
            assert state["usage"]["provider_calls"]==3 and state["usage"]["calls"][0]["total_tokens"]==15
            assert not reader.provider.calls and len(sender.calls)==3
            gates[2].set()
            await asyncio.wait_for(asyncio.gather(*list(h.jobs.values())),5)
            final=events(await reader.post(value,recovery=True))[-1][1]
            expected=2 if expire else 3
            assert [r["character_id"] for r in final["utterances"]]==IDS[:expected]
            assert not final.get("in_progress") and final["usage"]["provider_calls"]==3
            assert final["usage"]["calls"][2]["accounting_status"]==("unknown" if expire else "confirmed")
            with engine.connect() as connection:
                charges=connection.execute(text("SELECT count FROM public_rate_limit WHERE subject_hash='synthetic-subject' AND scope='chat_day'")).scalar_one()
            assert charges==3
        finally:await reader.close()
    finally:
        for gate in gates:gate.set()
        if not socket.done():
            await incoming.put({"type":"http.disconnect"})
            await asyncio.wait_for(socket,5)
        if h.jobs:await asyncio.gather(*list(h.jobs.values()),return_exceptions=True)
        await h.close()


@pytest.mark.parametrize("expire",[False,True],ids=["live","expired-owner"])
def test_sqlite_incremental_stream_disconnect_and_fencing(expire):
    async def check():
        h=Harness()
        await verified_prefix_case(h,h.store.engine,expire=expire)
    asyncio.run(check())


@pytest.mark.parametrize("expire",[False,True],ids=["live","expired-owner"])
@pytest.mark.skipif(not os.getenv("TEST_POSTGRES_URL"), reason="real TEST_POSTGRES_URL required")
def test_postgres_incremental_stream_disconnect_and_fencing(database,expire):
    migrate(database)
    async def check():
        h=Harness(store=PublicStore("",engine=database))
        await verified_prefix_case(h,database,expire=expire)
    asyncio.run(check())


def test_lost_checkpoint_ack_reconciles_each_http_without_double_charge():
    async def check():
        h=Harness()
        original=h.store.checkpoint_group
        def lost_ack(*args,**kwargs):
            original(*args,**kwargs)
            raise PublicStoreUnavailable("synthetic lost ACK")
        h.store.checkpoint_group=lost_ack
        value=participants(h,2)
        h.provider.responses=[json.dumps(utterance(cid)) for cid in IDS[:2]]
        try:
            state=events(await h.post(value))[-1][1]
            assert [r["character_id"] for r in state["utterances"]]==IDS[:2]
            assert state["usage"]["provider_calls"]==len(h.provider.calls)==2
            assert state["usage"]["total_tokens"]==30
            assert events(await h.post(value,recovery=True))[-1][1]["utterances"]==state["utterances"]
            with h.store.engine.connect() as connection:
                assert connection.execute(text("SELECT count FROM public_rate_limit WHERE scope='chat_day'")).scalar_one()==2
        finally:await h.close()
    asyncio.run(check())


def test_v2_published_schema_and_large_history_are_compatible_with_22_members():
    from pathlib import Path
    from fastapi.testclient import TestClient
    from backend.snow_app.config import Settings
    from backend.snow_app.public_main import create_app
    from tests.test_public_api import _settings
    from tests.group_fixtures import envelope

    schema=TypeAdapter(ChatEnvelopeV2|SummaryEnvelopeV2).json_schema()
    saved=json.loads((Path(__file__).resolve().parents[1]/"docs/group-chat-v2/schema.json").read_bytes())
    assert schema==saved
    data=envelope()
    data["protocol"]="public-group-chat-v2"
    chat=data["chat"]
    chat.update(members=IDS,mentions=IDS,mention=IDS[0],round_seq=10)
    body={"type":"message","text":"雪"*200}
    turn={"round_seq":1,"round_id":"00000000-0000-0000-0000-000000000001","status":"complete","communication_channel":"text",
          "user":{"content_blocks":[body],"created_at":"2026-12-03T00:00:00Z"},
          "utterances":[{"speaker":cid,"content_blocks":[body],"created_at":"2026-12-03T00:00:00Z"} for cid in IDS]}
    chat["recent_history"]=[dict(turn,round_seq=i,round_id=f"00000000-0000-0000-0000-{i:012d}") for i in range(1,7)]
    assert len(json.dumps(data,ensure_ascii=False).encode())>65536
    assert validate_envelope(data,"chat")["members"]==IDS
    with pytest.raises(GroupError,match="request_too_large"):validate_envelope(data,"chat",wire_bytes=2*1024*1024+1)

    # Exercise both declared Content-Length and streamed bytes in the normal public ASGI entrypoint.
    settings=_settings()
    store=PublicStore(settings.database_url)
    store.create_schema()
    app=create_app(settings,Settings.from_environment(),store)
    headers={"Origin":"https://snow.xiaob.dev","Content-Type":"application/json"}
    path="/public/v2/group/chat/stream"
    with TestClient(app) as client:
        payload=json.dumps(data,ensure_ascii=False).encode()
        response=client.post(path,content=payload,headers=headers)
        assert response.status_code==503 and response.json()["detail"]["code"]=="group_chat_disabled"
        assert client.post("/public/v1/chat",content=payload,headers=headers).status_code==413
        oversized=iter([b" "*(1024*1024),b" "*(1024*1024),b" "])
        assert client.post(path,content=oversized,headers=headers).status_code==413



def test_utterance_is_not_emitted_when_its_checkpoint_is_rejected():
    async def check():
        h=Harness()
        value=participants(h,2)
        h.provider.responses=[json.dumps(utterance(cid)) for cid in IDS[:2]]
        original=h.store.checkpoint_group
        def reject(*args,**kwargs):
            if args[3]["utterances"]:
                raise PublicStoreUnavailable("synthetic rejected write")
            return original(*args,**kwargs)
        h.store.checkpoint_group=reject
        try:
            output=events(await h.post(value))
            assert not any(kind=="committed_block" for kind,_ in output)
            assert output[-1][0]=="error" and len(h.provider.calls)==1
            replay=await h.post(value,recovery=True)
            assert replay.status_code==503 and len(h.provider.calls)==1
            assert replay.json()["detail"]["usage"]["calls"][0]["accounting_status"]=="confirmed"
        finally:await h.close()
    asyncio.run(check())


@pytest.mark.parametrize("fault", ["lost_ack", "transient_before_commit", "persistent_before_commit"])
def test_final_transaction_reconciles_confirmed_speakers_without_model_retry(fault):
    async def check():
        h = Harness()
        value = participants(h, 2)
        rid = "group-chat:" + value["chat"]["request_id"]
        h.provider.responses = [json.dumps(utterance(cid)) for cid in IDS[:2]]
        attempts = 0
        original = h.store.complete_request

        def complete(*args, **kwargs):
            nonlocal attempts
            attempts += 1
            if fault == "persistent_before_commit" or (fault == "transient_before_commit" and attempts == 1):
                raise PublicStoreUnavailable("synthetic uncommitted result")
            original(*args, **kwargs)
            if fault == "lost_ack":
                raise PublicStoreUnavailable("synthetic final lost ACK")
        h.store.complete_request = complete
        try:
            delivered = events(await h.post(value))
            blocks = [row for kind,row in delivered if kind == "committed_block"]
            assert [row["character_id"] for row in blocks] == IDS[:2]
            state = delivered[-1][1]
            assert state.get("in_progress", False) == (fault == "persistent_before_commit")
            assert state["usage"]["provider_calls"] == len(h.provider.calls) == 2
            assert attempts == (1 if fault == "lost_ack" else 2)
            if fault == "persistent_before_commit":
                with h.store.engine.begin() as connection:
                    connection.execute(text("UPDATE public_request_leases SET lease_expires_at=:past WHERE request_id=:rid"),
                        {"rid":rid,"past":datetime.now(UTC)-timedelta(seconds=5)})
                assert h.store.recover_expired_requests() == 1
            replay = events(await h.post(value,recovery=True))
            assert [row for kind,row in replay if kind == "committed_block"] == blocks
            assert replay[-1][1]["usage"] == state["usage"] and not replay[-1][1].get("in_progress")
            assert len(h.provider.calls) == 2
        finally:
            await h.close()
    asyncio.run(check())
