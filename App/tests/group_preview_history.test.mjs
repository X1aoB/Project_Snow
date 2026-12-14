import test from 'node:test';
import assert from 'node:assert/strict';
import {GroupClient} from '../public_frontend/modules/group-client.mjs';
import {GroupStore} from '../public_frontend/modules/group-store.mjs';
import {chatSnapshot, completeRounds, newGroup} from '../public_frontend/modules/group-protocol.mjs';
import {eligibleGroup} from '../public_frontend/modules/group-proactive.mjs';

const members=['000000000001','000000000002'];
const ctx={provider:'mock',model:'fixture',credential:'not-a-secret',v2:true,natural:true,local_day_key:'2026-12-14'};
const turn=group=>chatSnapshot(group,[],ctx,{blocks:[{type:'message',text:'合成用例'}]});
const answer=(who,index)=>({character_id:who,utterance_index:index,content_blocks:[{type:'message',text:'回复 '+index}]});
const final={terminal:{disposition:'complete',usage:{provider_calls:2}}};

async function setup() {
  const host={isWriter:()=>true};
  const store=new GroupStore({indexedDB:null,isWriter:host.isWriter});
  const client=new GroupClient(host,{store});
  await client.ready;
  const create=title=>store.create(newGroup(members,id=>id,title));
  const a=await create('当前'),b=await create('另一群');
  const other=await store.begin(turn(b));
  await store.commit(other,[answer(members[0],0)],final);
  await client.refresh();
  const record=await store.begin(turn(a));
  return {store,client,a,b,record};
}

test('scoped reads preserve other groups and previously committed speaker order',async()=>{
  const {store,client,record,a,b}=await setup();
  await store.commit(record,[answer(members[1],0),answer(members[0],1)],final);
  const view=await client.refresh(record),all=await store.state();
  for(const id of [a.groupId,b.groupId]){
    const project=s=>completeRounds(s.messages.filter(m=>m.groupId===id).reverse(),s.records.filter(r=>r.groupId===id));
    assert.deepEqual(project(view),project(all));
    assert.equal(project(view).length,1);
  }
  assert.equal(client.unresolved,false);
  assert.equal(view.messages.length,5);
  client.close();
});

test('a different history epoch or writer invalidates the view used by the active round',async()=>{
  const {store,client,record,b}=await setup();
  await store.beginClearAll();
  let state=await client.refresh(record);
  assert.deepEqual([state.groups,state.records,state.messages],[[],[],[]]);
  await store.finishClearAll(async()=>{});
  await client.writerChanged(false);
  await client.writerChanged(true);
  state=await client.refresh(record);
  assert.ok(!state.groups.some(group=>group.groupId===b.groupId)&&!state.messages.length);
  await assert.rejects(store.commit(record,[answer(members[1],0)],final),/history_busy/);
  client.close();
});

test('one active request blocks other groups, archived gatherings cannot open proactive rounds',async()=>{
  const {store,client,record,b}=await setup();
  const other=(await store.state()).groups.find(g=>g.groupId===b.groupId);
  await assert.rejects(store.begin(turn(other)),/subject_generation_busy/);
  await store.commit(record,[],{terminal:{disposition:'partial',in_progress:true}});
  await assert.rejects(store.begin(turn(other)),/subject_generation_busy/);
  const now=Date.now()+3*3600*1000;
  assert.equal(eligibleGroup([{...other,createdFromGathering:true}],null,now,'2026-12-14'),null);
  assert.equal(eligibleGroup([other],null,now,'2026-12-14').groupId,b.groupId);
  client.close();
});
