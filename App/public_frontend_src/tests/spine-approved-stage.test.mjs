import test from 'node:test';
import assert from 'node:assert/strict';
import {applyApprovedPose,prepareHeldBlush,restoreRegions,retriggerApproved,triggerApproved} from '../../public_frontend/modules/character-stage/approved-actor.mjs';
import {createApprovedSource,loadApprovedController} from '../../public_frontend/modules/character-stage/approved-source.mjs';
import {sha256} from '../../public_frontend/modules/character-stage/resources.mjs';

test('015 holds the fitted blush under hair through loop boundaries, repeated lines and speech',()=>{
  const {pose,spine}=fixture(),s=pose.skeleton,face=s.slots[0],hair=s.slots[1],slot=s.slots[2];
  const vertices=new Float32Array(1200),art={vertices};
  vertices[1]=130;vertices[601]=-83;
  slot.data.name='xj_i9_cheek_015';
  slot.setAttachment=a=>{slot.attachment=a;};
  s.findSlot=name=>name==='face'?face:slot;
  s.getAttachment=()=>art;
  assert.equal(prepareHeldBlush(s,{gameId:'016'},{state:'embarrassed'}),null);
  assert.equal(prepareHeldBlush(s,{gameId:'015'},{state:'happy'}),null);
  pose.blush=prepareHeldBlush(s,{gameId:'015'},{state:'embarrassed'});
  assert.deepEqual([vertices[0],vertices[1],vertices[600],vertices[601]],[27,114,27,-71]);
  for(const t of [0,.4,4.1,4.2,8.2,10]){
    s.drawOrder=[face,hair,slot];slot.attachment=null;
    if(t===4.2)retriggerApproved(pose,{expressionState:'embarrassed',live:true},t);
    applyApprovedPose(pose,spine,t,t>=4);
    assert.equal(slot.attachment,art);
    assert.equal(slot.color.a,t===0?0:.036);
    assert.deepEqual(s.drawOrder,[face,slot,hair]);
  }
  assert.equal(vertices[0],27);
});

test('1024 mesh UVs preserve half-pixel source offsets, rotated region and accessory pages',()=>{
  const primary={name:' trim ',page:{name:'main.png'}},extra={name:'art',page:{name:'art.png'}};
  const constants={xy:[21,31],size:[31,17],orig:[53,33],offset:[3,7],degrees:90,rotate:true};
  const geometry={regions:{trim:{...constants,page:'main.png'},art:{...constants,page:'art.png'}}};
  restoreRegions({regions:[primary,extra]},{'main.png':{size:[1024,1024],sourceSize:[2048,2048]},
    'art.png':{size:[156,267],sourceSize:[156,267]}},geometry);
  assert.deepEqual([primary.x,primary.y,primary.width,primary.originalWidth,primary.offsetX,primary.offsetY],[10.5,15.5,15.5,26.5,1.5,3.5]);
  assert.equal(primary.name,'trim');assert.equal(primary.u2,38/2048);assert.equal(primary.v2,62/2048);
  assert.equal(extra.offsetX,3);assert.equal(extra.originalWidth,53);assert.equal(extra.v,31/267);
});
function fixture(hasMouth=true){
  const trace=[],slot=(name,alpha)=>({data:{name,color:{a:alpha}},attachment:{name},color:{a:0}});
  const slots=[slot('rest',1),slot('native-talk',1),slot('hidden-variant',0)];
  const pose={skeleton:{slots},actor:{apply(s,t){trace.push(['apply',t]);s.slots.forEach((s,i)=>{s.color.a=i===0?1:0;});},
    trigger(name,t){trace.push(['trigger',name,t]);},cancel(t){trace.push(['cancel',t]);}},recipe:{trigger:'amused',duration:1.4},
    data:{findAnimation(){return hasMouth?{apply(s,from,t){trace.push(['mouth',t]);}}:null;}},
    descriptor:{face_groups:{mouth:['rest']}},mouth:new Set(['native-talk','hidden-variant'])};
  return {trace,pose,slots,spine:{MixBlend:{replace:1},MixDirection:{mixIn:1}}};
}
test('controller changes retain the same idle phase; history restores the settled pose',()=>{
  const {trace,pose,spine}=fixture();
  triggerApproved(pose,{expressionState:'amused',live:true},5);
  applyApprovedPose(pose,spine,5.2,false);
  triggerApproved(pose,{expressionState:'neutral',live:true},5.4);
  triggerApproved(pose,{expressionState:'amused',live:false},7);
  assert.deepEqual(trace,[['trigger','amused',5],['apply',5.2],['cancel',5.4],['trigger','amused',5]]);
});
test('a repeated expression restarts its gesture, and one that cannot be interrupted plays on',()=>{
  const {trace,pose}=fixture();
  retriggerApproved(pose,{expressionState:'amused',live:true},2);
  assert.deepEqual(trace,[['cancel',2],['trigger','amused',2]]);
  pose.actor.cancel=()=>{throw Error('animationName cannot be null.');};
  retriggerApproved(pose,{expressionState:'amused',live:true},3);
  assert.equal(trace.length,2);
});
test('021 and 024 detached talk slots use their native mesh or leave the resting lip in place',()=>{
  const {pose,spine,slots}=fixture(),lip=slots[1],art={name:'zui_kaixin'};
  Object.assign(lip.data,{attachmentName:'zui_kaixin',index:4});
  lip.attachment=null;
  lip.setAttachment=value=>{lip.attachment=value;};
  pose.skeleton.getAttachment=()=>null;
  applyApprovedPose(pose,spine,0,true);
  assert.equal(slots[0].color.a,1);
  const {findAnimation}=pose.data;
  pose.skeleton.getAttachment=(index,name)=>index===4&&name===art.name?art:null;
  pose.data.findAnimation=name=>({apply(...args){
    assert.equal(lip.attachment,art);
    findAnimation(name).apply(...args);
  }});
  applyApprovedPose(pose,spine,.25,true);
  assert.deepEqual(slots.map(s=>s.color.a),[0,1,0]);
  applyApprovedPose(pose,spine,.5,false);
  assert.deepEqual(slots.map(s=>s.color.a),[1,0,0]);
});
test('speech borrows only native active mouth variants; action closes, absent mouth retains the face',()=>{
  const {trace,pose,spine,slots}=fixture();
  applyApprovedPose(pose,spine,1,false);
  assert.deepEqual(slots.map(s=>s.color.a),[1,0,0]);
  applyApprovedPose(pose,spine,1.2,true);
  assert.deepEqual(slots.map(s=>s.color.a),[0,1,0]);
  applyApprovedPose(pose,spine,1.3,false);
  assert.deepEqual(slots.map(s=>s.color.a),[1,0,0]);
  assert.deepEqual(trace,[['apply',1],['apply',1.2],['mouth',1.2],['apply',1.3]]);
  const absent=fixture(false);applyApprovedPose(absent.pose,spine,2,true);assert.deepEqual(absent.trace,[['apply',2]]);
});
test('approved controllers isolate modules and route the 004 interrupt adapter through the bound constructor',async()=>{
  const sha='c'.repeat(64),ad='e'.repeat(64),descriptor={id:'004'},actual=[];
  const controller={path:'controllers/'+sha+'.mjs',sha256:sha},cancelAdapter={path:'controllers/'+ad+'.mjs',sha256:ad};
  class C{constructor(...args){actual.push(args);}}
  const make=await loadApprovedController({controller,cancelAdapter},async path=>path===controller.path?{default:C}:
    {createTaskAController(Class,spine,data,char){actual.push('adapter');return new Class(spine,data,char);}});
  make('spine','rig',descriptor);assert.deepEqual(actual,['adapter',['spine','rig',descriptor]]);
  await assert.rejects(()=>loadApprovedController({controller:{...controller,path:'../other.mjs'}},()=>{throw Error('unreachable');}),/identity/);
});


test('bone reactions are optional, verified against the package and bound to their character',async t=>{
  const files=new Map(),saved={fetch:globalThis.fetch,location:globalThis.location};
  const add=async(path,value)=>{const bytes=new TextEncoder().encode(JSON.stringify(value));files.set('/spine-stage/'+path,bytes);return {path,bytes:bytes.length,sha256:await sha256(bytes)};};
  const file={bytes:1},manifest=await add('objects/one.json',{states:Object.fromEntries(Array.from({length:17},(_,i)=>[i?'s'+i:'gentle_smile',{rig:file,pages:{1024:{},2048:{}}}]))});
  const characters=Object.fromEntries(Array.from({length:22},(_,i)=>['c'+i,manifest]));
  const base={schema:'snow.spine.product/1',approvals:'44ff60d3297408c9480545a1db0b3bd3ecdc1020ecd218676677445e5631adfe',characters};
  const own=await add('reactions/own.json',{characterId:'c0',motions:{}}),other=await add('reactions/other.json',{characterId:'c9',motions:{}});
  const reactions=await add('reactions/index.json',{schema:'snow.spine.reactions/1',rules:{startle:{}},characters:{c0:own,c1:other}});
  globalThis.location={origin:'http://localhost'};globalThis.fetch=async url=>{const body=files.get(new URL(url).pathname);return body?new Response(body):new Response('',{status:404});};
  t.after(()=>Object.assign(globalThis,saved));
  const load=async(index,id)=>{
    await add('index.json',index);const source=createApprovedSource('http://localhost/spine-stage/');
    try{return await (await source.loadAssets(id,1024,new AbortController().signal)).loadReaction();}finally{source.dispose();}
  };
  assert.equal(await load(base,'c0'),null);
  const full={...base,reactions};
  assert.deepEqual(await load(full,'c0'),{entry:{characterId:'c0',motions:{}},rules:{startle:{}}});
  assert.equal(await load(full,'c1'),null);assert.equal(await load(full,'c2'),null);
  files.set('/spine-stage/reactions/own.json',new TextEncoder().encode('{"characterId":"c0","motions":1}'));
  await assert.rejects(()=>load(full,'c0'));
});
