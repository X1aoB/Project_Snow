import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";

const asset = name => readFileSync(new URL("../android/app/src/release/assets/" + name, import.meta.url), "utf8");
function fixture() {
  const window = new EventTarget(), document = new EventTarget(), values = new Map(), frames = [];
  let now = 0, clicks = 0;
  window.SnowNative = {postMessage() {}};
  window.navigator = { userActivation:{ isActive:false } };
  window.devicePixelRatio = 2;
  window.visualViewport = Object.assign(new EventTarget(), {scale:1, height:780});
  window.addEventListener("resize", () => clicks++);
  const shell = {dataset:{view:"chat"}};
  Object.assign(document, {
    readyState:"complete", hidden:false, hasFocus:()=>true, head:{append() {}},
    createElement:()=>({}), querySelector:()=>null,
    getElementById:id=>id==="chat-app" ? shell : null,
    documentElement:{dataset:{},style:{setProperty:(key,value)=>values.set(key,value)},toggleAttribute(){}}
  });
  const world = {window,top:window,location:{origin:"https://snow.xiaob.dev", pathname:"/",hash:"#chat"},
    document, Event, CustomEvent, innerHeight:780, innerWidth:360, clearTimeout, performance:{now:()=>now},
    requestAnimationFrame:f=>frames.push(f),MutationObserver:class {observe() {}}};
  runInNewContext(asset("phone.js"),world);
  function inset(px) {
    window.SnowPhone.insets(48,20,px);
    for (let n=0;n<4 && frames.length;n++) frames.shift()();
    assert.equal(frames.length,0,"resize notifications must converge");
    return values.get("--phone-ime");
  }
  function click(accept="image/png,image/webp,image/jpeg") {
    const event = new Event("click");
    Object.defineProperty(event, "target", {value:{isConnected:true,matches:()=>true,hasAttribute:()=>false,accept}});
    document.dispatchEvent(event);
  }
  return {window, document, world, inset, click, advance:n=>now+=n, resizeCount:()=>clicks};
}

test("overlay IME in physical pixels is counted exactly once, also after an OEM resize", () => {
  const f = fixture();
  assert.equal(f.inset(0),"0px");
  assert.equal(f.inset(600),"300px");
  f.window.visualViewport.height=480;
  assert.equal(f.inset(600),"300px");
  f.world.innerHeight=480;
  assert.equal(f.inset(600),"0px");
  f.world.innerHeight=f.window.visualViewport.height=780;
  assert.equal(f.inset(0),"0px");
  const count=f.resizeCount();
  f.inset(0);
  assert.equal(f.resizeCount(),count);
  assert.doesNotMatch(asset("phone.css"),/stage-dialogue-copy|#stage-speech|#stage-narration|snow-page-meter/);
});

test("one short lived active photo gesture cannot be reused by another chooser or on return", () => {
  const f=fixture(), consume=f.window.SnowPhone.consumePhoto;
  f.click();
  assert.equal(consume(), false);
  f.window.navigator.userActivation.isActive=true;
  f.click("image/*");
  assert.equal(consume(), false);
  f.click();
  assert.equal(consume(), true);
  assert.equal(consume(), false);
  f.click();
  f.advance(1600);
  assert.equal(consume(), false);
  f.click();
  f.window.SnowPhone.pause();
  assert.equal(consume(), false);
});
