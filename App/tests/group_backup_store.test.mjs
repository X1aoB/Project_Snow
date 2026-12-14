import test from 'node:test';
import assert from 'node:assert/strict';
import {GroupStore} from '../public_frontend/modules/group-store.mjs';
import {newGroup,chatSnapshot,completeRounds} from '../public_frontend/modules/group-protocol.mjs';

const ids=['000000000001','000000000002'];
async function fixture(){
  let owned=true;const store=new GroupStore({indexedDB:null,isWriter:()=>owned});await store.ready;await store.claimWriter();
  const group=await store.create(newGroup(ids,id=>id,'Synthetic group'));
  const snapshot=chatSnapshot(group,[],{provider:'synthetic',model:'synthetic',credential:'synthetic-private-credential',local_day_key:'2026-11-16'},
    {blocks:[{type:'message',text:'Synthetic input'}]});
  const record=await store.begin(snapshot);
  await store.commit(record,[{utterance_index:0,character_id:ids[0],content_blocks:[{type:'message',text:'Synthetic reply'}]}],
    {terminal:{disposition:'complete',usage:{provider_calls:1}}});
  return{store,setOwned:value=>owned=value,group,record};
}
function intercept(store,wrap){
  const original=store.transaction;
  store.transaction=function(write,action){return original.call(this,write,t=>action(write?wrap(t):t));};
}

async function empty(){
  let owned=true;const store=new GroupStore({indexedDB:null,isWriter:()=>owned});await store.ready;await store.claimWriter();
  return{store,setOwned:value=>owned=value};
}
const said=state=>state.messages.map(m=>[m.seq,m.id,m.role,m.status,m.contentBlocks[0]?.text]);

test('a file brings a group to another browser once, however often it is read',async()=>{
  const{store,group}=await fixture(),{store:other}=await empty();try{
    const file=JSON.stringify(await store.exportBackup());assert.ok(!file.includes('synthetic-private-credential'));
    assert.deepEqual(await other.restoreBackup(file),{groups:1,messages:2,rounds:1,characters:2});
    const first=await other.state();assert.deepEqual(said(first),said(await store.state()));
    assert.equal(first.groups[0].groupId,group.groupId);assert.equal(first.groups[0].nextSeq,3);
    await other.restoreBackup(file);assert.deepEqual(await other.state(),first);
    const own=await store.state();await store.restoreBackup(file);assert.deepEqual(await store.state(),own);
  }finally{store.close();other.close();}
});

test('a restored round is history: it cannot be fetched again, and a failed one stays incomplete',async()=>{
  const{store}=await fixture(),{store:other}=await empty();try{
    const file=await store.exportBackup();file.rounds[0].phase='failed';assert.equal(file.messages[1].status,'final');
    await other.restoreBackup(file);const state=await other.state(),[record]=state.records;
    assert.deepEqual([record.imported,record.phase,record.importedPhase],[true,'committed','failed']);
    for(const key of ['snapshot','usage'])assert.ok(!record[key]);
    assert.equal(state.messages[1].status,'partial');assert.equal(completeRounds(state.messages,state.records)[0].status,'partial');
    await assert.rejects(other.adopt(record.requestId),/group_backup_imported/);
    assert.equal((await other.exportBackup()).rounds[0].phase,'failed');
  }finally{store.close();other.close();}
});

test('reading a file needs the writing tab, no open round and no unfinished clearing, and refuses nonsense before writing',async()=>{
  const{store}=await fixture(),file=await store.exportBackup();store.close();
  const cases=[[async x=>x.setOwned(false),file,/history_busy/],[async x=>x.store.transaction(true,t=>t.put('group_records',{requestId:crypto.randomUUID(),operation:'chat',phase:'pending'})),file,/group_backup_pending/],
    [async x=>x.store.beginClearAll(),file,/group_backup_pending/],[async()=>{},{...file,rounds:[{...file.rounds[0],snapshot:{}}]},/invalid_group_backup/]];
  for(const [prepare,input,reason] of cases){
    const x=await empty();try{
      await prepare(x);const before=structuredClone(x.store.memory);
      await assert.rejects(x.store.restoreBackup(input),reason);assert.deepEqual(x.store.memory,before);
    }finally{x.store.close();}
  }
});

test('a group that does not fit any more is not left half written',async()=>{
  const{store}=await fixture(),{store:other}=await empty();try{
    const file=await store.exportBackup(),before=await other.state();let writes=0;
    intercept(other,t=>({...t,put:async(...args)=>{if(++writes===2)throw new DOMException('synthetic quota','QuotaExceededError');return t.put(...args);}}));
    await assert.rejects(other.restoreBackup(file),error=>error.name==='QuotaExceededError');assert.equal(writes,2);
    assert.deepEqual(await other.state(),before);
  }finally{store.close();other.close();}
});

test('two devices that talked at the same time end up with the same order',async()=>{
  const{store,group}=await fixture(),{store:other}=await empty();try{
    await other.restoreBackup(await store.exportBackup());
    const talk=async(target,text)=>{const g=(await target.state()).groups[0],r=await target.begin(chatSnapshot(g,[],{provider:'synthetic',model:'synthetic',credential:'synthetic',local_day_key:'2026-11-16'},{blocks:[{type:'message',text}]}));
      await target.commit(r,[{utterance_index:0,character_id:ids[1],content_blocks:[{type:'message',text:'回：'+text}]}],{terminal:{disposition:'complete',usage:{}}});await new Promise(done=>setTimeout(done,5));};
    await talk(store,'这台先说');await talk(other,'那台后说');
    const mine=await store.state(),theirs=await other.state();assert.equal(mine.messages.at(-1).seq,theirs.messages.at(-1).seq);
    await store.applyCloud(group.groupId,{messages:theirs.messages,records:theirs.records});await other.applyCloud(group.groupId,{messages:mine.messages,records:mine.records});
    const result=said(await store.state());assert.deepEqual(result,said(await other.state()));
    assert.deepEqual(result.map(row=>[row[0],row[4]]),[[1,'Synthetic input'],[2,'Synthetic reply'],[3,'这台先说'],[4,'回：这台先说'],[5,'那台后说'],[6,'回：那台后说']]);
  }finally{store.close();other.close();}
});

test('a late writer release also rejects export without returning private or partial output',async()=>{
  for(const boundary of ['messages','final-records']){
    const{store,setOwned}=await fixture();try{
      const before=await store.state(),original=store.transaction;let recordReads=0;
      store.transaction=function(write,action){return original.call(this,write,t=>action({...t,all:async name=>{
        const rows=await t.all(name);if(name==='group_records')recordReads++;
        if(boundary==='messages'?name==='group_messages':name==='group_records'&&recordReads===3)setOwned(false);return rows;
      }}));};
      await assert.rejects(store.exportBackup(),/history_busy/);assert.deepEqual(await store.state(),before);
    }finally{store.close();}
  }
});
