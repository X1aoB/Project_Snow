import test from "node:test";
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {runInNewContext} from "node:vm";

const origin = "https://snow.xiaob.dev";
const entry = origin + "/app.178ff6c66ed461f7.js";
const current = origin + "/app.42718b24e5de1fbb.js";
const program = readFileSync(new URL("../android/app/src/release/assets/site-events.js", import.meta.url), "utf8")
  .replace("import.meta.url", "moduleURL");

function phone({base=origin, path="/", url=entry, frame=false}={}) {
  const window = new EventTarget(), document = new EventTarget();
  const frames = [], events = [], hooks = new Map();
  const voice = Object.freeze({leave() { events.push("unexpected leave"); }, prime() { events.push("unexpected prime"); }});
  window.projectSnowVoice = voice;
  window.SnowNative = {postMessage(){}};
  const context = {
    window, document, top:frame ? {} : window, location:{origin:base,pathname:path}, moduleURL:url,
    state:{characters:[1], writerOwned:true}, chatVisit:1, ownsChatVoice:n=>n===context.chatVisit,
    requestAnimationFrame:fn=>frames.push(fn),
    featureOn:(name,fn)=>hooks.set(name,fn), deferUntilFirstScreenSettled:fn=>hooks.set("settled",fn),
    phonePost:name=>events.push(name), saveDraftNow:async()=>events.push("draft"),
    groupsRuntime:{flushDraft:()=>events.push("group")}, singleSpine:{syncSpeaking:()=>events.push("mouth")},
    snowFeatureLogic:{reading:{environment:value=>events.push(value.hidden ? "sleep" : "wake")}},
    $:()=>({dataset:{channel:"in_person"}}), syncInterfaceTone:()=>events.push("tone")
  };
  document.getElementById = ()=>null;
  runInNewContext(program,context);
  assert.equal(window.projectSnowVoice,voice);
  return {context, hooks, events, pause:()=>window.dispatchEvent(new Event("snow:pause")),
    resume:()=>window.dispatchEvent(new Event("snow:resume")),
    show:()=>{document.hidden=false; document.dispatchEvent(new Event("visibilitychange"));},
    draw:()=>frames.splice(0).forEach(fn=>fn())};
}

test("#142 lifecycle declines all unrecognised entries, origins, paths and embedded frames", ()=>{
  for (const params of [
    {url:origin+"/app.5de4ad2374527506.js"}, {url:entry+"?v=2"}, {url:entry+"#fragment"},
    {url:current+"?v=2"}, {url:current+"#fragment"}, {url:current},
    {url:entry.replace("461f7","461f8")}, {url:origin+"/ui/app.178ff6c66ed461f7.js"},
    {path:"/privacy/"}, {path:"/index.html/"}, {base:origin+".test"}, {frame:true},
    {base:origin.replace("https:","http:")}, {url:entry.replace(origin,origin+".test")}
  ]) {
    const p=phone(params);
    p.pause(); p.resume(); p.draw();
    assert.equal(p.hooks.size,0);
    assert.deepEqual(p.events,[]);
  }
});

test("#142 posts ready once and leaves audio to the website", ()=>{
  const p=phone({url:entry,path:"/index.html"});
  p.hooks.get("route-changed")(); p.hooks.get("settled")(); p.draw();
  p.pause(); p.pause(); p.context.document.hidden=true; p.resume();
  assert.deepEqual(p.events,["ready","sleep","draft","group"]);
  p.show(); p.resume(); p.draw();
  assert.deepEqual(p.events,["ready","sleep","draft","group","wake","tone","mouth"]);
  p.pause(); p.resume(); p.context.chatVisit++; p.draw();
  assert.deepEqual(p.events.slice(-5),["sleep","draft","group","wake","tone"]);
});
