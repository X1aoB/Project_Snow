// Local candidate verification against all approved expression rigs, without a GPU.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import {pathToFileURL} from 'node:url';
import {createHash} from 'node:crypto';
import {loadApprovedController} from '../public_frontend/modules/character-stage/approved-source.mjs';
import {createReactionOverlay} from '../public_frontend/modules/character-stage/reaction-overlay.mjs';

const [reserve, approved, candidate, destination] = process.argv.slice(2);
if (!destination || fs.existsSync(destination)) throw Error('Usage: RESERVE APPROVED CANDIDATE NEW-REPORT');
const pub = path.resolve(approved,'public'), overlayDir = path.resolve(candidate,'public');
const digest = bytes => createHash('sha256').update(bytes).digest('hex');
function read(dir, ref) {
  const bytes=fs.readFileSync(path.join(dir, typeof ref==='string'?ref:ref.path));
  if (ref.sha256) assert.equal(digest(bytes), ref.sha256);
  return JSON.parse(bytes);
}
const index = read(overlayDir,'index.json'), catalog = read(pub,'index.json');
const {stubLoader} = await import(pathToFileURL(path.resolve(reserve,'prototype/tools/anim-style/lib.mjs')));
const spine = (await import(pathToFileURL(path.join(pub,'spine-webgl-3.8.95.mjs')))).default;
const poseKeys = ['x','y','rotation','scaleX','scaleY','shearX','shearY'];
function bonePose(bone) { return poseKeys.map(key=>bone[key]); }
function slotPose(slot) {
  return [slot.getAttachment()?.name,slot.color.r,slot.color.g,slot.color.b,slot.color.a,...slot.deform];
}
function snapshot(skeleton) {
  return {bones:skeleton.bones.map(bonePose),slots:skeleton.slots.map(slotPose),
    order:skeleton.drawOrder.map(s=>s.data.index)};
}
function checkProtected(skeleton, base, bones, slots) {
  skeleton.bones.forEach((b,i)=>{
    if (!bones.has(b.data.name)) assert.deepEqual(bonePose(b),base.bones[i],b.data.name);
  });
  skeleton.slots.forEach((s,i)=>{
    if (!slots.has(s.data.name)) assert.deepEqual(slotPose(s),base.slots[i],s.data.name);
  });
  assert.deepEqual(skeleton.drawOrder.map(s=>s.data.index),base.order);
}
function checkDonorSlots(skeleton, raw) {
  for (const [name,timelines] of Object.entries(raw?.slots || {})) {
    const slot=skeleton.findSlot(name), key=timelines.attachment[0].name;
    const attachment=key?skeleton.getAttachment(slot.data.index,key):null;
    assert.equal(slot.getAttachment(),attachment,name);
    assert.ok(Math.abs(slot.color.a-parseInt(timelines.color[0].color.slice(-2),16)/255)<1e-6,name);
  }
}
const rows=[];
for (const [id, ref] of Object.entries(index.characters)) {
  const entry=read(overlayDir,ref), manifest=read(pub,catalog.characters[id]);
  const row={characterId:id,expressions:0,combinations:0,speechSamples:0,endpoints:0,originalFaces:0};
  for (const expression of index.expressions) {
    const recipe=manifest.states[expression==='neutral'?'gentle_smile':expression];
    const reader=new spine.SkeletonJson(stubLoader(spine));
    const raw=read(pub,recipe.rig);
    const clips=Object.fromEntries(Object.entries(recipe.clips).map(([name,file])=>[name,read(pub,file)]));
    const data=reader.readSkeletonData({...raw,animations:clips});
    const make=await loadApprovedController(recipe,file=>import(pathToFileURL(path.join(pub,file))));
    const ctrl=make(spine,data,read(pub,recipe.descriptor)), skeleton=new spine.Skeleton(data);
    if (expression!=='neutral') ctrl.trigger(recipe.trigger,0);
    const overlay=createReactionOverlay(spine,reader,data,entry,index.rules);
    for (const motion of index.motions) {
      const {attack,end}=entry.timing[motion];
      for (const [variant,state] of Object.entries(index.rules[motion][expression])) {
        const face=entry.faces[state];
        for (const [time,speaking] of [[attack,false],[attack,true],[end,false]]) {
          ctrl.apply(skeleton,.85+time);
          const base=snapshot(skeleton);
          const args={motion,expression,variant,time,speaking};
          assert.equal(overlay.apply(skeleton,args),true);
          const allowedBones=new Set(), allowedSlots=new Set();
          if (time<end) {
            for (const key of Object.keys(entry.motions[motion].bones)) allowedBones.add(key);
            if (face) {
              for(const part of ['eyes',...(!speaking&&face.mouthSource?['mouth']:[])]) {
                for(const key of Object.keys(face[part].bones)) allowedBones.add(key);
                for(const key of entry.slotGroups[part]) allowedSlots.add(key);
                checkDonorSlots(skeleton,face[part]);
              }
            }
          }
          checkProtected(skeleton,base,allowedBones,allowedSlots);
          skeleton.updateWorldTransform();
          for (const b of skeleton.bones) assert.ok([b.worldX,b.worldY,b.a,b.b,b.c,b.d].every(Number.isFinite),b.data.name);
          overlay.restore();
          assert.deepEqual(snapshot(skeleton),base,entry.gameId+'/'+expression+'/'+motion+'/'+variant);
          if(speaking)++row.speechSamples;
          if(time===end)++row.endpoints;
        }
        ++row.combinations;
        if(state===null)++row.originalFaces;
      }
    }
    ++row.expressions;
  }
  rows.push(row);console.log(entry.gameId,row.combinations,'expression/motion/variant cases');
}
fs.mkdirSync(path.dirname(destination),{recursive:true});
fs.writeFileSync(destination,JSON.stringify({
  schema:'snow.spine.reaction-layer-check/1',indexSha256:digest(fs.readFileSync(path.join(overlayDir,'index.json'))),
  expressionAgeAtTrigger:.85,rows,
},null,2)+'\n',{flag:'wx'});
