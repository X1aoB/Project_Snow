"""Actual provider HTTP mapping -> durable SSE -> the real JS recovery client."""
import asyncio
from copy import deepcopy
import json
from pathlib import Path
import shutil
import subprocess

import httpx
import pytest

from backend.snow_app.group_contracts import request_hash
from tests.group_fixtures import Harness, envelope, events


APP = Path(__file__).resolve().parents[1]
CLIENT_PROBE = r'''
import assert from 'node:assert/strict';
let raw='';for await(const chunk of process.stdin)raw+=chunk;
const fixture=JSON.parse(raw);
const {GroupClient}=await import(fixture.client);
const {GroupStore}=await import(fixture.store);
const {CHAT,CHAT_PATH,newGroup}=await import(fixture.protocol);
const request=fixture.request,d=request.chat,credential=d.credential;
delete d.credential;
const store=new GroupStore({indexedDB:null,isWriter:()=>true});await store.ready;
const host={isWriter:()=>true,persistent:()=>false,notice(){},clearSingle:async()=>{},
  capability:()=>({protocol:CHAT,summary_protocol:'public-group-summary-v1',enabled:true,gathering_enabled:false}),
  withNetwork:action=>action(),busy:()=>false,context:()=>({...d,credential})};
let calls=0;
const client=new GroupClient(host,{store,fetcher:async(url,options)=>{
  const index=calls++,body=JSON.parse(options.body);
  assert.equal(url,CHAT_PATH);assert.equal(body.chat.request_id,d.request_id);
  if(index===0){assert.equal(body.chat.credential,credential);delete body.chat.credential;}
  else {assert.equal(options.headers['X-Snow-Recovery-Only'],'1');assert.equal(body.chat.credential,undefined);}
  assert.deepEqual(body,request);
  const reply=fixture.responses[index];assert.ok(reply,'unexpected transport retry');
  return new Response(reply.body,{status:reply.status});
}});await client.ready;
try{
  const g={...newGroup(d.members,id=>'Synthetic '+id),groupId:d.group_id,nextRoundSeq:d.round_seq};
  await store.create(g);
  const record=await store.begin({endpoint:CHAT_PATH,envelope:request});
  await client.execute(record,false,credential);
  let state=await store.state();assert.equal(state.records[0].phase,'recovering');assert.equal(client.unresolved,true);
  await assert.rejects(client.send(g.groupId,{blocks:d.content_blocks}),/subject_generation_busy/);assert.equal(calls,1);
  await client.recover(record.requestId);
  state=await store.state();assert.equal(state.records[0].phase,'recovering');assert.equal(state.records.length,1);
  assert.deepEqual(state.records[0].snapshot.envelope,request);assert.equal(state.messages.length,1);
  await assert.rejects(client.send(g.groupId,{blocks:d.content_blocks}),/subject_generation_busy/);assert.equal(calls,2);
  process.stdout.write(JSON.stringify({phase:state.records[0].phase,requests:calls,records:state.records.length}));
}finally{client.close();}
'''


@pytest.mark.parametrize('upstream_status', [500, 502, 503])
@pytest.mark.parametrize('adapter, code, status', [('off','provider_request_failed',502),('on','provider_unavailable',503)])
def test_upstream_http_failure_keeps_original_uuid_and_never_generates_again(upstream_status, adapter, code, status, monkeypatch):
    monkeypatch.setenv("PUBLIC_OPENAI_PARAMETER_ADAPTER", adapter)
    async def scenario():
        h = Harness()
        attempts = []

        async def rejected(url, **kwargs):
            attempts.append(1)
            return httpx.Response(upstream_status, json={'error': 'synthetic upstream failure'},
                                  request=httpx.Request('POST', url))

        # Exercise real simple_completion status mapping; no transport/network.
        h.provider.post = rejected
        request = envelope()
        try:
            first = await h.post(request)
            assert first.status_code == 200
            failure = next(value for event, value in events(first) if event == 'error')
            assert failure['code'] == code
            assert failure['request_id'] == request['chat']['request_id']
            lookup_status, cached = h.store.lookup_request('group-chat:' + request['chat']['request_id'],
                                                   'synthetic-subject', request_hash(request))
            assert lookup_status == 'completed'
            assert cached['usage']['accounting_status'] == 'unknown'
            assert cached['usage']['provider_calls'] == 1
            recovery = deepcopy(request)
            recovery['chat'].pop('credential')
            restored = await h.post(recovery, recovery=True)
            replay = await h.post(request)
            assert restored.status_code == replay.status_code == status
            assert restored.json()['detail']['code'] == failure['code']
            assert len(attempts) == 1
            assert h.opened == 1
            return request, [{'status': reply.status_code, 'body': reply.text} for reply in (first, restored)]
        finally:
            await h.close()

    request, responses = asyncio.run(scenario())
    node = shutil.which('node')
    assert node, 'Node is required for this provider-to-client regression'
    modules = APP / 'public_frontend/modules'
    fixture = {'request': request, 'responses': responses,
               **{name: (modules / ('group-' + name + '.mjs')).as_uri() for name in ('client', 'store', 'protocol')}}
    probe = subprocess.run([node, '--input-type=module', '-e', CLIENT_PROBE], cwd=APP,
                           input=json.dumps(fixture, ensure_ascii=False), text=True, encoding='utf-8',
                           capture_output=True, timeout=30)
    assert probe.returncode == 0, probe.stderr
    assert json.loads(probe.stdout) == {'phase': 'recovering', 'requests': 2, 'records': 1}
