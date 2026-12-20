import {createCharacterStage} from './character-stage.mjs';
import {createApprovedSource} from './approved-source.mjs';

export function approvedStageOptions(options={}) {
  const root=options.root||new URL('/spine-stage/',location.origin).href;
  const source=createApprovedSource(root);
  // Start modules and the selected asset together, only once a dynamic
  // stage has actually been requested. No speculative catalogue-wide work.
  let pending;
  const engine=()=>pending ||= Promise.all([
    import('./webgl.mjs'), import(new URL('spine-webgl-3.8.95.mjs',root).href)
  ]);
  const load=options.wardrobe ? options.wardrobe.bind(source.loadAssets) : source.loadAssets;
  return {source,options:{
    loadAssets(...args) {
      if(!pending)void engine().catch(()=>{}); // createDynamic observes the same failure.
      return load(...args);
    },
    async createDynamic(args) {
      const [{createWebGLRenderer},runtime]=await engine();
      return createWebGLRenderer({...args,spine:runtime.default,framing:options.framing});
    }
  }};
}

export function stageForDisplay({root,wardrobe,framing}={}) {
  return approvedStageOptions({root,wardrobe,framing});
}

// Optional handoff from an explicit in-person visit. Nothing here creates
// a WebGL context. An abandoned trip owns its abort until a stage takes it.
export function prepareSingleStage({characterId,wardrobe,root,framing="solo"}) {
  const display=stageForDisplay({root,wardrobe,framing});
  const controller=new AbortController();
  const load=display.options.loadAssets, revision=wardrobe?.revision;
  let pending=load(characterId,2048,controller.signal);
  pending.catch(()=>{}); // A mounted stage still observes the original rejection.
  let taken=false, disposed=false;
  function cancel() {
    if (disposed) return;
    disposed=true;
    controller.abort(); display.source.dispose();
    pending=null;
  }
  return {
    discard(){ if(!taken) cancel(); },
    take(id,clothes){
      if (taken || disposed) return null;
      if (id!==characterId || wardrobe!==clothes || revision!==clothes?.revision) {
        cancel(); return null;
      }
      taken=true;
      return {source:{dispose:cancel}, options:{...display.options,
        async loadAssets(next,tier,signal) {
          if (!pending || next!==characterId || tier!==2048) return load(next,tier,signal);
          const first=pending;pending=null;
          const abort=()=>controller.abort();
          if (signal.aborted) abort();
          else signal.addEventListener('abort',abort,{once:true});
          try { return await first; }
          finally { signal.removeEventListener('abort',abort); }
        }
      }};
    }
  };
}

export function mountSingleStage(host,{characterId,mobile=false,reducedMotion=false,onStatus,root,dynamicEnabled=true,wardrobe,framing="solo",prepared}) {
  const scope={sceneKey:'single-'+characterId,epoch:1};
  const approved=dynamicEnabled ? (prepared?.take(characterId,wardrobe) || stageForDisplay({root,wardrobe,framing})) : null;
  const stage=createCharacterStage({host,characterIds:[characterId],mode:'single',channel:'in_person',mobile,dynamicEnabled,
    reducedMotion,onStatus,externalStill:true,...approved?.options,mountStatic(){return {update(){},dispose(){}};}});
  stage.setParticipants({...scope,characterIds:[characterId]});
  let active=null;
  return {present({requestId,utteranceIndex=0,expressionState='neutral',stageMotion='none',live=true}){
      active={...scope,requestId,utteranceIndex,characterId};
      return stage.presentUtterance({...active,expressionState,stageMotion,live});
    },
    setSpeaking(speaking){if(active)stage.setSpeaking({...active,speaking:!!speaking});},
    dispose(){stage.dispose();approved?.source.dispose();}
  };
}
