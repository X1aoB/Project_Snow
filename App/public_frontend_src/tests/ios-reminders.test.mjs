import { test } from "node:test";
import assert from "node:assert/strict";
import { setImmediate as tick } from "node:timers/promises";
import { installPhoneInvitation } from "../../public_frontend/modules/phone-invitation.mjs";
import { createIOSBridge } from "../../public_frontend/modules/ios-bridge.mjs";

const account = { signed_in:true, history_scope:"a".repeat(64), session_id:"455c32a9-6684-4ec9-bc66-c6a9010fc5e3" };
const enabled = {permission:"allowed",registration:"off",reminder:true};

test("device reminders are independent from APNs and never send account or model data", async () => {
  const calls = [];
  let state = enabled;
  const win = {
    location:{href:"https://snow.xiaob.dev/#home"},
    webkit:{messageHandlers:{projectSnowIOS:{postMessage(){}}}},
    ProjectSnowIOS:{version:1,async call(op,args) {
      if (op === "session") return true;
      calls.push([op,args]);
      if (op === "noticeState") return state;
      return op === "reminder";
    }},
  };
  win.top = win;
  const ios = createIOSBridge(win), control = ios.noticeControls;
  assert.equal(await control.state(), null);
  assert.equal(await control.toggle(true), false);
  assert.equal(await control.schedule(0), false);
  await ios.session(account);
  const at = Date.now() + 60000;
  assert.equal(await control.toggle("yes"), false);
  for (const value of [-1,1,Date.now()-1,at+131*60000,[at],{},Infinity]) assert.equal(await control.schedule(value), false);
  assert.deepEqual(await control.state(),enabled);
  assert.equal(await control.toggle(true),true);
  assert.equal(await control.schedule(at),true);
  assert.equal(await control.schedule(0),true);
  assert.equal(await control.toggle(false),true);
  assert.deepEqual(calls, [
    ["noticeState",{}],["reminder",{enabled:true}],["reminder",{at}],["reminder",{at:0}],["reminder",{enabled:false}],
  ]);
  for (state of [{...enabled,extra:true}, {...enabled,reminder:1}, {...enabled,registration:"received"},
    {...enabled,permission:"ready"}, null]) assert.equal(await control.state(),null);
  const stale = control.schedule(at);
  await ios.leave();
  assert.equal(await stale,false);
  assert.equal(calls.filter(([op])=>op==="reminder").length,4);
});

function plan(t,permission = () => enabled) {
  const listeners = new Map(), jobs = [], now = Date.now(), next = now + 5*60000;
  const before = {window:globalThis.window, document:globalThis.document};
  globalThis.window = new EventTarget();
  globalThis.document = new EventTarget();
  t.after(() => {
    for (const [name,value] of Object.entries(before)) {
      if (value === undefined) delete globalThis[name];
      else globalThis[name] = value;
    }
  });
  const prefs = {viewPreferences:{quietHours:{enabled:false}},proactivePreferences:{enabled:true}};
  const status = {known:true,enabled:false};
  const state = { account:{...account,line:true}, featurePreferences:prefs, selected:"a",
    writerOwned:true,storageAvailable:true, credential:"fixture",credentialExpiresAt:now+180*60000,
    config:{proactive_messages:{enabled:true,letters:{enabled:true,background:{enabled:true}}}} };
  const host = {
    on:(name,callback)=>listeners.set(name,callback),constants:{LOCAL_DEMO_SESSION:"demo"}, state,
    configured:()=>true,foreground:()=>!document.hidden, storeGet:async()=>({nextAt:next}),
    background:{view:()=>status},
    noticeControls:{state:permission, schedule:async stamp=>jobs.push(stamp)},
  };
  const proactive = {
    refresh:async()=>{},
    preferences:()=>({enabled:true,serverEnabled:true,expiresAt:new Date(now+180*60000).toISOString()}),
  };
  installPhoneInvitation(host, proactive, "test");
  return {jobs, state, prefs, status, next, emit:(key,data)=>listeners.get(key)(data)};
}

test("change in quiet hours, account service, permission, or line cancels the current deadline", async t => {
  let granted = enabled;
  const {jobs,prefs,state,status,emit,next} = plan(t,()=>granted);
  await tick();
  assert.deepEqual(jobs,[next]);
  const due = new Date(next).toISOString().slice(11,16);
  prefs.viewPreferences.quietHours={enabled:true,timeZone:"UTC",start:due,
    end:new Date(next+60000).toISOString().slice(11,16)};
  emit("quiet-hours-changed");
  assert.equal(jobs.at(-1),0);
  prefs.viewPreferences.quietHours.enabled = false;
  emit("quiet-hours-changed");
  assert.equal(jobs.at(-1),next);
  for (const updates of [{enabled:true},{enabled:false,known:false},{known:true,pendingStop:true}]) {
    Object.assign(status,updates);
    emit("account-letters-changed");
    assert.equal(jobs.at(-1),0);
  }
  status.pendingStop = false;
  emit("account-letters-changed");
  assert.equal(jobs.at(-1),next);
  granted = {...enabled,permission:"denied"};
  emit("native-notifications-changed");
  await tick();
  assert.equal(jobs.at(-1),0);
  granted = enabled;
  emit("native-notifications-changed");
  await tick();
  assert.equal(jobs.at(-1),next);
  state.credential = null;
  emit("line-changed");
  await tick();
  assert.equal(jobs.at(-1),0);
});

test("logout discards the pending permission read and never arms another account", async t => {
  const pending = Promise.withResolvers();
  const {jobs,state,emit} = plan(t,()=>pending.promise);
  state.account = null;
  emit("account-changed",{signedIn:false});
  pending.resolve(enabled);
  await tick();
  assert.ok(jobs.every(at=>at===0));
});
