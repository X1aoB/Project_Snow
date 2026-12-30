import test from 'node:test';
import assert from 'node:assert/strict';
import {setImmediate} from 'node:timers/promises';
import {GroupClient} from '../../public_frontend/modules/group-client.mjs';
import {newGroup,chatSnapshot,completeRounds,CHAT,SUMMARY} from '../../public_frontend/modules/group-protocol.mjs';

const ids=['000000000001','000000000002'];
const context={provider:'synthetic',model:'synthetic',credential:'synthetic',state_package:'synthetic',local_day_key:'2026-11-16'};
const input={blocks:[{type:'message',text:'synthetic'}],mention:''};
const terminal=(requestId,groupId)=>({protocol:CHAT,request_id:requestId,group_id:groupId,communication_channel:'text',disposition:'complete',
  utterances:[{utterance_index:0,character_id:ids[0],content_blocks:[{type:'message',text:'synthetic'}],used_document_ids:[]}],
  usage:{accounting_status:'confirmed',provider_calls:1,input_tokens:1,output_tokens:1,total_tokens:2},unavailable_members:[],idempotent_replay:false});
const flush=async()=>{await setImmediate();await setImmediate();};
async function tick(t,ms=1000){t.mock.timers.tick(ms);await flush();}
async function setup(t){
  t.mock.timers.enable({apis:['setTimeout']});
  const state={busy:false,writer:true,enabled:true,chatUnknown:false,summaryMode:'success',calls:[],lockRace:false};
  const client=new GroupClient({isWriter:()=>state.writer,persistent:()=>false,notice(){},clearSingle:async()=>{},busy:()=>state.busy,
    capability:()=>({protocol:CHAT,summary_protocol:SUMMARY,enabled:state.enabled,gathering_enabled:state.enabled}),context:()=>context,
    withNetwork:fn=>{if(state.lockRace){state.lockRace=false;throw Error('subject_generation_busy');}return fn();}},
    {fetcher:async(path,options)=>{
      const envelope=JSON.parse(options.body),d=envelope.summary||envelope.chat,recovery=options.headers['X-Snow-Recovery-Only']==='1';
      state.calls.push({operation:envelope.summary?'summary':'chat',requestId:d.request_id,recovery});
      if(envelope.summary){
        if(state.summaryMode==='unknown'&&!recovery)throw TypeError('synthetic_disconnect');
        if(state.summaryMode==='failed')return new Response(JSON.stringify({detail:{code:'summary_validation',
          usage:{kind:'group_summary',provider_calls:1,total_tokens:null}}}),{status:422});
        return new Response(JSON.stringify({protocol:SUMMARY,request_id:d.request_id,group_id:d.group_id,summary:'synthetic',summary_through_seq:d.target_through_seq,usage:{provider_calls:1}}));
      }
      if(state.chatUnknown&&!recovery)throw TypeError('synthetic_disconnect');
      if(state.chatFailure&&!recovery)return new Response(JSON.stringify({detail:{code:'generation_validation'}}),{status:422});
      return new Response('event: state\ndata: '+JSON.stringify({...terminal(d.request_id,d.group_id),idempotent_replay:recovery})+'\n\n');
    }});
  await client.ready;const group=await client.store.create(newGroup(ids,id=>id));
  async function seed(count){for(let i=0;i<count;i++){
    const s=await client.store.state(group.groupId),g=s.groups[0],r=await client.store.begin(chatSnapshot(g,completeRounds(s.messages,s.records),context,input));
    const value=terminal(r.requestId,g.groupId);await client.store.commit(r,value.utterances,{terminal:value});
  }}
  t.after(()=>client.close());
  return {client,group,state,seed,summaries:()=>state.calls.filter(call=>call.operation==='summary')};
}

test('eleventh complete chat defers while the shared subject is busy and issues one fresh summary after idle',async t=>{
  const {client,group,state,seed,summaries}=await setup(t);await seed(10);await client.send(group.groupId,input);
  state.busy=true;await tick(t);await tick(t);assert.equal(summaries().length,0);
  state.busy=false;await tick(t);assert.equal(summaries().length,1);
  assert.equal((await client.store.state()).groups[0].summaryThroughSeq,9);
  await tick(t,10000);assert.equal(summaries().length,1);
});
test('a shared-network race retains the summary intent without starting a paid attempt',async t=>{
  const {client,group,state,seed,summaries}=await setup(t);await seed(11);client.scheduleSummary(group.groupId);
  state.lockRace=true;await tick(t);assert.equal(summaries().length,0);
  await tick(t);assert.equal(summaries().length,1);
});
test('one completed round leaves the shared network available while its idle summary check reads storage',async t=>{
  const {client,group,state,seed}=await setup(t);
  await seed(1);
  let occupied=false, admissions=0, release;
  client.host.withNetwork=async action=>{
    if(occupied)throw Error('subject_generation_busy');
    occupied=true;admissions++;
    try{return await action();}finally{occupied=false;}
  };
  const read=client.store.state.bind(client.store);
  let hold=true;
  client.store.state=async id=>{
    const data=await read(id);
    if(hold&&id===group.groupId){hold=false;await new Promise(resolve=>{release=resolve;});}
    return data;
  };
  client.scheduleSummary(group.groupId);
  t.mock.timers.tick(1000);await flush();
  try{
    assert.equal(typeof release,'function');
    await client.send(group.groupId,input);
    assert.deepEqual(state.calls.map(c=>c.operation),['chat']);
    assert.equal(admissions,1);
  }finally{release?.();await flush();}
});
test('successful original-ID chat recovery reevaluates the threshold once',async t=>{
  const {client,group,state,seed,summaries}=await setup(t);await seed(10);state.chatUnknown=true;
  await client.send(group.groupId,input);const record=(await client.store.state()).records.at(-1);
  await tick(t,5000);assert.equal(summaries().length,0);
  await client.recover(record.requestId);await tick(t);assert.equal(summaries().length,1);
  const chats=state.calls.filter(call=>call.operation==='chat');
  assert.deepEqual(chats.map(c=>[c.requestId,c.recovery]),[[record.requestId,false],[record.requestId,true]]);
});
test('failed summary target is not retried by idle reevaluation; a new complete round can enlarge it',async t=>{
  const {client,group,state,seed,summaries}=await setup(t);await seed(11);state.summaryMode='failed';client.scheduleSummary(group.groupId);
  await tick(t);assert.equal(summaries().length,1);
  client.scheduleSummary(group.groupId);await tick(t);await tick(t,10000);assert.equal(summaries().length,1);
  const receipts=(await client.store.usageRecords()).filter(row=>row.usage.kind==='group_summary');
  assert.deepEqual(receipts.map(row=>[row.groupId,row.usage.provider_calls,row.usage.total_tokens]),[[group.groupId,1,null]]);
  state.summaryMode='success';await client.send(group.groupId,input);await tick(t);assert.equal(summaries().length,2);
});
test('unknown summary keeps its original ID and recovery never automatically submits another summary',async t=>{
  const {client,group,state,seed,summaries}=await setup(t);await seed(11);state.summaryMode='unknown';client.scheduleSummary(group.groupId);
  await tick(t);const original=summaries()[0].requestId;assert.equal(client.unresolved,true);
  client.scheduleSummary(group.groupId);await tick(t);await tick(t,10000);assert.equal(summaries().length,1);
  await client.recover(original);await tick(t);
  assert.deepEqual(summaries().map(call=>[call.requestId,call.recovery]),[[original,false],[original,true]]);
});
test('unresolved summary permits a manual round in the same room but no new summary or automatic invitation',async t=>{
  const {client,group,state,seed,summaries}=await setup(t);await seed(11);
  state.summaryMode='unknown';client.scheduleSummary(group.groupId);await tick(t);
  const original=summaries()[0].requestId;
  await client.send(group.groupId,input);
  assert.equal(client.pendingSummary(group.groupId)?.requestId,original);
  assert.equal(client.pendingChat(group.groupId),null);
  await assert.rejects(client.send(group.groupId,{...input,trigger:'proactive'}),/subject_generation_busy/);
  await tick(t,10000);
  assert.deepEqual(state.calls.map(call=>call.operation),['summary','chat']);
  await client.recover(original);
  assert.equal(client.pendingSummary(group.groupId),null);
  assert.deepEqual(summaries().map(call=>[call.requestId,call.recovery]),[[original,false],[original,true]]);
  assert.equal((await client.store.state()).messages.length,24);
});
for(const action of ['cancel','clear','writer','close','disabled'])test(`${action} removes a waiting summary intent and does not revive it later`,async t=>{
  const {client,group,state,seed,summaries}=await setup(t);await seed(11);state.busy=true;client.scheduleSummary(group.groupId);await tick(t);
  if(action==='cancel')client.cancelSummary();
  if(action==='clear')await client.beginClearAll();
  if(action==='writer'){state.writer=false;await client.writerChanged(false);state.writer=true;await client.writerChanged(true);}
  if(action==='close')client.close();
  if(action==='disabled'){state.enabled=false;await tick(t);state.enabled=true;}
  state.busy=false;await tick(t,10000);assert.equal(summaries().length,0);assert.equal(client.summaryIntents.size,0);
});
test('cancellation during asynchronous snapshot reading prevents persistence or provider submission',async t=>{
  const {client,group,seed,summaries}=await setup(t);await seed(11);
  const original=client.store.state.bind(client.store);let release;
  client.store.state=async id=>{const value=await original(id);await new Promise(resolve=>release=resolve);return value;};
  client.scheduleSummary(group.groupId);t.mock.timers.tick(1000);await flush();assert.equal(typeof release,'function');
  client.cancelSummary();release();await flush();client.store.state=original;
  assert.equal(summaries().length,0);assert.equal((await original()).records.filter(r=>r.operation==='summary').length,0);
});
test('ordinary refresh of imported or historical completed records never schedules automatic paid work',async t=>{
  const {client,seed,summaries}=await setup(t);await seed(11);await client.refresh();await tick(t,10000);
  assert.equal(summaries().length,0);assert.equal(client.summaryIntents.size,0);
});
test('cancelling after the pending record is persisted still prevents the first provider request',async t=>{
  const {client,group,seed,summaries}=await setup(t);await seed(11);
  const off=client.on((type,state)=>{if(type==='change'&&state.records.some(r=>r.operation==='summary'&&r.phase==='pending'))client.cancelSummary();});
  client.scheduleSummary(group.groupId);await tick(t);off();
  assert.equal(summaries().length,0);
  const records=(await client.store.state()).records.filter(r=>r.operation==='summary');
  assert.equal(records.length,1);assert.equal(records[0].phase,'failed');
  assert.equal(client.unresolved,false);
  client.scheduleSummary(group.groupId);await tick(t);assert.equal(summaries().length,0);
});
test('multiple requests to evaluate the same group coalesce before idle and do not create duplicate summaries',async t=>{
  const {client,group,seed,summaries}=await setup(t);await seed(11);
  for(let i=0;i<5;i++)client.scheduleSummary(group.groupId);
  await tick(t);await tick(t,10000);assert.equal(summaries().length,1);
});
test('a new chat in B preserves the queued summary for A and evaluates both groups without duplicate calls',async t=>{
  const {client,group,seed,summaries}=await setup(t);await seed(10);await client.send(group.groupId,input);
  const other=await client.store.create(newGroup(ids,id=>id));await client.send(other.groupId,input);
  await tick(t);await tick(t);
  assert.equal(summaries().length,1);
  const groups=(await client.store.state()).groups;
  assert.equal(groups.find(g=>g.groupId===group.groupId).summaryThroughSeq,9);
  assert.equal(groups.find(g=>g.groupId===other.groupId).summaryThroughSeq,0);
  await tick(t,10000);assert.equal(summaries().length,1);assert.equal(client.summaryIntents.size,0);
});
for(const failure of ['preflight','confirmed'])test(`${failure} chat failure in B resumes the pre-existing summary intent for A`,async t=>{
  const {client,group,state,seed,summaries}=await setup(t);await seed(11);client.scheduleSummary(group.groupId);
  const other=await client.store.create(newGroup(ids,id=>id));
  if(failure==='preflight')await assert.rejects(client.send(other.groupId,{...input,blocks:[]}),/invalid_request/);
  else {state.chatFailure=true;assert.equal(await client.send(other.groupId,input),null);state.chatFailure=false;}
  await tick(t);assert.equal(summaries().length,1);
  assert.equal((await client.store.state(group.groupId)).groups.find(g=>g.groupId===group.groupId).summaryThroughSeq,9);
});
test('unknown chat in B defers A without new paid work until original-ID reconciliation succeeds',async t=>{
  const {client,group,state,seed,summaries}=await setup(t);await seed(11);client.scheduleSummary(group.groupId);
  const other=await client.store.create(newGroup(ids,id=>id));state.chatUnknown=true;await client.send(other.groupId,input);
  const pending=(await client.store.state(other.groupId)).records[0];await tick(t);await tick(t,10000);
  assert.equal(summaries().length,0);assert.equal(state.calls.length,1);
  await client.recover(pending.requestId);await tick(t);await tick(t);
  assert.equal(summaries().length,1);
  assert.deepEqual(state.calls.filter(c=>c.operation==='chat').map(c=>[c.requestId,c.recovery]),[[pending.requestId,false],[pending.requestId,true]]);
});
test('new same-group chat invalidates an in-flight summary evaluation and recomputes a single newer target',async t=>{
  const {client,group,seed,summaries}=await setup(t);await seed(11);
  const original=client.store.state.bind(client.store);let release,hold=true;
  client.store.state=async id=>{const value=await original(id);if(hold&&id===group.groupId){hold=false;await new Promise(resolve=>release=resolve);}return value;};
  client.scheduleSummary(group.groupId);t.mock.timers.tick(1000);await flush();assert.equal(typeof release,'function');
  await client.send(group.groupId,input);release();await flush();client.store.state=original;
  await tick(t);await tick(t,10000);
  const state=await client.store.state(group.groupId);
  assert.equal(summaries().length,1);assert.equal(state.groups[0].summaryThroughSeq,10);
  assert.equal(state.records.filter(r=>r.operation==='summary').length,1);
});
