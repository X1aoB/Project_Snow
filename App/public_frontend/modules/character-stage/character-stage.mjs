import { StageModel, FrameClock, PerformanceWindows } from './model.mjs';
import { failureReason } from './playback.mjs';

// Static fallback and resource resolution are supplied by the host. No URL, text or world package in events.
export function createCharacterStage(options) {
  const { host, mode, characterIds, mountStatic, loadAssets, createDynamic, mobile = false,
    dynamicEnabled = false, channel = 'text', reducedMotion = false, onStatus = () => {} } = options;
  if (!host || typeof mountStatic !== 'function') throw Error('stage_host_invalid');
  const doc = host.ownerDocument, win = doc.defaultView;
  const model = new StageModel({ mode, characterIds });
  const root = doc.createElement('div'), staticLayer = doc.createElement('div');
  root.dataset.characterStage = 'v1'; root.style.cssText = 'position:relative;width:100%;height:100%;overflow:hidden;pointer-events:none';
  staticLayer.style.cssText = 'position:absolute;inset:0;display:flex;pointer-events:none';
  root.append(staticLayer); host.append(root);
  const media = win.matchMedia('(prefers-reduced-motion: reduce)');
  // Every display refresh, on phones too, and the original 2048 textures everywhere: 12-09 「请采用原素质动画，不要克扣画质」.
  const clock = new FrameClock(), windows = new PerformanceWindows(), TIER = 2048;
  let disposed = false, manualPaused = false, forcedStatic = false, generation = 0, pending = null;
  let renderer = null, canvas = null, raf = null, staticViews = new Map(), roster = '', status = '';
  let frameFloor = -Infinity, prefetchAbort=null, prefetchTimer=null;
  function report(reason) {
    const value = { renderer: renderer ? 'dynamic' : 'static', visibleLimit: model.limit, reason };
    const serialized = JSON.stringify(value);
    if (serialized !== status) { status = serialized; onStatus(value); }
  }
  function reduced() { return reducedMotion || media.matches; }
  function paused() { return manualPaused || doc.hidden; }
  function cancelFrame() { if (raf !== null) win.cancelAnimationFrame(raf); raf = null; clock.reset(); frameFloor = -Infinity; windows.reset(); }
  function release() {
    prefetchAbort?.abort();prefetchAbort=null;clearTimeout(prefetchTimer);prefetchTimer=null;
    ++generation; pending?.abort(); pending = null; cancelFrame();
    const previous = renderer; renderer = null; previous?.dispose(); canvas?.remove(); canvas = null;
    staticLayer.style.transition = 'none'; staticLayer.style.visibility = 'visible'; staticLayer.style.opacity = '1';
  }
  function fallback(reason) { release(); forcedStatic = true; staticDraw(); report(reason); }
  const departing=new Set();
  function staticDraw(live=false) {
    const snapshot = model.snapshot(), ids = new Set(snapshot.characters.map(c => c.characterId));
    const oldOrder=[...staticLayer.children||[]];
    for (const [id, view] of staticViews) if (!ids.has(id)) {
      staticViews.delete(id);
      const finish=()=>{departing.delete(finish);view.handle.dispose();view.host.remove();};
      if(live&&view.host.animate){
        const pos=oldOrder.indexOf(view.host),count=Math.max(1,ids.size);
        Object.assign(view.host.style,{position:'absolute',left:(100*pos/count)+'%',width:(100/count)+'%'});
        const animation=view.host.animate(reduced()?[{opacity:1},{opacity:0}]:[{transform:'translateX(0)'},{transform:'translateX(-100%)'}],
          {duration:reduced()?100:500,easing:'ease-in-out'});
        departing.add(finish);animation.finished.then(()=>{if(departing.has(finish))finish();},()=>{if(departing.has(finish))finish();});
      }else finish();
    }
    for (const value of snapshot.characters) {
      let view = staticViews.get(value.characterId);
      if (!view) {
        const cell = doc.createElement('div'); cell.style.cssText = 'position:relative;flex:1;min-width:0;height:100%;pointer-events:none';
        staticLayer.append(cell);
        const handle = mountStatic({ host: cell, characterId: value.characterId, expressionState: value.expressionState });
        view = { host: cell, handle }; staticViews.set(value.characterId, view);
      }
      const nextIndex=snapshot.characters.indexOf(value),oldIndex=oldOrder.indexOf(view.host);
      staticLayer.append(view.host); view.handle.update({ ...value, speaking: false });
      view.host.dataset.waiting=String(snapshot.characters.some(c=>c.eventKey||c.focused)&&!value.eventKey&&!value.focused);
      if(live&&oldIndex!==nextIndex&&view.host.animate){
        const start=oldIndex<0?1:oldIndex-nextIndex;
        view.host.animate(reduced()?[{opacity:0},{opacity:1}]:[{transform:'translateX('+start*100+'%)'},{transform:'translateX(0)'}],
          {duration:reduced()?100:500,easing:'ease-in-out'});
      }
    }
  }
  function frame(now) {
    raf = null;
    if (disposed || paused() || !renderer) return;
    // Keep the vsync timestamp (callback execution time jitters). Only clamp
    // timestamps queued before the latest actor commit, excluding its stall.
    const dt = clock.tick(Math.max(now, frameFloor));
    if (dt !== null) {
      try { renderer.draw(dt, model.snapshot(), win.devicePixelRatio || 1); }
      catch (error) { fallback(failureReason(error)); return; }
      if (!pending && windows.frame(now)) {
        if (model.lowerLimit()) { roster = model.visible.join(','); report('performance'); staticDraw(); rebuild(); return; }
        fallback('performance'); return;
      }
    }
    raf = win.requestAnimationFrame(frame);
  }
  function start() { if (!disposed && !paused() && renderer && raf === null) raf = win.requestAnimationFrame(frame); }
  function prefetch(){
    if(disposed||paused()||pending||!renderer?.prepareAsset||mode!=='gathering')return;
    prefetchAbort?.abort();clearTimeout(prefetchTimer);
    const active=renderer,abort=new AbortController();prefetchAbort=abort;
    const id=model.participants.find(id=>!model.visible.includes(id));if(!id)return;
    prefetchTimer=setTimeout(()=>{void(async()=>{
      try{
        const asset=await loadAssets(id,TIER,abort.signal);
        if(abort.signal.aborted||disposed||renderer!==active)return;
        await active.prepareAsset(asset);
      }catch{/* Speculation is optional; foreground loading remains available. */}
    })();},0);
  }
  function rebuild() {
    release();
    if (disposed || !model.visible.length) return;
    if (!dynamicEnabled || channel !== 'in_person') { report('disabled'); return; }
    if (reduced()) { report('reduced_motion'); return; }
    if (forcedStatic) return;
    if (!loadAssets || !createDynamic) { report('resource_failure'); return; }
    const owner = generation, abort = new AbortController(); pending = abort;
    const ids = [...model.visible], tier = TIER;
    const current = () => !disposed && generation === owner && !abort.signal.aborted;
    void (async () => {
      let candidate = null, element = null;
      try {
        const assets = await Promise.all(ids.map(id => loadAssets(id, tier, abort.signal)));
        if (!current()) return;
        element = doc.createElement('canvas'); element.setAttribute('aria-hidden', 'true');
        element.style.cssText = 'position:absolute;inset:0;width:100%;height:100%;pointer-events:none;opacity:0';
        root.append(element); canvas = element;
        candidate = await createDynamic({ canvas: element, assets, signal: abort.signal, mobile, gathering: mode === 'gathering',
          onLost: () => { if (current() || (!disposed && renderer === candidate)) fallback('webgl_lost'); } });
        if (!current()) { candidate.dispose(); element.remove(); return; }
        renderer = candidate; pending = null;
        // First frame succeeds before hiding the still-usable fallback.
        renderer.draw(0, model.snapshot(), win.devicePixelRatio || 1);
        if (!current()) return;
        // A single actor's real still lives outside this component. Its host
        // switches it off in onStatus, in the same paint as the opaque canvas.
        const transition = options.externalStill ? 'none' : 'opacity 200ms';
        element.style.transition = staticLayer.style.transition = transition;
        element.style.opacity = '1'; staticLayer.style.opacity = '0';
        report('ready'); start(); prefetch();
      } catch (error) {
        if (current()) fallback(failureReason(error));
        else { candidate?.dispose(); element?.remove(); }
      }
    })();
  }
  function sync() {
    try { renderer?.draw(0, model.snapshot(), win.devicePixelRatio || 1); }
    catch (error) { fallback(failureReason(error)); }
  }
  function changeRoster(live) {
    if (!renderer?.replaceAssets) { staticDraw(live); rebuild(); return; }
    if(renderer.preparedFor && !renderer.preparedFor(model.visible)){
      staticDraw(live);staticLayer.style.opacity='1';if(canvas)canvas.style.opacity='0';
    }
    const active = renderer, owner = ++generation, abort = new AbortController();
    pending?.abort(); pending = abort; windows.reset();
    const current = () => !disposed && renderer === active && owner === generation && !abort.signal.aborted;
    const ids = [...model.visible], tier = TIER;
    void (async () => {
      try {
        const assets = await Promise.all(ids.map(id => loadAssets(id, tier, abort.signal)));
        if (!current()) return;
        await active.replaceAssets(assets, { signal: abort.signal, live });
        if (!current()) return;
        // Actor preparation can block the main thread. Its wall time precedes
        // the committed transition and must not become its first animation dt.
        clock.reset();
        frameFloor = win.performance?.now() ?? -Infinity;
        pending = null; windows.reset(); staticDraw(); sync();
        if(canvas)canvas.style.opacity='1';staticLayer.style.opacity='0';start();prefetch();
      } catch (error) { if (current()) fallback(failureReason(error)); }
    })();
  }
  function visibility() { if (disposed) return; if(paused()){prefetchAbort?.abort();clearTimeout(prefetchTimer);void renderer?.cancelPreparation?.();} model.paused = paused(); cancelFrame(); if (!pending) staticDraw(); sync(); start(); prefetch(); }
  function motionPreference() { if (disposed) return; if (reduced()) fallback('reduced_motion'); }
  doc.addEventListener('visibilitychange', visibility); media.addEventListener('change', motionPreference);
  model.paused = paused(); report('initial');
  return {
    setParticipants(value) {
      const sameScene = model.scope?.sceneKey === value?.sceneKey;
      if (!model.setParticipants(value)) return;
      if (!sameScene) forcedStatic = false;
      roster = model.visible.join(','); staticDraw(); rebuild();
    },
    cueSpeaker(value) {
      if (disposed || !model.cueSpeaker(value)) return;
      const next = model.visible.join(',');
      if (next !== roster) { roster = next; changeRoster(false); }
      else { staticDraw(); sync(); }
    },
    async presentUtterance(value) {
      const result = model.present(value);
      if (!result.applied) return result;
      const next = model.visible.join(',');
      if (next !== roster) { roster = next; changeRoster(value.live); }
      else { if (!pending) staticDraw(); sync(); }
      return result;
    },
    setSpeaking(value) { if (disposed) return; model.setSpeaking(value); sync(); },
    pause() { if (disposed) return; manualPaused = true; visibility(); },
    resume() { if (disposed) return; manualPaused = false; visibility(); },
    dispose() {
      if (disposed) return; disposed = true; release(); model.dispose();
      doc.removeEventListener('visibilitychange', visibility); media.removeEventListener('change', motionPreference);
      for (const view of staticViews.values()) view.handle.dispose(); staticViews.clear(); for(const finish of [...departing])finish();root.remove();
    },
  };
}
