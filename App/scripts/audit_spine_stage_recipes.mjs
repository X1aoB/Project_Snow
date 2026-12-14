// Read-only audit of original closed-mouth curves in the pinned local candidate.
import fs from 'node:fs/promises';
import path from 'node:path';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { prepareAnimations } from '../public_frontend/modules/character-stage/animation.mjs';
const [packagePath,output]=process.argv.slice(2);
if(!output)throw Error('usage: node scripts/audit_spine_stage_recipes.mjs <private package> <new output.json>');
const hash=bytes=>createHash('sha256').update(bytes).digest('hex'),root=path.resolve(packagePath);
const manifest=JSON.parse(await fs.readFile(path.join(root,'preview.json'))),rows=[];
assert.equal(manifest.developmentOnly,true);assert.equal(manifest.humanApproval,false);
async function read(file){const bytes=await fs.readFile(path.join(root,file.path));assert.equal(hash(bytes),file.sha256);return JSON.parse(bytes);}
for(const character of manifest.characters){
  const input=await read(character.skeleton),mapping=(await read(character.mapping)).expressions;
  const prepared=prepareAnimations(input,mapping,{gameId:character.gameId,allowDraft:true});
  const close=input.bones.filter(b=>/close/i.test(b.name)).map(b=>b.name);
  for(const loop of new Set(Object.values(mapping).map(e=>e.loop))){
    const body=prepared.json.animations[prepared.bodyNames.get(loop)];let curves=0,nonUnitScale=false;
    for(const bone of close){
      const original=input.animations[loop].bones?.[bone]?.scale;
      if(original){assert.deepEqual(body.bones[bone].scale,original);curves++;nonUnitScale ||= original.some(f=>(f.x??1)!==1||(f.y??1)!==1);}
      else assert.deepEqual(body.bones[bone].scale,[{x:1,y:1}]);
    }
    rows.push({gameId:character.gameId,loop,originalScaleCurves:curves,nonUnitScale,preserved:true});
  }
}
const result={loops:rows.length,loopsWithScale:rows.filter(r=>r.originalScaleCurves>0).length,nonUnitScaleLoops:rows.filter(r=>r.nonUnitScale).length,rows,packageSHA256SUMS:hash(await fs.readFile(path.join(root,'SHA256SUMS')))};
await fs.writeFile(output,JSON.stringify(result,null,2)+'\n',{flag:'wx'});
console.log(JSON.stringify({loops:result.loops,loopsWithScale:result.loopsWithScale,nonUnitScaleLoops:result.nonUnitScaleLoops}));
