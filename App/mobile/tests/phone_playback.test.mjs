import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";

const origin = "https://snow.xiaob.dev";
const entry = origin + "/app.5de4ad2374527506.js";
const code = readFileSync(new URL("../android/app/src/release/assets/site-141.js", import.meta.url), "utf8")
  .replace("import.meta.url", "moduleURL");

function visit({host = origin, frame, path = "/", moduleURL = entry} = {}) {
  const window = new EventTarget(), document = new EventTarget(), hooks = new Map();
  const hostApi = {}, records = [], thread = {channel:"in_person"};
  const state = {selected:"one", arrivalRequestByCharacter:new Map(), chatRequestByCharacter:new Map()};
  let view = "chat", pending;
  window.SnowNative = {postMessage() { throw Error("no bridge traffic expected"); }};
  const voice = window.projectSnowVoice = {
    ready() { records.push("ready"); }, stage() { records.push("stage"); },
    line() { records.push("line"); }, leave() { records.push("leave"); }, hush() { records.push("hush"); }
  };
  const context = {
    window, document, state, moduleURL, host:hostApi,
    top:frame ? {} : window, location:{origin:host, pathname:path},
    featureOn(type, listener) { const all=hooks.get(type) || []; all.push(listener); hooks.set(type,all); },
    route:()=>({view}), groupsRuntime:null, currentThread:()=>thread, typingStateFor:()=>pending,
    submitUserBlocks:async()=>true, id:()=>"generated", deferUntilFirstScreenSettled(){},
    requestAnimationFrame() {},
    arriveSceneAction:async()=>true, setTypingState:()=>voice.hush(),
    syncSingleSpine:(_actor,_message,_expression,live)=>live
  };
  runInNewContext(code, context);
  return {hooks, records, voice, state, thread, hostApi, context,
    fire(type) { for (const cb of hooks.get(type) || []) cb(); },
    to(next) { view=next; this.fire("route-changed"); },
    pending(id) { pending={requestId:id}; }
  };
}

test("unknown entries, lookalike pages and frames receive no module extension", () => {
  for (const options of [
    {frame:true}, {host:origin + ".test"}, {host:origin.replace("https:", "http:")},
    {path:"/privacy/"}, {path:"/index.html/"}, {moduleURL:entry+"?v=2"}, {moduleURL:entry+"#fragment"},
    {moduleURL:entry.replace("/app.", "/ui/app.")}, {moduleURL:entry.replace("7506", "7507")},
    {moduleURL:entry.replace(origin, origin+".test")}
  ]) {
    const page = visit(options);
    assert.equal(page.hooks.size,0);
    assert.equal(page.hostApi.submitUserBlocks,undefined);
  }
  assert.ok(visit({path:"/index.html"}).hooks.has("route-changed"));
});

test("multiple route signals retire a turn once and reject later queued lines, not an explicit replay", () => {
  const page = visit(), message = {characterId:"one",requestId:"round"};
  page.state.playingActivity = "demo";
  page.voice.line({message, live:true});
  page.to("chat");
  page.to("home");
  page.fire("surface-changed");
  page.to("chat");
  page.voice.line({message:{...message,utteranceIndex:1}, live:true});
  page.voice.line({message,again:true});
  page.voice.line({message:{...message,requestId:"fresh"},live:true});
  assert.deepEqual(page.records,["line","leave","line","line"]);
});

test("leave while waiting for arrival, preparation or submit, then re-enter the same person", async () => {
  const page = visit();
  page.state.arrivalRequestByCharacter.set("one", "arrival");
  page.pending("typing");
  page.state.chatRequestByCharacter.set("one", {requestId:"chat"});
  const pending = page.hostApi.submitUserBlocks([]);
  page.to("list");
  page.to("chat");
  assert.equal(await pending,true);
  for (const requestId of ["arrival","typing","chat","generated"]) {
    const message = {characterId:"one",requestId};
    assert.equal(await page.voice.ready(message),false);
    assert.equal(page.voice.stage(message,true),null);
    page.context.setTypingState(message);
    assert.equal(page.context.syncSingleSpine(null,message,null,true),null);
  }
  page.voice.stage({characterId:"one", requestId:"new"},true);
  assert.deepEqual(page.records,["leave","stage"]);
});

test("selection and channel changes stop only the previous visit", () => {
  const page = visit();
  page.state.selected="two";
  page.fire("selected-changed");
  page.voice.stage({characterId:"one", requestId:"old"},true);
  page.voice.stage({characterId:"two", requestId:"new"},true);
  page.thread.channel="text";
  page.fire("channel-changed");
  page.fire("channel-changed");
  page.voice.stage({characterId:"two", requestId:"another"},true);
  assert.deepEqual(page.records,["leave","stage","leave"]);
});

test("an arrival that gets an id after going back cannot silence the next visit", async () => {
  const page = visit();
  const pending = page.context.arriveSceneAction();
  page.to("list");
  page.to("chat");
  const late = {phase:"arrival", characterId:"one", requestId:"old-arrival"};
  page.context.setTypingState(late);
  await pending;
  assert.equal(await page.voice.ready(late),false);
  assert.equal(page.voice.stage(late,true),null);
  page.context.setTypingState({...late, requestId:"fresh"});
  assert.deepEqual(page.records,["leave","hush"]);
});
