import test from 'node:test';
import assert from 'node:assert/strict';
import {bubuEyeMotion, prepareAnimations} from '../../public_frontend/modules/character-stage/animation.mjs';
import {createReactionOverlay} from '../../public_frontend/modules/character-stage/reaction-overlay.mjs';
import {ActorPlayback} from '../../public_frontend/modules/character-stage/playback.mjs';

const curve = (x, time = 1) => [{time:0}, {time:time-.1}, {time,x}];
const eyes = (time=1) => ({rotate:[{time:0}, {time:time-.1}, {time,angle:7}]});
const idle = {bones:{yan_l7:eyes(),meimao_l1:{translate:curve(3)},talk_bone:{translate:curve(9)}}};
const hold = {
  bones:{yan_l7:eyes(.8),meimao_l1:{translate:[{x:0,y:0}]},close_bone:{translate:curve(14)}},
  slots:{yan_l7:{attachment:[{name:'synthetic'}]}},
  deform:{default:{yan_l7:{a:curve(6)},talk_bone:{a:curve(9)}}},
};

test('020 maps only moving eye and brow curves from this rig, retaining the exact active face',()=>{
  const original = structuredClone([idle,hold]);
  const sample = bubuEyeMotion(idle, hold, idle);
  assert.equal(sample.time,.8);
  assert.deepEqual(Object.keys(sample.tracks.bones),['yan_l7','meimao_l1']);
  assert.deepEqual(sample.tracks.bones.meimao_l1.translate.at(-1),{time:.8,x:3});
  assert.deepEqual(Object.keys(sample.tracks.deform.default),['yan_l7']);
  assert.equal(sample.tracks.slots,undefined);
  assert.deepEqual([idle,hold],original);
  assert.equal(bubuEyeMotion({},null,idle),null);
  const moving = structuredClone(hold);
  moving.bones.meimao_l1.translate=curve(7,.8);
  assert.equal(bubuEyeMotion(idle,moving,idle).tracks.bones.meimao_l1.translate.at(-1).x,7);
  const custom=structuredClone(hold);
  custom.bones.meimao_l1.translate=[{x:6}];
  assert.equal(bubuEyeMotion(idle,custom,idle).tracks.bones.meimao_l1,undefined);
});

test('both approved outfits retain their own mapped motion, never borrowing one for a missing state or look',()=>{
  for(const [lookId,gameId,allowed] of [['look-020','020',true],['look-020a','020',true],
    ['look-020','019',false],['look-unknown','020',false]]){
    const rig={bones:[{name:'root'}],slots:[],animations:{idle,xj_happy:{bones:hold.bones}}};
    const {entries}=prepareAnimations(rig,{neutral:{loop:'idle'},happy:{loop:'idle',hold:'xj_happy'}},
      {gameId,lookId,allowDraft:true,localCostume:true});
    assert.equal(Boolean(entries.neutral.eyeMotion),allowed);
    assert.equal(entries.happy.eyeMotion?.time,allowed ? .8 : undefined);
    assert.equal(entries.angry.eyeMotion,undefined);
    assert.equal(entries.angry.fallback,true);
  }
});

function syntheticOverlay() {
  const names=['torso','yan_l7','meimao_l1','talk_bone'];
  const slot={color:{r:1,g:1,b:1,a:1,set(){}},deform:[2],getAttachment:()=>null,setAttachment(){}};
  const rig={slots:[slot],bones:names.map(()=>({x:0}))};
  const data={animations:[],findBoneIndex:n=>names.indexOf(n),findSlotIndex:n=>n==='yan_l7'?0:-1};
  const reader={readAnimation(raw,name){
    data.animations.push({duration:1,apply(s,from,time,loop,events,weight){
      for(const [b,c] of Object.entries(raw.bones||{})) {
        const v=(c.translate||c.rotate).at(-1);
        s.bones[names.indexOf(b)].x+=(v.angle||v.x)*weight;
      }
      if(raw.deform?.default?.yan_l7)slot.deform[0]+=6*weight;
    }});
  }};
  const sample=bubuEyeMotion(idle,hold,idle);
  const entry={gameId:'020',motions:{},timing:{}},rules={};
  for(const m of ['lean_in','tremble','recoil','startle']){
    entry.motions[m]={bones:{torso:{translate:curve(2)}}};
    entry.timing[m]={attack:.1,releaseStart:.35,end:.6};
    rules[m]={happy:{standard:null},sad:{standard:null}};
  }
  const overlay=createReactionOverlay({MixBlend:{},MixDirection:{}},reader,data,entry,rules,
    expression=>expression==='happy'?sample:null);
  return {rig,overlay,data};
}

test('020 repeated, interrupted and muted reactions restore the eye mesh and never touch speech or another face',()=>{
  const {rig,overlay,data}=syntheticOverlay(),playback=new ActorPlayback(null);
  rig.bones[3].x=23;
  const at=(eventKey,stageMotion,dt,speaking,expression='happy',live=true,paused=false)=>{
    playback.update({eventKey,stageMotion,live},paused,dt);
    overlay.apply(rig,{motion:playback.motion,expression,time:playback.motionTime,speaking});
    const result=rig.bones.map(b=>b.x);
    assert.equal(result[3],23);
    assert.equal(rig.slots[0].deform[0]>2,result[1]>0);
    overlay.restore();
    assert.deepEqual(rig.bones.map(b=>b.x),[0,0,0,23]);
    assert.deepEqual(rig.slots[0].deform,[2]);
    return result.slice(0,3);
  };
  const peak=at('one','startle',.08,false);
  assert.equal(peak[1],7);
  assert.deepEqual(at('one','startle',.18,true),[2,0,3]);
  assert.deepEqual(at('two','startle',.08,true),peak);
  assert.deepEqual(at('three','recoil',.25,true),[2,0,3]);
  assert.deepEqual(at('four','lean_in',.25,false),[2,7*.28,3]);
  assert.deepEqual(at('five','tremble',.25,true),[2,7*.15,3]);
  assert.deepEqual(at('five','tremble',.6,false),[0,0,0]);
  assert.deepEqual(at('six','startle',.08,true,'sad'),[2,0,0]);
  assert.deepEqual(at('history','startle',.08,true,'happy',false),[0,0,0]);
  assert.deepEqual(at('paused','startle',.08,true,'happy',true,true),[0,0,0]);
  assert.deepEqual(at('paused','startle',.08,true),[0,0,0]);
  assert.deepEqual(data.animations,[]);
});
