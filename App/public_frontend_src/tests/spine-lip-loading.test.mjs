import test from 'node:test';
import assert from 'node:assert/strict';
import {speechEnvelope} from '../../public_frontend/modules/speech-timeline.js';
import {prepareSingleStage} from '../../public_frontend/modules/character-stage/product.mjs';
import {prepareAnimationSteps, ActorAnimation} from '../../public_frontend/modules/character-stage/animation.mjs';
import {consumeSteps} from '../../public_frontend/modules/character-stage/preparation.mjs';
import {conversationPoses} from '../../public_frontend/modules/character-stage/costume-poses.mjs';

import {verifiedBytes,sha256} from '../../public_frontend/modules/character-stage/resources.mjs';

// Streams use the test clock. Never slow down a real browser or service.
function fakeDownload(t,steps) {
  return async (_url,{signal}) => ({
    ok:true,headers:new Headers(),
    body:{ getReader:()=>({
      async read() {
        if (!steps.length) return {done:true};
        const [delta,chunk]=steps.shift();
        t.mock.timers.tick(delta);
        if (signal.aborted) throw new DOMException('Aborted','AbortError');
        return {done:false,value:Uint8Array.from(chunk)};
      },
      async cancel(){}
    })}
  });
}
test('an active portrait transfer can span several timeout windows without redownloading',async t=>{
  t.mock.timers.enable({apis:['setTimeout']});
  const body=Uint8Array.of(1,2,3),file={bytes:body.length,sha256:await sha256(body),path:'a.bin'};
  const fetcher=fakeDownload(t,[[8500,[1]],[9000,[2]],[10000,[3]]]);
  assert.deepEqual(await verifiedBytes('https://stage.invalid/',file,null,{fetcher}),body);
});
test('stalled, empty and unbounded portrait streams still cancel',async t=>{
  t.mock.timers.enable({apis:['setTimeout']});
  const cases=[[[12001,[1]]],[[500,[1]],[7500,[]],[5000,[2]]],Array.from({length:5},()=>[10500,[1]])];
  for (const steps of cases) {
    const data=Uint8Array.from(steps.flatMap(([,chunk])=>chunk));
    const file={bytes:data.length,sha256:await sha256(data),path:'a.bin'};
    await assert.rejects(verifiedBytes('https://stage.invalid/',file,null,{fetcher:fakeDownload(t,steps)}),{name:'AbortError'});
  }
});

function samples(level) {
  const sampleRate = 24000;
  const silence = new Float32Array(sampleRate), speech = silence.slice();
  for (let i = 0; i < sampleRate; ++i) {
    const t = i / sampleRate;
    if (t < .24 || t > .65) speech[i] = level * Math.sin(t * 2 * Math.PI * 210);
  }
  return { length:sampleRate, sampleRate, numberOfChannels:2, getChannelData:i=>i ? speech : silence };
}
test('quiet speech tracks the audio clock through pauses and ordinary volume remains audible',()=>{
  for (const level of [.1, .006, .001]) {
    const speaking=speechEnvelope(samples(level));
    assert.deepEqual([-.01,.07,.20,.32,.50,.75,.98,1,1.1].map(speaking),
      [false,true,true,false,false,true,true,false,false]);
  }
});
test('silence and low-level noise are not speech and a missing PCM buffer is not fatal',()=>{
  for (const amp of [0,.00005]) assert.equal(speechEnvelope(samples(amp))(.1),false);
  assert.equal(speechEnvelope({}),null);
  assert.equal(speechEnvelope({...samples(1),getChannelData(){throw Error('unavailable');}}),null);
});
function trip(t) {
  const old=globalThis.location;
  globalThis.location={origin:'https://stage.invalid'};
  t.after(()=>{if(old)globalThis.location=old;else delete globalThis.location;});
  const requests=[];
  const wardrobe={revision:2,bind(){return async (id,tier,signal)=>{
    requests.push({id,tier,signal});return {id};
  }}};
  const prepared=prepareSingleStage({characterId:'a',wardrobe});
  return {requests,wardrobe,prepared};
}
test('an explicit visit hands off the same selected 2048 asset once and releases ownership',async t=>{
  const {requests,wardrobe,prepared}=trip(t);
  const live=prepared.take('a',wardrobe);
  assert.equal(prepared.take('a',wardrobe),null);
  prepared.discard();
  assert.equal(requests[0].signal.aborted,false);
  const data=await live.options.loadAssets('a',2048,new AbortController().signal);
  assert.deepEqual(data,{id:'a'});assert.equal(requests.length,1);
  assert.equal(requests[0].tier,2048);
  live.source.dispose();
  assert.equal(requests[0].signal.aborted,true);
});
for(const change of ['cancel','actor','costume','account']) {
  test('abandoned visit cannot overwrite the next portrait on '+change,t=>{
    const {requests,wardrobe,prepared}=trip(t);
    if(change==='costume')wardrobe.revision++;
    if(change==='cancel')prepared.discard();
    assert.equal(prepared.take(change==='actor'?'b':'a',change==='account'?{...wardrobe}:wardrobe),null);
    assert.equal(requests[0].signal.aborted,true);
    assert.equal(prepared.take('a',wardrobe),null);
  });
}
test('an unlit talk mesh leaves the resting lip in place and mask restoration is exact',()=>{
  const model=Object.create(ActorAnimation.prototype);
  Object.assign(model,{prepared:{slotMask:{talk:[1],closed:[0]}},speaking:true,
    entry:{talk:'live'},masked:[],alphas:[]});
  const skeleton={slots:[{attachment:{},color:{a:1}},{attachment:{},color:{a:0}}]};
  model.maskMouth(skeleton);assert.equal(skeleton.slots[0].color.a,1);model.unmaskMouth();
  skeleton.slots[1].color.a=1;
  model.maskMouth(skeleton);assert.equal(skeleton.slots[0].color.a,0);model.unmaskMouth();
  assert.equal(skeleton.slots[0].color.a,1);
});
test('the two extra pairs on the reviewed 002b rig stay exclusive, and no hand slot moves',()=>{
  const slots=[{name:'BSzui',bone:'root'},{name:'BSzui2',bone:'root'},{name:'YCzui',bone:'root'},
    {name:'YCzui2',bone:'root'},{name:'hand',bone:'root'},{name:'regular',bone:'talk_bone'}];
  const source={bones:[{name:'root'},{name:'talk_bone',parent:'root'}],slots,
    animations:{idle:{slots:{BSzui2:{color:[{color:'ffffffff'}]},hand:{color:[{color:'ffffffff'}]}}}}};
  const prepared=consumeSteps(prepareAnimationSteps(source,{neutral:{loop:'idle'}},
    {gameId:'002',lookId:'look-002b',localCostume:true,allowDraft:true}));
  assert.deepEqual(prepared.slotMask.closed,[0,2]);assert.deepEqual(prepared.slotMask.talk,[1,3,5]);
  const entry=prepared.entries.neutral;
  assert.ok(prepared.json.animations[entry.talk].slots.BSzui2);
  assert.ok(prepared.json.animations[entry.loop].slots.hand);
});
test('008c-02 attaches a detached mesh on the speech track only, never on other outfits',()=>{
  for(const lookId of ['look-008c-02','look-008']){
    const source={bones:[{name:'root'},{name:'close_bone',parent:'root'}],
      slots:[{name:'lip',bone:'close_bone',attachment:'own'}],
      animations:{idle:{slots:{lip:{attachment:[{time:0,name:null}]}}},cycle:{slots:{lip:{color:[{color:'ffffffff'}]}}}}};
    const prepared=consumeSteps(prepareAnimationSteps(source,{neutral:{loop:'idle',lip_cycle:'cycle'}},
      {gameId:'008',lookId,localCostume:true,allowDraft:true}));
    const track=prepared.json.animations[prepared.entries.neutral.talk].slots.lip;
    assert.equal(track.attachment?.[0].name,lookId==='look-008c-02'?'own':undefined);
    assert.equal(source.animations.cycle.slots.lip.attachment,undefined);
  }
});
test('020 can reuse its own thinking lips without changing the outfit-specific pose or input',()=>{
  const src={neutral:{loop:'idle'},thinking:{loop:'think',talk_source:'voice'},confused:{loop:'doubt',hold:'brow'}};
  const next=conversationPoses(src,'020','look-020');
  assert.deepEqual(next.confused,{loop:'doubt',hold:'brow',talk_source:'voice'});
  assert.equal(src.confused.talk_source,undefined);
  assert.equal(conversationPoses(src,'020','look-020a').confused.talk_source,undefined);
});
