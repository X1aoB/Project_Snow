import {readApprovedAnimation} from './approved-animation.mjs';
import {atlasAttachmentLoader,visibleBounds} from './geometry.mjs';
import {ActorPlayback} from './playback.mjs';
import {assetURL,gpuImage,releaseImage} from './resources.mjs';
import {loadApprovedController} from './approved-source.mjs';
import {PreparationWork} from './preparation.mjs';
import {bubuEyeMotion} from './animation.mjs';

// Spine mesh UVs use the decoded texture size AND the original trim offsets.
// Keep all eight values at the same (possibly half-pixel) scale before parsing attachments.
export function restoreRegions(atlas,pages,geometry) {
  for(const region of atlas.regions) {
    const name=region.name.trim(),page=pages[region.page.name],g=geometry?.regions?.[name];
    if(!page||!g||g.page&&g.page!==region.page.name)throw Error('stage_geometry_region');
    const [w,h]=page.size,scale=w/page.sourceSize[0];
    if(scale!==h/page.sourceSize[1]||![.5,1].includes(scale))throw Error('stage_geometry_scale');
    Object.assign(region,{name,x:g.xy[0]*scale,y:g.xy[1]*scale,width:g.size[0]*scale,height:g.size[1]*scale,
      originalWidth:g.orig[0]*scale,originalHeight:g.orig[1]*scale,offsetX:g.offset[0]*scale,offsetY:g.offset[1]*scale,
      rotate:g.rotate,degrees:g.degrees});
    region.u=region.x/w;region.v=region.y/h;
    region.u2=(region.x+(region.rotate?region.height:region.width))/w;
    region.v2=(region.y+(region.rotate?region.width:region.height))/h;
  }
}

function speechAnimation(rig,clip,descriptor) {
  const talk=new Set();
  for(const b of rig.bones){
    if(/talk/i.test(b.name)||talk.has(b.parent))talk.add(b.name);
  }
  const slots=new Set([...(descriptor.face_groups?.talk||[]),...rig.slots.filter(s=>talk.has(s.bone)).map(s=>s.name)]);
  const bones=Object.fromEntries(Object.entries(clip.bones||{}).filter(([n])=>talk.has(n)));
  for(const b of rig.bones) {
    if(talk.has(b.name)&&!talk.has(b.parent))bones[b.name]={...bones[b.name],scale:bones[b.name]?.scale||[{x:1,y:1}]};
    // Never collapse the resting bones. 021's speaking lip mesh is also
    // weighted to close_bone. Hide only its idle slots after a valid draw.
  }
  const deform={};
  for(const [skin,values] of Object.entries(clip.deform||{}))deform[skin]=Object.fromEntries(Object.entries(values).filter(([n])=>slots.has(n)));
  return {slots,clip:{bones,deform,slots:Object.fromEntries(Object.entries(clip.slots||{}).filter(([n])=>slots.has(n)))}};
}

const poseFields=['x','y','rotation','scaleX','scaleY','shearX','shearY'];
function capture(skeleton) {
  return new Map(skeleton.bones.map(b=>[b.data.name,poseFields.map(k=>b[k])]));
}
function blend(skeleton,previous,weight) {
  if(!previous||weight>=1)return;
  for(const bone of skeleton.bones){
    const values=previous.get(bone.data.name);
    if(!values)continue;
    poseFields.forEach((key,i)=>{
      // A layer change is atomic even while head position is interpolating.
      if(key.startsWith("scale")&&/^(?:talk|close)_bone$/i.test(bone.data.name))return;
      let delta=bone[key]-values[i];
      if(key==='rotation')delta=((delta+540)%360)-180;
      bone[key]=values[i]+delta*weight;
    });
  }
}

// Preserve the absolute idle clock through every controller change. Only its reaction
// starts at the new utterance boundary. Restores settle immediately into their held pose.
export function triggerApproved(pose,value,time) {
  if(!value||value.expressionState==='neutral'){pose.actor.cancel(time);return;}
  pose.actor.trigger(pose.recipe.trigger,value.live?time:time-pose.recipe.duration-.6);
}

// A repeated expression restarts its gesture. The approved controller of 006's focused pose
// throws when interrupted half-way; that gesture plays on instead of losing the whole stage.
export function retriggerApproved(pose,value,time) {
  try{pose.actor.cancel(time);}catch{return;}
  triggerApproved(pose,value,time);
}

// The original 015 mesh has two concentric fans on the head bone. Its loop
// fades them all the way out and draws above the fringe. Adjust this instance
// only, leaving other costumes, source rigs and expressions untouched.
export function prepareHeldBlush(skeleton,manifest,recipe) {
  if(manifest.gameId!=='015'||recipe.state!=='embarrassed')return null;
  const slot=skeleton.findSlot('xj_i9_cheek_015'),face=skeleton.findSlot('face');
  if(!slot||!face)return null;
  const art=skeleton.getAttachment(slot.data.index,'xj_i9_015_blush');
  if(!art||art.bones||art.vertices?.length!==1200)return null;
  const v=art.vertices,mid=v.length/2;
  for(const start of [0,mid]){
    const center=v[start+1],inward=start===0?-16:12;
    for(let i=start;i<start+mid;i+=2){
      v[i]+=27;
      v[i+1]=center+inward+(v[i+1]-center)*.90;
    }
  }
  return {slot,face,art,start:null};
}

function holdBlush(blush,order,time) {
  const {slot,face,art}=blush;
  if(slot.attachment!==art)slot.setAttachment(art);
  blush.start??=time;
  slot.color.a=.036*Math.min(1,Math.max(0,(time-blush.start)/.32));
  const i=order.indexOf(slot),f=order.indexOf(face);
  if(f>=0&&i>f+1){
    order.splice(i,1);
    order.splice(f+1,0,slot);
  }
}

export function applyApprovedPose(pose,spine,time,speaking) {
  const {skeleton,actor,data,mouth,descriptor}=pose;
  skeleton.x=skeleton.y=0;skeleton.scaleX=skeleton.scaleY=1;
  actor.apply(skeleton,time);
  if(pose.blush)holdBlush(pose.blush,skeleton.drawOrder,time);
  if(!speaking)return;
  const animation=data.findAnimation('snow_runtime_mouth');
  if(!animation)return;
  // Some expressions explicitly detach the silent talk layer (notably
  // 024 amused/confused). Restore this rig's own mesh before deforming it.
  for(const slot of skeleton.slots){
    if(!mouth.has(slot.data.name))continue;
    if(!slot.attachment && slot.data.attachmentName){
      const art=skeleton.getAttachment(slot.data.index,slot.data.attachmentName);
      if(art)slot.setAttachment(art);
    }
    slot.color.a=slot.data.color.a;
  }
  animation.apply(skeleton,0,time,true,[],1,spine.MixBlend.replace,spine.MixDirection.mixIn);
  const visible=skeleton.slots.some(slot=>mouth.has(slot.data.name)
    && slot.color.a>.15 && slot.attachment);
  if(!visible){
    for(const slot of skeleton.slots)if(mouth.has(slot.data.name))slot.color.a=0;
    return;
  }
  for(const slot of skeleton.slots){
    if(!mouth.has(slot.data.name) && (descriptor.face_groups?.mouth?.includes(slot.data.name)
        || /^xj_.*mouth/i.test(slot.data.name)))slot.color.a=0;
  }
}

export async function createApprovedActor({spine,context,asset,signal,work,releaseTextures,reportExpression=()=>{}}) {
  const {manifest,tier}=asset, gl=context.gl, pool=new Map();
  let clock=0,active=null,intent=null,wanted='',revision=0,loading=null,closed=false,failure=null;
  let blendFrom=null,blendStart=-1,key=null,presented=null,speaking=false;
  let reviewState=null;
  const mouthDisabled=['007','015'].includes(manifest.gameId);
  const playback=new ActorPlayback(null);
  function drop(pose) {
    if(!pose)return;
    for(const id of pose.textureKeys){
      const tex=pool.get(id);
      if(tex&&!--tex.refs){releaseTextures([tex.texture]);pool.delete(id);}
    }
  }
  async function prepare(recipe,isNeutral,abortSignal,task) {
    const textureKeys=[];
    try {
      const entries=Object.entries(recipe.clips).filter(([name])=>!isNeutral||name===recipe.base);
      const speechSource=isNeutral?recipe.neutralSpeech:recipe.speech;
      const [rig,descriptor,clipList,atlasBytes,geometry,make,speech]=await Promise.all([
        asset.json(recipe.rig,abortSignal,task),asset.json(recipe.descriptor,abortSignal,task),
        Promise.all(entries.map(async([n,f])=>[n,await asset.json(f,abortSignal,task)])),
        asset.bytes(recipe.atlas,abortSignal),recipe.geometry?asset.json(recipe.geometry,abortSignal,task):null,
        loadApprovedController(recipe,file=>import(assetURL(asset.root,file))),
        speechSource?asset.json(speechSource.file,abortSignal,task):null
      ]);
      if(!/^3\.8\./.test(rig.skeleton.spine))throw Error('stage_skeleton_version');
      const pages=recipe.pages[tier], aliases=new Map();
      for(const [name,page] of Object.entries(pages)){
        task.check();
        const id=page.file.sha256;
        if(!pool.has(id)){
          const encoded=await asset.bytes(page.file,abortSignal);
          const im=await gpuImage(encoded,page.file.path.endsWith('.webp')?'image/webp':'image/png',abortSignal);
          if(im.width!==page.size[0]||im.height!==page.size[1]){releaseImage(im);throw Error('stage_texture_dimensions');}
          try {
            await task.run('texture_upload',()=>{
              if(pool.has(id)){releaseImage(im);return;}
              gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL,true);
              // Power-of-two pages get mipmaps: drawn at about half size, a plain linear page shimmers as she moves.
              const mips=[im.width,im.height].every(n=>(n&(n-1))===0),texture=new spine.webgl.GLTexture(context,im,mips);
              pool.set(id,{texture,mips,refs:0,size:Math.ceil(im.width*im.height*4*(mips?4/3:1)),encoded:encoded.length});
            });
          }catch(e){releaseImage(im);throw e;}
        }
        pool.get(id).refs++;textureKeys.push(id);aliases.set(name,pool.get(id).texture);
      }
      const atlas=new spine.TextureAtlas(new TextDecoder().decode(atlasBytes),name=>{
        const tex=aliases.get(name);if(!tex)throw Error('stage_atlas_missing_page');return tex;
      });
      // The atlas file says Linear and the atlas applies it; put the mipmapped filter back on those pages.
      for(const id of textureKeys)if(pool.get(id)?.mips)pool.get(id).texture.setFilters(spine.TextureFilter.MipMapLinearLinear,spine.TextureFilter.Linear);
      restoreRegions(atlas,pages,geometry);
      const reader=new spine.SkeletonJson(atlasAttachmentLoader(spine,atlas));
      const data=await task.run('skeleton_structure',()=>reader.readSkeletonData({...rig,animations:{}}));
      for(const [n,clip] of clipList)await task.steps('animation_parse',readApprovedAnimation(spine,reader,data,n,clip));
      let nativeSpeech=speech||clipList.find(([n])=>n===recipe.base)[1];
      // The approved teasing pose for 012 names a blink-only track with no
      // speech keys. Use the same pose's own approved neutral lips, not a new rig.
      if (!isNeutral && manifest.gameId==='012' && speechSource?.source==='zhayan' &&
          recipe.neutralSpeech?.file && ['bones','slots','deform'].every(k=>!Object.keys(nativeSpeech[k]||{}).length)) {
        nativeSpeech=await asset.json(recipe.neutralSpeech.file,abortSignal,task);
      }
      const mouth=speechAnimation(rig,nativeSpeech,descriptor);
      // A costume may carry names from another rig. Only animate slots and
      // timelines actually present on this pose, never swap in a generic jaw.
      const available=new Set(rig.slots.map(slot=>slot.name));
      for(const name of mouth.slots)if(!available.has(name))mouth.slots.delete(name);
      const voiceReady=mouth.slots.size>0&&!mouthDisabled && (Object.keys(mouth.clip.slots).some(name=>mouth.slots.has(name))
        || Object.values(mouth.clip.deform).some(skin=>Object.keys(skin).some(name=>mouth.slots.has(name)))
        || Object.keys(nativeSpeech.bones||{}).some(name=>Object.hasOwn(mouth.clip.bones,name)&&/talk/i.test(name)));
      if(voiceReady)await task.steps('speech_mouth',readApprovedAnimation(spine,reader,data,'snow_runtime_mouth',mouth.clip));
      const actor=await task.run('controller',()=>make(spine,data,descriptor));
      const skeleton=await task.run('initial_pose',()=>{
        const skeleton=new spine.Skeleton(data);
        actor.apply(skeleton,clock);skeleton.updateWorldTransform();
        return skeleton;
      });
      const visible=await task.run('visible_bounds',()=>visibleBounds(spine,skeleton));
      const pad=visible.height*.05;
      const bounds={x:visible.x-pad,y:visible.y-pad,width:visible.width+pad*2,height:visible.height+pad*2};
      const total=recipe.rig.bytes+entries.reduce((n,[,f])=>n+f.bytes,0);
      const blush=prepareHeldBlush(skeleton,manifest,recipe);
      let eyeMotion=null;
      if(manifest.gameId==='020'&&!isNeutral) {
        const source=descriptor.items?.find(row=>row.state===recipe.state)?.face_animation;
        const face=source&&clipList.find(([name])=>name===source)?.[1];
        if(face)eyeMotion=bubuEyeMotion(face,null,clipList.find(([name])=>name===recipe.base)?.[1]);
      }
      return {actor,skeleton,blush,bounds,data,atlas,textureKeys,skeletonBytes:total*2,descriptor,recipe,mouth:mouth.slots,voiceReady,eyeMotion};
    }catch(error){drop({textureKeys});throw error;}
  }
  function select(value) {
    const state=value?.expressionState||'neutral',event=value?.eventKey;
    if(wanted===state){
      if(event&&key!==event&&!loading)retriggerApproved(active,value,clock);
      if(event)key=event;
      intent=value;return;
    }
    wanted=state;intent=value;key=event;
    const owner=++revision;
    loading?.abort();
    const ac=new AbortController();loading=ac;
    const task=new PreparationWork({signal:ac.signal,current:()=>!closed&&owner===revision,report:reportExpression});
    const recipe=manifest.states[state==='neutral'?'gentle_smile':state];
    void prepare(recipe,state==='neutral',ac.signal,task).then(next=>{
      if(closed||owner!==revision){drop(next);return;}
      blendFrom=capture(active.skeleton);blendStart=clock;
      // The outgoing rig is blended from its last drawn pose and released; its controller needs no goodbye.
      drop(active);active=next;presented=state;loading=null;
      triggerApproved(next,intent,clock);
    }).catch(error=>{if(!closed&&owner===revision){loading=null;failure=error;}});
  }
  active=await prepare(manifest.states.gentle_smile,true,signal,work);
  wanted=presented='neutral';
  const framing=active.bounds;
  // Scrubbing needs a common expression origin across all three panes. Arm bridges
  // from the previous selection belong to live dialogue and are discarded here.
  async function prepareReview(state) {
    if(state!=='neutral'&&!Object.hasOwn(manifest.states,state))throw Error('stage_review_expression');
    const owner=++revision;
    loading?.abort();loading=null;
    if(reviewState===state&&presented===state)return;
    const recipe=manifest.states[state==='neutral'?'gentle_smile':state];
    if(presented!==state||reviewState!==null){
      const ac=new AbortController();loading=ac;
      const task=new PreparationWork({signal:ac.signal,current:()=>!closed&&owner===revision,report:reportExpression});
      let next;
      try{next=await prepare(recipe,state==='neutral',ac.signal,task);}
      finally{if(owner===revision)loading=null;}
      if(closed||owner!==revision){drop(next);throw new DOMException('Aborted','AbortError');}
      drop(active);active=next;
    }
    clock=0;blendFrom=null;key=null;wanted=presented=reviewState=state;
    if(state!=='neutral')triggerApproved(active,{expressionState:state,live:true},0);
  }
  return {characterId:asset.characterId,playback,
    prepareReview,
    get eyeMotion(){return active.eyeMotion;},
    get waitForExpression(){return manifest.gameId==='020'&&!!loading;},
    get changing(){return !!loading;},get speaking(){return speaking;},get mouthDisabled(){return !active.voiceReady;},get skeleton(){return active.skeleton;},get atlas(){return active.atlas;},get bounds(){return framing;},
    get textureBytes(){return [...pool.values()].reduce((sum,p)=>sum+p.size,0);},
    get encodedBytes(){return [...pool.values()].reduce((sum,p)=>sum+p.encoded,0);},
    get skeletonBytes(){return active.skeletonBytes;},get expression(){return presented;},
    pose(value,paused,dt,reviewTime=null){
      if(failure)throw failure;
      if(Number.isFinite(reviewTime))clock=reviewTime;
      else if(!paused)clock+=dt;
      if(value&&!(Number.isFinite(reviewTime)&&reviewState===value.expressionState))select(value);
      const {skeleton}=active;
      speaking=!!(!paused&&value?.speaking&&active.voiceReady);
      applyApprovedPose(active,spine,clock,speaking);
      blend(skeleton,blendFrom,Math.min(1,(clock-blendStart)/.25));
      if(clock-blendStart>=.25)blendFrom=null;
    },
    dispose(){closed=true;++revision;loading?.abort();drop(active);}
  };
}
