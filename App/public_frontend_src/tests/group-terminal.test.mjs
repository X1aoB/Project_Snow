import test from 'node:test';
import assert from 'node:assert/strict';
import { CHAT, SUMMARY, CHAT_PATH, SUMMARY_PATH, newGroup, uuid } from '../../public_frontend/modules/group-protocol.mjs';
import { GroupClient } from '../../public_frontend/modules/group-client.mjs';
import { GroupStore } from '../../public_frontend/modules/group-store.mjs';

const members = ['000000000001', '000000000002'];
const input = {blocks:[{type:'message', text:'fixture'}]};
const context = {credential:'synthetic', provider:'synthetic', model:'test', local_day_key:'2026-12-01'};

function failure({protocol, chat}) {
  const {group_id, communication_channel, gathering_id = null, request_id} = chat;
  return {code:'provider_unavailable', stage:'provider', retryable:false, request_id,
    group_terminal:{protocol, group_id, communication_channel, gathering_id},
    usage:{provider:chat.provider,model:chat.model,provider_calls:1, accounting_status:'unknown', kind:gathering_id?'gathering':'group_chat',
      ...(protocol === CHAT ? {} : {calls:[{call_index:0, purpose:'speaker', character_id:members[0], accounting_status:'unknown'}]})}};
}

async function room(t, {meeting=false, v2=true, previousSummary=false} = {}) {
  const store = new GroupStore({indexedDB:null, isWriter:()=>true});
  const host = {isWriter:()=>true, capability:()=>({protocol:CHAT,summary_protocol:SUMMARY,enabled:true,gathering_enabled:true}),
    withNetwork:fn=>fn(), context:()=>({...context,v2}), busy:()=>false};
  const requests = [];
  const client = new GroupClient(host, {store, fetcher:async(url, options)=>{
    assert.equal(url, CHAT_PATH);
    const body = JSON.parse(options.body);
    requests.push({id:body.chat.request_id, review:options.headers['X-Snow-Group-Terminal'],
      recovery:options.headers['X-Snow-Recovery-Only'], credential:'credential' in body.chat});
    if ('credential' in body.chat) throw TypeError('synthetic_disconnect');
    return Response.json({detail:failure(body)}, {status:503});
  }});
  t.after(()=>client.close());
  await client.ready;
  const group = await store.create(newGroup(members, id=>id));
  if (previousSummary) {
    const old = await store.begin({endpoint:SUMMARY_PATH, envelope:{protocol:SUMMARY,summary:{
      group_id:group.groupId, request_id:uuid(), members, former_members:[],
      summary_through_seq:0, history_summary:'', target_through_seq:1,
    }}});
    await store.commit(old,[],{phase:'recovering',errorCode:'network_error'});
    await client.refresh();
  }
  const turn = meeting ? {gathering:{id:uuid(),participants:members},blocks:[{type:'speech', text:'fixture'}]} : input;
  await client.send(group.groupId, turn);
  const original = client.pendingChat(group.groupId, turn.gathering?.id);
  assert.equal(original.phase, 'recovering');
  return {client, store, group, requests, turn, original, id:original.requestId};
}

for (const v2 of [false,true]) for (const meeting of [false,true]) {
  test('explicit terminal failure acknowledgement preserves history, fees and draft, v2='+v2+' meeting='+meeting, async t=>{
    const {client,store,group,requests,turn,original,id} = await room(t, {meeting, v2});
    const channel = meeting?'in_person':'text';
    const options = {current:()=>true, confirmFailure:async()=>false};
    await store.saveDraft(group.groupId, channel, {text:'next'});
    await client.recover(id, options);
    await assert.rejects(client.send(group.groupId, turn), /subject_generation_busy/);
    await assert.rejects(store.exportBackup(),/group_backup_pending/);
    let prompts = 0;
    options.confirmFailure = async()=>{
      prompts++;
      assert.equal(client.active,null);
      assert.equal(client.unresolved,true);
      await client.recover(id, options);
      return true;
    };
    await client.recover(id, options);
    assert.equal(prompts,1);
    assert.equal(client.unresolved,false);
    assert.equal(requests.length,3);
    assert.deepEqual(requests[0],{id,credential:true,recovery:undefined,review:undefined});
    for (const call of requests.slice(1)) assert.deepEqual(call,{id,credential:false,recovery:'1',review:'1'});
    const state = await store.state();
    const row = state.records[0];
    assert.equal(row.phase,'expired');
    assert.equal(row.errorCode,'provider_unavailable');
    assert.deepEqual(row.snapshot,original.snapshot);
    assert.deepEqual(row.usage,failure(row.snapshot.envelope).usage);
    assert.equal(state.messages.length,1);
    assert.equal(state.groups[0].drafts[channel].text,'next');
    const backup = await store.exportBackup();
    assert.equal(backup.rounds[0].phase,'expired');
    assert.ok(!JSON.stringify(backup).includes('group_terminal'));
    await client.recover(id, options);
    assert.equal(requests.length,3);
    await client.send(group.groupId, turn);
    assert.equal(requests.length,4);
    assert.notEqual(requests.at(-1).id,id);
    assert.equal((await store.usageRecords()).length,1);
    assert.equal((await store.state()).messages.length,2);
  });
}

test('unknown, unbound, redirected and incomplete errors cannot authorize a new turn', async t=>{
  const {client,id,original} = await room(t);
  let prompts = 0;
  for (const mutate of [
    d=>{delete d.group_terminal;}, d=>{delete d.usage;}, d=>{d.usage.provider_calls=0;},
    d=>{d.request_id=uuid();}, d=>{d.group_terminal.group_id=uuid();}, d=>{d.group_terminal.protocol=CHAT;},
    d=>{d.group_terminal.gathering_id=uuid();}, d=>{d.group_terminal.communication_channel='in_person';},
    d=>{d.retryable=true;}, d=>{d.in_progress=true;}, d=>{d.stage='generation_queue';},
    d=>{d.disposition='partial';}, d=>{d.utterances=[{}];},
    d=>{d.usage.provider='different';}, d=>{d.usage.model='different';},
    d=>{d.usage.calls[0].character_id='000000000099';}, d=>{d.usage.calls[0].accounting_status='confirmed';},
    d=>{d.usage.calls[0].input_tokens=-1;}, d=>{d.usage.total_tokens=80;},
    d=>{d.code='public_database_unavailable';}, d=>{d.usage.calls=[];}, d=>{d.usage.kind='group_summary';},
    d=>{d.usage.calls[0].call_index=4;}, d=>{d.code='subscription_result_unknown';},
    (_,r)=>{r.status=502;}, (_,r)=>{r.redirected=true;}, (_,r)=>{r.sse=true;}
  ]) {
    client.fetcher = async()=>{
      const detail = failure(original.snapshot.envelope), r = {status:503};
      mutate(detail,r);
      if (r.sse) return new Response('event: error\ndata: '+JSON.stringify(detail)+'\n\n');
      const response = Response.json({detail}, {status:r.status});
      if (r.redirected) Object.defineProperty(response,'redirected',{value:true});
      return response;
    };
    await client.recover(id, {current:()=>true,confirmFailure:()=>{prompts++;return true;}});
    assert.equal(client.unresolved,true);
    assert.equal(prompts,0);
  }
});

for (const v2 of [false,true]) {
  test('a charged 5xx survives missing and conflicting lookups without a second attempt, v2='+v2,async t=>{
    const {client,store,group,id,turn,original,requests}=await room(t,{v2,meeting:!v2});
    const options={current:()=>true,confirmFailure:()=>false};
    await client.recover(id,options);
    const [{usage}]=await store.usageRecords();
    const untrusted = failure(original.snapshot.envelope);
    delete untrusted.group_terminal;
    untrusted.usage.provider_calls=0;
    let prompts=0;
    options.confirmFailure=()=>{prompts++;return true;};
    for(const [status,detail] of [[503,untrusted],[409,{code:'request_id_conflict'}],
      [503,{code:'generation_validation',stage:'provider',request_id:id,retryable:false}],
      [410,{code:'request_result_unavailable',request_id:id}]]){
      client.fetcher=async()=>Response.json({detail},{status});
      await client.recover(id,options);
      const [row]=(await store.state()).records;
      assert.equal(row.phase,'recovering');
      assert.deepEqual(row.usage,usage);
      assert.deepEqual(row.snapshot,original.snapshot);
      await assert.rejects(client.send(group.groupId,turn),/subject_generation_busy/);
    }
    assert.equal(prompts,0);
    assert.equal(requests.filter(r=>r.credential).length,1);
  });
}

test('a committed prefix prevents acknowledging an apparently empty provider failure',async t=>{
  const {client,store,id,original} = await room(t);
  const prior={provider_calls:2,accounting_status:'unknown'};
  await store.commit(original,[{character_id:members[0],utterance_index:0,content_blocks:input.blocks}],
    {sequences:[0],phase:'recovering',usage:prior});
  let prompts=0;
  await client.recover(id,{current:()=>true,confirmFailure:()=>{prompts++;return true;}});
  assert.equal(prompts,0);
  assert.equal(client.unresolved,true);
  assert.deepEqual((await store.usageRecords())[0].usage,prior);
  assert.equal((await store.state()).messages.length,2);
});

test('an apparent failure cannot replace a previously confirmed charge with an unknown one',async t=>{
  const {client,store,id,original}=await room(t);
  const detail=failure(original.snapshot.envelope);
  const prior=structuredClone(detail.usage);
  prior.calls[0].accounting_status=prior.accounting_status='confirmed';
  prior.calls[0].total_tokens=prior.total_tokens=8;
  await store.commit(original,[],{phase:'recovering',usage:prior});
  let prompts=0;
  const options={current:()=>true,confirmFailure:()=>{prompts++;return true;}};
  await client.recover(id,options);
  assert.equal(prompts,0);
  assert.equal(client.unresolved,true);
  assert.deepEqual((await store.usageRecords())[0].usage,prior);
  client.fetcher=async()=>Response.json({detail:{...detail,usage:prior}},{status:503});
  await client.recover(id,options);
  assert.equal(prompts,1);
  assert.equal(client.unresolved,false);
  assert.deepEqual((await store.usageRecords())[0].usage,prior);
});

test('an unresolved summary remains protected after acknowledging just the chat', async t=>{
  const {client,store,group,requests,turn,id}=await room(t,{previousSummary:true});
  const summary=client.pendingSummary(group.groupId);
  assert.ok(summary);
  const options={current:()=>true,confirmFailure:()=>true};
  await Promise.all([client.recover(id,options),client.recover(id,options)]);
  assert.equal(requests.length,2);
  assert.equal(client.pendingChat(group.groupId),null);
  assert.deepEqual(client.pendingSummary(group.groupId),summary);
  assert.equal(client.unresolved,true);
  await assert.rejects(store.exportBackup(),/group_backup_pending/);
  await client.send(group.groupId,turn);
  assert.equal(requests.length,3);
  assert.notEqual(requests.at(-1).id,id);
});

test('automatic lookup and an old store never persist permission to retire a round',async t=>{
  const {client,store,id,requests}=await room(t);
  await client.recover(id);
  store.retainFailure=undefined;
  let prompts=0;
  await client.recover(id,{current:()=>true,confirmFailure:()=>{prompts++;return true;}});
  assert.equal(prompts,0);
  assert.equal(client.unresolved,true);
  assert.equal(requests.length,3);
  assert.ok(requests.slice(1).every(r=>r.recovery==='1' && !r.review && !r.credential));
});

for(const change of ['session','writer','meeting','record']){
  test('confirmation expires when '+change+' changes',async t=>{
    const {client,store,group,id,original} = await room(t);
    let current=true,prompts=0;
    await client.recover(id,{current:()=>current,confirmFailure:async()=>{
      prompts++;
      if(change==='session')current=false;
      if(change==='writer')await store.claimWriter();
      if(change==='meeting')await store.edit(group.groupId,[...members,'000000000003'],'');
      if(change==='record')await store.commit(original,[],{phase:'recovering',errorCode:'request_in_progress'});
      return true;
    }});
    assert.equal(prompts,1);
    assert.equal((await store.state()).records[0].phase,'recovering');
  });
}
