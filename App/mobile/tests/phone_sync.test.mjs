import test from "node:test";
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {runInNewContext} from "node:vm";

const source = readFileSync(new URL("../android/app/src/release/assets/site-sync.js",import.meta.url),"utf8")
  .replaceAll("import.meta.url","entry");
const origin = "https://snow.xiaob.dev";
const url = origin + "/app.178ff6c66ed461f7.js";

function environment(entry = url) {
  const window = new EventTarget(), document = new EventTarget(), hooks = {}, status = [], times = [], timers = new Map();
  let next = 0, now = 100000, tracking = false, pulls = 0, owner = "one", editing = false, module;
  const sent = [];
  const state = {account:{session_id:"first"}, cloud:{}, writerOwned:true, storageAvailable:true};
  const host = {busy:()=>false,editingComposer:()=>editing,
    phoneCursor:(value,id)=>{ if (tracking && id === state.account.session_id) sent.push(value); }};
  document.querySelector = () => null;
  window.SnowNative = {postMessage(){}};
  const navigator = {onLine:true};
  const api = {syncNow:async value => {
    assert.equal(value,host);
    pulls++;
    if (api.fail) throw Error("offline");
    state.cloud = {at:now};
    host.phoneCursor("012345abcdef.1",state.account.session_id);
    return true;
  }};
  runInNewContext(source,{window,document,top:window,location:{origin,pathname:"/"},entry,state,host,navigator,
    setTimeout:(fn,delay)=>{timers.set(++next,{fn,delay});return next;}, clearTimeout:n=>timers.delete(n),
    Date:{now:()=>now},queueMicrotask,CustomEvent,
    phoneEnabled:()=>!!owner && !state.cloud.paused, phoneOwner:()=>owner,featureOn:(name,fn)=>{hooks[name]=fn;},
    loadOptionalModule:async path=>{assert.equal(path,"/ui/cloud.js");return module || api;}});
  window.addEventListener("snow:phone-sync-status",event=>{
    assert.deepEqual(Object.keys(event.detail).sort(),["at","phase"]);
    status.push(event.detail.phase);
    times.push(event.detail.at);
  });
  window.addEventListener("snow:phone-sync",e=>{tracking=e.detail.tracking;});
  const dispatch = (name,detail) => window.dispatchEvent(new CustomEvent("snow:"+name,{detail,cancelable:true}));
  return {window,host,state,document,navigator,api,status,times,sent,hooks,advance:n=>{now+=n;},
    request:reason=>!dispatch("phone-sync-request",{reason}), track:()=>dispatch("phone-sync",{tracking:true}),
    change:()=>{owner="two";state.account.session_id="second";hooks["account-changed"]();},
    account:value=>{owner=value;hooks["account-changed"]();},
    hold:p=>{module=p;},edit:active=>{editing=active;}, pulls:()=>pulls, pending:()=>timers.size,
    run:async()=>{for (const [id,task] of [...timers]) {timers.delete(id);await task.fn();}},
    pause:()=>dispatch("pause"), resume:()=>dispatch("resume")};
}

test("only the two audited app modules supply a compatibility sync listener",()=>{
  for (const entry of [url+"?r",url+"#x",url.replace("/app.","/ui/app."),url.replace("461f7","461f8"),
    origin+"/app.42718b24e5de1fbb.js",
    url.replace(origin,origin+".invalid")]) assert.equal(environment(entry).request("manual"),false);
  const p = environment(origin+"/app.5de4ad2374527506.js");
  assert.equal(p.request("unsupported"),false);
  assert.equal(p.request("manual"),true);
});

test("grant after initial sync replays the confirmed cursor without a second pull",async()=>{
  const p = environment();
  p.host.phoneCursor("012345abcdef.4",p.state.account.session_id);
  p.state.cloud.at=30000;
  p.hooks["account-changed"]();
  assert.equal(p.status.at(-1),"synced");
  p.track(); p.request("permission");
  await Promise.resolve(); await p.run();
  assert.deepEqual(p.sent,["012345abcdef.4"]);
  assert.equal(p.pulls(),0);
  p.change(); p.track(); await Promise.resolve();
  assert.deepEqual(p.sent,["012345abcdef.4"]);
  assert.equal(p.times.at(-1),0);
  p.account("");p.request("permission");await p.run();
  assert.equal(p.status.at(-1),"unavailable");
  assert.equal(p.times.at(-1),0);
});

test("empty, malformed and overflowing cursors still require a successful sync, even after a failed first attempt",async()=>{
  for (const bad of ["","012345abcdef.9223372036854775808","missing.4"]) {
    const p = environment();
    p.host.phoneCursor(bad,p.state.account.session_id);
    p.track();p.request("permission");p.api.fail=true;
    await p.run();assert.equal(p.status.at(-1),"failed");
    p.hooks["account-changed"]();p.api.fail=false;await p.run();
    assert.equal(p.pulls(),2);
    assert.deepEqual(p.sent,["012345abcdef.1"]);
    p.state.cloud.paused=true;p.hooks["cloud-changed"]();
    p.track();await Promise.resolve();assert.equal(p.sent.length,1);
  }
});

test("permission without a cursor joins manual requests, preserves editing and retries on reconnect",async()=>{
  const p = environment();
  p.track(); p.edit(true); p.request("permission"); p.request("manual"); await p.run();
  assert.equal(p.pulls(),0);
  p.pause(); p.edit(false); await p.run(); assert.equal(p.pending(),0);
  p.navigator.onLine = false; p.resume(); p.request("resume"); assert.equal(p.pending(),0);
  p.navigator.onLine = true; p.window.dispatchEvent(new Event("online"));
  p.api.fail=true; await p.run(); assert.equal(p.pulls(),1); assert.equal(p.status.at(-1),"failed");
  p.api.fail=false; await p.run(); assert.equal(p.pulls(),2); assert.deepEqual(p.sent,["012345abcdef.1"]);
  assert.equal(p.status.at(-1),"synced");
  p.request("resume");await p.run();assert.equal(p.pulls(),2);
  p.advance(60001);p.request("resume");await p.run();assert.equal(p.pulls(),3);
});

test("account change during module load abandons the old request, paused local records never join",async()=>{
  const p=environment();
  let release;
  p.hold(new Promise(r=>{release=r;}));
  p.request("manual");const running=p.run();p.change();release(p.api);await running;
  assert.equal(p.pulls(),0);
  p.state.cloud.paused=true;
  p.request("manual");p.request("permission");await p.run();assert.equal(p.pulls(),0);
  assert.equal(p.status.at(-1),"paused");
});
