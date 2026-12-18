"""Bound the wire cost of 22 actual owners carrying 12 signed observations each."""
import asyncio
import json
from uuid import UUID

from backend.snow_app.group_contracts import GROUP_V2_MAX_BYTES, validate_envelope
from backend.snow_app.group_memory import _scope_tag, prepare_group_memories
from backend.snow_app.public_contracts import SessionMemory
from backend.snow_app.public_security import PublicSecurityError
from backend.snow_app.session_context import MEMORY_PROOF_LIMIT, sign_session_memory
from tests.group_fixtures import Harness, IDS, events, utterance
from tests.test_group_extended_protocol import extended


def test_22_owners_with_12_real_maximum_proofs_and_12_full_rounds(record_property):
    async def check():
        h=Harness()
        try:
            req=extended(h,"mentions","shared_memory")
            d=req["chat"]
            d.update(members=IDS,former_members=[],mentions=IDS,mention=IDS[0],round_seq=13,
                     history_summary="雪"*6000,memories={})
            stamp="2026-12-04T12:00:00Z"
            message={"type":"message","text":"🌨"*200}
            d["recent_history"]=[{"round_seq":i,"round_id":str(UUID(int=i)),"status":"complete",
                "communication_channel":"text","user":{"content_blocks":[{"type":"message","text":"🌨"*2000}],
                "created_at":stamp},"utterances":[{"speaker":owner,"created_at":stamp,"content_blocks":[message]}
                                                  for owner in IDS]} for i in range(1,13)]
            def sign(m,owner):
                return sign_session_memory(h.settings,m,subject_hash="synthetic-subject",character_id=owner)
            def memory(owner,i,padding):
                return SessionMemory(memory_id=f"g:scope-{owner}-{i:02d}",kind="shared_scene_event",
                    value="雪"*157+f"{i:03d}",segment_id=d["group_id"],source_request_id=d["request_id"],
                    occurred_at=stamp,source_message_ids=[_scope_tag(d),"w"*padding])
            # Approach the actual signed-token ceiling with a valid receipt.
            low,high=0,MEMORY_PROOF_LIMIT
            while low<high:
                mid=(low+high+1)//2
                try:
                    sign(memory(IDS[0],0,mid),IDS[0])
                    low=mid
                except PublicSecurityError:
                    high=mid-1
            for owner in IDS:
                rows=[]
                for i in range(12):
                    m=memory(owner,i,low)
                    proof=sign(m,owner)
                    assert MEMORY_PROOF_LIMIT-2<=len(proof)<=MEMORY_PROOF_LIMIT
                    rows.append({"memory":m.model_dump(mode="json"),"proof":proof})
                d["memories"][owner]=rows
            body=json.dumps(req,ensure_ascii=False,separators=(",",":")).encode()
            record_property("wire_utf8_bytes",len(body))
            record_property("proofs",len(IDS)*12)
            assert 65536<len(body)<=GROUP_V2_MAX_BYTES
            assert validate_envelope(req,"chat",wire_bytes=len(body))["members"]==IDS
            verified=prepare_group_memories(h.settings,"synthetic-subject",d)
            assert all(len(verified[owner])==12 for owner in IDS)
            h.provider.responses=[json.dumps(utterance(owner)) for owner in IDS]
            response=await h.client.post("/public/v2/group/chat/stream",content=body,headers={"Content-Type":"application/json"})
            state=events(response)[-1][1]
            assert state["disposition"]=="complete" and len(state["utterances"])==22
            return body
        finally:
            await h.close()
    body=asyncio.run(check())
    from fastapi.testclient import TestClient
    from backend.snow_app.config import Settings
    from backend.snow_app.public_main import create_app
    from backend.snow_app.public_store import PublicStore
    from tests.test_public_api import _settings
    settings=_settings()
    store=PublicStore(settings.database_url)
    store.create_schema()
    headers={"Origin":"https://snow.xiaob.dev","Content-Type":"application/json"}
    with TestClient(create_app(settings, Settings.from_environment(),store)) as public:
        # Exercise the same body through the production byte-count middleware.
        response=public.post("/public/v2/group/chat/stream",content=body,headers=headers)
        assert response.status_code==503 and response.json()["detail"]["code"]=="group_chat_disabled"
        assert public.post("/public/v1/chat",content=body,headers=headers).status_code==413
