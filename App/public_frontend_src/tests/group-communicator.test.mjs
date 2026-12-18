import test from 'node:test';
import assert from 'node:assert/strict';
import {newGroup,chatSnapshot,summarySnapshot,completeRounds,GroupAssembler,uuid} from '../../public_frontend/modules/group-protocol.mjs';
import {GroupStore} from '../../public_frontend/modules/group-store.mjs';
import {GroupClient} from '../../public_frontend/modules/group-client.mjs';
import {parseGroupBackup} from '../../public_frontend/modules/group-backup.mjs';
import {unreadMessages,searchGroups,mentionAt} from '../../public_frontend/modules/group-history.mjs';

test('v2 accepts all three signed receipts for every attendee and discards mismatched receipts independently of the paid chat',()=>{
  const members=Array.from({length:22},(_,i)=>(i+1).toString(16).padStart(12,'0'));
  const group=newGroup(members,id=>id),snapshot=chatSnapshot(group,[],context,{blocks:[{type:'message',text:'合成'}]}),d=snapshot.envelope.chat;
  const receipt=(id,i)=>({proof:'synthetic-receipt',memory:{memory_id:'g:'+d.request_id+':'+id+':'+i,source_request_id:d.request_id,
    segment_id:d.group_id,kind:['user_statement','shared_scene_event','assistant_commitment'][i],value:'合成记忆'}});
  const member_memories=Object.fromEntries(members.map(id=>[id,[0,1,2].map(i=>receipt(id,i))]));
  const state={protocol:snapshot.envelope.protocol,request_id:d.request_id,group_id:d.group_id,disposition:'complete',
    communication_channel:'text',utterances:[speaker(members[0],0,'合成')],usage:{provider_calls:1},member_memories};
  const read=value=>{const assembler=new GroupAssembler({snapshot});assembler.accept('state',structuredClone(value));return assembler.terminal;};
  assert.equal(Object.values(read(state).member_memories).flat().length,66);
  const subset=read({...state,member_memories:{outsider:[receipt('outsider',0)],[members[0]]:[null,receipt(members[1],0),receipt(members[0],1)]}});
  assert.deepEqual(Object.keys(subset.member_memories),[members[0]]);assert.equal(subset.member_memories[members[0]].length,1);assert.equal(subset.usage.provider_calls,1);
});
const ids=['000000000001','000000000002','000000000003','000000000004'];
const context={v2:true,provider:'synthetic',model:'unit',credential:'synthetic',state_package:'',local_day_key:'2026-12-02'};
const speaker=(id,i,text)=>({utterance_index:i,character_id:id,content_blocks:[{type:'message',text}],used_document_ids:[]});
async function setup(){
  const store=new GroupStore({indexedDB:null,isWriter:()=>true});await store.claimWriter();
  const group=await store.create(newGroup(ids,id=>id,'synthetic group'));
  return {group,store};
}
test('only character messages after the exact read cursor count; muted groups never count',()=>{
  const messages=[{groupId:'g',seq:1,role:'character'},{groupId:'g',seq:2,role:'user'},{groupId:'h',seq:3,role:'character'},{groupId:'g',seq:4,role:'character'}];
  assert.deepEqual(unreadMessages({groupId:'g',lastReadSeq:1},messages),[messages[3]]);
  assert.deepEqual(unreadMessages({groupId:'g',muted:true},messages),[]);
});
test('mention popup uses the caret position and leaves unrelated text untouched',()=>{
  assert.deepEqual(mentionAt('给 @芙 的礼物',4),{start:2,end:4,query:'芙'});
  assert.equal(mentionAt('name@example.com',10),null);
  assert.equal(mentionAt('打字 @ 芙提雅',8),null);
});
test('v2 prioritizes mentions before the quote and still reads the legacy quote-first delivery',async()=>{
  const {group}=await setup(),input={blocks:[{type:'message',text:'合成'}],mentions:[ids[1],ids[2]],quote:{character_id:ids[0],text:'合成原文'}};
  const snapshot=chatSnapshot(group,[],context,input),d=snapshot.envelope.chat;
  assert.equal(snapshot.envelope.protocol,'public-group-chat-v2');assert.equal(d.mention,ids[1]);assert.deepEqual(d.mentions,ids.slice(1,3));
  assert.deepEqual(chatSnapshot(group,[],context,{...input,mentions:ids.slice(1)}).envelope.chat.mentions,ids.slice(1));
  const result={protocol:snapshot.envelope.protocol,request_id:d.request_id,group_id:group.groupId,disposition:'complete',communication_channel:'text',utterances:ids.slice(0,3).map((id,i)=>speaker(id,i,'合成'))};
  assert.equal(new GroupAssembler({snapshot}).accept('state',result).length,3);
  result.delivery_version=2;result.utterances=[ids[1],ids[2],ids[0]].map((id,i)=>speaker(id,i,'合成'));
  assert.equal(new GroupAssembler({snapshot}).accept('state',result).length,3);
  [result.utterances[1].character_id,result.utterances[2].character_id]=[ids[0],ids[2]];
  assert.throws(()=>new GroupAssembler({snapshot}).accept('state',result),/invalid_response/);
});
test('only a submitted user draft is consumed, and only in its own channel',async()=>{
  for(const trigger of ['continue','proactive','user']){
    const {group,store}=await setup();
    await store.saveDraft(group.groupId,'text',{text:'draft'});
    await store.saveDraft(group.groupId,'in_person',{action:'action'});
    const blocks=trigger==='user'?[{type:'message',text:'draft'}]:[];
    const snapshot=chatSnapshot(group,[],context,{trigger,blocks});
    const record=await store.begin(snapshot);
    const {drafts}= (await store.state()).groups[0];
    assert.equal(drafts.text?.text,trigger==='user'?undefined:'draft');
    assert.equal(drafts.in_person.action,'action');
    assert.deepEqual(record.snapshot,snapshot);
  }
});
test('continue round has no user words, survives backup and projection into follow-up context',async()=>{
  const {group,store}=await setup();
  const snap=chatSnapshot(group,[],context,{blocks:[],trigger:'continue'}),record=await store.begin(snap);
  await store.commit(record,[speaker(ids[0],0,'合成回答')],{terminal:{disposition:'complete',usage:{provider_calls:0}}});
  const state=await store.state(),round=completeRounds(state.messages,state.records)[0];
  assert.equal(round.trigger,'continue');assert.deepEqual(round.user.content_blocks,[]);
  assert.deepEqual(searchGroups(state,'合成').map(r=>r.messageId),[record.requestId+':0']);
  const exported=await store.exportBackup();assert.equal(exported.version,2);
  assert.equal(exported.messages.find(m=>m.role==='user').trigger,'continue');
  assert.throws(()=>chatSnapshot(group,[],context,{blocks:[]}),/invalid_request/);
});
test('favorites bind to group and message, travel with an export, and clearing removes drafts and favorites',async()=>{
  const {group,store}=await setup(),other=await store.create(newGroup(ids.slice(0,2),id=>id,'另一个群'));
  const record=await store.begin(chatSnapshot(group,[],context,{blocks:[{type:'message',text:'合成输入'}]}));
  await store.commit(record,[speaker(ids[1],0,'合成收藏台词')],{terminal:{disposition:'complete',usage:{}}});
  const id=record.requestId+':0';await assert.rejects(store.favorite(other.groupId,id),/invalid_group_history/);
  await store.favorite(group.groupId,id);await store.markRead(group.groupId,2);await store.saveDraft(group.groupId,'text',{text:'合成草稿'});
  const hit=searchGroups(await store.state(),'收藏',{groupId:group.groupId,favorites:true})[0];
  assert.deepEqual([hit.groupId,hit.messageId,hit.characterId],[group.groupId,id,ids[1]]);
  const favorite=(await store.exportBackup()).messages.find(m=>m.favorite);assert.deepEqual([favorite.id,favorite.characterId],[id,ids[1]]);
  await store.clear(group.groupId);const state=await store.state(group.groupId);
  assert.equal(state.messages.length,0);assert.deepEqual(state.groups.find(g=>g.groupId===group.groupId).drafts,{});
});
test('catalog stickers round-trip only whitelisted fields; one assistant sticker per round',async()=>{
  const {group,store}=await setup(),sticker={type:'sticker',asset_id:'synthetic_01',caption:'合成贴纸'};
  const snapshot=chatSnapshot(group,[],context,{blocks:[sticker]}),d=snapshot.envelope.chat,record=await store.begin(snapshot);
  const row={...speaker(ids[0],0,''),content_blocks:[sticker]};
  const result={protocol:snapshot.envelope.protocol,request_id:d.request_id,group_id:group.groupId,disposition:'complete',communication_channel:'text',utterances:[row],usage:{}};
  const utterances=new GroupAssembler(record).accept('state',result);await store.commit(record,utterances,{terminal:result});
  assert.throws(()=>new GroupAssembler(record).accept('state',{...result,utterances:[row,{...row,utterance_index:1}]}),/invalid_response/);
  const backup=await store.exportBackup();assert.deepEqual(backup.messages[1].contentBlocks,[sticker]);
  backup.messages[0].contentBlocks[0].src='https://example.invalid/synthetic';assert.throws(()=>parseGroupBackup(backup),/invalid_group_backup/);
});
test('a historical sticker and an automatic round remain readable after v2 is disabled without altering the v2 snapshot',async()=>{
  const {group,store}=await setup();
  const snapshot=chatSnapshot(group,[],context,{blocks:[],trigger:'continue'}),record=await store.begin(snapshot);
  const sticker={type:'sticker',asset_id:'synthetic_02',caption:'合成'};
  await store.commit(record,[{...speaker(ids[0],0,''),content_blocks:[sticker]}],{terminal:{disposition:'complete',usage:{}}});
  const state=await store.state(),g=state.groups[0],history=completeRounds(state.messages,state.records);
  const next=chatSnapshot(g,history,{...context,v2:false},{blocks:[{type:'message',text:'合成后续'}]});
  assert.equal(next.envelope.protocol,'public-group-chat-v1');
  const projected=next.envelope.chat.recent_history[0];
  assert.equal(projected.trigger,undefined);assert.match(projected.user.content_blocks[0].text,/没有发言/);
  assert.deepEqual(projected.utterances[0].content_blocks,[{type:'message',text:'［贴纸］合成'}]);
  assert.deepEqual(state.records[0].snapshot,snapshot);assert.equal(history[0].utterances[0].content_blocks[0].type,'sticker');
});
test('a failing UI listener and a late transport notification cannot downgrade a confirmed model charge',async()=>{
  const {group,store}=await setup();
  const host={context:()=>context,capability:()=>({protocol:'public-group-chat-v1',summary_protocol:'public-group-summary-v1',enabled:true,versions:[1,2]}),
    isWriter:()=>true,withNetwork:fn=>fn(),busy:()=>false,notice(){}};
  const client=new GroupClient(host,{store,fetcher:async(_url,{body})=>{
    const {chat:d,protocol}=JSON.parse(body);
    const terminal={protocol,request_id:d.request_id,group_id:d.group_id,communication_channel:'text',disposition:'complete',
      usage:{accounting_status:'confirmed',provider_calls:1},utterances:[speaker(ids[0],0,'合成')]};
    return new Response('event: state\n'+'data: '+JSON.stringify(terminal)+'\n\n');
  }});
  await client.ready;client.on(type=>{if(type==='utterance')throw Error('synthetic_render_failure');});
  const result=await client.send(group.groupId,{blocks:[{type:'message',text:'合成输入'}]});
  assert.equal(result.usage.accounting_status,'confirmed');const record=(await store.state()).records[0];
  await store.commit(record,[],{phase:'recovering',errorCode:'network_error'});
  assert.equal((await store.state()).records[0].phase,'committed');client.close();
});
test('full local search excludes a nonmatching keyword, a different group and an unstarred result',async()=>{
  const {group,store}=await setup(),r=await store.begin(chatSnapshot(group,[],context,{blocks:[{type:'message',text:'检索甲'}]}));
  await store.commit(r,[speaker(ids[0],0,'乙')],{terminal:{disposition:'complete',usage:{}}});
  const state=await store.state();assert.equal(searchGroups(state,'不存在').length,0);
  assert.equal(searchGroups(state,'检索甲',{groupId:uuid()}).length,0);
  assert.equal(searchGroups(state,'甲',{favorites:true}).length,0);
  assert.equal(searchGroups(state,'检索甲').length,1);
});
test('summary switches to the active model independently of previous round models',async()=>{
  const {group}=await setup(),input={blocks:[{type:'message',text:'合成'}]};
  const old=chatSnapshot(group,[],context,input),next={...context,model:'other-synthetic'};
  const turns=Array.from({length:11},(_,i)=>({round_id:uuid(),round_seq:i+1,status:'complete'}));
  assert.equal(old.envelope.chat.model,'unit');
  assert.equal(chatSnapshot(group,[],next,input).envelope.chat.model,next.model);
  assert.equal(summarySnapshot(group,turns,[],next).envelope.summary.model,next.model);
});
