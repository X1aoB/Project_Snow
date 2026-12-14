import {readApprovedAnimation} from '../public_frontend/modules/character-stage/approved-animation.mjs';
// Offline independent reference is the review controller and full untrimmed skeleton.
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import {pathToFileURL} from 'node:url';
import {createHash} from 'node:crypto';
import {loadApprovedController} from '../public_frontend/modules/character-stage/approved-source.mjs';
const [reserve,packageDir,out]=process.argv.slice(2);
if(!out||fs.existsSync(out))throw Error('Provide reserve, built package, and new report path');
const root=path.join(reserve,'derived/spine-expr'), approval=path.join(root,'actions/20261127-final-approvals-01'),pub=path.resolve(packageDir,'public');
const {stubLoader,spineRuntime}=await import(pathToFileURL(path.resolve(reserve,'prototype/tools/anim-style/lib.mjs')));
const review=spineRuntime(), product=(await import(pathToFileURL(path.join(pub,'spine-webgl-3.8.95.mjs')))).default;
const read=f=>JSON.parse(fs.readFileSync(f,'utf8'));
function packed(ref){
  const raw=fs.readFileSync(path.join(pub,ref.path));
  if(createHash('sha256').update(raw).digest('hex')!==ref.sha256)throw Error('packed_digest');
  return JSON.parse(raw);
}
const controllers=new Map(),catalogs=new Map();
function referenceClass(ref) {
  if(!controllers.has(ref.path)) {
    const code=fs.readFileSync(path.join(root,ref.path),'utf8');
    const context={console,Float32Array,Float64Array,Int16Array,Uint16Array,Uint32Array,Int32Array,Uint8Array,ArrayBuffer,Math,spine:review};
    vm.runInNewContext(code,context); controllers.set(ref.path,context.I2Controller);
  }
  return controllers.get(ref.path);
}
function compare(a,b) {
  a.updateWorldTransform(); b.updateWorldTransform();
  const equal=(l,r)=>Number.isFinite(l)&&Number.isFinite(r)&&Math.abs(l-r)<=1e-6;
  for(let i=0;i<a.bones.length;i++)for(const field of ['a','b','c','d','worldX','worldY'])if(!equal(a.bones[i][field],b.bones[i][field]))throw Error('bone:'+a.bones[i].data.name+':'+field);
  for(let i=0;i<a.slots.length;i++){
    const s=a.slots[i],t=b.slots[i];
    if(s.getAttachment()?.name!==t.getAttachment()?.name||s.deform.length!==t.deform.length)throw Error('attachment:'+s.data.name);
    if(['r','g','b','a'].some(k=>!equal(s.color[k],t.color[k])))throw Error('slot_color:'+s.data.name);
    for(let j=0;j<s.deform.length;j++)if(!equal(s.deform[j],t.deform[j]))throw Error('deform:'+s.data.name);
    if(a.drawOrder[i].data.index!==b.drawOrder[i].data.index)throw Error('draw_order:'+i);
  }
}
const rows=[],mapping=read(path.join(packageDir,'character-map.json')),idx=read(path.join(pub,'index.json'));
for(const [id,,cid] of mapping){
  const approved=read(path.join(approval,'characters',id+'.json'));
  const states=packed(idx.characters[cid]).states;
  let previousRig='',original;
  for(const item of approved.items.sort((a,b)=>a.skeleton.path.localeCompare(b.skeleton.path))){
    const row={key:item.key,frames:0};
    try{
      const d=item.playback.descriptor;
      if(!catalogs.has(d.catalog.path))catalogs.set(d.catalog.path,read(path.join(root,d.catalog.path)));
      const desc=catalogs.get(d.catalog.path)[d.collection][d.index];
      if(previousRig!==item.skeleton.path){
        original=new review.SkeletonJson(stubLoader(review)).readSkeletonData(read(path.join(root,item.skeleton.path)));
        previousRig=item.skeleton.path;
      }
      const recipe=states[item.state],raw=packed(recipe.rig);
      raw.animations=Object.fromEntries(Object.entries(recipe.clips).map(([n,v])=>[n,packed(v)]));
      const reader=new product.SkeletonJson(stubLoader(product));
      const compiled=reader.readSkeletonData({...raw,animations:{}});
      for(const [name,clip] of Object.entries(raw.animations))for(const _ of readApprovedAnimation(product,reader,compiled,name,clip)){}
      const R=referenceClass(item.playback.review_controller_bundle);
      const a=new R(review,original,desc), sa=new review.Skeleton(original);
      const make=await loadApprovedController(recipe,file=>import(pathToFileURL(path.join(pub,file))));
      const b=make(product,compiled,packed(recipe.descriptor)),sb=new product.Skeleton(compiled);
      a.trigger(item.playback.trigger_state,0); b.trigger(recipe.trigger,0);
      for(let f=0;f<=Math.ceil((item.duration+.6)*30);f++){
        const t=f/30;a.apply(sa,t);b.apply(sb,t);compare(sa,sb);row.frames++;
      }
      if(item.playback.cancel_adapter){b.cancel(item.duration/2);b.apply(sb,item.duration/2+.1);}
    }catch(e){row.error=String(e.message);}
    rows.push(row);
  }
  console.log(id,rows.filter(r=>r.error).length,'errors so far');
}
fs.writeFileSync(out,JSON.stringify({schema:'snow.spine.pose-comparison/1',fps:30,threshold:1e-6,rows},null,2)+'\n',{flag:'wx'});
if(rows.length!==374||rows.some(r=>r.error))process.exitCode=1;
