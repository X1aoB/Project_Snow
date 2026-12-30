import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {CHAT,CHAT_PATH,clone,uuid,newGroup,chatSnapshot,summarySnapshot,wire,bytes,completeRounds,GroupAssembler} from '../../public_frontend/modules/group-protocol.mjs';
import {GroupStore} from '../../public_frontend/modules/group-store.mjs';
import {GroupClient,groupRequest} from '../../public_frontend/modules/group-client.mjs';
const ids=Array.from({length:22},(_,i)=>(i+1).toString(16).padStart(12,'0'));
const context={provider:'synthetic',model:'synthetic-model',credential:'synthetic-credential-placeholder',state_package:'synthetic-signed',local_day_key:'2026-11-03'};
const input={blocks:[{type:'message',text:'合成输入'}],mention:''};
const group=()=>newGroup(ids.slice(0,3),id=>'角色'+id);
const utterance=(index=0,id=ids[0])=>({utterance_index:index,character_id:id,content_blocks:[{type:'message',text:'合成回复'}],used_document_ids:[]});
const terminal=(record,utterances=[utterance()])=>({protocol:CHAT,request_id:record.requestId,group_id:record.groupId,communication_channel:'text',disposition:'complete',utterances,
  usage:{accounting_status:'confirmed',provider_calls:1,input_tokens:10,output_tokens:5,total_tokens:15},unavailable_members:[],idempotent_replay:false});
async function setup(){let owned=true;const store=new GroupStore({indexedDB:null,isWriter:()=>owned});await store.ready;await store.claimWriter();const g=await store.create(group());return{store,g,setOwned:value=>owned=value};}
const begin=(store,g)=>store.begin(chatSnapshot(g,[],context,input));
test('failed initialization closes group resources, and existing durable data never silently becomes a memory group',async()=>{
  for(const mode of ['ready','refresh','required']){
    let closed=0;const store={ready:mode==='ready'?Promise.reject(Error('synthetic startup failure')):Promise.resolve(),
      memory:mode==='required'?{}:null,state:async()=>{throw Error('synthetic read failure');},close:()=>closed++};
    const client=new GroupClient({isWriter:()=>false,requirePersistent:mode==='required'},{store});
    await assert.rejects(client.ready,mode==='required'?/history_storage_required/:/synthetic/);assert.equal(closed,1);
  }
});
function round(n,{partial=false,long=false}={}){return{round_id:uuid(),round_seq:n,communication_channel:'text',status:partial?'partial':'complete',
  user:{content_blocks:[{type:'message',text:long?'文'.repeat(2000):'合成输入'}],created_at:'2026-11-03T12:00:00Z'},
  utterances:[{speaker:ids[0],content_blocks:[{type:'message',text:'合成回复'}],created_at:'2026-11-03T12:00:01Z'}]};}

test('wire only adds credentials to a transient copy, recovery preserves exact snapshot',()=>{
  const g=group(),snapshot=chatSnapshot(g,[],context,input),before=JSON.stringify(snapshot);
  assert.equal(wire(snapshot,context.credential).chat.credential,context.credential);
  assert.equal(JSON.stringify(wire(snapshot,'changed',true)),JSON.stringify(snapshot.envelope));
  assert.equal(JSON.stringify(snapshot),before);assert.ok(!before.includes(context.credential));
});
test('UTF-8 budget removes oldest complete rounds, never current input/state; summaries shrink at paragraphs',()=>{
  const g=group();g.nextRoundSeq=20;g.summary='段'.repeat(3000)+'\n\n'+'落'.repeat(2998);
  const rounds=Array.from({length:15},(_,i)=>round(i+1,{long:true}));
  const snapshot=chatSnapshot(g,rounds,context,input),d=snapshot.envelope.chat;
  assert.ok(bytes(wire(snapshot,context.credential))<=65536);assert.ok(d.recent_history.length<12);
  assert.deepEqual(d.content_blocks,input.blocks);assert.equal(d.state_package,context.state_package);
  assert.equal(d.recent_history.at(-1).round_seq,15);
  assert.throws(()=>chatSnapshot(g,[],{...context,state_package:'文'.repeat(10923)},input),/request_too_large/);
});
test('summary needs more than ten complete rounds, retains last two and never retries same failed target on idle',()=>{
  const g=group(),ten=Array.from({length:10},(_,i)=>round(i+1));
  assert.equal(summarySnapshot(g,[...ten,round(11,{partial:true})],[],context),null);
  const rounds=[...ten,round(11),round(12,{partial:true})],snapshot=summarySnapshot(g,rounds,[],context);
  assert.equal(snapshot.envelope.summary.target_through_seq,10);assert.equal(snapshot.envelope.summary.recent_history.length,10);
  const failed={operation:'summary',phase:'failed',snapshot};
  assert.equal(summarySnapshot(g,rounds,[failed],context),null);
  assert.ok(summarySnapshot(g,rounds,[failed],context,{retry:true}));
  assert.ok(summarySnapshot(g,[...rounds,round(13)],[failed],context));
  assert.equal(summarySnapshot(g,rounds,[{...failed,phase:'recovering'}],context,{retry:true}),null);
});
test('user and credential-free request persist before paid transport; sequence advances per utterance',async()=>{
  const{store,g}=await setup(),record=await begin(store,g),s=await store.state(g.groupId);
  assert.equal(s.messages.length,1);assert.equal(s.records.length,1);assert.ok(!JSON.stringify(s).includes(context.credential));
  assert.equal(s.messages[0].id,record.requestId+':-1');
  await store.commit(record,[utterance(0),utterance(1,ids[1])],{terminal:terminal(record,[utterance(0),utterance(1,ids[1])]),sequences:[0,1]});
  await store.commit(record,[utterance(0)],{terminal:terminal(record),sequences:[0]});
  const final=await store.state(g.groupId);assert.deepEqual(final.messages.map(m=>m.seq),[1,2,3]);
  assert.equal(final.groups[0].nextRoundSeq,2);assert.equal(completeRounds(final.messages,final.records).length,1);
});
test('delete and clear cannot resurrect late messages or summary',async()=>{
  for(const action of ['remove','clear']){
    const{store,g}=await setup(),record=await begin(store,g);
    await store[action](g.groupId);const result=await store.commit(record,[utterance()],{terminal:terminal(record)});
    assert.equal(result.applied,false);const s=await store.state(g.groupId);assert.equal(s.messages.length,0);assert.equal(s.records.length,0);
    if(action==='clear'){assert.equal(s.groups[0].title,g.title);assert.notEqual(s.groups[0].epoch,g.epoch);}
  }
});
test('a room cannot accept a prior continuation after a member leaves and rejoins',async()=>{
  const {store,g}=await setup();
  const snapshot=chatSnapshot(g,[],{...context,v2:true},{blocks:[],trigger:'continue',topic:'刚结束故事接龙'});
  await store.edit(g.groupId,[ids[1],ids[2]],'暂离');
  await store.edit(g.groupId,g.members,'回到原群');
  await assert.rejects(store.begin(snapshot,{revision:g.membershipRevision}),/membership_changed/);
  const state=await store.state();
  assert.equal(state.records.length,0);
  assert.equal(state.messages.length,0);
  assert.equal(state.groups[0].nextRoundSeq,g.nextRoundSeq);
});
test('membership edits while pending retain only accounting and mark departed speakers in history',async()=>{
  const{store,g}=await setup(),record=await begin(store,g);
  await store.edit(g.groupId,[ids[1],ids[2]],'新名称');
  const result=await store.commit(record,[utterance()],{terminal:terminal(record)});
  assert.equal(result.applied,false);const s=await store.state(g.groupId);
  assert.equal(s.messages.length,1);assert.deepEqual(s.groups[0].formerMembers,[ids[0]]);
  assert.equal(s.records[0].usage.provider_calls,1);assert.equal(s.records[0].errorCode,'membership_changed');
  await store.edit(g.groupId,ids.slice(0,3),'重新加入');assert.deepEqual((await store.state()).groups[0].formerMembers,[]);
});
test('writer fence rejects old callbacks after lose/regain, explicit recovery adopts the new fence',async()=>{
  const{store,g,setOwned}=await setup(),record=await begin(store,g);
  setOwned(false);store.releaseWriter();setOwned(true);await store.claimWriter();
  await assert.rejects(store.commit(record,[utterance()],{terminal:terminal(record)}),/history_busy/);
  const adopted=await store.adopt(record.requestId);assert.notEqual(adopted.writerFence,record.writerFence);
  await store.commit(adopted,[utterance()],{terminal:terminal(adopted)});assert.equal((await store.state()).messages.length,2);
});
test('cross-database clear tombstone survives crash and fences old requests until restart finishes',async()=>{
  const{store,g}=await setup(),record=await begin(store,g);let single=1;
  await store.beginClearAll();assert.equal((await store.state()).groups.length,0);
  await assert.rejects(store.finishClearAll(async()=>{throw Error('crash');}),/crash/);
  assert.equal((await store.state()).meta.clearPending,true);
  await store.claimWriter();await store.finishClearAll(async()=>single=0);
  const s=await store.state();assert.equal(single,0);assert.equal(s.meta.clearPending,false);assert.equal(s.groups.length,0);
  await assert.rejects(store.commit(record,[utterance()],{terminal:terminal(record)}),/history_busy/);
});
test('late summary cannot replace a newer cursor, group revision or deleted group',async()=>{
  const{store,g}=await setup(),rounds=Array.from({length:11},(_,i)=>round(i+1)),snapshot=summarySnapshot(g,rounds,[],context);
  const record=await store.begin(snapshot);
  await store.transaction(true,async t=>{const current=await t.get('groups',g.groupId);current.summary='更新摘要';current.summaryThroughSeq=99;await t.put('groups',current);});
  await store.commit(record,[],{terminal:{summary:'迟到摘要',summary_through_seq:snapshot.envelope.summary.target_through_seq,usage:{provider_calls:1}}});
  assert.equal((await store.state()).groups[0].summary,'更新摘要');
});
test('SSE assembler persists only whole in-person utterances and deduplicates replay blocks',()=>{
  const g=group(),snapshot=chatSnapshot(g,[],context,{blocks:[{type:'speech',text:'合成'}],gathering:{id:uuid(),participants:g.members}}),d=snapshot.envelope.chat;
  const record={requestId:d.request_id,groupId:g.groupId,snapshot},a=new GroupAssembler(record);
  const block={request_id:d.request_id,group_id:g.groupId,communication_channel:'in_person',utterance_index:0,character_id:ids[0],sequence:0,block_index:0,block:{type:'speech',text:'合成发言'},performance:{expression_state:'neutral',stage_motion:'none'}};
  assert.deepEqual(a.accept('committed_block',block),[]);assert.deepEqual(a.accept('committed_block',block),[]);
  assert.deepEqual(a.accept('committed_block',{...block,sequence:1,block_index:1,block:{type:'action',text:'合成动作'},performance:undefined}),[]);
  const ready=a.accept('state',{...terminal(record),communication_channel:'in_person',utterances:[{utterance_index:0,character_id:ids[0],content_blocks:[block.block,{type:'action',text:'合成动作'}],used_document_ids:[],performance:block.performance}]});
  assert.equal(ready.length,1);assert.equal(ready[0].content_blocks.length,2);
});
test('transport consumes split UTF-8 events, rejects missing terminal and never retries a failed request',async()=>{
  const g=group(),snapshot=chatSnapshot(g,[],context,input),record={requestId:snapshot.envelope.chat.request_id,groupId:g.groupId,snapshot};
  let calls=0;const chunks=new TextEncoder().encode('event: state\ndata: '+JSON.stringify(terminal(record))+'\n\n');
  const fetcher=async()=>{calls++;return new Response(new ReadableStream({start(c){for(let i=0;i<chunks.length;i+=7)c.enqueue(chunks.slice(i,i+7));c.close();}}));};
  const result=await groupRequest(snapshot,{credential:context.credential,fetcher});assert.equal(result.request_id,record.requestId);assert.equal(calls,1);
  await assert.rejects(groupRequest(snapshot,{fetcher:async()=>new Response('event: progress\ndata: {}\n\n')}),/request_in_progress/);
});
test('storage failure means zero network calls; recovery carries original body and no credential',async()=>{
  const{store,g}=await setup();let calls=0,request;
  const host={isWriter:()=>true,persistent:()=>false,notice(){},clearSingle:async()=>{},capability:()=>({protocol:CHAT,summary_protocol:'public-group-summary-v1',enabled:true,gathering_enabled:true}),
    withNetwork:action=>action(),context:()=>context,busy:()=>false};
  const client=new GroupClient(host,{store,fetcher:async(url,options)=>{calls++;request=options;return new Response(JSON.stringify({detail:{code:'request_result_unavailable'}}),{status:410});}});await client.ready;
  const original=store.begin.bind(store);store.begin=async()=>{throw Error('storage-failed');};
  await assert.rejects(client.send(g.groupId,input),/storage-failed/);assert.equal(calls,0);
  store.begin=original;const record=await begin(store,g);await client.recover(record.requestId);
  assert.equal(calls,1);assert.equal(request.headers['X-Snow-Recovery-Only'],'1');assert.deepEqual(JSON.parse(request.body),record.snapshot.envelope);
  assert.equal((await store.state()).records[0].phase,'expired');client.close();
});


test('assembler rejects gaps, owner changes, altered terminal content and excessive repeated speakers',()=>{
  const g=group(),snapshot=chatSnapshot(g,[],context,input),d=snapshot.envelope.chat,record={requestId:d.request_id,groupId:g.groupId,snapshot};
  const packet={request_id:d.request_id,group_id:g.groupId,communication_channel:'text',sequence:0,utterance_index:0,block_index:0,character_id:ids[0],block:utterance().content_blocks[0]};
  for(const change of [{sequence:1},{utterance_index:1},{character_id:ids[21]},{group_id:uuid()}])assert.throws(()=>new GroupAssembler(record).accept('committed_block',{...packet,...change}),/invalid_response/);
  const a=new GroupAssembler(record);a.accept('committed_block',packet);
  const changed=terminal(record);changed.utterances[0].content_blocks[0].text='altered';assert.throws(()=>a.accept('state',changed),/invalid_response/);
  assert.throws(()=>new GroupAssembler(record).accept('state',terminal(record,[utterance(0),utterance(1),utterance(2)])),/invalid_response/);
  const mentioned=clone(record);mentioned.snapshot.envelope.chat.mention=ids[1];assert.throws(()=>new GroupAssembler(mentioned).accept('state',terminal(record)),/invalid_response/);
});

function clientHost(store,overrides={}){return {isWriter:()=>true,persistent:()=>false,notice(){},clearSingle:async()=>{},
  capability:()=>({protocol:CHAT,summary_protocol:'public-group-summary-v1',enabled:true,gathering_enabled:true}),
  withNetwork:action=>action(),context:()=>context,busy:()=>false,...overrides};}
const eventStream=result=>'event: state\ndata: '+JSON.stringify(result)+'\n\n';

test('a disconnected room keeps its original receipt across reload and does not lock another room',async t=>{
  const {store,g}=await setup(),other=await store.create(group()),requests=[];
  const fetcher=async(_,options)=>{
    const body=JSON.parse(options.body),d=body.chat,lookup=options.headers['X-Snow-Recovery-Only']==='1';
    requests.push([d.group_id,lookup]);
    if(!lookup&&d.group_id===g.groupId)throw TypeError('synthetic_disconnect');
    if(lookup)assert.deepEqual(body,original.snapshot.envelope);
    else assert.equal(d.credential,context.credential);
    return new Response(eventStream(terminal({requestId:d.request_id,groupId:d.group_id})));
  };
  const first=new GroupClient(clientHost(store),{store,fetcher});await first.ready;
  await first.send(g.groupId,input);const original=(await store.state(g.groupId)).records[0];
  await store.saveDraft(g.groupId,'text',{text:'synthetic-draft'});
  first.close();
  const next=new GroupClient(clientHost(store),{store,fetcher});t.after(()=>next.close());await next.ready;
  await next.send(other.groupId,input);
  assert.equal(next.pendingChat(g.groupId)?.requestId,original.requestId);
  assert.equal(next.pendingChat(other.groupId),null);
  await assert.rejects(next.send(g.groupId,input),/subject_generation_busy/);
  await assert.rejects(store.exportBackup(),/group_backup_pending/);
  await next.recover(original.requestId);
  await next.recover(original.requestId);
  assert.deepEqual(requests,[[g.groupId,false],[other.groupId,false],[g.groupId,true]]);
  const result=await store.state();
  assert.equal(result.messages.length,4);assert.equal(next.unresolved,false);
  assert.deepEqual(result.groups.find(row=>row.groupId===g.groupId).drafts.text,{text:'synthetic-draft'});
  await assert.rejects(store.commit(original,[],{phase:'recovering'}),/history_busy/);
});

test('text and each meeting have separate pending receipts; late lines rejoin their own round in a valid backup',async()=>{
  const {store,g}=await setup(),meeting={id:uuid(),participants:g.members};
  const original=await begin(store,g);
  await store.commit(original,[],{phase:'recovering',errorCode:'network_error'});
  const inPerson=async gathering=>{
    const current=(await store.state(g.groupId)).groups[0];
    return store.begin(chatSnapshot(current,[],context,{gathering,blocks:[{type:'speech',text:'合成'}]}));
  };
  const first=await inPerson(meeting);
  await store.commit(first,[],{phase:'recovering',errorCode:'request_timeout'});
  await assert.rejects(inPerson(meeting),/subject_generation_busy/);
  const second=await inPerson({...meeting,id:uuid()});
  await store.commit(second,[],{phase:'failed',errorCode:'generation_validation'});
  await store.markRead(g.groupId,3);
  const line={...utterance(),content_blocks:[{type:'speech',text:'合成'}],performance:{expression_state:'neutral',stage_motion:'none'}};
  await store.commit(first,[line],{terminal:{...terminal(first,[line]),communication_channel:'in_person'}});
  await store.commit(original,[utterance()],{terminal:terminal(original)});
  const {groups:[room],messages}=await store.state(g.groupId);
  assert.deepEqual(messages.map(m=>m.seq),[1,2,3,4,5]);
  assert.deepEqual(messages.map(m=>m.roundSeq),[1,1,2,2,3]);
  assert.equal(room.lastReadSeq,5);
  assert.deepEqual(room.drafts.unreadCarry,[original.requestId+':0']);
  assert.equal((await store.exportBackup()).messages.length,5);
});

test('a final rejection cannot be reopened by a late stream or failure callback',async()=>{
  const {store,g}=await setup(),record=await begin(store,g);
  await store.commit(record,[],{phase:'failed',errorCode:'generation_validation'});
  await store.commit(record,[],{phase:'recovering',errorCode:'network_error'});
  await store.commit(record,[utterance()],{terminal:terminal(record)});
  const state=await store.state(g.groupId);
  assert.equal(state.records[0].phase,'failed');assert.equal(state.messages.length,1);
});

test('a throttled lookup or mismatched rejection does not release an unknown paid result for retry',async t=>{
  const {store,g}=await setup(),record=await begin(store,g),calls=[];
  const errors=[
    {code:'rate_limit_exceeded',stage:'generation_queue',request_id:record.requestId},
    {code:'generation_validation',stage:'generation_validation',request_id:uuid()},
    {code:'generation_validation',stage:'generation_validation',request_id:record.requestId},
  ];
  const client=new GroupClient(clientHost(store),{store,fetcher:async(_,options)=>{
    calls.push(options);
    return Response.json({detail:errors.shift()},{status:calls.length===1?429:422});
  }});t.after(()=>client.close());await client.ready;
  for(let i=0;i<2;i++){
    await client.recover(record.requestId);
    assert.equal(client.pendingChat(g.groupId)?.phase,'recovering');
    await assert.rejects(client.send(g.groupId,input),/subject_generation_busy/);
  }
  await client.recover(record.requestId);
  assert.equal(client.unresolved,false);
  assert.equal((await store.state()).records[0].phase,'failed');
  assert.equal(calls.length,3);
  for(const call of calls){
    assert.equal(call.headers['X-Snow-Recovery-Only'],'1');
    assert.deepEqual(JSON.parse(call.body),record.snapshot.envelope);
  }
});

test('an in-progress receipt yields the network after bounded lookups and leaves its prefix recoverable',async t=>{
  t.mock.timers.enable({apis:['setTimeout']});
  const {store,g}=await setup(),calls=[],other=await store.create(group());
  const record=await store.begin(chatSnapshot(g,[],{...context,v2:true},input));
  const prefix={...terminal(record),protocol:'public-group-chat-v2',delivery_version:2,disposition:'partial',in_progress:true};
  const client=new GroupClient(clientHost(store),{store,fetcher:async(_,options)=>{
    calls.push(options);const d=JSON.parse(options.body).chat;
    return new Response(eventStream(d.group_id===g.groupId?prefix:terminal({requestId:d.request_id,groupId:d.group_id})));
  }});t.after(()=>client.close());await client.ready;
  const checking=client.recover(record.requestId);
  const flush=()=>new Promise(resolve=>setImmediate(resolve));
  await flush();
  for(let i=0;i<6;i++){t.mock.timers.tick(5000);await flush();}
  assert.equal(client.active,null);
  await checking;
  assert.equal(client.pendingChat(g.groupId)?.requestId,record.requestId);
  assert.ok(calls.length>1&&calls.length<=4);
  const count=calls.length;
  assert.ok(calls.every(call=>call.headers['X-Snow-Recovery-Only']==='1'&&call.body===JSON.stringify(record.snapshot.envelope)));
  await client.send(other.groupId,input);
  assert.equal(calls.length,count+1);
  prefix.in_progress=false;prefix.disposition='complete';
  await client.recover(record.requestId);
  const state=await store.state(g.groupId);
  assert.equal(state.messages.length,2);assert.equal(state.records[0].phase,'committed');
  assert.equal(calls.at(-1).headers['X-Snow-Recovery-Only'],'1');
});

test('a writer handoff during request preparation preserves the draft and never dispatches the retired request',async t=>{
  const {store,g}=await setup();let calls=0;
  const client=new GroupClient(clientHost(store,{context:()=>({...context,v2:true}),memoryContext:async()=>{
    await client.writerChanged(false);await client.writerChanged(true);
  }}),{store,fetcher:async()=>{calls++;throw TypeError('unexpected fetch');}});
  t.after(()=>client.close());await client.ready;
  await store.saveDraft(g.groupId,'text',{text:'synthetic draft'});
  await assert.rejects(client.send(g.groupId,input),/history_busy/);
  const state=await store.state();assert.equal(calls,0);assert.equal(state.records.length,0);
  assert.equal(state.groups[0].drafts.text.text,'synthetic draft');
});

test('losing the failure write leaves a receipt to look up but no global transport lock',async t=>{
  const {store,g}=await setup(),other=await store.create(group());
  const client=new GroupClient(clientHost(store),{store,fetcher:async(_,options)=>{
    const d=JSON.parse(options.body).chat;
    if(d.group_id===g.groupId)throw TypeError('synthetic disconnect');
    return new Response(eventStream(terminal({requestId:d.request_id,groupId:d.group_id})));
  }});t.after(()=>client.close());await client.ready;
  const commit=store.commit.bind(store);
  store.commit=async()=>{store.commit=commit;throw Error('history_storage_required');};
  await client.send(g.groupId,input);
  assert.equal(client.pendingChat(g.groupId)?.phase,'pending');
  assert.equal((await client.send(other.groupId,input)).disposition,'complete');
  await assert.rejects(client.send(g.groupId,input),/subject_generation_busy/);
});

test('offline, timed-out and untyped HTTP failures preserve the original request until explicit credential-free recovery',async()=>{
  for(const failure of ['offline','timeout','http']){
    const{store,g}=await setup();let calls=0,paid=0,original,networkContext=context;
    const fetcher=async(url,options)=>{
      calls++;const body=JSON.parse(options.body),recovery=options.headers['X-Snow-Recovery-Only']==='1';
      if(!recovery){paid++;original=clone(body);delete original.chat.credential;
        if(failure==='offline')throw TypeError('synthetic_offline');
        if(failure==='timeout')return new Promise((_,reject)=>options.signal.addEventListener('abort',()=>reject(Error('synthetic_abort')),{once:true}));
        return new Response('synthetic gateway failure',{status:502});
      }
      assert.equal(url,CHAT_PATH);assert.deepEqual(body,original);assert.equal(body.chat.credential,undefined);
      return new Response(eventStream({...terminal({requestId:body.chat.request_id,groupId:g.groupId}),idempotent_replay:true}));
    };
    const client=new GroupClient(clientHost(store,{context:()=>networkContext}),{store,fetcher,requestTimeoutMs:15});await client.ready;
    assert.equal(await client.send(g.groupId,input),null);let s=await store.state();assert.equal(s.records[0].phase,'recovering');
    const saved=JSON.stringify(s.records[0].snapshot),requestId=s.records[0].requestId;
    assert.equal(s.messages.length,1);assert.equal(calls,1);
    await assert.rejects(client.send(g.groupId,input),/subject_generation_busy/);assert.equal(calls,1);
    networkContext={...context,model:'changed',credential:'changed-synthetic-credential',state_package:'changed',local_day_key:'2099-01-01'};
    await client.recover(requestId);s=await store.state();assert.equal(JSON.stringify(s.records[0].snapshot),saved);
    assert.equal(s.records[0].phase,'committed');assert.equal(s.messages.length,2);assert.equal(paid,1);assert.equal(calls,2);client.close();
  }
});

test('unknown typed server errors keep the original request unresolved across SSE and HTTP recovery',async()=>{
  for(const code of ['provider_request_failed','provider_response_too_large','subscription_result_unknown','synthetic_gateway_error']){
    const{store,g}=await setup();let calls=0,paid=0,original;
    const client=new GroupClient(clientHost(store),{store,fetcher:async(url,options)=>{
      calls++;const body=JSON.parse(options.body),recovery=options.headers['X-Snow-Recovery-Only']==='1';
      const error={code,stage:'provider',retryable:false,request_id:body.chat.request_id};
      if(!recovery){paid++;original=clone(body);delete original.chat.credential;
        return new Response('event: error\ndata: '+JSON.stringify(error)+'\n\n');}
      assert.equal(url,CHAT_PATH);assert.deepEqual(body,original);assert.equal(body.chat.credential,undefined);
      return Response.json({detail:error},{status:502});
    }});await client.ready;
    try{
      await client.send(g.groupId,input);let s=await store.state();const saved=clone(s.records[0]);
      assert.equal(saved.phase,'recovering',code);assert.equal(client.unresolved,true);
      await assert.rejects(client.send(g.groupId,input),/subject_generation_busy/);assert.equal(calls,1);
      await client.recover(saved.requestId);s=await store.state();assert.equal(s.records[0].phase,'recovering');
      assert.deepEqual(s.records[0].snapshot,saved.snapshot);assert.equal(s.records.length,1);assert.equal(s.messages.length,1);
      await assert.rejects(client.send(g.groupId,input),/subject_generation_busy/);assert.equal(paid,1);assert.equal(calls,2);
    }finally{client.close();}
  }
});

test('confirmed no-call and completed validation failures do not block a later user-requested round',async()=>{
  for(const code of ['group_chat_disabled','invalid_group_members','credential_invalid','credential_revoked','provider_not_enabled',
    'reasoning_effort_not_supported','subject_generation_busy','generation_queue_full','rate_limit_exceeded','service_draining',
    'subscription_not_connected','subscription_model_unavailable','subscription_busy','subscription_protocol_error','provider_credential_rejected',
    'provider_rate_limited','generation_validation','summary_validation']){
    const{store,g}=await setup();let calls=0;
    const client=new GroupClient(clientHost(store),{store,fetcher:async()=>{calls++;return Response.json({detail:{code}},{status:422});}});await client.ready;
    try{
      await client.send(g.groupId,input);const before=await store.state();
      assert.equal(before.records[0].phase,'failed',code);assert.equal(client.unresolved,false);assert.equal(calls,1);
      await client.send(g.groupId,input);const after=await store.state();assert.equal(calls,2);assert.equal(after.records.length,2);
      assert.notEqual(after.records[0].requestId,after.records[1].requestId);
    }finally{client.close();}
  }
});

test('a durable terminal returns without waiting for EOF and cancels the stream exactly once',async()=>{
  const{store,g}=await setup();let cancelled=0;
  const client=new GroupClient(clientHost(store),{store,requestTimeoutMs:20,fetcher:async(_,options)=>{
    const d=JSON.parse(options.body).chat;
    let aborted;return new Response(new ReadableStream({start(controller){
      aborted=()=>controller.error(Error('synthetic_socket_abort'));options.signal.addEventListener('abort',aborted,{once:true});
      controller.enqueue(new TextEncoder().encode(eventStream(terminal({requestId:d.request_id,groupId:g.groupId}))));
    },cancel(){cancelled++;options.signal.removeEventListener('abort',aborted);}}));
  }});await client.ready;
  assert.ok(await client.send(g.groupId,input));assert.equal((await store.state()).records[0].phase,'committed');assert.equal(cancelled,1);client.close();
});

test('a duplicate request ID never creates a second user message, sequence or transport call',async()=>{
  const{store,g}=await setup();let calls=0;
  const client=new GroupClient(clientHost(store),{store,fetcher:async(_,options)=>{calls++;const d=JSON.parse(options.body).chat;return new Response(eventStream(terminal({requestId:d.request_id,groupId:g.groupId})));}});
  await client.ready;const requestId=uuid();await client.send(g.groupId,{...input,requestId});const before=await store.state();
  await assert.rejects(client.send(g.groupId,{...input,requestId}),/request_id_conflict/);
  const after=await store.state();assert.equal(calls,1);assert.deepEqual(after.messages,before.messages);assert.equal(after.groups[0].nextRoundSeq,2);client.close();
});

test('member changes during transport permit only the old accounting receipt and no live utterance',async()=>{
  const{store,g}=await setup();let resolve,wireBody;const reached=new Promise(r=>resolve=r);let finish;
  const response=new Promise(r=>finish=r),client=new GroupClient(clientHost(store),{store,fetcher:async(_,options)=>{wireBody=JSON.parse(options.body);resolve();return response;}});await client.ready;
  const spoken=[];client.on((kind,value)=>{if(kind==='utterance')spoken.push(value);});
  const request=client.send(g.groupId,input);await reached;await store.edit(g.groupId,ids.slice(1,3),'synthetic-new-roster');
  finish(new Response(eventStream(terminal({requestId:wireBody.chat.request_id,groupId:g.groupId}))));await request;
  const s=await store.state();assert.equal(spoken.length,0);assert.equal(s.messages.length,1);assert.equal(s.records[0].errorCode,'membership_changed');
  assert.equal(s.records[0].usage.provider_calls,1);assert.deepEqual(s.records[0].snapshot.envelope.chat.members,g.members);client.close();
});

test('queued writer claims cannot advance the fence or restore ownership after release',async()=>{
  const{store,setOwned}=await setup();let unblock;
  const blocked=store.transaction(false,()=>new Promise(r=>unblock=r));await new Promise(r=>setImmediate(r));
  const before=store.memory.group_meta.get('global').writerFence,claim=store.claimWriter();setOwned(false);store.releaseWriter();unblock();await blocked;
  await assert.rejects(claim,/history_busy/);assert.equal(store.fence,null);assert.equal(store.memory.group_meta.get('global').writerFence,before);
});
