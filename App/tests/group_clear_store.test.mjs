import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import {readFileSync} from 'node:fs';
import {GroupStore} from '../public_frontend/modules/group-store.mjs';
import {newGroup,chatSnapshot} from '../public_frontend/modules/group-protocol.mjs';

const app=readFileSync(new URL('../public_frontend/app.js',import.meta.url),'utf8');
const clearSource=app.slice(app.indexOf('function historyScope()'),app.indexOf('async function confirmHistoryClear('))
  +app.slice(app.indexOf('async function deleteCharacterHistory('),app.indexOf('async function exportHistory()'));
const ids=['000000000001','000000000002','000000000003'];
const deferred=()=>{let resolve;const promise=new Promise(r=>resolve=r);return{promise,resolve};};

// Transactional main-DB substitute: writes are isolated until completion and an
// aborted writer check cannot clear/replace any committed rows or lease.
class MainDatabase {
  constructor(){this.data={threads:new Map(),messages:new Map(),app_state:new Map()};this.transactions=0;}
  transaction(names,mode){
    assert.deepEqual(Array.from(names),['threads','messages','app_state']);assert.equal(mode,'readwrite');this.transactions++;
    const data=structuredClone(this.data);let pending=0,finished=false,queued=false;
    const settle=()=>{if(queued)return;queued=true;queueMicrotask(()=>{queued=false;if(finished||pending)return;finished=true;this.data=data;tx.oncomplete?.();});};
    const tx={error:null,abort(){if(finished)return;finished=true;queueMicrotask(()=>tx.onabort?.());},
      objectStore:name=>({clear(){data[name].clear();},put(value){data[name].set(value.key,structuredClone(value));},
        // IndexedDB resolves reads in request order, before a later clear.
        get(key){const request={},value=structuredClone(data[name].get(key));pending++;queueMicrotask(()=>{if(finished)return;request.result=value;request.onsuccess?.();pending--;settle();});return request;}})};
    settle();return tx;
  }
}
function mainHost({db=new MainDatabase(),locks=true,open=async()=>db,writer='synthetic-a'}={}){
  const ctx={host:{},state:{writerOwned:true,writerId:writer,storageAvailable:true,historyEpoch:0},writerOwnershipGeneration:1,historyClearPending:null,writerReleasePending:null,
    navigator:{locks:locks?{request(){}}:null},openDB:open,updateComposerAvailability(){},Date,Promise,Map,Error};
  vm.createContext(ctx);vm.runInContext(clearSource,ctx);return{ctx,db};
}
async function stores(){
  let owner='a';const a=new GroupStore({indexedDB:null,isWriter:()=>owner==='a'}),b=new GroupStore({indexedDB:null,isWriter:()=>owner==='b'});
  await Promise.all([a.ready,b.ready]);let shared=a.memory,queue=Promise.resolve();const original=GroupStore.prototype.transaction;
  for(const store of [a,b])store.transaction=function(write,action){
    const promise=queue.then(async()=>{this.memory=shared;try{return await original.call(this,write,action);}finally{shared=this.memory;}});
    queue=promise.catch(()=>{});return promise;
  };
  await a.claimWriter();return{a,b,takeover:async()=>{owner='b';a.releaseWriter();await b.claimWriter();}};
}

test('title-only and unchanged saves retain in-flight replies; actual roster edits fence them',async()=>{
  for(const change of ['title','unchanged','members']){
    const store=new GroupStore({indexedDB:null,isWriter:()=>true});await store.ready;await store.claimWriter();
    try{
      const g=await store.create(newGroup(ids.slice(0,2),id=>id,'Before'));
      const record=await store.begin(chatSnapshot(g,[],{provider:'synthetic',model:'synthetic',credential:'synthetic',local_day_key:'2026-11-16'},
        {blocks:[{type:'message',text:'Synthetic request'}]}));
      await store.edit(g.groupId,change==='members'?ids.slice(1):g.members,change==='title'?'After':g.title);
      const u={utterance_index:0,character_id:ids[0],content_blocks:[{type:'message',text:'Synthetic reply'}]};
      const result=await store.commit(record,[u],{terminal:{disposition:'complete',usage:{provider_calls:1}}});
      const state=await store.state();assert.equal(result.applied,change!=='members');
      assert.equal(state.groups[0].membershipRevision,Number(change==='members'));
      assert.equal(state.messages.filter(m=>m.role==='character').length,Number(change!=='members'));
      assert.equal(state.records[0].usage.provider_calls,1);
    }finally{store.close();}
  }
});

test('same clear token shares one completion and keeps pending durable on failure',async()=>{
  const{a,b}=await stores();try{
    await a.beginClearAll();const entered=deferred(),finish=deferred();let calls=0;
    const callback=async guard=>{calls++;entered.resolve();await finish.promise;await guard();};
    const first=a.finishClearAll(callback);await entered.promise;const second=a.finishClearAll(callback);
    await new Promise(setImmediate);assert.equal(calls,1);assert.equal((await a.state()).meta.clearPending,true);
    finish.resolve();await Promise.all([first,second]);assert.equal(calls,1);assert.equal((await a.state()).meta.clearPending,false);
    await a.beginClearAll();await assert.rejects(a.finishClearAll(async()=>{throw Error('synthetic_storage_failure');}),/synthetic_storage_failure/);
    assert.equal((await a.state()).meta.clearPending,true);
  }finally{a.close();b.close();}
});

test('late cross-database clear cannot erase the new writer records after takeover',async()=>{
  for(const locks of [true,false]){
    const{a,b,takeover}=await stores(),db=new MainDatabase(),entered=deferred(),resume=deferred();
    db.data.app_state.set('writer_lease',{key:'writer_lease',owner:'synthetic-a',expiresAt:Date.now()+15000});
    const old=mainHost({db,locks,open:()=>{entered.resolve();return resume.promise;}});
    const current=mainHost({db,locks,writer:'synthetic-b'});
    try{
      await a.beginClearAll();
      const stale=a.finishClearAll(guard=>old.ctx.clearSingleHistorySafely(guard));
      const rejection=assert.rejects(stale,/history_busy/);await entered.promise;
      old.ctx.writerOwnershipGeneration++;old.ctx.state.writerOwned=false;await takeover();
      db.data.app_state.set('writer_lease',{key:'writer_lease',owner:'synthetic-b',expiresAt:Date.now()+15000});
      await b.finishClearAll(guard=>current.ctx.clearSingleHistorySafely(guard));
      db.data.threads.set('new-record',{synthetic:true});
      const before=structuredClone(db.data);resume.resolve(db);await rejection;
      assert.deepEqual(db.data,before);assert.equal((await b.state()).meta.clearPending,false);
    }finally{a.close();b.close();}
  }
});

test('same-tab release and reacquisition cannot revive a main clear callback',async()=>{
  const db=new MainDatabase(),entered=deferred(),resume=deferred();db.data.threads.set('new-record',1);
  const{ctx}=mainHost({db,open:()=>{entered.resolve();return resume.promise;}});
  const stale=ctx.clearSingleHistorySafely();const rejection=assert.rejects(stale,/history_busy/);await entered.promise;
  ctx.writerOwnershipGeneration+=2;resume.resolve(db);await rejection;
  assert.equal(db.transactions,0);assert.equal(db.data.threads.get('new-record'),1);
});

test('main clear rechecks the fixed group token after delayed database open',async()=>{
  const{a,b,takeover}=await stores(),db=new MainDatabase(),entered=deferred(),resume=deferred();
  const old=mainHost({db,open:()=>{entered.resolve();return resume.promise;}});
  try{
    await a.beginClearAll();const stale=a.finishClearAll(guard=>old.ctx.clearSingleHistorySafely(guard));
    const rejection=assert.rejects(stale,/history_busy/);await entered.promise;
    // Even a stale local writer flag cannot bypass the durable group fence.
    await takeover();await b.finishClearAll(async()=>{});db.data.threads.set('new-record',1);
    resume.resolve(db);await rejection;assert.equal(db.transactions,0);assert.equal(db.data.threads.get('new-record'),1);
  }finally{a.close();b.close();}
});

test('main transaction rejects a replaced or expired lease and preserves a valid lease',async()=>{
  for(const lease of [{owner:'synthetic-b',expiresAt:Date.now()+15000},{owner:'synthetic-a',expiresAt:0},{owner:'synthetic-a',expiresAt:Date.now()+15000}]){
    const db=new MainDatabase();db.data.threads.set('new-record',1);db.data.app_state.set('writer_lease',{key:'writer_lease',...lease});
    const{ctx}=mainHost({db,locks:false});const before=structuredClone(db.data);
    if(lease.owner!=='synthetic-a'||lease.expiresAt===0){await assert.rejects(ctx.clearSingleHistorySafely(),/history_busy/);assert.deepEqual(db.data,before);}
    else{await ctx.clearSingleHistorySafely();assert.equal(db.data.threads.size,0);assert.equal(db.data.app_state.get('writer_lease').owner,'synthetic-a');}
  }
});

test('missing persistent main database never acknowledges a cross-database clear',async()=>{
  const{a,b}=await stores();const{ctx}=mainHost({open:async()=>null});try{
    await a.beginClearAll();await assert.rejects(a.finishClearAll(guard=>ctx.clearSingleHistorySafely(guard,{requirePersistent:true})),/history_storage_required/);
    assert.equal((await a.state()).meta.clearPending,true);
  }finally{a.close();b.close();}
});

test('clearing history retains only a valid account delivery cursor, never the letter or extra fields',async()=>{
  const key='account_letter_cursor_v1';
  for(const after of [9,0,-1,1.5,'9',Number.MAX_SAFE_INTEGER+1]){
    const {ctx,db}=mainHost();
    db.data.messages.set('synthetic',1);
    db.data.app_state.set(key,{key,after,unexpected:'fixture'});
    db.data.app_state.set('other',1);
    await ctx.clearSingleHistorySafely();
    assert.equal(db.data.messages.size,0);
    assert.deepEqual([...db.data.app_state],after===9?[[key,{key,after:9}]]:[]);
  }
});

test('account inbox clear is awaited once and a failed or stale result cannot acknowledge local deletion',async()=>{
  for(const outcome of ['failure','writer','session','owner','epoch']){
    const {ctx,db}=mainHost(),waiting=deferred(),requests=[];
    let acknowledged=0;
    db.data.threads.set('untouched',1);
    ctx.state.account={session_id:'session',records:{enabled:true,owner_tag:'owner'}};
    ctx.host.background={async clear(scope){
      requests.push({...scope});
      await waiting.promise;
      if(outcome==='failure')throw Error('synthetic_inbox_error');
    }};
    Object.assign(ctx,{externalRequestBusy:()=>false,ensureGroupSupport:async()=>true,groupsRuntime:null,
      readReceipt:()=>()=>{acknowledged++;}});
    const first=ctx.clearAllHistory();
    const rejection=assert.rejects(first,outcome==='failure'?/synthetic_inbox_error/:/history_busy/);
    await new Promise(setImmediate);
    assert.equal(ctx.clearAllHistory(),first);
    assert.deepEqual(requests,[{session:'session',owner:'owner'}]);
    assert.equal(db.transactions,0);
    if(outcome==='writer')ctx.writerOwnershipGeneration++;
    if(outcome==='session')ctx.state.account.session_id='next-session';
    if(outcome==='owner')ctx.state.account.records.owner_tag='next-owner';
    if(outcome==='epoch')ctx.state.historyEpoch++;
    waiting.resolve();await rejection;
    assert.equal(ctx.historyClearPending,null);
    assert.equal(db.transactions,0);
    assert.equal(acknowledged,0);
    assert.equal(db.data.threads.get('untouched'),1);
  }
});

test('both deletion paths recheck the original writer and sync scope after reading the account cursor',async()=>{
  const {accountLetters}=await import('../public_frontend/modules/background-letters.mjs');
  for(const target of ['all','thread'])for(const change of ['writer','paused','timeline','current']){
    const {ctx,db}=mainHost(),cursor=deferred(),reads=[],requests=[];
    const session='12345678-1234-4567-8123-123456789012';
    ctx.state.account={signed_in:true,session_id:session,records:{enabled:true,owner_tag:'owner'}};
    ctx.state.config={accounts:{enabled:true},proactive_messages:{letters:{background:{notice_version:'background-letter-cost-1'}}}};
    Object.assign(ctx,{externalRequestBusy:()=>false,globalRequestBusy:()=>false,groupsRuntime:null,
      ensureGroupSupport:async()=>true,readReceipt:()=>()=>assert.fail('premature acknowledgement')});
    Object.assign(ctx.host,{state:ctx.state,emit(){},
      storeGet:(...args)=>{reads.push(args);return cursor.promise;},
      v2(path,options){
        requests.push([path,options.method,options.headers['X-Snow-Record-Session'],JSON.parse(options.body)]);
        throw Error('synthetic_service_failure');
      }});
    ctx.host.background=accountLetters(ctx.host,{owner:()=>'owner',bridge(){}});
    const clear=target==='all'?ctx.clearAllHistory():ctx.deleteCharacterHistory(ids[0],ctx.historyScope());
    const rejected=assert.rejects(clear,change==='current'?/synthetic_service_failure/:/history_busy/);
    await new Promise(setImmediate);
    assert.deepEqual(reads,[['app_state','account_letter_cursor_v1']]);
    if(change==='writer')ctx.writerOwnershipGeneration+=2;
    if(change==='paused')ctx.state.cloud={paused:true};
    if(change==='timeline')ctx.state.account.records.timeline='abc012ef3456';
    if(target==='thread')await assert.rejects(ctx.clearAllHistory(),/history_busy/);
    cursor.resolve({after:7});await rejected;
    const payload={through:7,scope:target,...(target==='thread'?{character_id:ids[0]}:{})};
    assert.deepEqual(requests,change==='current'?[['/letters/inbox/clear','POST',session,payload]]:[]);
    assert.equal(db.transactions,0);
  }
});

test('leaving this device never deletes the account inbox or sends a read receipt',async()=>{
  const {ctx,db}=mainHost();
  ctx.state.account={session_id:'session',records:{enabled:true,owner_tag:'owner'}};
  ctx.host.background={clear:()=>assert.fail('account deletion during a local clear')};
  Object.assign(ctx,{externalRequestBusy:()=>false,ensureGroupSupport:async()=>true,
    readReceipt:()=>assert.fail('read receipt during a local clear'),
    groupsRuntime:{beginClearAll:async()=>{throw Error('synthetic_group_stop');}}});
  await assert.rejects(ctx.clearAllHistory({local:true}),/synthetic_group_stop/);
  assert.equal(db.data.app_state.get('groups_clear_pending').pending,true);
});

test('a clear is local while sync is paused, even with a signed-in account',()=>{
  const {ctx}=mainHost();
  assert.deepEqual({...ctx.historyScope()},{session:'',owner:''});
  ctx.state.account={session_id:'first',records:{enabled:true,owner_tag:'account'}};
  ctx.state.cloud={paused:true};
  assert.deepEqual({...ctx.historyScope()},{session:'first',owner:''});
  ctx.state.cloud.paused=false;
  assert.deepEqual({...ctx.historyScope()},{session:'first',owner:'account'});
  ctx.state.account.records.enabled=false;
  assert.deepEqual({...ctx.historyScope()},{session:'first',owner:''});
});

test('whole-history clear deduplicates clicks and rejects ownership lost during optional boot',async()=>{
  const db=new MainDatabase(),waiting=deferred();db.data.threads.set('new-record',1);const{ctx}=mainHost({db});
  const prepared=[];let acknowledged=0;
  ctx.state.account={session_id:'session',records:{enabled:true,owner_tag:'owner'}};
  ctx.host.background={clear:()=>assert.fail('a stale writer cannot start an account inbox clear')};
  Object.assign(ctx,{externalRequestBusy:()=>false,ensureGroupSupport:()=>waiting.promise,groupsRuntime:null,
    readReceipt:(...args)=>{prepared.push(args);return ()=>{acknowledged++;};}});
  const first=ctx.clearAllHistory(),second=ctx.clearAllHistory();assert.equal(first,second);const rejection=assert.rejects(first,/history_busy/);
  ctx.writerOwnershipGeneration++;waiting.resolve(true);await rejection;
  assert.deepEqual(prepared,[['all']]);assert.equal(acknowledged,0);
  assert.equal(db.transactions,0);assert.equal(db.data.threads.get('new-record'),1);
});

test('handoff waits for the explicit clear draft reset and still deduplicates releases',async()=>{
  const{ctx}=mainHost();const finish=deferred(),order=[];let oldDraft=true;
  ctx.historyClearPending=finish.promise.then(()=>{oldDraft=false;order.push('clear');});
  Object.assign(ctx,{changeGroupWriter:async()=>{},cancelBackgroundSummaries:()=>{},
    saveDraftNow:async()=>{assert.equal(oldDraft,false);order.push('draft');},dbPutThread:async()=>{},
    window:{clearInterval(){}},$:()=>({hidden:true})});
  Object.assign(ctx.state,{chatRequestByCharacter:new Map(),threads:new Map(),historyEpoch:0,
    writerRelease:()=>order.push('release'),writerChannel:{postMessage:()=>order.push('broadcast')}});
  vm.runInContext(app.slice(app.indexOf('function releaseWriter()'),app.indexOf('async function refreshStoredHistory()')),ctx);
  const one=ctx.releaseWriter(),two=ctx.releaseWriter();assert.equal(one,two);
  await new Promise(setImmediate);assert.deepEqual(order,[]);assert.equal(ctx.state.writerOwned,true);
  finish.resolve();await one;assert.deepEqual(order,['clear','draft','release','broadcast']);assert.equal(ctx.state.writerOwned,false);
});
