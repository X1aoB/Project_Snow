import test from 'node:test';
import assert from 'node:assert/strict';
import { createWebGLRenderer } from '../spine-stage/webgl.mjs';
import { planSurface, retainedBytes, MiB, MAX_PIXELS, MAX_DPR, TEXTURE_LIMIT, TOTAL_LIMIT } from '../spine-stage/memory.mjs';
import { ActorPlayback, slotPosition, failureReason } from '../spine-stage/playback.mjs';
import { createAssetSource, sha256 } from '../spine-stage/resources.mjs';

const ids=['a','b','c','d'].map(s=>s.repeat(12));
const value=(id=ids[0],key='one',live=true)=>({characterId:id,eventKey:key,live,expressionState:'neutral',speaking:true,stageMotion:'startle'});
function fixture(id=ids[0]) {
  return {characterId:id,tier:1024,texture:new Uint8Array(8),textureType:'image/webp',animation:'idle',gameId:'001',allowDraft:true,
    skeleton:{skeleton:{spine:'3.8.86'},bones:[{name:'root'},{name:'talk',parent:'root'},{name:'close',parent:'root'}],slots:[{name:'mouth',bone:'talk'}],animations:{idle:{},other:{}}},
    mapping:{neutral:{loop:'idle'},happy:{loop:'other',talk_source:'idle',mix:{idle:1.5}}},atlas:'synthetic atlas',
    geometry:{schema:'project-snow-spine-atlas-geometry-1',required_geometry_adapter:'project-snow-spine-atlas-geometry-1',required_before_attachment_loading:true,
      skeleton_scale:1,texture_scale:0.5,source_page_size:[2048,2048],page_size:[1024,1024],page:'fake.webp',
      regions:{body:{degrees:0,rotate:false,xy:[0,0],size:[10,20],orig:[10,20],offset:[0,0]}}}};
}
// Rendering-independent synthetic Spine implementation. Real controller/renderer and
// mapping/geometry/playback/budget code run unchanged; only graphics and Spine are fakes.
const burn=ms=>{const end=performance.now()+ms;while(performance.now()<end){/* synthetic CPU cost */}};
function graphics({payload=null,boundsCost=0,animationCost=0,duration=2}={}) {
  const calls={draws:[],uploads:[],released:0,lost:0},listeners=new Map();let attrs,unpackPremultiply=false;
  const gl={MAX_VIEWPORT_DIMS:1,UNPACK_PREMULTIPLY_ALPHA_WEBGL:2,SCISSOR_TEST:3,COLOR_BUFFER_BIT:4,
    getParameter:()=>[16384,16384],getContextAttributes:()=>attrs,getExtension:()=>({loseContext(){calls.lost++;}}),
    pixelStorei(parameter,value){if(parameter===this.UNPACK_PREMULTIPLY_ALPHA_WEBGL)unpackPremultiply=value;},viewport(){},clearColor(){},clear(){},enable(){},disable(){},scissor(){}};
  const canvas={clientWidth:300,clientHeight:600,width:0,height:0,getContext(_,a){if(a)attrs=a;return gl;},
    addEventListener:(n,f)=>listeners.set(n,f),removeEventListener:n=>listeners.delete(n)};
  class Region {computeWorldVertices(b,out){burn(boundsCost);out.set([0,0,10,0,10,20,0,20]);}}
  class Skeleton {constructor(data){this.data=data;this.bones=data.bones.map(b=>({data:b,scaleX:1,scaleY:1,active:true,a:1,b:0,c:0,d:1}));this.drawOrder=[{getAttachment:()=>new Region(),color:{a:1},bone:this.bones[0]}];}updateWorldTransform(){for(const b of this.bones){b.a=b.scaleX;b.d=b.scaleY;}}}
  class State {constructor(data){this.data=data;this.tracks=[];}getCurrent(i){return this.tracks[i];}
    setAnimation(i,name,loop){return this.tracks[i]={animation:this.data.data.findAnimation(name),trackTime:0,loop};}
    addAnimation(i,name,loop){return {animation:this.data.data.findAnimation(name),loop};}setEmptyAnimation(i){this.tracks[i]=null;}
    update(dt){for(const t of this.tracks)if(t)t.trackTime+=dt;}
    apply(sk){sk.bones[1].scaleX=sk.bones[1].scaleY=this.tracks[2]?1:0;sk.bones[2].scaleX=sk.bones[2].scaleY=this.tracks[2]?0:1;}}
  const spine={RegionAttachment:Region,MeshAttachment:class {},Skeleton,AnimationState:State,AnimationStateData:class{constructor(data){this.data=data;}},
    AtlasAttachmentLoader:class{newRegionAttachment(){}newMeshAttachment(){}},
    TextureAtlas:class{constructor(_,create){this.pages=[{name:'fake.webp',width:1024,height:1024}];this.regions=[{name:'body',page:this.pages[0]}];create('fake.webp');}},
    SkeletonJson:class{readSkeletonData(json){const animations={},data={bones:json.bones,payload,animations,findAnimation:name=>animations[name]||null};
        for(const [name,animation]of Object.entries(json.animations||{}))this.readAnimation(animation,name,data);return data;}
      readAnimation(json,name,data){burn(animationCost);data.animations[name]={name,duration};}},
    webgl:{ManagedWebGLRenderingContext:class{constructor(){this.restorables=[];}},
      GLTexture:class{constructor(context,image){calls.uploads.push({premultiply:unpackPremultiply});this.image=image;context.restorables.push(this);}getImage(){return this.image;}dispose(){calls.released++;}},
      SceneRenderer:class{camera={position:{set(){}}};begin(){}end(){}dispose(){}drawSkeleton(s,pma){calls.draws.push({x:s.x,y:s.y,scale:s.scaleY,pma});}}}};
  return {canvas,spine,calls,decodeImage:async()=>({width:1024,height:1024,src:'synthetic'}),signal:new AbortController().signal,onLost(){}};
}

test('actual renderer closes on pause, deduplicates motion, suppresses history, and retains top padding',async()=>{
  const g=graphics(),r=await createWebGLRenderer({...g,assets:[fixture()]});
  const v=value();r.draw(0.1,{characters:[v]},1);const first=r.inspect();
  assert.ok(first.animation[0].motionTime>=0.1);assert.equal(first.animation[0].speaking,true);
  r.draw(0.1,{characters:[v]},1);assert.ok(r.inspect().animation[0].motionTime>=0.2);
  r.draw(0,{characters:[{...v,expressionState:'happy',eventKey:'happy'}]},1);
  assert.equal(r.inspect().tracks[0][0].mixDuration,1.5);
  assert.equal(r.inspect().tracks[0][2].animation,'xj_runtime_talk_0');
  r.draw(0,{characters:[v],paused:true},1);assert.equal(r.inspect().animation[0].speaking,false);assert.equal(r.inspect().animation[0].motion,'none');
  r.draw(0.1,{characters:[value(ids[0],'history',false)]},1);assert.equal(r.inspect().animation[0].motion,'none');
  assert.ok(first.bounds[0].height>20);assert.ok(first.bounds[0].y<0);
  assert.equal(g.canvas.getContext('webgl').getContextAttributes().depth,false);
  r.dispose();assert.equal(g.calls.released,1);assert.equal(g.calls.lost,1);
});
test('a narrow solo view centres the portrait through resize, without changing review or gathering views',async()=>{
  for (const options of [{}, {reviewClock:true}, {gathering:true}, {mobile:true,gathering:true}]) {
    const g=graphics(), r=await createWebGLRenderer({...g,...options,assets:[fixture()]});
    const [bounds] = r.inspect().bounds;
    for (const [width,height] of [[260,900],[320,720],[1280,800],[390,844]]) {
      g.canvas.clientWidth=width;g.canvas.clientHeight=height;
      r.draw(0,{characters:[]},2);
      const {x,y,scale}=g.calls.draws.at(-1);
      const fit=Math.min(height/bounds.height,width*(options.gathering?1.3:1)/bounds.width);
      assert.ok(Math.abs(x+(bounds.x+bounds.width/2)*scale-width/2)<1e-6);
      if (options.gathering || options.reviewClock) {
        assert.equal(scale,options.mobile?height/bounds.height:fit);
        assert.ok(Math.abs(y+(bounds.y+bounds.height)*scale-height)<1e-6);
      } else {
        assert.ok(scale>=fit && scale*bounds.height>=height*.84-1e-6 && scale*bounds.height<=height+1e-6);
        assert.ok(Math.abs(y+(bounds.y+bounds.height/2)*scale-height/2)<1e-6);
      }
    }
    r.dispose();
  }
});
test('same context keeps outgoing actor and animates all four across the shared three slots',async()=>{
  const g=graphics(),r=await createWebGLRenderer({...g,assets:ids.slice(0,3).map(fixture)});
  r.draw(0,{characters:[]},1);await r.replaceAssets(ids.slice(1).map(fixture),{signal:g.signal,live:true});
  r.draw(0.25,{characters:[]},1);
  assert.deepEqual(r.inspect().positions.map(a=>a.position),[-0.5,0.5,1.5,2.5]);assert.equal(g.calls.released,0);
  r.draw(0.25,{characters:[]},1);assert.deepEqual(r.inspect().visibleOrder,ids.slice(1));assert.equal(r.inspect().actorCount,3);assert.equal(g.calls.released,1);
  await r.replaceAssets(ids.slice(0,3).map(fixture),{signal:g.signal,live:false});assert.equal(r.inspect().transition,null);
  r.dispose();assert.equal(g.calls.released,5);assert.equal(g.calls.lost,1);
});
test('large DPR surfaces stay dynamic at bounded resolution; truly excessive retained memory rejects drawing',async()=>{
  // A 2560 x 1440 stage at DPR 3 would be 33 million pixels: drawn sharp, but capped.
  const g=graphics();g.canvas.clientWidth=2560;g.canvas.clientHeight=1440;
  const r=await createWebGLRenderer({...g,assets:[fixture()]});r.draw(0,{characters:[]},3);
  const i=r.inspect();assert.ok(i.surface.effectiveDpr<3&&i.surface.effectiveDpr>1.5);assert.ok(g.canvas.width*g.canvas.height<=MAX_PIXELS);assert.ok(i.memory.withinBudget);r.dispose();
  const big=graphics({payload:new Uint8Array(TOTAL_LIMIT)}),overflow=await createWebGLRenderer({...big,assets:[fixture()]});
  assert.throws(()=>overflow.draw(0,{characters:[]},1),/stage_residency_budget/);overflow.dispose();
  assert.equal(failureReason(Error('stage_residency_budget')),'memory_budget');
});
test('interrupted replacement retains a re-entering actor and starts from drawn positions; aborted decode releases nothing twice',async()=>{
  const g=graphics(),r=await createWebGLRenderer({...g,assets:ids.slice(0,3).map(fixture)});
  await r.replaceAssets(ids.slice(1).map(fixture),{signal:g.signal});r.draw(0.25,{characters:[]},1);
  const before=r.inspect().positions;
  await r.replaceAssets([ids[2],ids[3],ids[0]].map(fixture),{signal:g.signal});
  assert.deepEqual(r.inspect().positions,before);assert.equal(g.calls.released,0);
  r.draw(0.5,{characters:[]},1);assert.deepEqual(r.inspect().visibleOrder,[ids[2],ids[3],ids[0]]);assert.equal(r.inspect().actorCount,3);
  r.dispose();assert.equal(g.calls.released,4);
  let resolve;const pending=new Promise(r=>resolve=r),lateImage={width:1024,height:1024,src:'pending'};
  const late=graphics(),p=createWebGLRenderer({...late,decodeImage:()=>pending,assets:[fixture()]});
  // Abort occurs while the image decoder is delayed, before any texture is uploaded.
  const abort=new AbortController(),other=graphics();let resolveOther,started;
  const decoding=new Promise(resolve=>{started=resolve;});
  const q=createWebGLRenderer({...other,signal:abort.signal,decodeImage:()=>new Promise(resolve=>{resolveOther=resolve;started();}),assets:[fixture()]});
  await decoding;abort.abort();resolveOther(lateImage);await assert.rejects(q,{name:'AbortError'});assert.equal(lateImage.src,'');assert.equal(other.calls.released,0);assert.equal(other.calls.lost,1);
  resolve({width:1024,height:1024,src:'ok'});(await p).dispose();assert.equal(late.calls.released,1);
});
test('surface planning counts retained graphs and refuses non-canvas overages instead of hiding failures as DPR',()=>{
  const array=new Float32Array(100),object={array,alias:array};object.self=object;
  assert.ok(retainedBytes(object)>400);assert.ok(retainedBytes(object)<700);
  for(const dpr of [1,2,3])for(const [w,h] of [[390,800],[960,620],[1400,800],[1800,1000]]){
    const p=planSurface({textureBytes:12*MiB,skeletonBytes:10*MiB},w,h,dpr);
    assert.ok(p.memory.withinBudget);assert.ok(p.effectiveDpr<=MAX_DPR);assert.ok(p.width*p.height<=MAX_PIXELS);
    // Ordinary screens are drawn at their own pixel ratio, not rounded down.
    if(w*h*dpr*dpr<=MAX_PIXELS)assert.equal(p.effectiveDpr,dpr);
  }
  assert.throws(()=>planSurface({textureBytes:TEXTURE_LIMIT+MiB},100,100),/budget/);
  assert.equal(slotPosition('a',['a','b','c'],['b','c','d'],0.25),-0.5);
});
test('asset source fetches and verifies mapping, not merely the four geometry resources',async()=>{
  const original=globalThis.fetch,files=new Map(),requests=[];
  async function file(name,obj){const bytes=new TextEncoder().encode(JSON.stringify(obj));files.set(name,bytes);return {path:name,bytes:bytes.length,sha256:await sha256(bytes)};}
  const skeleton=await file('skeleton.json',{}),atlas=await file('atlas.txt','atlas'),geometry=await file('geo.json',{}),texture={...await file('texture.webp','bytes'),mediaType:'image/webp'};
  const mapping=await file('mapping.json',{expressions:{neutral:{loop:'idle'},happy:{loop:'happy'}}});
  globalThis.fetch=async url=>{const name=new URL(url).pathname.slice(1);requests.push(name);return new Response(files.get(name));};
  const source=createAssetSource({root:'http://localhost/',characters:[{characterId:ids[0],skeleton,mapping,variants:{1024:{atlas,geometry,texture}}}]});
  try{const asset=await source.load(ids[0],1024);assert.equal(asset.mapping.happy.loop,'happy');assert.ok(requests.includes('mapping.json'));}
  finally{source.dispose();globalThis.fetch=original;}
});

test('preparation wall time gives the event loop turns during fourth actor construction',async t=>{
  const g=graphics({boundsCost:1,animationCost:3,duration:4}),r=await createWebGLRenderer({...g,assets:ids.slice(0,3).map(fixture)});
  const asset=fixture(ids[3]);for(let i=0;i<24;i++)asset.skeleton.animations['extra'+i]={};
  let beats=0,last=performance.now(),maxGap=0,loading=true;
  const timer=setInterval(()=>{const now=performance.now();maxGap=Math.max(maxGap,now-last);last=now;beats++;
    if(loading)assert.deepEqual(r.inspect().visibleOrder,ids.slice(0,3));},1);
  const started=performance.now();
  try{
    await r.replaceAssets([fixture(ids[1]),fixture(ids[2]),asset],{signal:g.signal});loading=false;
    maxGap=Math.max(maxGap,performance.now()-last);
    const measured=r.inspect().preparation.at(-1),wallMs=performance.now()-started;
    t.diagnostic(JSON.stringify({preparationWall:true,wallMs,maxGap,beats,maxChunkMs:measured.maxChunkMs}));
    assert.ok(wallMs>190,'fixture exercises a formerly long synchronous task');
    assert.ok(beats>=10,'microtask yields alone do not service timers');
    assert.ok(maxGap<=50,`main-thread blockage ${maxGap} ms`);
    assert.ok(measured.maxChunkMs<=50);
    assert.equal(r.inspect().transition.elapsed,0);
    r.draw(0,{characters:[]},1);assert.equal(r.inspect().transition.elapsed,0);
    r.draw(.25,{characters:[]},1);assert.equal(r.inspect().transition.elapsed,.25);
    r.draw(.25,{characters:[]},1);assert.equal(r.inspect().transition,null);
  }finally{clearInterval(timer);r.dispose();}
});

test('preparation abort after upload releases the new actor and leaves the old roster intact',async()=>{
  const g=graphics(),abort=new AbortController();let cancel=false;
  const r=await createWebGLRenderer({...g,assets:ids.slice(0,3).map(fixture),onPreparation:row=>{
    if(cancel&&row.label==='texture_atlas')abort.abort();
  }});
  cancel=true;
  await assert.rejects(r.replaceAssets(ids.slice(1).map(fixture),{signal:abort.signal}),{name:'AbortError'});
  assert.deepEqual(r.inspect().visibleOrder,ids.slice(0,3));assert.equal(r.inspect().transition,null);
  assert.equal(g.calls.released,1);r.dispose();assert.equal(g.calls.released,4);
});

test('texture uploads premultiply before allocation and skeleton drawing uses the same alpha convention',async()=>{
  const g=graphics(),r=await createWebGLRenderer({...g,assets:ids.slice(0,3).map(fixture)});
  await r.replaceAssets(ids.slice(1).map(fixture),{signal:g.signal});r.draw(.25,{characters:[]},1);
  assert.equal(g.calls.uploads.length,4);assert.ok(g.calls.uploads.every(x=>x.premultiply===true));
  assert.equal(g.calls.draws.length,4);assert.ok(g.calls.draws.every(x=>x.pma===true));r.dispose();
});

// Whoever has the line is drawn last, in front of the others. This puts three drawn rows back in the order of their places.
const placed=(rows,speaker)=>{const order=[0,1,2].filter(i=>i!==speaker).concat(speaker);return [0,1,2].map(place=>rows[order.indexOf(place)]);};
test('startle moves the speaking skeleton upward and returns it without moving its neighbours',async()=>{
  const g=graphics(),r=await createWebGLRenderer({...g,assets:ids.slice(0,3).map(fixture)});
  r.draw(0,{characters:[]},1);const baseline=g.calls.draws.slice(-3);
  r.draw(.25,{characters:[value(ids[0],'startle')]},1);const peak=placed(g.calls.draws.slice(-3),0);
  assert.ok(Math.abs(peak[0].y-baseline[0].y-12)<1e-6);assert.equal(peak[0].x,baseline[0].x);
  assert.deepEqual(peak.slice(1),baseline.slice(1));
  r.draw(.25,{characters:[value(ids[0],'startle')]},1);assert.deepEqual(placed(g.calls.draws.slice(-3),0),baseline);
  r.draw(.25,{characters:[value(ids[0],'history-startle',false)]},1);assert.deepEqual(placed(g.calls.draws.slice(-3),0),baseline);r.dispose();
});

// Root scale shows whether a bone cue was applied; the skeleton's y shows the whole-body cue.
function boneCues(g) {
  const samples=[], Reader=g.spine.SkeletonJson, Scene=g.spine.webgl.SceneRenderer;
  g.spine.SkeletonJson=class extends Reader {
    readSkeletonData(raw){
      const data=super.readSkeletonData(raw);data.animations=Object.entries(raw.animations||{}).map(([name])=>({name,duration:2}));
      data.findAnimation=name=>data.animations.find(a=>a.name===name)||null;
      data.findBoneIndex=name=>data.bones.findIndex(b=>b.name===name);
      data.findSlotIndex=()=>-1;
      return data;
    }
    readAnimation(raw,name,data){
      if(raw.broken)throw Error('synthetic damaged reaction');
      data.animations.push({name,duration:name.startsWith('mo_')?.5:2,apply(sk){sk.bones[0].scaleX+=.25;}});
    }
  };
  g.spine.MixBlend={add:1,replace:2};g.spine.MixDirection={mixIn:0};
  g.spine.webgl.SceneRenderer=class extends Scene {
    drawSkeleton(s,pma){samples.push([s.bones[0].scaleX,s.y]);super.drawSkeleton(s,pma);}
  };
  const entry=characterId=>({characterId,motions:{startle:{bones:{root:{scale:[{x:1.25,y:1}]}}}},
    timing:{startle:{attack:.1,releaseStart:.3,end:.55}},faces:{}});
  return {samples,entry,rules:{startle:{neutral:{standard:null},happy:{standard:null}}}};
}
const settled=async renderer=>{for(let i=0;i<200&&!renderer.inspect().animation.every(a=>a.reactionReady);i++)await new Promise(r=>setTimeout(r,5));};

test('a live line plays the bone cue on its speaker only, then returns to the pose it found',async()=>{
  const g=graphics(),{samples,entry,rules}=boneCues(g);
  const assets=ids.slice(0,3).map(id=>({...fixture(id),loadReaction:async()=>({entry:entry(id),rules})}));
  const r=await createWebGLRenderer({...g,assets,gathering:true});
  try{
    r.draw(0,{characters:[]},1);const rest=samples.slice(-3);await settled(r);
    r.draw(.2,{characters:[value(ids[1],'first')]},1);
    assert.deepEqual(placed(samples.slice(-3),1),[rest[0],[1.25,rest[1][1]],rest[2]]);
    assert.deepEqual(r.inspect().animation.map(a=>a.reactionBones),[false,true,false]);
    r.draw(.1,{characters:[value(ids[1],'first')],paused:true},1);assert.deepEqual(placed(samples.slice(-3),1),rest);
    r.draw(.2,{characters:[value(ids[1],'second')]},1);assert.equal(samples.at(-1)[0],1.25);
    r.draw(.4,{characters:[value(ids[1],'second')]},1);assert.deepEqual(placed(samples.slice(-3),1),rest);
    r.draw(.2,{characters:[value(ids[1],'history',false)]},1);assert.deepEqual(placed(samples.slice(-3),1),rest);
  }finally{r.dispose();}
});
test('a cue that began before its bones arrived finishes as the whole-body move',async()=>{
  const g=graphics(),{samples,entry,rules}=boneCues(g);let arrive;
  const r=await createWebGLRenderer({...g,assets:[{...fixture(),loadReaction:()=>new Promise(done=>{arrive=()=>done({entry:entry(ids[0]),rules});})}]});
  try{
    r.draw(0,{characters:[]},1);const [,rest]=samples.at(-1);
    r.draw(.2,{characters:[value()]},1);assert.equal(samples.at(-1)[0],1);assert.ok(samples.at(-1)[1]>rest+5);
    arrive();await settled(r);
    r.draw(.05,{characters:[value()]},1);assert.equal(samples.at(-1)[0],1);assert.ok(samples.at(-1)[1]>rest+5);
    r.draw(.2,{characters:[value(ids[0],'next')]},1);assert.deepEqual(samples.at(-1),[1.25,rest]);
  }finally{r.dispose();}
});
test('missing, failed or damaged reaction data keeps the stage and its whole-body cue',async()=>{
  for(const load of [async()=>null,async()=>{throw Error('synthetic 404');},null]){
    const g=graphics(),{samples,entry,rules}=boneCues(g);
    const damaged=entry(ids[0]);damaged.motions.startle.broken=true;
    const r=await createWebGLRenderer({...g,assets:[{...fixture(),loadReaction:load||(async()=>({entry:damaged,rules}))}]});
    try{
      r.draw(0,{characters:[]},1);const [,rest]=samples.at(-1);await new Promise(done=>setTimeout(done,30));
      r.draw(.2,{characters:[value()]},1);assert.equal(samples.at(-1)[0],1);assert.ok(samples.at(-1)[1]>rest+5);
      assert.equal(r.inspect().animation[0].reactionReady,false);
    }finally{r.dispose();}
  }
});

test('reviewed bone cue is drawn on its selected party member only and repeated seeks restore the base',async()=>{
  const g=graphics(), {samples,entry,rules}=boneCues(g);
  const reviewReaction={characters:Object.fromEntries(ids.slice(0,3).map(id=>[id,entry(id)])),rules};
  const r=await createWebGLRenderer({...g,reviewReaction,reviewClock:true,gathering:true,assets:ids.slice(0,3).map(fixture)});
  try{
    const event=value(ids[1],'review');
    for(const [time,paused,live,expected] of [
      [.2,false,true,1.25],[.2,false,true,1.25],[.55,false,true,1],[.2,true,true,1],[.2,false,false,1],
    ]){
      r.draw(0,{characters:[{...event,live}],reviewTime:time,reviewPoseTime:1+time,paused},1);
      assert.deepEqual(placed(samples.slice(-3),1).map(([scale])=>scale),[1,expected,1]);
    }
  }finally{r.dispose();}
});


test('renderer prepares fourth actor once, accounts its residency and consumes it on swap',async()=>{
  const g=graphics();const signal=new AbortController().signal;
  const renderer=await createWebGLRenderer({canvas:g.canvas,spine:g.spine,assets:ids.slice(0,3).map(fixture),signal,onLost(){},decodeImage:async()=>({width:1024,height:1024,src:'synthetic'})});
  try{
    renderer.draw(0,{characters:[]},1);const before=renderer.inspect().textureBytes;
    assert.equal(await renderer.prepareAsset(fixture(ids[3])),true);
    assert.equal(renderer.inspect().warmReady,true);assert.equal(renderer.inspect().textureBytes,before+Math.ceil(4*MiB*4/3)); // a 1024 page and its mipmaps
    const uploads=g.calls.uploads.length,start=performance.now();
    await renderer.replaceAssets(ids.slice(1).map(fixture),{signal,live:true});
    assert.equal(g.calls.uploads.length,uploads);assert.ok(performance.now()-start<300);
    renderer.draw(0,{characters:[]},1);assert.equal(renderer.inspect().transition.elapsed,0);
    assert.equal(renderer.inspect().warmReady,false);
  }finally{renderer.dispose();}
});
test('in a gathering the speaker stands in front and stays bright, the others darken and nobody turns see-through',async()=>{
  const g=graphics(),lights=[],Scene=g.spine.webgl.SceneRenderer,Bare=g.spine.Skeleton;
  g.spine.Skeleton=class extends Bare{constructor(data){super(data);this.color={r:1,g:1,b:1,a:1};}};
  g.spine.webgl.SceneRenderer=class extends Scene{drawSkeleton(s,pma){lights.push({...s.color});super.drawSkeleton(s,pma);}};
  const r=await createWebGLRenderer({...g,gathering:true,assets:ids.slice(0,3).map(fixture)});
  r.draw(0,{characters:[]},1);assert.ok(lights.slice(-3).every(c=>c.r===1&&c.a===1));
  for(let i=0;i<20;i++)r.draw(.1,{characters:[value(ids[0],'line')]},1);
  const [second,third,speaker]=lights.slice(-3);
  assert.equal(speaker.r,1);assert.ok(second.r<.75&&third.r<.75);assert.ok([second,third,speaker].every(c=>c.a===1));
  r.dispose();
});
