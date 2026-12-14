import test from 'node:test';
import assert from 'node:assert/strict';
import {createReactionOverlay} from '../../public_frontend/modules/character-stage/reaction-overlay.mjs';

// Two incompatible mouth slots model a current gesture from a newer rig and a
// donor from an earlier one. All timing and artwork in this fixture are synthetic.
const timing = {attack:.16,releaseStart:.4,end:.65};
function fixture(gameId='001') {
  const names=['eye','mouth','custom-mouth','talk'];
  const bones=['torso','brow','arm'];
  const data={animations:[],slots:names.map(name=>({name})),findSlotIndex:name=>names.indexOf(name),findBoneIndex:name=>bones.indexOf(name)};
  const rawFace=(target,brow)=>({
    sampleTime:0,eyes:{bones:{brow},slots:{eye:{art:target}},deform:{eye:[1,3]}},
    mouth:{slots:{mouth:{art:target+'-mouth'}},deform:{mouth:[3,5]}},
  });
  const entry={gameId,slotGroups:{eyes:['eye'],mouth:['mouth','custom-mouth','talk','absent-in-this-rig']},
    faces:{surprised:rawFace('wide',10),focused:rawFace('narrow',-4)},timing:{startle:timing},
    motions:{startle:{bones:{torso:3},duration:.5}}};
  const rules={startle:{happy:{standard:'surprised',soft:'focused'},surprised:{standard:null}}};
  const reader={readAnimation(raw,name){
    data.animations.push({name,duration:raw.duration||0,apply(sk,from,t,loop,events,alpha,blend){
      for(const [bone,value] of Object.entries(raw.bones||{})){
        const target=sk.bones[bones.indexOf(bone)];
        target.x+=alpha*(blend==='add'?value:value-target.x);
      }
      for(const [name,{art}] of Object.entries(raw.slots||{})){
        const slot=sk.slots[names.indexOf(name)];slot.setAttachment(art);slot.color.a=1;
      }
      for(const [name,vertices] of Object.entries(raw.deform||{})){
        const slot=sk.slots[names.indexOf(name)];slot.deform=vertices.map((v,i)=>(slot.deform[i]||0)*(1-alpha)+v*alpha);
      }
    }});
  }};
  const mix={MixBlend:{replace:'replace',add:'add'},MixDirection:{mixIn:0}};
  const overlay=createReactionOverlay(mix,reader,data,entry,rules);
  function sampleGesture(age,speaking=false){
    return {bones:[{x:age*2},{x:1},{x:15+age*4}],slots:names.map((name,i)=>({
      color:{r:1,g:1,b:1,a:[1,0,!speaking?1:0,speaking?1:0][i],set(r,g,b,a){Object.assign(this,{r,g,b,a});}},
      attachment:name,getAttachment(){return this.attachment;},setAttachment(a){if(a!==this.attachment){this.attachment=a;this.deform.length=0;}},
      deform:[age,age+.1],
    }))};
  }
  return {overlay,data,sampleGesture};
}
const cue={motion:'startle',expression:'happy'};

test('running gesture keeps its clock and arm while the additive body and chosen donor peak and return',()=>{
  const {overlay,sampleGesture,data}=fixture();
  for(const time of [0,.08,.2,.52,.65,1,.2]){
    const sk=sampleGesture(.85+time),initial=sk.bones.map(b=>b.x),initialFFD=sk.slots.map(slot=>slot.deform.slice());
    assert.equal(overlay.apply(sk,{...cue,time}),true);
    assert.equal(sk.bones[2].x,initial[2]);
    assert.equal(sk.bones[0].x,initial[0]+(time>0&&time<.5?3:0));
    if(time===.2){
      assert.equal(sk.bones[1].x,10);assert.equal(sk.slots[0].attachment,'wide');
      assert.deepEqual(sk.slots.slice(1).map(s=>s.color.a),[1,0,0]);
    }else if(time===.08||time===.52)assert.ok(sk.bones[1].x>1&&sk.bones[1].x<10);
    else assert.deepEqual(sk.bones.map(b=>b.x),initial);
    overlay.restore();
    assert.deepEqual(sk.bones.map(b=>b.x),initial);
    assert.deepEqual(sk.slots.map(s=>s.attachment),['eye','mouth','custom-mouth','talk']);
    assert.deepEqual(sk.slots.map(s=>s.deform),initialFFD);
    assert.deepEqual(sk.slots.map(s=>s.color.a),[1,0,1,0]);
  }
  assert.equal(data.animations.length,0);
});

test('chosen variant, retain-original cells, and absent cells select exactly their declared face',()=>{
  const {overlay,sampleGesture}=fixture();
  for(const [expression,variant,art,brow,handled] of [
    ['happy','soft','narrow',-4,true],['surprised','standard','eye',1,true],
    ['surprised','soft','eye',1,false],['unknown','standard','eye',1,false],
  ]){
    const sk=sampleGesture(1);
    assert.equal(overlay.apply(sk,{...cue,expression,variant,time:.25}),handled);
    assert.equal(sk.slots[0].attachment,art);assert.equal(sk.bones[1].x,brow);overlay.restore();
  }
});

test('speech and both closed-mouth characters retain their own mouth and use the reaction eyes',()=>{
  for(const id of ['001','007','015']){
    const speaking=id==='001',{overlay,sampleGesture}=fixture(id);
    const sk=sampleGesture(1,speaking),before=sk.slots.slice(1).map(s=>[s.attachment,s.color.a,...s.deform]);
    overlay.apply(sk,{...cue,time:.25,speaking});
    assert.equal(sk.slots[0].attachment,'wide');assert.equal(sk.bones[1].x,10);
    assert.deepEqual(sk.slots.slice(1).map(s=>[s.attachment,s.color.a,...s.deform]),before);overlay.restore();
  }
});
