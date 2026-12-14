import assert from 'node:assert/strict';
import test from 'node:test';
import {capturePart, faceRule, rigInfo} from '../../scripts/build_spine_reactions.mjs';

test('the donor changes only where the current expression needs a different face', () => {
  assert.deepEqual(faceRule('lean_in','neutral'),{standard:'focused',soft:'gentle_smile'});
  assert.deepEqual(faceRule('lean_in','happy'),{standard:null});
  assert.deepEqual(faceRule('startle','happy'),{standard:'surprised'});
  assert.deepEqual(faceRule('startle','surprised'),{standard:null});
  assert.deepEqual(faceRule('tremble','embarrassed'),{standard:null});
  assert.deepEqual(faceRule('tremble','happy'),{standard:'concerned'});
  for (const mood of ['angry','confused','annoyed']) assert.deepEqual(faceRule('recoil',mood),{standard:null});
  assert.deepEqual(faceRule('recoil','concerned'),{standard:'surprised',soft:null});
  assert.throws(()=>faceRule('lean_in','missing'),/Unknown expression/);
});

function rig(withCustom = true) {
  const skin = {
    eye:{eye:{type:'mesh',uvs:[0,0],vertices:[0,0]}},
    hand:{hand:{type:'mesh',uvs:[0,0],vertices:[2,1,0,0,.5,2,0,0,.5]}},
    mouth:withCustom ? {lip:{type:'mesh',uvs:[0,0],vertices:[4,3]}} : {},
  };
  return {bones:[{name:'root'},{name:'eyelid',parent:'root'},{name:'hand',parent:'root'},
    {name:'mouth',parent:'root'}],slots:[{name:'eye',bone:'eyelid'},{name:'hand',bone:'hand'},
    {name:'mouth',bone:'mouth'}],skins:[{name:'default',attachments:skin}]};
}

function sampleRig(raw) {
  const color = {r:1,g:1,b:1,a:1};
  const bones = raw.bones.map(row => {
    const data = {...row,x:0,y:0,rotation:0,scaleX:1,scaleY:1,shearX:0,shearY:0};
    return {...data,data,rotation:5};
  });
  const attachments = [{name:'eye',vertices:[0,0]},null,{name:'lip',vertices:[4,3]}];
  const slots = raw.slots.map((slot,index)=>({data:{...slot,index},color,
    getAttachment:()=>attachments[index],deform:index === 2 ? [6,2] : []}));
  return {bones, slots, getAttachment:(index,key) => key === attachments[index]?.name ? attachments[index] : null};
}

test('a face bone also weighted to a hand mesh cannot be projected onto the current gesture', () => {
  const raw = rig(), info = rigInfo(raw), mask = new Set(['eye']);
  const {raw:face,complete} = capturePart(sampleRig(raw),info,[info],mask,mask);
  assert.equal(complete,true);
  assert.deepEqual(face.bones,{});
  assert.deepEqual(Object.keys(face.slots),['eye']);
});

test('a nonportable visible lip requires a fallback and deforms retain their setup-relative offsets', () => {
  const base = rig(), info = rigInfo(base), mask = new Set(['mouth']);
  const skeleton = sampleRig(base);
  const result = capturePart(skeleton,info,[info],mask,mask);
  assert.equal(result.complete,true);
  assert.deepEqual(result.raw.deform.default.mouth.lip,[{vertices:[2,-1]}]);
  const older = rigInfo(rig(false));
  const fallback = capturePart(skeleton,info,[info,older],mask,mask);
  assert.equal(fallback.complete,false);
  assert.equal(fallback.raw.slots.mouth.attachment[0].name,null);
  assert.deepEqual(fallback.raw.deform.default,{});
});
