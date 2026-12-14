// Offline acceptance for the local generated package, using all approved rig versions.
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import {pathToFileURL} from 'node:url';

const [reserve, approved, bodies, candidate, output] = process.argv.slice(2);
if (!output || fs.existsSync(output)) throw Error('Expected RESERVE C-N9 C-N12 CANDIDATE NEW-REPORT');
const pub = path.resolve(approved,'public'), overlay = path.resolve(candidate,'public');
const read = file => JSON.parse(fs.readFileSync(file));
const sha = data => createHash('sha256').update(data).digest('hex');
function packed(root,ref) {
  const bytes = fs.readFileSync(path.join(root,ref.path));
  assert.equal(sha(bytes),ref.sha256);
  assert.equal(bytes.length,ref.bytes);
  return JSON.parse(bytes);
}
const {stubLoader} = await import(pathToFileURL(path.resolve(reserve,'prototype/tools/anim-style/lib.mjs')));
const spine = (await import(pathToFileURL(path.join(pub,'spine-webgl-3.8.95.mjs')))).default;
const index = read(path.join(overlay,'index.json')), approvedIndex = read(path.join(pub,'index.json'));
const previous = read(path.join(bodies,'public/motions.json'));
const results = [];
for (const [cid,ref] of Object.entries(index.characters)) {
  const actor = packed(overlay,ref), manifest = packed(pub,approvedIndex.characters[cid]);
  assert.equal(actor.characterId,cid);
  assert.equal(manifest.gameId,actor.gameId);
  // JSON.stringify canonicalizes the C-N12 Python writer's signed zeroes.
  assert.equal(JSON.stringify(actor.motions),JSON.stringify(previous[cid].motions));
  assert.deepEqual(actor.slotGroups.eyes.filter(s=>actor.slotGroups.mouth.includes(s)),[]);
  const row = {characterId:cid, gameId:actor.gameId, approvedRigs:0, expressions:0,
    motionChoices:0, closedMouth:['007','015'].includes(actor.gameId), mouthSubstitutions:[]};
  for (const [state,face] of Object.entries(actor.faces)) {
    if (row.closedMouth) assert.deepEqual(face.mouth,{});
    else if (state !== face.mouthSource) row.mouthSubstitutions.push([state,face.mouthSource]);
    assert(Object.keys(face.eyes.bones).length > 0);
    for (const part of [face.eyes,face.mouth]) {
      for (const [slot,tracks] of Object.entries(part.slots || {})) {
        assert.equal(tracks.attachment.length,1,slot);
        assert.equal(tracks.color.length,1,slot);
      }
    }
  }
  const tested = new Set();
  for (const expression of index.expressions) {
    const recipe = manifest.states[expression === 'neutral' ? 'gentle_smile' : expression];
    const rigKey = recipe.rig.sha256;
    if (!tested.has(rigKey)) {
      // Compile all four donors on every distinct target rig, including those
      // from older stages that have none of the newer custom lip attachments.
      const reader = new spine.SkeletonJson(stubLoader(spine));
      const data = reader.readSkeletonData(packed(pub,recipe.rig));
      for (const face of Object.values(actor.faces)) {
        for (const raw of [face.eyes,face.mouth]) {
          if (!Object.keys(raw).length) continue;
          reader.readAnimation(raw,'face',data);
          const animation = data.animations.pop();
          const skeleton = new spine.Skeleton(data);
          animation.apply(skeleton,0,0,false,null,1,spine.MixBlend.replace,spine.MixDirection.mixIn);
          skeleton.updateWorldTransform();
          for (const [name,slotRaw] of Object.entries(raw.slots)) {
            const slot = skeleton.findSlot(name), wanted = slotRaw.attachment[0].name;
            assert.equal(slot.getAttachment(),wanted ? skeleton.getAttachment(slot.data.index,wanted) : null);
            assert(slot.deform.every(Number.isFinite),'nonfinite mesh: ' + name);
          }
          for (const bone of skeleton.bones) assert([bone.a,bone.b,bone.c,bone.d,bone.worldX,bone.worldY].every(Number.isFinite));
        }
      }
      tested.add(rigKey);
    }
    for (const motion of index.motions) {
      const options = index.rules[motion][expression];
      assert(Object.hasOwn(options,'standard'));
      for (const state of Object.values(options)) {
        assert(state === null || Object.hasOwn(actor.faces,state));
        row.motionChoices++;
      }
    }
    row.expressions++;
  }
  row.approvedRigs = tested.size;
  results.push(row);
}
assert.equal(results.length,22);
const report = {candidate:index.candidate, indexSha256:sha(fs.readFileSync(path.join(overlay,'index.json'))),
  bodyCount:results.length*index.motions.length,
  expressionCount:results.reduce((v,row)=>v+row.expressions,0),
  compileRigCount:results.reduce((v,row)=>v+row.approvedRigs,0),
  choiceCount:results.reduce((v,row)=>v+row.motionChoices,0), results};
fs.mkdirSync(path.dirname(output),{recursive:true});
fs.writeFileSync(output,JSON.stringify(report,null,2)+'\n',{flag:'wx'});
console.log(report.bodyCount,'body clips;',report.compileRigCount,'target rigs;',report.choiceCount,'choices');
