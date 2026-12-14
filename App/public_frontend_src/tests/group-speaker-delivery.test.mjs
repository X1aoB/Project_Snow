import test from 'node:test';
import assert from 'node:assert/strict';
import {chatSnapshot,newGroup,GroupAssembler,requestByteLimit,completeRounds,wire,CHAT,CHAT_V2,uuid} from '../../public_frontend/modules/group-protocol.mjs';
import {GroupClient} from '../../public_frontend/modules/group-client.mjs';
import {GroupStore} from '../../public_frontend/modules/group-store.mjs';
import {parseGroupBackup} from '../../public_frontend/modules/group-backup.mjs';

const ids=Array.from({length:22},(_,i)=>(i+1).toString(16).padStart(12,'0'));
const context={v2:true,provider:'synthetic',model:'unit',credential:'unit',state_package:'',local_day_key:'2026-12-03'};
const group=newGroup(ids,id=>id);
const blocks=[{type:'message',text:'合成文字'}];
const snap=(extra={})=>chatSnapshot(group,[],context,{blocks,mentions:ids,...extra});
const row=(character_id,utterance_index)=>({utterance_index,character_id,content_blocks:blocks,used_document_ids:[]});
const terminal=(snapshot,rows)=>({protocol:CHAT_V2,request_id:snapshot.envelope.chat.request_id,group_id:group.groupId,
  delivery_version:2,communication_channel:'text',disposition:'complete',utterances:rows,unavailable_members:[],usage:{provider_calls:rows.length}});
const block=(state,u)=>({request_id:state.request_id,group_id:state.group_id,communication_channel:'text',
  sequence:u.utterance_index,utterance_index:u.utterance_index,character_id:u.character_id,block_index:0,block_count:1,block:u.content_blocks[0]});

/** The same groups in another browser, taken there as a file. */
async function elsewhere(store){
  const other=new GroupStore({indexedDB:null,isWriter:()=>true});await other.claimWriter();
  await other.restoreBackup(await store.exportBackup());return other;
}
test('22 explicit text speakers publish independently before terminal; long backups round-trip',async()=>{
  const snapshot=snap(),rows=ids.map(row),state=terminal(snapshot,rows),a=new GroupAssembler({snapshot});
  const store=new GroupStore({indexedDB:null,isWriter:()=>true});await store.claimWriter();
  await store.create(group);
  const record=await store.begin(snapshot);
  for(const u of rows){
    const ready=a.accept('committed_block',block(state,u));
    assert.deepEqual(ready,[u]);
    const committed=await store.commit(record,ready,{sequences:[u.utterance_index]});
    assert.equal(committed.appended.length,1);
    assert.equal((await store.commit(record,ready)).appended.length,0);
  }
  assert.deepEqual(a.accept('state',state),[]);
  await store.commit(record,[],{terminal:state});
  assert.equal(parseGroupBackup(await store.exportBackup()).counts.messages,23);
  const other=await elsewhere(store);
  assert.equal((await other.state(group.groupId)).messages.length,23);
  assert.equal(requestByteLimit(CHAT),65536);
  assert.equal(requestByteLimit(CHAT_V2),2*1024*1024);
  assert.throws(()=>new GroupAssembler({snapshot}).accept('state',{...state,utterances:rows.map(u=>row(ids[0],u.utterance_index))}),/invalid_response/);
  assert.throws(()=>new GroupAssembler({snapshot}).accept('state',{...state,delivery_version:undefined}),/invalid_response/);
});

test('an in-progress prefix keeps its original record pending and all call accounting until final recovery',async()=>{
  const snapshot=snap(),store=new GroupStore({indexedDB:null,isWriter:()=>true});
  await store.claimWriter();await store.create(group);
  const record=await store.begin(snapshot),rows=ids.map(row);
  const usage={provider_calls:2,calls:[{call_index:0,accounting_status:'confirmed'},{call_index:1,accounting_status:'unknown'}]};
  await store.commit(record,rows.slice(0,1),{terminal:{...terminal(snapshot,rows.slice(0,1)),usage,in_progress:true,disposition:'partial'}});
  const pending=(await store.state()).records[0];
  assert.equal(pending.phase,'recovering');assert.deepEqual(pending.usage,usage);
  await store.commit(record,rows,{terminal:terminal(snapshot,rows)});
  const settled=await store.state();
  assert.equal(settled.records.length,1);assert.equal(settled.records[0].requestId,record.requestId);
  assert.equal(settled.records[0].phase,'committed');assert.equal(settled.messages.length,23);
});
test('partial delivery skips a failed priority speaker, preserving relative order and the owner-bound receipts',()=>{
  const snapshot=snap(),rows=[ids[0],ids[2]].map(row),state={...terminal(snapshot,rows),disposition:'partial',in_progress:true};
  const request=state.request_id,owner=ids[0],receipt=i=>({memory:{memory_id:'g:'+request+':'+owner+':'+i,
    segment_id:group.groupId,source_request_id:request,value:'合成见闻 '+i,kind:'shared_scene_event'},proof:'synthetic'});
  state.member_memories={[owner]:Array.from({length:24},(_,i)=>receipt(i))};
  const read=(value)=>{const assembler=new GroupAssembler({snapshot});assembler.accept('state',structuredClone(value));return assembler.terminal;};
  assert.equal(read(state).member_memories[owner].length,24);
  state.member_memories[owner][4]=receipt(5);
  assert.equal(read(state).member_memories[owner].length,23);
  assert.throws(()=>read({...state,utterances:[ids[2],ids[0]].map(row)}),/invalid_response/);
  assert.throws(()=>read({...state,disposition:'complete',in_progress:false}),/invalid_response/);
});

test('stop addresses the original snapshot without credentials and preserves a zero-speaker round across backup',async()=>{
  const store=new GroupStore({indexedDB:null,isWriter:()=>true});
  const events=[];
  const client=new GroupClient({isWriter:()=>true,notice(){},busy:()=>false,clearSingle:async()=>{},capability:()=>({}),withNetwork:fn=>fn()},
    {store,fetcher:async(path,opts)=>{
      const body=JSON.parse(opts.body),chat=body.chat;
      events.push({path,id:chat.request_id,credential:'credential' in chat});
      return new Response(JSON.stringify({...terminal({envelope:{chat}},[]),disposition:'stopped',usage:{provider_calls:0,calls:[]}}));
    }});
  try{
    await client.ready;await store.create(group);
    const snapshot=snap(),record=await store.begin(snapshot);
    await client.stop(record.requestId);
    await client.stop(record.requestId);
    assert.deepEqual(events,[{path:'/public/v2/group/chat/stop',id:record.requestId,credential:false}]);
    const state=await store.state(),r=state.records[0];
    assert.equal(r.phase,'committed');assert.equal(r.stopped,true);assert.equal(r.usage.provider_calls,0);
    assert.equal(state.messages.length,1);
    assert.equal((await store.exportBackup()).rounds[0].phase,'stopped');
    const imported=await (await elsewhere(store)).state(group.groupId);
    const rounds=completeRounds(imported.messages,imported.records);
    assert.equal(rounds[0].status,'stopped');assert.equal(rounds[0].utterances.length,0);
    const v1=chatSnapshot(group,rounds,{...context,v2:false},{blocks});
    assert.deepEqual(v1.envelope.chat.recent_history,[]);
  }finally{client.close();}
});
test('partial and stopped zero-speaker receipts are limited to current delivery rules',()=>{
  const snapshot=snap(),state=terminal(snapshot,[]);
  for(const disposition of ['partial','stopped']){
    const value={...state,disposition,in_progress:true};
    assert.deepEqual(new GroupAssembler({snapshot}).accept('state',value),[]);
    assert.throws(()=>new GroupAssembler({snapshot}).accept('state',{...value,delivery_version:undefined}),/invalid_response/);
  }
  assert.throws(()=>new GroupAssembler({snapshot}).accept('state',state),/invalid_response/);
  assert.throws(()=>new GroupAssembler({snapshot}).accept('state',{...state,disposition:'partial'}),/invalid_response/);
});
test('oversize owner memory payload removes lowest ranked receipts from the fullest lists without editing local copies',()=>{
  const memories=Object.fromEntries(ids.map(id=>[id,Array.from({length:12},(_,i)=>({proof:'x'.repeat(10000),memory:{value:String(i)}}))]));
  const snapshot=chatSnapshot(group,[],{...context,memories},{blocks});
  const lists=Object.values(snapshot.envelope.chat.memories),sizes=lists.map(rows=>rows.length);
  assert.equal(Object.keys(memories).length,22);
  assert.ok(Object.values(memories).every(rows=>rows.length===12));
  assert.ok(Math.max(...sizes)-Math.min(...sizes)<=1&&Math.min(...sizes)>0&&Math.max(...sizes)<12);
  assert.ok(lists.every(rows=>rows.every(({memory},i)=>memory.value===String(i))));
  assert.ok(Buffer.byteLength(JSON.stringify(wire(snapshot,context.credential)))<=requestByteLimit(CHAT_V2));
});
test('gathering and proactive invite all members but never accept a fourth reply; old double replies still load',()=>{
  for(const input of [{trigger:'proactive',mentions:[],blocks:[]},{gathering:{id:uuid(),participants:ids},blocks:[{type:'speech',text:'合成'}]}]){
    const snapshot=snap(input),chat=snapshot.envelope.chat,rows=ids.slice(0,4).map(row);
    if(input.gathering)for(const u of rows){u.content_blocks=[{type:'speech',text:'合成'}];u.performance={expression_state:'neutral',stage_motion:'none'};}
    const result={...terminal(snapshot,rows),communication_channel:chat.communication_channel};
    assert.throws(()=>new GroupAssembler({snapshot}).accept('state',result),/invalid_response/);
    result.utterances=rows.slice(0,3);
    assert.equal(new GroupAssembler({snapshot}).accept('state',result).length,3);
  }
  const snapshot=snap({mentions:[]}),state=terminal(snapshot,[ids[1],ids[1]].map(row));delete state.delivery_version;
  assert.equal(new GroupAssembler({snapshot}).accept('state',state).length,2);
});
