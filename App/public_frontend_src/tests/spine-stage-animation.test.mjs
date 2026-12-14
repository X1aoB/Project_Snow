import test from 'node:test';
import assert from 'node:assert/strict';
import { prepareAnimations, ActorAnimation, motionAt } from '../spine-stage/animation.mjs';
import { memoryEstimate, MiB, TEXTURE_LIMIT } from '../spine-stage/memory.mjs';
const fixture = () => ({ bones:[{name:'root'},{name:'arm',parent:'root'},{name:'talk',parent:'root'},{name:'close',parent:'root'},{name:'eye',parent:'root'}],
  slots:[{name:'talkSlot',bone:'talk'},{name:'eyeSlot',bone:'eye'}], animations:{
    idle:{ bones:{arm:{rotate:[{angle:3}]},talk:{scale:[{x:1,y:1},{time:1,x:0.2,y:0.2}]}},slots:{talkSlot:{attachment:[{name:'talk'}]}},deform:{default:{talkSlot:{talk:[{vertices:[1,2]}]}}}},
    enter:{bones:{arm:{rotate:[{angle:10}]}}}, xj_face:{bones:{eye:{rotate:[{angle:5}]}}}, xj_hold:{bones:{eye:{rotate:[{angle:8}]}}} } });
const mapping = { neutral:{loop:'idle'}, happy:{loop:'idle',enter:'enter',face:'xj_face',hold:'xj_hold',talk_source:'idle',approved:true} };
test('three-track preparation leaves input unchanged and excludes every talk timeline from the body',()=>{
  const input=fixture(), before=JSON.stringify(input), p=prepareAnimations(input,mapping,{gameId:'001'});
  assert.equal(JSON.stringify(input),before);
  const body=p.json.animations[p.entries.happy.loop], talk=p.json.animations[p.entries.happy.talk];
  assert.deepEqual(body.bones.arm,input.animations.idle.bones.arm); assert.equal(body.bones.talk.scale[0].x,0);
  assert.equal(body.slots.talkSlot,undefined); assert.equal(body.deform.default.talkSlot,undefined);
  assert.equal(talk.bones.arm,undefined); assert.deepEqual(talk.slots.talkSlot,input.animations.idle.slots.talkSlot);
  assert.equal(talk.bones.close.scale[0].x,0); assert.equal(body.bones.close.scale[0].x,1);
});
test('unapproved mappings fall back; draft opt-in is explicit; 007 and 015 cannot animate the mouth',()=>{
  const draft={neutral:mapping.neutral,happy:{...mapping.happy,approved:false}};
  assert.equal(prepareAnimations(fixture(),draft).entries.happy.fallback,true);
  assert.equal(prepareAnimations(fixture(),draft,{allowDraft:true}).entries.happy.fallback,false);
  for(const gameId of ['007','015']) assert.equal(prepareAnimations(fixture(),mapping,{gameId}).entries.happy.talk,null);
  const bad=fixture();bad.animations.xj_face.bones.talk={rotate:[]};assert.throws(()=>prepareAnimations(bad,mapping));
});
test('mouth with no explicit scale timeline is shown over the hidden body group',()=>{
  const f=fixture();delete f.animations.idle.bones.talk;
  const p=prepareAnimations(f,mapping);
  assert.deepEqual(p.json.animations[p.entries.neutral.talk].bones.talk.scale,[{x:1,y:1}]);
});
function state() {
  const tracks=[], queued=[];
  return {tracks,queued,getCurrent:i=>tracks[i],setAnimation(i,name,loop){return tracks[i]={animation:{name,duration:2},trackTime:0,loop};},
    addAnimation(i,name,loop,delay){const value={i,name,loop,delay};queued.push(value);return value;},
    setEmptyAnimation(i,mix){tracks[i]=null;return {mixDuration:mix};}};
}
test('oneshot queues body loop and face hold, mouth toggles affect only track 2 and keep the expression',()=>{
  const p=prepareAnimations(fixture(),mapping), s=state(), a=new ActorAnimation(s,p);
  a.sync({expressionState:'happy',speaking:true},true);
  assert.equal(s.tracks[0].animation.name,p.entries.happy.enter);assert.equal(s.tracks[1].animation.name,'xj_face');
  assert.deepEqual(s.queued.map(x=>x.name),[p.entries.happy.loop,'xj_hold']);
  const body=s.tracks[0],face=s.tracks[1]; a.mouthTo(false);
  assert.equal(s.tracks[0],body);assert.equal(s.tracks[1],face);assert.equal(s.tracks[2],null);
  a.sync({expressionState:'happy',speaking:false});assert.equal(s.queued.length,2);
});
test('history skips enter; actor-local motions settle and residency counts decoded, cache and DPR buffers',()=>{
  const p=prepareAnimations(fixture(),mapping),s=state();new ActorAnimation(s,p).sync({expressionState:'happy',speaking:false},false);
  assert.equal(s.tracks[0].animation.name,p.entries.happy.loop);
  assert.notEqual(motionAt('tremble',0.2).x,0);assert.equal(motionAt('none',0.2).scale,1);
  for(const m of ['lean_in','tremble','recoil','startle']) assert.deepEqual(motionAt(m,1),{x:0,y:0,scale:1});
  const m=memoryEstimate({textureBytes:12*MiB,cacheBytes:8*MiB,encodedBytes:3*MiB,width:780,height:1240});
  assert.equal(m.decodedBytes,12*MiB);assert.equal(m.canvasBytes,780*1240*8);assert.ok(m.totalBytes>35*MiB);
  assert.equal(memoryEstimate({textureBytes:TEXTURE_LIMIT+MiB,width:1,height:1}).withinBudget,false);
  assert.equal(memoryEstimate({textureBytes:12*MiB,width:10000,height:10000}).withinBudget,false);
});

test('preserve nonzero closed-mouth scale curves, and choose pair mix and a distinct talk_source',()=>{
  const f=fixture();f.animations.idle.bones.close={scale:[{x:0.7,y:0.83},{time:1,x:1,y:1,curve:'stepped'}]};
  const m={...mapping,happy:{loop:'enter',talk_source:'idle',mix:{idle:1.5},approved:true}};
  const p=prepareAnimations(f,m),s=state(),a=new ActorAnimation(s,p);
  assert.deepEqual(p.json.animations[p.entries.neutral.loop].bones.close.scale,f.animations.idle.bones.close.scale);
  s.tracks[0].trackTime=3.4;a.sync({expressionState:'happy',speaking:true},true);
  assert.equal(s.tracks[0].mixDuration,1.5);assert.ok(Math.abs(s.tracks[0].trackTime-1.4)<1e-9);
  assert.equal(s.tracks[2].animation.name,p.entries.neutral.talk);
  f.animations.idle.bones.close.scale[0].x=0;assert.throws(()=>prepareAnimations(f,m),/closed_mouth_hidden/);
});
