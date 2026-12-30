import test from "node:test";
import assert from "node:assert/strict";
import {chatSnapshot, summarySnapshot, freezeDaySnapshot, newGroup, siteDay, wire} from "../../public_frontend/modules/group-protocol.mjs";
import {GroupStore} from "../../public_frontend/modules/group-store.mjs";
import {GroupClient} from "../../public_frontend/modules/group-client.mjs";

const old = "2026-12-05T15:59:59Z", current = "2026-12-05T16:00:00Z";
const nonce = "2c541699-f02d-4918-95b3-a4ea966f8688";
const group = {...newGroup(["000000000001","000000000002"], id=>id), summary:"old summary", nextRoundSeq:16};
const context = {v2:true, model:"synthetic",provider:"openai",credential:"synthetic",local_day_key:"2026-12-06",
  site_day:siteDay(current), continuity_decision:"start_today"};
const rounds = Array.from({length:15}, (_,i)=>({round_id:crypto.randomUUID(),round_seq:i+1,communication_channel:"text",
  user:{created_at:i<3?old:current,content_blocks:[{type:"message",text:"synthetic"}]},utterances:[],status:"complete"}));
const input = {requestId:nonce,blocks:[{type:"message",text:"synthetic"}]};

const host = {
  isWriter:()=>true, persistent:()=>false, notice(){}, busy:()=>false, withNetwork:fn=>fn(),
  capability:()=>({protocol:"public-group-chat-v1",summary_protocol:"public-group-summary-v1",
    enabled:true,gathering_enabled:true,versions:[2]})
};

test("new meeting refreshes an expired world before freezing; receipt lookup uses only the stored envelope",async t=>{
  const calls=[];
  let world="expired",refreshes=0;
  const client=new GroupClient({...host,day:()=>context.site_day,
    context:()=>({...context,state_package:world}),ensureGatheringWorld:async()=>{refreshes++;world="current";}},
    {fetcher:async(_,opts)=>{
      calls.push(opts);
      if(calls.length===1)throw TypeError("synthetic disconnect");
      return Response.json({detail:{code:"request_result_unavailable"}},{status:410});
    }});
  t.after(()=>client.close());await client.ready;
  const room=await client.store.create(newGroup(group.members,id=>id));
  const gathering={id:crypto.randomUUID(),participants:room.members};
  await client.send(room.groupId,{gathering,blocks:[{type:"speech",text:"synthetic"}]});
  const record=client.pendingChat(room.groupId,gathering.id);
  assert.equal(JSON.parse(calls[0].body).chat.state_package,"current");
  assert.equal(record.snapshot.dayContext.expected_site_day,context.site_day);
  world="later";
  await client.recover(record.requestId);
  assert.equal(refreshes,1);assert.equal(calls.length,2);
  assert.equal(calls[1].headers["X-Snow-Recovery-Only"],"1");
  assert.deepEqual(JSON.parse(calls[1].body),record.snapshot.envelope);
  assert.equal(client.pendingChat(room.groupId,gathering.id),null);
});

test("a midnight during local history preparation keeps the draft and sends nothing",async t=>{
  let day=context.site_day,calls=0;
  const client=new GroupClient({...host,day:()=>day,context:()=>({...context}),
    memoryContext:async()=>{day="2026-12-07";}},{fetcher:async()=>{calls++;}});
  t.after(()=>client.close());await client.ready;
  const room=await client.store.create(newGroup(group.members,id=>id));
  await client.store.saveDraft(room.groupId,"text",{text:"still here"});
  await assert.rejects(client.send(room.groupId,input),/group_day_changed/);
  const state=await client.store.state();
  assert.equal(calls,0);assert.equal(state.records.length,0);
  assert.equal(state.groups[0].drafts.text.text,"still here");
});

for(const operation of ["summary","chat"])test("late "+operation+" receipt cannot replace a newer day's segment or summary",async()=>{
  const store=new GroupStore({indexedDB:null,isWriter:()=>true});
  await store.claimWriter();
  const room=await store.create({...group,summary:""});
  const oldSnapshot=operation==="summary"?summarySnapshot(room,rounds,[],context):chatSnapshot(room,[],context,{
    gathering:{id:crypto.randomUUID(),participants:room.members},blocks:[{type:"speech",text:"synthetic"}]});
  const waiting=await store.begin(await freezeDaySnapshot(oldSnapshot));
  await store.commit(waiting,[],{phase:"recovering",errorCode:"network_error"});
  const today="2026-12-07",segment=crypto.randomUUID(),latest=(await store.state()).groups[0];
  const next=await store.begin(await freezeDaySnapshot(chatSnapshot(latest,[],{
    ...context,site_day:today,local_day_key:today},input)));
  await store.commit(next,[],{terminal:{disposition:"complete",site_day:today,segment_id:segment,usage:{provider_calls:1}}});
  await store.commit(waiting,[],{terminal:{disposition:"complete",site_day:context.site_day,segment_id:crypto.randomUUID(),
    summary:"stale",summary_through_seq:oldSnapshot.envelope.summary?.target_through_seq,usage:{provider_calls:2}}});
  const {groups:[current],records}=await store.state();
  assert.deepEqual([current.siteDay,current.segmentId,current.segmentStartDay,current.summary,current.summaryThroughSeq],
    [today,segment,today,"",0]);
  const receipt=records.find(r=>r.requestId===waiting.requestId);
  assert.deepEqual([receipt.phase,receipt.siteDay,receipt.usage.provider_calls],["committed",context.site_day,2]);
});

test("midnight projects chat, gathering, proactive and summary into one Hong Kong day", () => {
  assert.equal(siteDay(old),"2026-12-05"); assert.equal(context.site_day,"2026-12-06");
  for(const extra of [{},{trigger:"proactive", blocks:[]},{gathering:{participants:group.members,id:crypto.randomUUID()},
    blocks:[{type:"speech",text:"synthetic"}]}]){
    const {chat}=chatSnapshot(group,rounds,context,{...input,...extra}).envelope;
    assert.equal(chat.history_summary,""); assert.equal(chat.continuity_decision,"start_today");
    assert(chat.recent_history.every(r=>r.round_seq>3));
  }
  const {summary}=summarySnapshot(group,rounds,[],context).envelope;
  assert.equal(summary.history_summary,"");assert.equal(summary.recent_history[0].round_seq,4);
  const continued=summarySnapshot(group,rounds,[],{...context,continuity_decision:"continue_previous"}).envelope.summary;
  assert.equal(continued.history_summary,"old summary");assert.equal(continued.recent_history[0].round_seq,1);
});

test("frozen snapshot has rc.05 wire shape and binds every new field to its request UUID",async()=>{
  const snap=await freezeDaySnapshot(chatSnapshot(group,rounds,context,input));
  const oldClientBody=structuredClone(snap.envelope);
  assert.equal(oldClientBody.chat.request_id,"279d7421-a847-875b-a595-719c107a3d31");
  assert.deepEqual(wire(snap,"",true),oldClientBody);
  assert(!Object.hasOwn(oldClientBody.chat,"continuity_decision"));
  assert.equal(wire(snap,"synthetic").chat.continuity_decision,"start_today");
  const changed=await freezeDaySnapshot(chatSnapshot(group,rounds,{...context,continuity_decision:"continue_previous"},input));
  assert.notEqual(changed.envelope.chat.request_id,oldClientBody.chat.request_id);
  const again=await freezeDaySnapshot(chatSnapshot(group,rounds,context,input));assert.deepEqual(again,snap);
  const {site_day, ...priorHost}=context;
  const legacy=chatSnapshot(group,rounds,priorHost,input), baseline=structuredClone(legacy);
  assert.deepEqual(await freezeDaySnapshot(legacy),baseline);
});
