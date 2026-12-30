import {createApprovedActor} from './approved-actor.mjs';
import { actorFrame } from './framing.mjs';
import { applyExactGeometry, atlasAttachmentLoader, setAnimationWithPhase, idleBoundsSteps } from './geometry.mjs';
import { dataImage, releaseImage } from './resources.mjs';
import { prepareAnimationSteps, ActorAnimation, motionAt } from './animation.mjs';
import { ActorPlayback, slotPosition } from './playback.mjs';
import { planSurface, memoryEstimate, retainedByteSteps, textureEstimate, TEXTURE_LIMIT, MiB } from './memory.mjs';
import { PreparationWork, yieldOrdinaryTask } from './preparation.mjs';
import { WarmSlot } from './warm-slot.mjs';

/** WebGL 1 can only build mipmaps for power-of-two pages; the small odd-sized accessory pages stay linear. */
export const mipmapped = image => [image.width, image.height].every(n => n > 0 && (n & (n - 1)) === 0);
export async function loadSpine() { return (await import('./vendor/spine-webgl-3.8.95.mjs')).default; }

export async function createWebGLRenderer({ canvas, assets, framing = "", signal, onLost, spine = null, mobile = false, gathering = false, decodeImage = dataImage, onPreparation = () => {}, preparationOptions = {}, reviewClock = false, reviewMotions = null, reviewReaction = null }) {
  spine ||= await loadSpine();
  const reactionModule=reviewClock&&(reviewReaction||reviewMotions)?await import('./reaction-overlay.mjs'):null;
  if (signal.aborted) throw new DOMException('Aborted', 'AbortError');
  const startup=[];
  const nativeStep=(name,action)=>{
    const start=performance.now();
    try{return action();}finally{startup.push({name,ms:performance.now()-start});}
  };
  const gl = nativeStep('webgl_context',()=>canvas.getContext('webgl', { alpha: true, premultipliedAlpha: true, depth: false, stencil: false, antialias: false, preserveDrawingBuffer: false }));
  if (!gl) throw Error('stage_webgl_unavailable');
  const context = new spine.webgl.ManagedWebGLRenderingContext(gl);
  const maxViewport = gl.getParameter(gl.MAX_VIEWPORT_DIMS);
  let scene, disposed = false, revision = 0, memory = null, surface = null, transition = null, order = [];
  let peakTransientJsonBytes = 0;
  const preparation=[];
  const actors = new Map(), caches = new Set(), reviewed = new WeakMap();
  const overlays = new WeakMap();
  function overlayFor(actor) {
    const source=reviewReaction?{module:reactionModule,entry:reviewReaction.characters[actor.characterId],rules:reviewReaction.rules}:actor.reaction;
    if(!source?.module||source.entry?.characterId!==actor.characterId)return null;
    const data=actor.skeleton.data;
    if(!overlays.has(data)){
      const reader=new spine.SkeletonJson(atlasAttachmentLoader(spine,actor.atlas));
      const currentEyes=expression=>shownExpression(actor)===expression
        ? actor.eyeMotion || actor.animation?.entry?.eyeMotion : null;
      overlays.set(data,source.module.createReactionOverlay(spine,reader,data,source.entry,source.rules,currentEyes));
    }
    return overlays.get(data);
  }
  const shownExpression=actor=>actor.expression||actor.animation?.expression;
  // Compile the cues of the rig on screen between frames, one at a time, before one is needed.
  async function warmReaction(actor) {
    const expression=shownExpression(actor);
    if(actor.reactionWarm===expression)return;
    actor.reactionWarm=expression;
    for(const motion of Object.keys(actor.reaction.rules)){
      await yieldOrdinaryTask();
      if(disposed||actor.released||!actor.reaction||shownExpression(actor)!==expression)return;
      overlayFor(actor).prepare(motion,expression);
    }
  }
  const dropReaction=actor=>{actor.reaction=null;actor.cueBones=false;};
  async function armReaction(actor,asset) {
    try{
      const [module,reaction]=await Promise.all([import('./reaction-overlay.mjs'),asset.loadReaction()]);
      if(disposed||actor.released||!reaction)return;
      actor.reaction={module,...reaction};
      await warmReaction(actor);
    }catch{dropReaction(actor);/* The whole-body cue is a complete fallback. */}
  }
  let warm, replacing=0;
  const lost = () => { if (!disposed) onLost(); };
  canvas.addEventListener('webglcontextlost', lost);
  // The canvas size is read from a ResizeObserver, not from clientWidth on every frame: that read forces a
  // layout whenever the dialogue text changed since the last frame, which is every frame while it types.
  let cssWidth = Math.max(1, canvas.clientWidth || 0), cssHeight = Math.max(1, canvas.clientHeight || 0);
  const sizer = typeof globalThis.ResizeObserver === 'function' ? new globalThis.ResizeObserver(entries => {
    const box = entries.at(-1)?.contentRect; if (box) { cssWidth = Math.max(1, box.width); cssHeight = Math.max(1, box.height); } }) : null;
  sizer?.observe(canvas);
  const cssSize = () => sizer ? [cssWidth, cssHeight] : [Math.max(1, canvas.clientWidth), Math.max(1, canvas.clientHeight)];
  function releaseTextures(textures) {
    for (const texture of textures) {
      texture.dispose(); releaseImage(texture.getImage());
      const at = context.restorables.indexOf(texture); if (at >= 0) context.restorables.splice(at, 1);
    }
  }
  function releaseActor(actor) {
    if (actor.released) return; actor.released = true;
    if (actor.dispose) actor.dispose(); else releaseTextures(actor.textures);
  }
  function dispose() {
    if (disposed) return; disposed = true; revision++;
    canvas.removeEventListener('webglcontextlost', lost); sizer?.disconnect();
    void warm?.dispose();
    try { for (const actor of actors.values()) releaseActor(actor); scene?.dispose(); }
    finally { actors.clear(); caches.clear(); assets = []; context.restorables.length = 0; gl.getExtension('WEBGL_lose_context')?.loseContext(); }
  }
  async function makeActor(asset, abortSignal, background=false) {
    const actor=await buildActor(asset,abortSignal,background);
    if(asset.loadReaction&&!reviewClock)void armReaction(actor,asset);
    return actor;
  }
  async function buildActor(asset, abortSignal, background) {
    const textures = []; let image;
    const stats={characterId:asset.characterId,chunks:0,totalWorkMs:0,maxChunkMs:0,labels:{}};
    const record=row=>{stats.chunks++;stats.totalWorkMs+=row.ms;stats.maxChunkMs=Math.max(stats.maxChunkMs,row.ms);
      const label=stats.labels[row.label]||={chunks:0,totalMs:0,maxMs:0};label.chunks++;label.totalMs+=row.ms;label.maxMs=Math.max(label.maxMs,row.ms);
      onPreparation({characterId:asset.characterId,...row});};
    // A visible expression owns the rendering budget until its rig is ready.
    // Preparing a fourth actor on the same frame otherwise doubles parse/upload work.
    async function yieldBackground() {
      while (!disposed && !abortSignal.aborted && [...actors.values()].some(actor=>actor.changing)){
        await new Promise(resolve=>setTimeout(resolve,8));
      }
      if(globalThis.scheduler?.postTask)await globalThis.scheduler.postTask(()=>{}, {priority:'background',signal:abortSignal});
      else await yieldOrdinaryTask();
    }
    const backgroundOptions=background?{budgetMs:4,fairnessMs:12,yieldNow:yieldBackground,ordinaryYield:yieldBackground}:{};
    const work=new PreparationWork({...preparationOptions,...backgroundOptions,signal:abortSignal,current:()=>!disposed,report:record});
    for(const row of asset.preparation||[])record(row);
    if(asset.approved) {
      const actor=await createApprovedActor({spine,context,asset,signal:abortSignal,work,releaseTextures,reportExpression:record});
      if(asset.cache)caches.add(asset.cache);
      preparation.push(stats);if(preparation.length>32)preparation.shift();
      return actor;
    }
    try {
      image = await decodeImage(asset.texture, asset.textureType, abortSignal);
      if (disposed || abortSignal.aborted) { image.src = ''; throw new DOMException('Aborted', 'AbortError'); }
      if (image.width !== asset.tier || image.height !== asset.tier) { image.src = ''; throw Error('stage_texture_dimensions'); }
      const atlas = await work.run('texture_atlas',()=>{
        gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, true);
        const atlas=new spine.TextureAtlas(asset.atlas, page => {
        if (page !== asset.geometry.page || textures.length) throw Error('stage_atlas_page');
        const texture = new spine.webgl.GLTexture(context, image, mipmapped(image)); textures.push(texture); return texture;
        });
        for (const texture of textures) if (texture.useMipMaps) texture.setFilters(spine.TextureFilter.MipMapLinearLinear, spine.TextureFilter.Linear);
        applyExactGeometry(atlas, asset.geometry);return atlas;
      });
      if (!/^3\.8\./.test(asset.skeleton.skeleton?.spine || '')) throw Error('stage_skeleton_version');
      const prepared = asset.mapping ? await work.steps('expression_prepare',prepareAnimationSteps(asset.skeleton, asset.mapping, { gameId: asset.gameId, allowDraft: asset.allowDraft, localCostume:asset.localCostume, lookId:asset.lookId })) : null;
      peakTransientJsonBytes = Math.max(peakTransientJsonBytes,await work.steps('transient_accounting',retainedByteSteps([asset.skeleton, prepared?.json])));
      const reader = new spine.SkeletonJson(atlasAttachmentLoader(spine, atlas)); reader.scale = 1;
      const json=prepared?.json||asset.skeleton;
      const data=await work.run('skeleton_structure',()=>reader.readSkeletonData({...json,animations:{}}));
      for(const [name,animation] of Object.entries(json.animations||{}))await work.run('animation_parse',()=>reader.readAnimation(animation,name,data));
      const initial = prepared?.entries.neutral.loop || asset.animation;
      if (!data.findAnimation(initial)) throw Error('stage_animation_missing');
      const {skeleton,state,animation,playback}=await work.run('initial_pose',()=>{
        const skeleton = new spine.Skeleton(data), stateData = new spine.AnimationStateData(data); stateData.defaultMix = 0.25;
        const state = new spine.AnimationState(stateData); state.setAnimation(0, initial, true);
        const animation = prepared && new ActorAnimation(state, prepared), playback = new ActorPlayback(animation);
        state.apply(skeleton); skeleton.updateWorldTransform();return {skeleton,state,animation,playback};
      });
      const bounds = await work.steps('idle_bounds',idleBoundsSteps(spine, data, initial));
      const skeletonBytes=await work.steps('retained_accounting',retainedByteSteps([skeleton,state,animation]));
      work.check();preparation.push(stats);if(preparation.length>32)preparation.shift();
      if (asset.cache) caches.add(asset.cache);
      return { characterId: asset.characterId, lookId: asset.lookId, motionGain: asset.motionGain, skeleton, state, animation, playback, bounds, atlas, textures,
        textureBytes: Math.ceil(image.width * image.height * 4 * (mipmapped(image) ? 4 / 3 : 1)), encodedBytes: asset.texture.length * 4,
        skeletonBytes };
    } catch (error) { releaseActor({ textures }); if (image) image.src = ''; throw error; }
  }
  function baseMemory(includeWarm=true) {
    const list=[...actors.values(),...(includeWarm&&warm?.actor?[warm.actor]:[])];
    const sum = key => list.reduce((n, a) => n + a[key], 0);
    return { textureBytes: sum('textureBytes'), encodedBytes: sum('encodedBytes'), skeletonBytes: sum('skeletonBytes'),
      cacheBytes: [...caches].reduce((n, cache) => n + cache.bytes, 0) };
  }
  warm=new WarmSlot({prepare:(asset,signal)=>makeActor(asset,signal,true),release:releaseActor,canFit:(asset,actor)=>{
    if(!actor&&replacing)return false;
    const base=baseMemory(false),textureBytes=textureEstimate(asset.tier);
    const extra=actor||{textureBytes,encodedBytes:(asset.estimatedEncoded??asset.texture.length)*4,skeletonBytes:(asset.jsonBytes||0)*24+2*MiB};
    const proposal={...base,width:canvas.width,height:canvas.height};
    for(const key of ['textureBytes','encodedBytes','skeletonBytes'])proposal[key]+=extra[key];
    // Includes the retained decoded image, byte cache and current DPR surface.
    return memoryEstimate(proposal).withinBudget;
  }});
  function plan(dpr) {
    const [cssWidth, cssHeight] = cssSize();
    let candidate;
    try { candidate = planSurface(baseMemory(), cssWidth, cssHeight, dpr, maxViewport); } catch { /* Try evicting encoded cache first. */ }
    if (!candidate || candidate.budgetLimited) {
      void warm.clear();
      for (const cache of caches) cache.trim(0);
      candidate = planSurface(baseMemory(), cssWidth, cssHeight, dpr, maxViewport);
    }
    return candidate;
  }
  function finishTransition() {
    for (const [id, actor] of actors) if (!order.includes(id)) { releaseActor(actor); actors.delete(id); }
    transition = null;
  }
  const positionOf = id => transition ? slotPosition(id, transition.previous, order, transition.elapsed, transition.live, transition.initial) : order.indexOf(id);
  try {
    // Give native context creation and shader compilation separate turns on a cold GPU.
    await yieldOrdinaryTask();
    if(signal.aborted)throw new DOMException('Aborted','AbortError');
    scene = nativeStep('scene_shaders',()=>new spine.webgl.SceneRenderer(canvas, context, true));
    for (const asset of assets) {
      if (baseMemory().textureBytes + textureEstimate(asset.tier) > TEXTURE_LIMIT) throw Error('stage_texture_budget');
      const actor = await makeActor(asset, signal); actors.set(actor.characterId, actor); order.push(actor.characterId);
    }
    assets = []; // Source JSON, compiled JSON and byte arrays are no longer renderer-owned.
    return {
      dispose,
      async prepareReview(characterId,expressionState,{stageMotion,reactionVariant='standard'}={}) {
        const actor=actors.get(characterId);
        if(!reviewClock||!actor?.prepareReview)throw Error('stage_review_unavailable');
        await actor.prepareReview(expressionState);
        if(disposed||actors.get(characterId)!==actor)throw new DOMException('Aborted','AbortError');
        overlayFor(actor)?.prepare(stageMotion,expressionState,reactionVariant);
      },
      preparedFor(ids){return ids.every(id=>actors.has(id)||warm.actor?.characterId===id);},
      cancelPreparation(){return warm.clear();},
      async prepareAsset(asset){
        if(disposed||replacing||actors.has(asset.characterId))return false;
        if(asset.cache)caches.add(asset.cache);
        return warm.offer(asset);
      },
      async replaceAssets(nextAssets, { signal: abortSignal, live = true }) {
        const owner = ++revision, additions = [], next = nextAssets.map(a => a.characterId);
        if (new Set(next).size !== next.length || next.length < 1 || next.length > 3) throw Error('stage_roster_invalid');
        replacing++;
        try {
          if(warm.row&&!next.includes(warm.row.id))await warm.clear();
          for (const asset of nextAssets) if (!actors.has(asset.characterId)) {
            const extra = additions.reduce((n,a) => n + a.textureBytes, 0);
            if (baseMemory().textureBytes + extra + textureEstimate(asset.tier) > TEXTURE_LIMIT) throw Error('stage_texture_budget');
            additions.push(await warm.take(asset.characterId)||await makeActor(asset, abortSignal));
          }
          if (disposed || abortSignal.aborted || owner !== revision) throw new DOMException('Aborted', 'AbortError');
          // Retarget from the currently drawn positions. An outgoing actor can re-enter
          // before 500 ms; keep its texture and avoid snapping retained actors to slots.
          const initial = Object.fromEntries([...actors.keys()].map(id => [id, positionOf(id)]));
          for (const actor of additions) actors.set(actor.characterId, actor);
          transition = { previous: [...order], next, elapsed: 0, live, initial }; order = next;
          if (!live) finishTransition();
        } catch (error) { for (const actor of additions) if (!actors.has(actor.characterId)) releaseActor(actor); throw error; }
        finally{replacing--;}
      },
      draw(dt, snapshot, dpr = globalThis.devicePixelRatio || 1) {
        if (disposed) return;
        if(gl.isContextLost?.())throw Error('stage_context_lost');
        // Loading can span a resize. Sample layout once at handoff, never in the frame loop.
        const firstPortrait = !surface && !gathering && !reviewClock && framing;
        if (firstPortrait) {
          cssWidth = canvas.clientWidth; cssHeight = canvas.clientHeight;
          if (!cssWidth || !cssHeight || !actors.size) throw Error('stage_surface_unavailable');
        }
        surface = plan(dpr); memory = surface.memory;
        if (canvas.width !== surface.width || canvas.height !== surface.height) { canvas.width = surface.width; canvas.height = surface.height; }
        const [width, height] = cssSize();
        if (transition && !snapshot.paused) { transition.elapsed += dt; if (transition.elapsed >= 0.5) finishTransition(); }
        gl.viewport(0, 0, canvas.width, canvas.height); gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT);
        scene.camera.viewportWidth = width; scene.camera.viewportHeight = height; scene.camera.position.set(width / 2, height / 2, 0);
        // In a narrow three-person view, stagger the rows so an expressive
        // hand never crosses a neighbour's face. Keep the speaking cue.
        const stagger = gathering && framing === "gathering" && !reviewClock && order.length === 3 && height > width;
        const speaker = snapshot.characters?.find(c => c.eventKey || c.focused)?.characterId;
        const layer = actor => stagger && order[1] === actor.characterId ? -1 : Number(actor.characterId === speaker);
        for (const actor of [...actors.values()].sort((a, b) => layer(a) - layer(b))) {
            const { skeleton, state, bounds } = actor;
            const value = snapshot.characters?.find(c => c.characterId === actor.characterId);
            if(actor.pose)actor.pose(value,snapshot.paused,dt,reviewClock?(snapshot.reviewPoseTime??snapshot.reviewTime):null);
            // Loading a new rig can outlast a whole reaction. Never spend its peak on
            // the previous face. On handoff only the current, still-live event can play.
            const waiting=!reviewClock && actor.waitForExpression && !snapshot.paused;
            let motion=actor.playback.update(waiting?null:value, snapshot.paused||waiting, dt);
            if (actor.motionGain === 0) motion = {x:0,y:0,scale:1};
            if(!actor.pose){state.update(snapshot.paused ? 0 : dt); state.apply(skeleton);}
            const speaking=actor.speaking??actor.animation?.speaking;
            const mouthDisabled=actor.mouthDisabled??actor.animation?.prepared.mouthDisabled;
            if(skeleton.color && gathering){
              const light=!speaker||actor.characterId===speaker?1:0.72, color=skeleton.color;
              actor.light=snapshot.paused||actor.light===undefined?light:actor.light+(light-actor.light)*Math.min(1,dt*7);
              color.r=color.g=color.b=actor.light;color.a=1;
            }
            let overlay=null,oldBones=null;
            if(reviewClock && Number.isFinite(snapshot.reviewTime)&&!snapshot.paused){
              const t=snapshot.reviewTime, name=value?.live?value.stageMotion:'none';
              motion=motionAt(name,t);
              if(name&&name!=='none')overlay=overlayFor(actor);
              if(overlay?.apply(skeleton,{motion:name,expression:value.expressionState,time:t,variant:value.reactionVariant,
                  speaking,mouthDisabled})){
                motion={x:0,y:0,scale:1};
              }else if(reviewMotions?.[name]){
                let clips=reviewed.get(skeleton.data);
                if(!clips){
                  clips={};
                  const reader=new spine.SkeletonJson(atlasAttachmentLoader(spine,actor.atlas));
                  for(const [n,raw] of Object.entries(reviewMotions)){
                    reader.readAnimation(raw,'xj_stage_'+n,skeleton.data);
                    clips[n]={clip:skeleton.data.findAnimation('xj_stage_'+n),
                      bones:Object.keys(raw.bones).map(bone=>skeleton.data.findBoneIndex(bone))};
                  }
                  reviewed.set(skeleton.data,clips);
                }
                oldBones=reactionModule.captureReactionBones(skeleton,clips[name].bones);
                clips[name].clip.apply(skeleton,0,t,false,[],1,spine.MixBlend.add,spine.MixDirection.mixIn);
                motion={x:0,y:0,scale:1};
              }
            }
            if(!reviewClock){
              // Choose once per line, so a cue that began as a whole-body move also ends as one.
              if(actor.cueKey!==actor.playback.eventKey){actor.cueKey=actor.playback.eventKey;actor.cueBones=!!actor.reaction;}
              const {motion:name,motionTime:t}=actor.playback;
              if(actor.cueBones&&name!=='none'&&t<1){
                try{
                  overlay=overlayFor(actor);
                  // The rule belongs to the rig being drawn; the next expression may still be loading.
                  if(overlay?.apply(skeleton,{motion:name,expression:shownExpression(actor),time:t,speaking,
                      motionGain:actor.motionGain,mouthDisabled}))motion={x:0,y:0,scale:1};
                }catch{overlay?.restore();overlay=null;dropReaction(actor);}
              }else if(actor.reaction&&!actor.changing&&actor.reactionWarm!==shownExpression(actor))void warmReaction(actor).catch(()=>dropReaction(actor));
            }
            const position = positionOf(actor.characterId);
            const cell = width / order.length;
            // Authoring renders keep the original bounds. Each shared seat is
            // centred on its actor, even when the costume has asymmetric props.
            const portrait = !gathering && !reviewClock && actors.size === 1;
            const framed = portrait || gathering && !reviewClock && framing === "gathering";
            const frame = framed && framing && actorFrame(actor.characterId, actor.lookId, framing, true);
            const side = stagger ? Math.max(-1, Math.min(1, position - 1)) : 0;
            const figureHeight = height * (1 - Math.abs(side) * .21);
            const full = figureHeight / bounds.height;
            const fit = Math.min(full, cell * (gathering ? 1.3 : 1) / bounds.width);
            const scale = frame ? full * frame.zoom : mobile && gathering ? full : portrait ? Math.max(fit, full * 0.84) : fit;
            const top = frame ? figureHeight * (1 - frame.top) : portrait ? (height + bounds.height * scale) / 2 : height;
            const centre = bounds.x + bounds.width / 2 + (frame?.dx || 0) * bounds.height;
            skeleton.scaleX = skeleton.scaleY = scale * motion.scale;
            skeleton.x = cell * (position + 0.5 + side * .06) - centre * skeleton.scaleX + motion.x;
            skeleton.y = top - (bounds.y + bounds.height) * skeleton.scaleY + motion.y;
            skeleton.updateWorldTransform();
            try {
              actor.animation?.maskMouth(skeleton);
              scene.begin(); scene.drawSkeleton(skeleton, true); scene.end();
            } finally {
              actor.animation?.unmaskMouth();
              overlay?.restore();
              if(oldBones)reactionModule.restoreReactionBones(oldBones);
            }
        }
        if (firstPortrait && (gl.isContextLost() || !gl.drawingBufferWidth || !gl.drawingBufferHeight ||
            gl.getError() !== gl.NO_ERROR)) throw Error('stage_draw_failed');
      },
      setTrackAnimation(characterId, track, name, loop = true) {
        const actor = actors.get(characterId);
        if (disposed || ![0, 1, 2].includes(track) || !actor?.skeleton.data.findAnimation(name)) return false;
        setAnimationWithPhase(actor.state, track, name, loop); return true;
      },
      inspect() {
        const list = [...actors.values()];
        return { startup:structuredClone(startup), actorCount: list.length, visibleOrder: [...order], transition: transition && { ...transition }, textureBytes: baseMemory().textureBytes,
          memory, surface, warmReady:!!warm.actor, warmCharacterId:warm.actor?.characterId||null, peakTransientJsonBytes, preparation:structuredClone(preparation), contextAttributes: gl.getContextAttributes(), bounds: list.map(a => a.bounds), premultipliedAlpha: true,
          positions: list.map(a => ({ characterId: a.characterId, position: positionOf(a.characterId) })),
          tracks: list.map(a => (a.state?.tracks||[]).map(t => t && ({ animation: t.animation.name, time: t.trackTime, mixDuration: t.mixDuration }))),
          animation: list.map(a => ({ characterId: a.characterId, expression: a.expression||a.animation?.expression, speaking: a.speaking??a.animation?.speaking,
            mouthDisabled: a.mouthDisabled??a.animation?.prepared.mouthDisabled, motion: a.playback.motion, motionTime: a.playback.motionTime,
            reactionReady: !!a.reaction, reactionBones: !!a.cueBones&&a.playback.motion!=='none',
            talkBones: a.skeleton.bones.filter(b => a.animation?.prepared.talkBones.has(b.data.name)).map(b => ({ name: b.data.name, scaleX: b.scaleX, scaleY: b.scaleY, worldScaleX: Math.hypot(b.a,b.c), worldScaleY: Math.hypot(b.b,b.d) })),
            closeBones: a.skeleton.bones.filter(b => a.animation?.prepared.closeBones.has(b.data.name)).map(b => ({ name: b.data.name, scaleX: b.scaleX, scaleY: b.scaleY })) })),
          geometryRegions: list.map(a => a.atlas.regions.length) };
      },
    };
  } catch (error) { dispose(); throw error; }
}
