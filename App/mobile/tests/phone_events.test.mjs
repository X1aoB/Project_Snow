import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";

const program = readFileSync(new URL("../android/app/src/release/assets/phone.js", import.meta.url), "utf8");
const tapKey = "00000000-1111-4222-8333-444444444444";
const eventId = "11111111-2222-4333-8444-555555555555";
const owner = "b".repeat(64);

function phone({ origin = "https://snow.xiaob.dev", frame = false } = {}) {
  const sent = [], rooms = [], window = new EventTarget(), document = new EventTarget();
  let clock = 1000;
  class Time extends Date { static now() { return clock; } }
  window.SnowNative = { postMessage(raw) { sent.push(JSON.parse(raw)); } };
  window.addEventListener("snow:open-room", event => rooms.push(event.detail));
  Object.assign(document, {
    readyState: "complete", hidden: false, dialog: false,
    getElementById() { return null; },
    querySelector() { return this.dialog ? {} : null; }
  });
  runInNewContext(program.replace("__ACCOUNT_TAP__", tapKey), {
    document, window, top: frame ? {} : window, location: {origin, pathname: "/"},
    Event, CustomEvent, Date: Time, requestAnimationFrame() { return 1; }
  });
  return { window, document, native: window.SnowPhone, rooms, sent, advance(ms) { clock += ms; } };
}

test("visible bubbles are bounded metadata and reveal no text", () => {
  const {window,sent} = phone();
  for (const bubbles of [1, 8, 9, 0, 2.5, "3", undefined]) {
    window.dispatchEvent(new CustomEvent("snow:device-event", {detail:{type:"message", bubbles, body:"fixture"}}));
    const args = sent.at(-1).args;
    assert.equal(args.bubbles, [1, 8].includes(bubbles) ? bubbles : undefined);
    assert.equal("body" in args, false);
  }
});

test("only a visible document can acknowledge a valid room or all cards", () => {
  const {window,document,sent,native} = phone();
  function read(kind, room) {
    window.dispatchEvent(new CustomEvent("snow:device-event", {detail:{type:"read", kind, room, extra:"ignored"}}));
  }
  read("thread", "t1"); read("group", "g2"); read("all");
  read("all", "one"); read("group", "bad/path"); read("account");
  document.hidden = true;
  read("thread", "hidden");
  document.hidden = false;
  native.pause();
  read("all");
  assert.deepEqual(sent.filter(m => m.op === "phoneRead").map(m => m.args), [
    {kind:"thread",room:"t1"}, {kind:"group",room:"g2"}, {kind:"all"}
  ]);
});

test("a private letter read sends one exact, visible receipt without dispatching a page event", () => {
  const {window,document,sent,native} = phone();
  let events = 0, focused = true;
  document.hasFocus = () => focused;
  for (const name of ["snow:device-event", "snow:open-room"])
    window.addEventListener(name, () => events++);
  const sessionId = "22222222-1111-4222-8333-444444444444";
  const room = "char1", messageId = "proactive:33333333-1111-4222-8333-444444444444";
  const acknowledge = (...args) => native.acknowledgeAccountLetter(...args);
  const valid = [owner,sessionId,room,messageId];
  assert.equal(acknowledge(...valid), true);
  assert.equal(events, 0);
  assert.equal(sent.at(-1).op, "phoneLetterRead");
  assert.deepEqual(sent.at(-1).args, {v:1,owner,sessionId,room,messageId});
  for (const [index, value] of [[0,""],[0,owner+"x"],[1,"session"],[2,"bad/path"],[2,"x".repeat(97)],
      [3,eventId],[3,messageId + "x"],[3,{}]]) {
    const args = valid.slice();
    args[index] = value;
    assert.equal(acknowledge(...args), false);
  }
  focused = false;
  assert.equal(acknowledge(...valid), false);
  focused = true;
  document.hidden = true;
  assert.equal(acknowledge(...valid), false);
  document.hidden = false;
  native.pause();
  assert.equal(acknowledge(...valid), false);
  assert.equal(sent.length, 1);
});

test("a completed document still waits for the signed-in page before routing a cold tap", () => {
  const {window, native, rooms} = phone();
  native.open("group", "older", "accountA", false);
  native.open("thread", "last", "accountB", true);
  assert.equal(rooms.length, 0);
  window.dispatchEvent(new Event("snow:device-ready"));
  native.scopeReady();
  assert.equal(rooms.length, 1);
  assert.deepEqual(Object.keys(rooms[0]).sort(), ["kind", "remote", "room"]);
  assert.equal(rooms[0].room, "last");
  assert.equal(rooms[0].remote, true);
  assert.equal(Object.isFrozen(rooms[0]), true);
  assert.equal(native.acceptsRoom(rooms[0], "accountB"), true);
  assert.equal(native.acceptsRoom(rooms[0], "accountA"), false);
  assert.equal(native.acceptsRoom({...rooms[0]}, "accountB"), false);
});

test("a late Android bridge can acknowledge readiness and drops abandoned taps", () => {
  const {native, rooms, advance} = phone();
  native.open("thread", "old", "", false);
  advance(45001);
  native.scopeReady();
  assert.equal(rooms.length, 0);
  native.open("group", "new", "", false);
  assert.equal(rooms.length, 1);
  assert.equal(native.acceptsRoom(rooms[0], ""), true);
});

test("only native account taps carry a one-use event in a trusted, frozen thread detail", () => {
  const {native,rooms,window} = phone();
  native.openAccount(tapKey, "char1", owner, eventId);
  assert.equal(rooms.length, 0);
  native.scopeReady();
  const [detail] = rooms;
  assert.deepEqual({...detail}, {kind:"thread", room:"char1", remote:true, eventId});
  assert.equal(Object.isFrozen(detail), true);
  assert.equal(native.acceptsRoom({...detail}, owner), false);
  assert.equal(native.acceptsRoom(detail, "a".repeat(64)), false);
  assert.equal(native.acceptsRoom(detail, owner), true);
  assert.equal(native.acceptsRoom(detail, owner), false);
  assert.throws(() => { window.SnowPhone = {}; });
  for (const [key,room,scope,event] of [
    [eventId, "char1", owner, eventId], [tapKey, "bad/path", owner, eventId],
    [tapKey, "char1", "", eventId], [tapKey, "char1", owner, eventId.replace("-4", "-5")]
  ]) native.openAccount(key,room,scope,event);
  assert.equal(rooms.length, 1);
  native.open("thread", "char1", owner, true, eventId);
  assert.deepEqual({...rooms[1]}, {kind:"thread", room:"char1", remote:true});
});

test("a pending account tap expires, and a scope reset drops it before readiness", () => {
  for (const reason of ["expired", "changed"]) {
    const {native,rooms,advance,window} = phone();
    native.openAccount(tapKey, "char1", owner, eventId);
    if (reason === "expired") advance(45001);
    else window.dispatchEvent(new CustomEvent("snow:device-event", {detail:{type:"account"}}));
    native.scopeReady();
    assert.equal(rooms.length, 0);
  }
});

test("notifications wait for the phone to resume, the page to be visible and dialogs to close", () => {
  const {native, rooms, document} = phone();
  native.scopeReady();
  native.pause();
  document.hidden = true;
  document.dialog = true;
  native.open("group", "one", "", false);
  native.resume();
  assert.equal(rooms.length, 0);
  document.hidden = false;
  document.dispatchEvent(new Event("visibilitychange"));
  assert.equal(rooms.length, 0);
  document.dialog = false;
  document.dispatchEvent(new Event("close"));
  document.dispatchEvent(new Event("visibilitychange"));
  assert.equal(rooms.length, 1);
});

test("embedded pages, off-site pages and http never gain the personal phone API", () => {
  for (const options of [{frame:true}, {origin:"https://snow.xiaob.dev.example"}, {origin:"http://snow.xiaob.dev"}])
    assert.equal(phone(options).native, undefined);
});

test("phone sync handoff stays cancellable and sends tracking before the permission request", () => {
  const {window,native,sent} = phone();
  assert.equal(native.requestSync("manual"),false);
  const events = [];
  window.addEventListener("snow:phone-sync", e=>events.push(e.detail));
  window.addEventListener("snow:phone-sync-request", e=>{events.push(e.detail);e.preventDefault();});
  native.sync(true);
  assert.equal(native.requestSync("permission"),true);
  assert.equal(native.requestSync("private"),false);
  native.pause();native.resume();native.resume();
  assert.deepEqual(JSON.parse(JSON.stringify(events)),[{tracking:true},{reason:"permission"},{reason:"resume"}]);
  assert.deepEqual(sent,[]);
});

test("the invitation bridge accepts only an integer deadline or explicit cancellation",()=>{
  const {window,sent} = phone();
  for (const detail of [{at:"0"},{at:-1},{at:123.5},{at:123,extra:true},{at:60000},{at:0}])
    window.dispatchEvent(new CustomEvent("snow:phone-invitation",{detail}));
  assert.deepEqual(sent.map(({op,args})=>[op,args]),[["phoneInvitation",{at:60000}],["phoneInvitation",{at:0}]]);
});
