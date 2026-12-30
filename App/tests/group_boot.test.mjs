// Exercise the production inline boot gate without adding a first-screen import.
import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import {readFileSync} from 'node:fs';
const app=readFileSync(new URL('../public_frontend/app.js',import.meta.url),'utf8');
const storage=app.slice(app.indexOf('const storageName ='),app.indexOf('const deviceSetting ='));
const gate=storage + app.slice(app.indexOf('let groupSupportNotice ='),app.indexOf('async function installGroupSupport('));
const caps={protocol:'public-group-chat-v1',summary_protocol:'public-group-summary-v1',enabled:false,gathering_enabled:false};
function setup({factory={databases:async()=>[]},failure=false,marker=false,writer=true}={}){
  const calls={installs:0,closed:0,memory:0,begin:0,finish:0,notices:[]};
  const ctx={accountSpace:null,setTimeout,clearTimeout,activityJournal:null,host:{},indexedDB:factory,groupsRuntime:null,writerOwnershipGeneration:0,historyClearPending:null,state:{writerOwned:writer},renderCharacters(){},
    storeGet:async()=>marker?{pending:true}:null,$:()=>null,
    useMemoryStorage:()=>calls.memory++,showBanner:text=>calls.notices.push(text),
    installGroupSupport:async(config,required)=>{calls.installs++;calls.required=required;if(failure)throw Error('synthetic import/init failure');
      ctx.groupsRuntime={close:()=>calls.closed++,beginClearAll:async()=>calls.begin++,finishClearAll:async()=>calls.finish++};}};
  vm.createContext(ctx);vm.runInContext(gate,ctx);
  return {ctx,calls,run:()=>ctx.ensureGroupSupport(caps),inspect:()=>ctx.inspectLocalGroups()};
}
test('both disabled on a fresh origin never open/create the group DB or install any module',async()=>{
  const x=setup({factory:{databases:async()=>[{name:'project-snow-public',version:4}],open:()=>{throw Error('must not open');}}});
  assert.equal(await x.run(),true);assert.equal(x.calls.installs,0);assert.equal(x.calls.notices.length,0);
});
test('a disabled group gate never opens another account’s default archive',async()=>{
  let opened=false;
  const x=setup({factory:{databases:async()=>[{name:'project-snow-public-groups'}],open(){opened=true;throw Error('other owner');}}});
  x.ctx.accountSpace={name:':'+ 'f'.repeat(32)};
  assert.equal(await x.run(),true);
  assert.equal(opened,false);
  assert.equal(x.calls.installs,0);
});
test('each valid capability independently loads groups; unsupported protocols do not',async()=>{
  for(const key of ['enabled','gathering_enabled']){const x=setup();await x.ctx.ensureGroupSupport({...caps,[key]:true});assert.equal(x.calls.installs,1);}
  const x=setup();await x.ctx.ensureGroupSupport({...caps,protocol:'unknown',enabled:true});assert.equal(x.calls.installs,0);
});

test('disabled groups preserve the single-chat memory warning when IDB itself is blocked',async()=>{
  const x=setup();x.ctx.state.storageAvailable=false;
  x.ctx.inspectLocalGroups=async()=>{throw Error('blocked getter');};
  assert.equal(await x.run(),true);assert.equal(x.calls.installs,0);assert.equal(x.calls.notices.length,0);
  const pending=setup({marker:true});pending.ctx.state.storageAvailable=false;
  pending.ctx.inspectLocalGroups=async()=>{throw Error('blocked getter');};
  assert.equal(await pending.run(),false);assert.equal(pending.calls.memory,1);
  assert.match(pending.calls.notices[0],/旧记录先不显示/);
});
test('existing records and interrupted group clear recover even with flags disabled',async()=>{
  for(const local of [{exists:true,pending:false},{exists:false,pending:true}]){
    const x=setup();x.ctx.inspectLocalGroups=async()=>local;assert.equal(await x.run(),true);assert.equal(x.calls.installs,1);assert.equal(x.calls.required,true);
  }
});
test('module/init failure is contained and local data is preserved',async()=>{
  const x=setup({failure:true});assert.equal(await x.ctx.ensureGroupSupport({...caps,enabled:true}),false);
  assert.equal(x.calls.memory,0);assert.match(x.calls.notices[0],/单聊可以继续/);
});
test('storage inspection failure does not reject the application boot',async()=>{
  const x=setup({factory:{databases:async()=>{throw Error('synthetic IDB failure');}}});
  assert.equal(await x.run(),false);assert.equal(x.calls.installs,0);assert.equal(x.calls.notices.length,1);
});
test('hung database enumeration times out without creating a DB or importing groups',async()=>{
  let opens=0,next=0;const timers=new Map();
  const x=setup({factory:{databases:()=>new Promise(()=>{}),open:()=>opens++}});
  x.ctx.setTimeout=callback=>{timers.set(++next,callback);return next;};
  x.ctx.clearTimeout=handle=>timers.delete(handle);
  const result=x.run();await new Promise(setImmediate);
  assert.equal(timers.size,1);[...timers.values()][0]();
  assert.equal(await result,false);assert.equal(timers.size,0);
  assert.equal(opens,0);assert.equal(x.calls.installs,0);assert.equal(x.calls.memory,0);
  assert.match(x.calls.notices[0],/单聊可以继续/);
});
test('successful database enumeration clears its deadline',async()=>{
  let created=0,cleared=0;
  const x=setup();x.ctx.setTimeout=()=>++created;x.ctx.clearTimeout=()=>cleared++;
  assert.equal(await x.run(),true);assert.equal(created,1);assert.equal(cleared,1);
});
test('pending clear plus import failure or no writer cannot reveal old local history',async()=>{
  for(const options of [{failure:true},{writer:false}]){
    const x=setup(options);x.ctx.inspectLocalGroups=async()=>({exists:true,pending:true});
    assert.equal(await x.run(),false);assert.equal(x.calls.memory,1);assert.match(x.calls.notices[0],/旧记录先不显示/);
  }
});
test('main DB clear intent survives failure before group clearPending was written',async()=>{
  const x=setup({marker:true});assert.equal(await x.run(),true);assert.equal(x.calls.begin,1);assert.equal(x.calls.finish,1);
  const failed=setup({marker:true,factory:{databases:async()=>{throw Error('unavailable');}}});
  assert.equal(await failed.run(),false);assert.equal(failed.calls.memory,1);
});
test('rechecking an already installed runtime completes a pending group-only clear',async()=>{
  const x=setup();await x.ctx.ensureGroupSupport({...caps,enabled:true});
  x.ctx.inspectLocalGroups=async()=>({exists:true,pending:true});
  assert.equal(await x.ctx.ensureGroupSupport(caps,{recheck:true}),true);
  assert.equal(x.calls.installs,1);assert.equal(x.calls.begin,0);assert.equal(x.calls.finish,1);
});
test('group writer failure cannot block single-chat draft persistence or lock release',async()=>{
  const x=setup();const order=[];
  x.ctx.groupsRuntime={writerChanged:async()=>{throw Error('synthetic optional failure');},close:()=>x.calls.closed++};
  Object.assign(x.ctx,{cancelBackgroundSummaries:()=>order.push('cancel'),saveDraftNow:async()=>order.push('draft'),
    dbPutThread:async()=>order.push('thread'),navigator:{locks:{request(){}}},window:{clearInterval(){}},
    updateComposerAvailability(){},$:id=>id==='tab-session-banner'?{hidden:true}:null});
  Object.assign(x.ctx.state,{chatRequestByCharacter:new Map(),threads:new Map([['synthetic',{}]]),historyEpoch:0,
    writerRelease:()=>order.push('release'),writerChannel:{postMessage:()=>order.push('broadcast')}});
  vm.runInContext('let writerReleasePending=null;'+app.slice(app.indexOf('function releaseWriter()'),app.indexOf('async function refreshStoredHistory()')),x.ctx);
  const one=x.ctx.releaseWriter(),two=x.ctx.releaseWriter();assert.equal(one,two);await one;
  assert.deepEqual(order,['cancel','draft','thread','release','broadcast']);
  assert.equal(x.ctx.state.writerOwned,false);assert.equal(x.calls.closed,1);assert.equal(x.calls.memory,0);
});
test('acquiring the main writer survives a failed group hook but preserves clear recovery',async()=>{
  for(const marker of [false,true]){
    const x=setup({marker});x.ctx.groupsRuntime={writerChanged:async()=>{throw Error('synthetic quota failure');},close(){}};
    Object.assign(x.ctx,{openDB:async()=>null,updateComposerAvailability(){},$:id=>id==='tab-session-banner'?{hidden:true}:null});
    vm.runInContext(app.slice(app.indexOf('async function acquireWriter('),app.indexOf('function releaseWriter()')),x.ctx);
    assert.equal(await x.ctx.acquireWriter(),true);assert.equal(x.ctx.state.writerOwned,true);
    assert.equal(x.calls.memory,Number(marker));assert.equal(x.ctx.groupsRuntime,null);
  }
});
test('history refresh rechecks pending clear before reading old single-chat records',async()=>{
  const x=setup({marker:true,writer:false});const reads=[];
  x.ctx.activityJournal={ensureBook:async host=>{
    assert.equal(host,x.ctx.host);reads.push('notebook');
  }};
  x.ctx.groupsRuntime={close(){}};
  Object.assign(x.ctx.state,{historyEpoch:0,threads:new Map(),persistedMessages:new Map(),memoryStores:{},dialogueByCharacter:new Map(),characters:[]});
  Object.assign(x.ctx,{migrateBrowserState:async()=>reads.push(x.calls.memory),loadCharacters:async()=>{},selectCharacter:async()=>{},reloadingHistory:null,wantedCharacter:'',restoreDraft(){},renderAll(){},featureEmit(){}});
  vm.runInContext(app.slice(app.indexOf('async function refreshStoredHistory()'),app.indexOf('function broadcastHistoryChange()')),x.ctx);
  await x.ctx.refreshStoredHistory();assert.deepEqual(reads,[1,'notebook']);assert.equal(x.ctx.groupsRuntime,null);
});
test('optional group refresh failure does not report a completed single-chat refresh as failed',async()=>{
  const x=setup();let singleRefresh=0;
  x.ctx.groupsRuntime={refresh:async()=>{throw Error('synthetic closed connection');},close(){}};
  Object.assign(x.ctx.state,{historyEpoch:0,threads:new Map(),persistedMessages:new Map(),memoryStores:{},dialogueByCharacter:new Map(),characters:[]});
  Object.assign(x.ctx,{migrateBrowserState:async()=>singleRefresh++,loadCharacters:async()=>{},selectCharacter:async()=>{},reloadingHistory:null,wantedCharacter:'',restoreDraft(){},renderAll(){},featureEmit(){}});
  vm.runInContext(app.slice(app.indexOf('async function refreshStoredHistory()'),app.indexOf('function broadcastHistoryChange()')),x.ctx);
  await x.ctx.refreshStoredHistory();assert.equal(singleRefresh,1);assert.equal(x.ctx.groupsRuntime,null);
  assert.equal(x.calls.memory,0);assert.match(x.calls.notices[0],/单聊可以继续/);
});
test('a failed optional notebook read cannot block chat history or bind the previous owner',async()=>{
  const x=setup();let loaded=0;
  Object.assign(x.ctx.state,{historyEpoch:0,threads:new Map(),persistedMessages:new Map(),memoryStores:{},dialogueByCharacter:new Map(),characters:[]});
  Object.assign(x.ctx,{activityJournal:{ensureBook:async()=>{throw Error('synthetic read failure');}},
    migrateBrowserState:async()=>{},loadCharacters:async()=>loaded++,selectCharacter:async()=>{},reloadingHistory:null,wantedCharacter:'',restoreDraft(){},renderAll(){},featureEmit(){}});
  vm.runInContext(app.slice(app.indexOf('async function refreshStoredHistory()'),app.indexOf('function broadcastHistoryChange()')),x.ctx);
  await x.ctx.refreshStoredHistory();assert.equal(loaded,1);assert.match(x.calls.notices[0],/仍可继续聊天/);
});
test('old browsers abort onupgradeneeded and close a late probe result',async()=>{
  let aborted=0,closed=0;
  const x=setup({factory:{open(){const request={transaction:{abort:()=>aborted++},result:{close:()=>closed++}};
    queueMicrotask(()=>{request.onupgradeneeded();request.onsuccess();});return request;}}});
  assert.equal((await x.inspect()).exists,false);assert.equal(aborted,1);assert.equal(closed,1);
});
test('existing empty group DB is inspected readonly and closed without importing',async()=>{
  let closed=0;const tx={objectStore(name){return{count(){const r={result:0};queueMicrotask(()=>r.onsuccess());return r;},
    get(){assert.equal(name,'group_meta');const r={result:{clearPending:false}};queueMicrotask(()=>r.onsuccess());return r;}};}};
  const x=setup({factory:{databases:async()=>[{name:'project-snow-public-groups'}],open(){const r={result:{close:()=>closed++,transaction(names,mode){
    assert.deepEqual(Array.from(names),['groups','group_messages','group_records','group_meta']);assert.equal(mode,'readonly');
    setTimeout(()=>tx.oncomplete(),0);return tx;}}};queueMicrotask(()=>r.onsuccess());return r;}}});
  assert.equal(await x.run(),true);assert.equal(closed,1);assert.equal(x.calls.installs,0);
});
test('boot overlaps wardrobe loading with group recovery and awaits both before displaying history', async () => {
  const boot = app.slice(app.indexOf('async function boot()'));
  const start = boot.indexOf('await startTabCoordination()');
  const end = boot.indexOf('$("me-avatar")', start);
  assert.ok(start >= 0 && end > start);
  const config = { group_chat: caps };
  const events = [];
  const gate = Promise.withResolvers();
  const clothing = Promise.withResolvers();
  const mailbox = Promise.withResolvers();
  const context = {
    letterCode: mailbox.promise, delay: () => new Promise(() => {}),
    config, isPreview: () => false,
    startTabCoordination: async () => {}, openDB: async () => {},
    loadClothing(value) {
      assert.equal(value, config);
      events.push('wardrobe');
      return clothing.promise;
    },
    ensureGroupSupport(value) {
      assert.equal(value, caps);
      events.push('gate');
      return gate.promise;
    },
    migrateBrowserState: async () => { events.push('migrate'); },
    pruneExpiredMessages: async () => {},
    async loadConfig(value, pending) {
      assert.equal(value, config);
      assert.equal(pending, clothing.promise);
      events.push('configure');
      await pending;
      events.push('ready');
    }
  };
  const run = vm.runInNewContext('(async () => {' + boot.slice(start, end) + '})()', context);
  const finished = run.then(() => events.push('display'));
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(events, ['wardrobe', 'gate']);
  gate.resolve(true);
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(events, ['wardrobe', 'gate', 'migrate', 'configure']);
  clothing.resolve(null);
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(events, ['wardrobe', 'gate', 'migrate', 'configure', 'ready']);
  mailbox.resolve(null);
  await finished;
  assert.deepEqual(events, ['wardrobe', 'gate', 'migrate', 'configure', 'ready', 'display']);
});
test('all-history deletion retries group recovery and persists the marker before clearing', () => {
  const start = app.indexOf('async function performClearAllHistory(');
  const end = app.indexOf('\n}', start);
  assert.ok(start >= 0 && end > start);
  const clear = app.slice(start, end);
  const recovery = clear.indexOf('if (!await ensureGroupSupport()) throw');
  const marker = clear.indexOf('key: "groups_clear_pending"');
  const begin = clear.indexOf('await groupsRuntime?.beginClearAll()');
  const single = clear.indexOf('await clearSingleHistorySafely(');
  assert.ok(recovery >= 0 && recovery < marker && marker < begin && begin < single);
});
