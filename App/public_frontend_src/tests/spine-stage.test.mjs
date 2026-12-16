import test from 'node:test';
import assert from 'node:assert/strict';
import { StageModel, FrameClock, PerformanceWindows } from '../spine-stage/model.mjs';
import { applyExactGeometry, GEOMETRY_SCHEMA, setAnimationWithPhase, atlasAttachmentLoader, visibleBounds } from '../spine-stage/geometry.mjs';
import { assetURL, verifiedBytes, sha256, ByteCache } from '../spine-stage/resources.mjs';
import { createCharacterStage } from '../spine-stage/character-stage.mjs';

const ids = ['a', 'b', 'c', 'd'].map(x => x.repeat(12));
const scope = { sceneKey: 'room', epoch: 1 };
const utterance = (id, n, extra = {}) => ({ ...scope, characterId: id, requestId: 'synthetic-request', utteranceIndex: n, expressionState: 'happy', stageMotion: 'none', live: true, ...extra });
const model = () => { const m = new StageModel({ mode: 'gathering', characterIds: ids }); m.setParticipants({ ...scope, characterIds: ids }); return m; };

test('ABC -> B -> D -> A follows entry order without moving a present speaker', () => {
  const m = model(); m.present(utterance(ids[1], 0)); assert.deepEqual(m.visible, ids.slice(0, 3));
  m.present(utterance(ids[3], 1)); assert.deepEqual(m.visible, ids.slice(1));
  m.present(utterance(ids[0], 2)); assert.deepEqual(m.visible, [ids[2], ids[3], ids[0]]);
});
test('recovery cannot replay, duplicate keys cannot change actor/expression, stale epochs cannot resurrect', () => {
  const m = model(), u = utterance(ids[3], 0, { live: false });
  assert.equal(m.present(u).applied, true); m.setSpeaking({ ...u, speaking: true }); assert.equal(m.speaking, null);
  assert.equal(m.present({ ...u, live: true }).reason, 'duplicate');
  assert.equal(m.present({ ...u, characterId: ids[0] }).reason, 'duplicate');
  m.setParticipants({ sceneKey: 'new', epoch: 2, characterIds: ids.slice(0, 2) });
  assert.equal(m.present(u).reason, 'stale');
  assert.equal(m.setParticipants({ ...scope, characterIds: ids }), false);
  assert.deepEqual(m.visible, ids.slice(0, 2));
});
test('a cue reserves a seat without consuming the real event or retaining the previous mouth',()=>{
  const m=model(), a=utterance(ids[0],0), b=utterance(ids[3],1);
  m.present(a);m.setSpeaking({...a,speaking:true});
  assert.equal(m.cueSpeaker({...b,epoch:12}),false);
  assert.equal(m.cueSpeaker(b),true);
  m.setSpeaking({...a,speaking:true});
  const cue=m.snapshot().characters;
  assert.equal(cue.find(c=>c.focused)?.characterId,ids[3]);
  assert.ok(cue.every(c=>!c.eventKey&&!c.speaking));
  assert.equal(m.present(b).applied,true);
  assert.equal(m.present(b).reason,'duplicate');
});
test('old speaking(false), pause and resume preserve only the current live key', () => {
  const m = model(), a = utterance(ids[0], 0), b = utterance(ids[1], 1);
  m.present(a); m.setSpeaking({ ...a, speaking: true });
  m.present(b); m.setSpeaking({ ...b, speaking: true }); m.setSpeaking({ ...a, speaking: false });
  assert.equal(m.snapshot().characters[1].speaking, true);
  m.paused = true; assert.ok(m.snapshot().characters.every(c => !c.speaking));
  m.setSpeaking({ ...b, speaking: false }); m.paused = false; assert.ok(m.snapshot().characters.every(c => !c.speaking));
  m.dispose(); assert.equal(m.present(b).reason, 'stale');
});
test('invalid registry, participants and unvalidated expression/motion are refused', () => {
  assert.throws(() => new StageModel({ mode: 'single', characterIds: ['001'] }));
  const m = model(); assert.throws(() => m.setParticipants({ ...scope, epoch: 2, characterIds: [ids[0], ids[0]] }));
  assert.equal(m.present(utterance(ids[0], 0, { expressionState: 'invented' })).reason, 'invalid');
  assert.equal(m.present(utterance(ids[0], 0, { stageMotion: 'script' })).reason, 'invalid');
});
test('performance degradation stays for a scene and a new scene can start at three again', () => {
  const m = model(); m.lowerLimit();
  m.setParticipants({ ...scope, epoch: 2, characterIds: ids }); assert.equal(m.limit, 2);
  m.setParticipants({ sceneKey: 'next', epoch: 3, characterIds: ids }); assert.equal(m.limit, 3);
  assert.equal(m.present(null).reason, 'stale');
});
test('two low five-second windows are required per downgrade, interruptions reset the sample', () => {
  const w = new PerformanceWindows(); let failures = 0;
  for (let i = 0; i <= 200; i++) if (w.frame(i * 50)) failures++;
  assert.equal(failures, 1); w.reset(); assert.equal(w.frame(100000), false);
  for (let i = 1; i <= 300; i++) assert.equal(w.frame(100000 + i * (1000 / 30)), false);
  const m = model(); m.lowerLimit(); assert.deepEqual(m.visible, [ids[1], ids[2]]); assert.equal(m.lowerLimit(), false);
});
test('30 FPS throttle at 165 Hz keeps animation time rather than slowing it', () => {
  const c = new FrameClock(30); let draws = 0, time = 0;
  for (let i = 0; i <= 1650; i++) { const dt = c.tick(i * 1000 / 165); if (dt !== null) { draws++; time += dt; } }
  assert.ok(draws >= 300 && draws <= 302); assert.ok(Math.abs(time - 10) < 0.01);
  c.reset(); assert.equal(c.tick(90000), 0);
});

function atlasCase(degrees) {
  const page = { name: 'texture.webp', width: 1024, height: 1024 };
  return { atlas: { pages: [page], regions: [{ name: ' body ', page }] }, geo: {
    schema: GEOMETRY_SCHEMA, required_geometry_adapter: GEOMETRY_SCHEMA, required_before_attachment_loading: true,
    skeleton_scale: 1, texture_scale: 0.5, source_page_size: [2048, 2048], page_size: [1024, 1024], page: page.name,
    regions: { body: { degrees, rotate: degrees === 90, xy: [1.5, 4.5], size: [20.5, 30.5], orig: [23, 35], offset: [0.5, 2.5] } } } };
}
test('exact half pixels, trim and 0/90/180/270 degrees follow the 3.8 UV convention', () => {
  for (const degrees of [0, 90, 180, 270]) {
    const { atlas, geo } = atlasCase(degrees); applyExactGeometry(atlas, geo); const r = atlas.regions[0];
    assert.equal(r.width, 20.5); assert.equal(r.originalHeight, 35); assert.equal(r.offsetY, 2.5); assert.equal(r.degrees, degrees);
    assert.equal(r.u2, (1.5 + (degrees === 90 ? 30.5 : 20.5)) / 1024); assert.equal(r.rotate, degrees === 90);
  }
});
test('missing, mismatched, fractional-corrupt and extra geometry cannot reach attachment creation', () => {
  for (const mutate of [g => { delete g.regions.body; }, g => { g.skeleton_scale = 0.5; }, g => { g.page_size[0] = 2048; },
    g => { g.regions.body.xy[0] = NaN; }, g => { g.regions.body.offset[0] = 100; }, g => { g.regions.body.rotate = true; },
    g => { g.regions.extra = g.regions.body; }, g => { g.regions.body.xy[0] = 1020; }]) {
    const { atlas, geo } = atlasCase(0); mutate(geo); assert.throws(() => applyExactGeometry(atlas, geo));
    assert.equal(atlas.regions[0].name, ' body ');
  }
});
test('attachment lookup trims paths without changing names or source JSON', () => {
  class Loader { newRegionAttachment(...args) { return args; } newMeshAttachment(...args) { return args; } }
  const loader = atlasAttachmentLoader({ AtlasAttachmentLoader: Loader }, {});
  assert.deepEqual(loader.newMeshAttachment('skin', ' name ', ' body '), ['skin', ' name ', 'body']);
});
test('framing excludes hidden effects and inactive bones, includes weighted mesh extents', () => {
  class Region { constructor(a=1) { this.color = { a }; } computeWorldVertices(b, out) { out.set([0, 0, 10, 0, 10, 20, 0, 20]); } }
  class Mesh { worldVerticesLength = 6; computeWorldVertices(s, start, n, out) { out.set([-5, 2, 5, 12, 8, 25]); } }
  const slot = (a, alpha=1, active=true) => ({ getAttachment: () => a, color: {a:alpha}, bone:{active} });
  const runtime = { RegionAttachment: Region, MeshAttachment: Mesh };
  const hidden = new Region(); hidden.computeWorldVertices = () => { throw Error('hidden effect must not frame the stage'); };
  const bounds = visibleBounds(runtime,{drawOrder:[slot(new Region()),slot(new Mesh()),slot(hidden,0),slot(hidden,1,false),slot(new Region(0))]});
  assert.deepEqual(bounds,{x:-5,y:0,width:15,height:25});
  assert.throws(()=>visibleBounds(runtime,{drawOrder:[]}));
});
test('phase-aware setAnimation mixes one track, keeps other tracks, and handles zero duration', () => {
  const tracks = [{ animation: { name: 'stand', duration: 2 }, trackTime: 4.8, loop: true }, { untouched: true }];
  const st = { getCurrent: i => tracks[i], setAnimation(i, name, loop) { return tracks[i] = { animation: { name, duration: name === 'zero' ? 0 : 2 }, trackTime: 0, loop }; } };
  setAnimationWithPhase(st, 0, 'angry'); assert.ok(Math.abs(tracks[0].trackTime - 0.8) < 1e-9);
  assert.equal(tracks[0].mixDuration, 0.25); assert.deepEqual(tracks[1], { untouched: true });
  setAnimationWithPhase(st, 0, 'zero'); assert.equal(tracks[0].trackTime, 0);
});
test('asset URL and byte verifier reject traversal, remote paths, bad sizes/hash and honor cancellation', async () => {
  const root = 'http://localhost:1234/assets/', bytes = new TextEncoder().encode('synthetic');
  const file = { path: 'characters/test.json', bytes: bytes.length, sha256: await sha256(bytes) };
  for (const path of ['../a', '/a', 'https://elsewhere/a', 'a/%2e%2e/b', 'a\\b', 'a//b']) assert.throws(() => assetURL(root, path));
  const fetcher = async (url, options) => { assert.equal(options.credentials, 'same-origin'); assert.equal(options.redirect, 'error'); return new Response(bytes); };
  assert.deepEqual(await verifiedBytes(root, file, null, { fetcher }), bytes);
  await assert.rejects(verifiedBytes(root, { ...file, sha256: '0'.repeat(64) }, null, { fetcher }));
  await assert.rejects(verifiedBytes(root, { ...file, bytes: 2 }, null, { fetcher }));
  await assert.rejects(verifiedBytes(root, { ...file, bytes: 100 }, null, { fetcher }));
  const controller = new AbortController(); controller.abort();
  await assert.rejects(verifiedBytes(root, file, controller.signal, { fetcher }), { name: 'AbortError' });
  await assert.rejects(verifiedBytes(root, file, null, { timeout: 5, fetcher: (_, { signal }) => new Promise((resolve, reject) => signal.addEventListener('abort', () => reject(Error('timeout')))) }));
});
test('cache expires without later access, obeys LRU byte budget, and cancels its timer', () => {
  let now = 0, cb, cancelled = 0;
  const cache = new ByteCache({ maxBytes: 4, ttl: 60, now: () => now, schedule: fn => { cb = fn; return 1; }, cancel: () => cancelled++ });
  cache.put('a', new Uint8Array(2)); cache.put('b', new Uint8Array(2)); cache.get('a'); cache.put('c', new Uint8Array(2));
  assert.equal(cache.get('b'), null); assert.equal(cache.bytes, 4);
  now = 61; cb(); assert.equal(cache.bytes, 0); cache.dispose(); assert.ok(cancelled > 0);
});

// Tiny owned DOM/RAF fake: tests the controller lifecycle without downloading jsdom.
function environment() {
  const listeners = new Map(), mediaListeners = new Map(), frames = new Map(); let next = 0;
  class Element {
    constructor(doc) { this.ownerDocument = doc; this.style = {}; this.dataset = {}; this.children = []; }
    append(child) { child.remove(); this.children.push(child); child.parent = this; }
    remove() { if (this.parent) this.parent.children = this.parent.children.filter(c => c !== this); this.parent = null; }
    setAttribute() {}
  }
  const media = { matches: false, addEventListener: (n, f) => mediaListeners.set(n, f), removeEventListener: n => mediaListeners.delete(n) };
  const win = { devicePixelRatio: 2, matchMedia: () => media, requestAnimationFrame: f => { frames.set(++next, f); return next; }, cancelAnimationFrame: n => frames.delete(n) };
  const doc = { defaultView: win, hidden: false, addEventListener: (n, f) => listeners.set(n, f), removeEventListener: n => listeners.delete(n) };
  doc.createElement = () => new Element(doc);
  const host = new Element(doc), values = [];
  const mountStatic = ({ characterId }) => ({ update: v => values.push(v), dispose() {} });
  return { host, doc, win, media, listeners, mediaListeners, frames, values, mountStatic };
}
const flush = () => new Promise(resolve => setImmediate(resolve));

test('first successful dynamic draw crossfades both layers over 200 ms and failure restores static immediately',async()=>{
  const e=environment();let complete,draws=0,fail=false,canvas;
  const stage=createCharacterStage({...e,mode:'single',characterIds:ids,dynamicEnabled:true,channel:'in_person',
    loadAssets:async()=>({}),createDynamic:({canvas:element})=>{canvas=element;return new Promise(resolve=>complete=()=>resolve({
      draw(){if(fail)throw Error('synthetic');if(!draws++){
        assert.equal(e.host.children[0].children[0].style.opacity,'1');
        assert.match(canvas.style.cssText,/opacity:0(?:;|$)/);
      }},dispose(){}}));}});
  stage.setParticipants({...scope,characterIds:[ids[0]]});await flush();
  const staticLayer=e.host.children[0].children[0];assert.equal(staticLayer.style.opacity,'1');assert.equal(draws,0);
  complete();await flush();assert.equal(draws,1);
  assert.equal(canvas.style.transition,'opacity 200ms');assert.equal(staticLayer.style.transition,'opacity 200ms');
  assert.equal(canvas.style.opacity,'1');assert.equal(staticLayer.style.opacity,'0');
  fail=true;stage.pause();assert.equal(staticLayer.style.opacity,'1');assert.equal(staticLayer.style.transition,'none');
  assert.equal(canvas.parent,null);stage.dispose();
});
test('roster loading retains canvas and old static order; commit uses the same renderer, stale loads never commit', async () => {
  const e=environment(), waits=[], changes=[];let disposed=0,creates=0;
  const stage=createCharacterStage({...e,mode:'gathering',characterIds:ids,dynamicEnabled:true,channel:'in_person',
    loadAssets:async id=>id===ids[3]?new Promise(resolve=>waits.push(()=>resolve({characterId:id}))):{characterId:id},
    createDynamic:async()=>{creates++;return {draw(){},dispose(){disposed++;},async replaceAssets(assets){changes.push(assets.map(a=>a.characterId));}};}});
  stage.setParticipants({...scope,characterIds:ids});await flush();const root=e.host.children[0],canvas=root.children[1];
  e.values.length=0;await stage.presentUtterance(utterance(ids[3],0));await flush();
  assert.equal(disposed,0);assert.equal(creates,1);assert.equal(root.children[1],canvas);assert.equal(e.values.length,0);
  waits.shift()();await flush();assert.deepEqual(changes,[ids.slice(1)]);assert.equal(disposed,0);assert.equal(root.children[1],canvas);
  stage.setParticipants({sceneKey:'next',epoch:2,characterIds:ids});await flush();
  await stage.presentUtterance({...utterance(ids[3],1),sceneKey:'next',epoch:2});await flush();
  stage.dispose();waits.shift()();await flush();assert.equal(changes.length,1);assert.equal(disposed,2);
});
test('controller reports memory_budget separately and retains static presentation',async()=>{
  const e=environment(),statuses=[];
  const stage=createCharacterStage({...e,mode:'single',characterIds:ids,dynamicEnabled:true,channel:'in_person',onStatus:s=>statuses.push(s),
    loadAssets:async()=>({}),createDynamic:async()=>({draw(){throw Error('stage_residency_budget');},dispose(){}})});
  stage.setParticipants({...scope,characterIds:[ids[0]]});await flush();
  assert.equal(statuses.at(-1).reason,'memory_budget');assert.equal(statuses.at(-1).renderer,'static');stage.dispose();
});
test('roster commit restarts the frame clock after synchronous actor preparation', async () => {
  const e=environment(), samples=[]; let committed=false,wall=0;
  e.win.performance={now:()=>wall};
  const stage=createCharacterStage({...e,mode:'gathering',characterIds:ids,dynamicEnabled:true,channel:'in_person',
    loadAssets:async characterId=>({characterId}),createDynamic:async()=>({
      draw(dt){if(committed)samples.push(dt);},dispose(){},async replaceAssets(){wall=253;committed=true;}
    })});
  const frame=(now,timestamp=now)=>{wall=now;const frames=[...e.frames.values()];e.frames.clear();frames.forEach(fn=>fn(timestamp));};
  stage.setParticipants({...scope,characterIds:ids});await flush();frame(0);frame(17);
  await stage.presentUtterance(utterance(ids[3],0));await flush();
  frame(253,111);frame(270,253);frame(287,270);
  assert.deepEqual(samples,[0,0,0.017]);stage.dispose();
});
test('controller keeps vsync pacing despite callback jitter before and after actor commits', async t => {
  for (const refreshHz of [60,120]) for (const mobile of [false,true]) {
    const e=environment(), samples=[]; let wall=0, timestamp=0;
    e.win.performance={now:()=>wall};
    const stage=createCharacterStage({...e,mode:'gathering',mobile,characterIds:ids,dynamicEnabled:true,channel:'in_person',
      loadAssets:async characterId=>({characterId}),createDynamic:async()=>({
        draw(dt){samples.push({timestamp,dt});},dispose(){},async replaceAssets(){wall+=236;}
      })});
    const frame=(i)=>{timestamp=i*1000/refreshHz;wall=timestamp+1+(i*37%101)/100;
      const frames=[...e.frames.values()];e.frames.clear();frames.forEach(fn=>fn(timestamp));};
    stage.setParticipants({...scope,characterIds:ids});await flush();samples.length=0;
    // Every refresh is drawn, phone or not (12-09: no 30/60 FPS cap).
    const fps=refreshHz, interval=1000/fps;
    const check=phase=>{const steady=samples.filter(x=>x.timestamp>=timestamp-4000);
      assert.ok(steady.length>=4*fps&&steady.length<=4*fps+1,`${refreshHz} Hz / ${fps} FPS count: ${steady.length}`);
      for(let i=1;i<steady.length;i++)assert.ok(Math.abs(steady[i].timestamp-steady[i-1].timestamp-interval)<0.001,
        `${refreshHz} Hz / ${fps} FPS cadence`);
      t.diagnostic(JSON.stringify({refreshHz,fps,phase,samples:steady.length,
        measuredFps:(steady.length-1)*1000/(steady.at(-1).timestamp-steady[0].timestamp),unevenIntervals:0}));};
    for(let i=0;i<=refreshHz*6;i++)frame(i);check('before');
    await stage.presentUtterance(utterance(ids[3],0));await flush();samples.length=0;
    for(let i=Math.ceil(wall*refreshHz/1000);i<=refreshHz*13;i++)frame(i);check('after');
    stage.dispose();
  }
});
test('quantized RAF clock keeps the cap and elapsed time through jitter and late callbacks',()=>{
  for(const hz of [60,120])for(const fps of [30,60])for(const quantum of [0.1,1])for(const origin of [1000,1000.37])for(const jitter of [0,0.35]){
    const clock=new FrameClock(fps),draws=[];let elapsed=0;
    for(let i=0;i<hz*60;i++){
      const now=Math.round((origin+i*1000/hz+jitter*((i*17%5)-2)/2)/quantum)*quantum;
      const dt=clock.tick(now);
      if(dt!==null){draws.push({i,now});elapsed+=dt;}
    }
    assert.equal(draws.length,fps*60,JSON.stringify({hz,fps,quantum,origin,jitter}));
    for(let i=1;i<draws.length;i++)assert.equal(draws[i].i-draws[i-1].i,hz/fps);
    assert.ok(Math.abs(elapsed-(draws.at(-1).now-draws[0].now)/1000)<1e-8);
    // A long frame advances using real elapsed time, never accumulates catch-up frames.
    const late=draws.at(-1).now+1000;assert.ok(clock.tick(late)>=1);
    assert.equal(clock.tick(late),null);clock.reset();assert.equal(clock.tick(late+500),0);
  }
});
test('quantized controller pacing stays uniform before and after actor commits',async t=>{
  for(const refreshHz of [60,120])for(const mobile of [false,true])for(const quantum of [0.1,1])for(const origin of [1000,1000.37])for(const jitter of [0,0.35]){
    const e=environment(),samples=[];let wall=origin,timestamp=origin,slot=0;
    e.win.performance={now:()=>wall};
    const stage=createCharacterStage({...e,mode:'gathering',mobile,characterIds:ids,dynamicEnabled:true,channel:'in_person',
      loadAssets:async characterId=>({characterId}),createDynamic:async()=>({draw(dt){samples.push({slot,timestamp,dt});},dispose(){},async replaceAssets(){wall+=236;}})});
    const frame=i=>{slot=i;const exact=origin+i*1000/refreshHz;
      timestamp=Math.round((exact+jitter*((i*17%5)-2)/2)/quantum)*quantum;wall=exact+2+(i*37%101)/100;
      const frames=[...e.frames.values()];e.frames.clear();frames.forEach(fn=>fn(timestamp));};
    stage.setParticipants({...scope,characterIds:ids});await flush();samples.length=0;
    const fps=refreshHz;
    const check=phase=>{const steady=samples.filter(x=>x.slot>slot-refreshHz*4);
      assert.equal(steady.length,fps*4);
      for(let i=1;i<steady.length;i++){
        assert.equal(steady[i].slot-steady[i-1].slot,refreshHz/fps);
        assert.ok(Math.abs(steady[i].dt*1000-(steady[i].timestamp-steady[i-1].timestamp))<1e-8);
      }
      t.diagnostic(JSON.stringify({quantized:true,refreshHz,fps,quantum,origin,jitter,phase,frames:steady.length,
        measuredFps:(steady.length-1)*1000/(steady.at(-1).timestamp-steady[0].timestamp),unevenRefreshIntervals:0}));};
    for(let i=0;i<=refreshHz*6;i++)frame(i);check('before');
    await stage.presentUtterance(utterance(ids[3],0));await flush();samples.length=0;
    for(let i=Math.ceil((wall-origin)*refreshHz/1000);i<=refreshHz*13;i++)frame(i);check('after');stage.dispose();
  }
});
test('disabled, text and reduced-motion stages make zero dynamic requests and retain static expression', async () => {
  for (const flags of [{}, { dynamicEnabled: true, channel: 'text' }, { dynamicEnabled: true, channel: 'in_person', reducedMotion: true }]) {
    const e = environment(); let requests = 0, factories = 0;
    const c = createCharacterStage({ ...e, mode: 'gathering', characterIds: ids, loadAssets: async () => { requests++; return {}; },
      createDynamic: async () => { factories++; return { draw() {}, dispose() {} }; }, ...flags });
    c.setParticipants({ ...scope, characterIds: ids }); await c.presentUtterance(utterance(ids[3], 0, {stageMotion:'startle'}));
    await flush(); assert.equal(requests, 0); assert.equal(factories, 0); assert.equal(e.values.at(-1).expressionState, 'happy');
    c.dispose(); c.dispose(); assert.equal(e.host.children.length, 0); assert.equal(e.listeners.size, 0); assert.equal(e.mediaListeners.size, 0);
  }
});
test('late renderer is disposed after a scene change, stale asset loads cannot replace the new scene', async () => {
  const e = environment(), pending = []; let releases = 0, creates = 0;
  const c = createCharacterStage({ ...e, mode: 'single', characterIds: ids, dynamicEnabled: true, channel: 'in_person',
    loadAssets: async id => ({ characterId: id }), createDynamic: () => { creates++; return new Promise(resolve => pending.push(resolve)); } });
  c.setParticipants({ ...scope, characterIds: [ids[0]] }); await flush();
  c.setParticipants({ sceneKey: 'other', epoch: 2, characterIds: [ids[1]] }); await flush();
  let staleDraws = 0;
  pending[0]({ dispose() { releases++; }, draw() { staleDraws++; } }); await flush();
  assert.equal(staleDraws, 0);
  assert.equal(releases, 1); assert.equal(creates, 2);
  pending[1]({ dispose() { releases++; }, draw() {} }); await flush(); assert.equal(e.frames.size, 1);
  c.dispose(); assert.equal(releases, 2); assert.equal(e.frames.size, 0);
});

test('mobile controller draws every refresh with the original 2048 pages, pause closes immediately and never catches up', async () => {
  const e = environment(), samples = [], tiers = [];
  const c = createCharacterStage({ ...e, mobile: true, mode: 'single', characterIds: ids, dynamicEnabled: true, channel: 'in_person',
    loadAssets: async (id,tier) => { tiers.push(tier); return {}; }, createDynamic: async () => ({ draw(dt,snapshot) { samples.push({dt,snapshot}); }, dispose() {} }) });
  c.setParticipants({ ...scope, characterIds: [ids[0]] }); await flush();
  samples.length = 0;
  for (let i=0; i<=1650; i++) { const frames=[...e.frames.values()]; e.frames.clear(); frames.forEach(fn=>fn(i*1000/165)); }
  assert.ok(samples.length >= 1650 && samples.length <= 1651); assert.deepEqual(tiers,[2048]);
  const u=utterance(ids[0],0); await c.presentUtterance(u); c.setSpeaking({...u,speaking:true});
  assert.equal(samples.at(-1).snapshot.characters[0].speaking,true);
  c.pause(); assert.equal(samples.at(-1).snapshot.characters[0].speaking,false); assert.equal(e.frames.size,0);
  c.setSpeaking({...u,speaking:false}); c.resume(); assert.equal(samples.at(-1).snapshot.characters[0].speaking,false);
  const frames=[...e.frames.values()]; e.frames.clear(); frames.forEach(fn=>fn(90000)); assert.equal(samples.at(-1).dt,0); c.dispose();
});
test('visibility, context loss, resource failure and preference changes fall back without stranding RAF', async () => {
  for (const failure of ['context', 'resource', 'motion']) {
    const e = environment(), statuses = []; let lost, releases = 0;
    const c = createCharacterStage({ ...e, mode: 'single', characterIds: ids, dynamicEnabled: true, channel: 'in_person', onStatus: s => statuses.push(s),
      loadAssets: async () => { if (failure === 'resource') throw Error('synthetic failure'); return {}; },
      createDynamic: async o => { lost = o.onLost; return { draw() {}, dispose() { releases++; } }; } });
    c.setParticipants({ ...scope, characterIds: [ids[0]] }); await flush();
    if (failure !== 'resource') {
      e.doc.hidden = true; e.listeners.get('visibilitychange')(); assert.equal(e.frames.size, 0);
      e.doc.hidden = false; e.listeners.get('visibilitychange')(); assert.equal(e.frames.size, 1);
      if (failure === 'context') lost(); else { e.media.matches = true; e.mediaListeners.get('change')(); }
      assert.equal(releases, 1);
    }
    assert.equal(statuses.at(-1).renderer, 'static'); assert.equal(e.frames.size, 0); c.dispose();
  }
});


test('gathering controller prewarms the next member after ready and cancels on pause',async()=>{
  const e=environment(),prepared=[];let cancelled=0;
  const stage=createCharacterStage({...e,mode:'gathering',characterIds:ids,dynamicEnabled:true,channel:'in_person',
    loadAssets:async characterId=>({characterId}),createDynamic:async()=>({draw(){},dispose(){},prepareAsset:async asset=>prepared.push(asset.characterId),cancelPreparation:()=>cancelled++})});
  try{
    stage.setParticipants({sceneKey:'warm',epoch:1,characterIds:ids});await flush();await new Promise(r=>setTimeout(r,10));
    assert.deepEqual(prepared,[ids[3]]);stage.pause();assert.equal(cancelled,1);
  }finally{stage.dispose();}
});
