import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";

const asset = name => readFileSync(new URL("../android/app/src/release/assets/" + name, import.meta.url), "utf8");
const key = "11111111-1111-4111-a111-111111111111";
const planId = "22222222-2222-4222-a222-222222222222";
const plan = Object.freeze({v:1,planId,at:2000000});

function harness({cold = true, wrong = false, frame = false, path = "/", challenge = key, pending} = {}) {
  const window = new EventTarget(), document = new EventTarget(), messages = [];
  window.fetch = (input, init) => ({input,init});
  window.SnowNative = {postMessage(value) { messages.push(JSON.parse(value)); }};
  if (pending !== undefined) Object.defineProperty(window, "SnowPhone", {
    configurable: true,
    value: Object.freeze({pendingBridge:true, letterWorker:pending, accountLetters:true, letterAllowed:()=>false})
  });
  document.readyState = "loading";
  const location = {origin:wrong ? "https://untrusted.invalid" : "https://snow.xiaob.dev", pathname:path};
  let time = plan.at;
  const world = {window,document,location,top:frame ? {} : window,CustomEvent,Event,Date:class extends Date {static now(){return time;}}};
  runInNewContext(asset("letter.js").replace("__LETTER_CHALLENGE__",challenge)
    .replace("__LETTER_MODE__",cold ? "cold" : "live"), world);
  if (!cold) runInNewContext(asset("phone.js"),world);
  return {window,messages,phone:window.SnowPhone, advance(ms){time+=ms;},
    emit(event,detail){window.dispatchEvent(new CustomEvent("snow:"+event,{detail}));}};
}

test("an older provider's pinned bootstrap only upgrades in its own mode on a trusted page", () => {
  for (const cold of [true, false]) {
    const {phone} = harness({cold, pending: cold});
    assert.equal(phone.pendingBridge, undefined);
    assert.equal(phone.letterWorker, cold);
    assert.equal(phone.letterAllowed(planId,plan.at), false);
  }
  for (const config of [{wrong:true},{frame:true},{challenge:"invalid"},{cold:false}]) {
    const {phone, messages} = harness({pending:true, ...config});
    assert.equal(phone.pendingBridge, true);
    assert.equal(messages.length, 0);
  }
});

for (const cold of [true,false]) test("plan metadata has no secrets, also on withdrawal, cold=" + cold, () => {
  const {messages,emit} = harness({cold});
  const ready = {...plan,recoverable:true,expiresAt:plan.at+30000,reason:"ready"};
  emit("phone-letter-plan", {...ready,anything:"discard"});
  const stopped = {v:1,planId:"",at:0,recoverable:false,expiresAt:0,reason:"quota"};
  emit("phone-letter-plan", stopped);
  emit("phone-letter-plan", {...plan,recoverable:1,expiresAt:"bad",reason:"discard"});
  assert.deepEqual(messages.map(row=>row.args),[ready,stopped,{...plan,recoverable:false,reason:"unavailable"}]);
});

test("the native fee request crosses only the live document and returns an opaque one-use answer", async () => {
  const cold = harness().phone;
  assert.equal(cold.localLetterConsent, true);
  assert.equal(cold.confirmLocalLetter, undefined);
  assert.equal(cold.registerLocalLetter, undefined);
  const {phone, messages} = harness({cold:false});
  const nonce = "33333333-3333-4333-a333-333333333333";
  const localGrant = "44444444-4444-4444-a444-444444444444";
  let result = {...plan, localGrant, provider:"synthetic", model:"synthetic", extra:"synthetic"};
  const requests = [];
  assert.equal(phone.confirmLocalLetter(key, nonce), false);
  phone.registerLocalLetter(async on => { requests.push(on); return result; });
  phone.registerLocalLetter(() => assert.fail("may not replace the handler"));
  assert.equal(phone.confirmLocalLetter("different", nonce), false);
  assert.equal(phone.confirmLocalLetter(key, "bad"), false);
  assert.equal(phone.confirmLocalLetter(key, nonce), true);
  assert.equal(phone.confirmLocalLetter(key, nonce), false);
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(requests,[true]);
  assert.deepEqual(messages.map(message => message.args),[{...plan,nonce,status:"approved",localGrant}]);
  result = {cancelled:true};
  assert.equal(phone.confirmLocalLetter(key, planId), true);
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(messages[1].args,{v:1,nonce:planId,status:"cancelled"});
  assert.equal(phone.confirmLocalLetter(key, nonce), true);
  assert.equal(phone.forgetLocalLetter("different"), false);
  assert.equal(phone.forgetLocalLetter(key), true);
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(requests,[true,true,true,false]);
  assert.equal(messages.length,2);
});

test("independent checks reject redirects without changing a foreground request", () => {
  const path = "/public/v2/letters/hosted", options = {method:"GET",redirect:"follow"};
  const {window} = harness();
  const request = window.fetch(path, options);
  assert.equal(request.input, path);
  assert.equal(request.init.redirect, "error");
  assert.equal(request.init.method, "GET");
  assert.equal(window.fetch(path).init.redirect, "error");
  assert.equal(harness({cold:false}).window.fetch(path, options).init.redirect, "follow");
  assert.equal(options.redirect, "follow");
});

test("a missed device deadline may only replace its plan, never submit a charge", () => {
  const {phone,window,advance,emit,messages}=harness();
  assert.equal(phone.accountLetters,true);
  emit("phone-letter-plan",{...plan, localGrant:key, secret:"unrelated"});
  assert.deepEqual(messages[0].args,{...plan,localGrant:key});
  advance(901000);
  window.addEventListener("snow:phone-letter-request",event=>event.preventDefault());
  assert.equal(phone.checkLetter(key,planId,plan.at,plan.at+1000000),false);
  assert.equal(phone.checkLetter(key,planId,plan.at,plan.at+1000000,true),true);
  assert.equal(phone.letterAllowed(planId,plan.at),false);
  assert.equal(phone.rescheduleLetter(planId,plan.at),true);
  assert.equal(phone.rescheduleLetter(key,plan.at),false);
  advance(100000);
  assert.equal(phone.rescheduleLetter(planId,plan.at),false);
});

test("only the signed top-level app receives the single-purpose cold bridge", () => {
  for (const config of [{wrong:true},{frame:true},{path:"/official/"},{path:"/privacy"},{challenge:""}])
    assert.equal(harness(config).phone,undefined);
  const {phone,messages,emit} = harness({path:"/index.html"});
  assert.equal(phone.letterWorker,true);
  for (const attr of ["open","sync","mount","pause","resume","back","status"]) assert.equal(phone[attr],undefined);
  emit("phone-letter-ready",{v:1});
  emit("phone-letter-plan", {...plan,planId:"wrong"});
  emit("phone-letter-plan", {...plan,at:1.2});
  emit("phone-letter-plan", {...plan,secret:"removed"});
  emit("phone-letter-plan", {v:1,planId:"",at:0});
  assert.deepEqual(messages.map(x => [x.op,x.args]),[
    ["phoneLetterReady",{v:1}],["phoneLetterPlan",plan],["phoneLetterPlan",{v:1,planId:"",at:0}]
  ]);
});

for (const cold of [true,false]) test("only the current check may run, late results are ignored, mode=" + cold, () => {
  const {phone,window,messages,emit,advance} = harness({cold});
  assert.equal(phone.letterWorker,cold);
  assert.equal(phone.letterAllowed(planId,plan.at),false);
  assert.equal(phone.checkLetter("guess",planId,plan.at),false);
  assert.equal(phone.checkLetter(key,planId,plan.at+1),false);
  assert.equal(phone.checkLetter(key,planId,plan.at,plan.at+240000),false); // old site does not accept
  let n = 0;
  window.addEventListener("snow:phone-letter-request", event => {
    event.preventDefault(); n++;
    assert.deepEqual(JSON.parse(JSON.stringify(event.detail)),plan);
    assert.equal(phone.letterAllowed(planId,plan.at),true);
  });
  assert.equal(phone.checkLetter(key,planId,plan.at,plan.at+240001),false);
  assert.equal(phone.checkLetter(key,planId,plan.at,plan.at),false);
  assert.equal(phone.checkLetter(key,planId,plan.at,plan.at+240000),true);
  assert.equal(phone.checkLetter(key,planId,plan.at,plan.at+240000),false);
  assert.equal(phone.letterAllowed(key,plan.at),false);
  emit("phone-invitation",{at:0});
  emit("phone-letter-result",{...plan,planId:key,status:"delivered"});
  assert.equal(phone.letterAllowed(planId,plan.at),true);
  emit("device-event",{type:"message",kind:"thread",room:"x",sender:"x",id:"x",at:plan.at,bubbles:5,body:"discard"});
  emit("phone-letter-result",{...plan,status:"delivered"});
  emit("phone-letter-result",{...plan,status:"delivered"});
  assert.equal(n,1);
  assert.equal(phone.letterAllowed(planId,plan.at),false);
  const events = messages.filter(m => ["phoneMessage","phoneLetterResult"].includes(m.op));
  assert.deepEqual(events.map(m => m.op),["phoneMessage","phoneLetterResult"]);
  assert.equal(events[0].args.bubbles,5);
  assert.equal("body" in events[0].args,false);
  assert.equal(phone.checkLetter(key,planId,plan.at,plan.at+240000),true);
  phone.cancelLetter(key,key,plan.at);
  assert.equal(phone.letterAllowed(planId,plan.at),true);
  advance(240001);
  assert.equal(phone.letterAllowed(planId,plan.at),false);
  phone.cancelLetter(key,planId,plan.at);
  assert.equal(phone.checkLetter(key,planId,plan.at,plan.at+240000),false);
  assert.equal(phone.checkLetter(key,planId,plan.at,plan.at+480001),true);
  window.dispatchEvent(new Event("pagehide"));
  assert.equal(phone.letterAllowed(planId,plan.at),false);
});

test("only the native challenge can request handoff; exact release and return each count once", () => {
  for (const property of ["handoffLetter","letterHandoff","returnLetter"])
    assert.equal(harness().phone[property],undefined);
  const {phone,window,messages,emit} = harness({cold:false});
  assert.equal(phone.letterHandoff(planId,plan.at),false);
  assert.equal(phone.handoffLetter("wrong",planId,plan.at),false);
  assert.equal(phone.handoffLetter(key,planId,plan.at),false); // no receiver
  emit("phone-letter-released",plan);
  let returns=0, requests=0;
  window.addEventListener("snow:phone-letter-handoff", event => {
    event.preventDefault(); requests++;
    assert.deepEqual(JSON.parse(JSON.stringify(event.detail)),plan);
    assert.equal(phone.letterHandoff(planId,plan.at),true);
    assert.equal(phone.letterAllowed(planId,plan.at),false);
  });
  window.addEventListener("snow:phone-letter-return",()=>returns++);
  assert.equal(phone.handoffLetter(key,planId,plan.at),true);
  emit("phone-letter-released",{...plan,at:plan.at+1});
  emit("phone-letter-released",{...plan,planId:key});
  assert.equal(messages.length,0);
  emit("phone-letter-released",plan);
  emit("phone-letter-released",plan);
  assert.deepEqual(messages.map(entry=>[entry.op,entry.args]),[["phoneLetterReleased",plan]]);
  assert.equal(phone.handoffLetter(key,planId,plan.at),false);
  assert.equal(phone.checkLetter(key,planId,plan.at,plan.at+240000),false);
  phone.returnLetter("wrong");
  phone.returnLetter(key);
  phone.returnLetter(key);
  assert.equal(returns,1);
  assert.equal(phone.handoffLetter(key,planId,plan.at),true);
  phone.returnLetter(key);
  emit("phone-letter-released",plan);
  assert.equal(messages.length,1);
  assert.equal(returns,2);
  assert.equal(requests,2);
});
