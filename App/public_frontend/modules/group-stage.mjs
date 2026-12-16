import { placePortrait } from "./character-stage/framing.mjs";

export function mountGatheringStage(host,options) {
  const {createCharacterStage,characters,prepareStatic,nameOf,gathering,epoch,mobile=false}=options;
  const scope={sceneKey:gathering.id,epoch};
  let disposed=false,stage,source=null;
  // Only the first live recording may overtake a cold renderer. Let the first
  // painted frame, a fallback or disposal release it. Text never waits here.
  let pendingFrame = options.dynamicEnabled === true && !options.reducedMotion, releaseFrame;
  function settleFrame() { pendingFrame = false; releaseFrame?.(); }
  function waitForFirstFrame() {
    if (!pendingFrame) return;
    pendingFrame = false;
    return new Promise(resolve => {
      const timer = setTimeout(settleFrame, 2500);
      releaseFrame = () => { clearTimeout(timer); releaseFrame = null; resolve(); };
    });
  }
  let productLoad;
  async function product(){
    productLoad ||= import('./character-stage/product.mjs').then(module=>{
      if(disposed)throw new DOMException('Aborted','AbortError');
      const display=module.stageForDisplay({root:options.root,wardrobe:options.wardrobe,framing:"gathering"});source=display.source;
      return display.options;
    });
    return productLoad;
  }
  try { stage=createCharacterStage({host,mode:'gathering',characterIds:characters,channel:'in_person',mobile,dynamicEnabled:options.dynamicEnabled===true,reducedMotion:options.reducedMotion===true,
    onStatus(status) {
      if (status.reason !== "initial") settleFrame();
      options.onStatus?.(status);
    },
    loadAssets:async(...args)=>(await product()).loadAssets(...args),
    createDynamic:async(args)=>(await product()).createDynamic(args),
    mountStatic({host:cell,characterId}) {
      cell.dataset.groupActor=characterId;
      const image=cell.ownerDocument.createElement('img'),label=cell.ownerDocument.createElement('span');
      image.alt='';image.hidden=true;image.className='group-static-art';label.className='group-actor-label';label.textContent=nameOf(characterId);cell.append(image,label);
      let abort=null,closed=false,surface=null,expression=null;
      function show(next){
        if(next===expression)return;
        expression=next;abort?.abort();
        const request=abort=new AbortController();
        Promise.resolve(prepareStatic(characterId,request.signal,next)).then(value=>{
          if(closed||request.signal.aborted){value?.dispose?.();return;}
          if(value?.src){
            placePortrait(image,value.avatar ? "" : characterId,value.lookId,"gathering");
            image.src=value.src;image.hidden=false;surface?.dispose?.();surface=value;
          }
          else value?.dispose?.();
        }).catch(()=>{});
      }
      return {update(value){cell.dataset.active=String(Boolean(value.eventKey));show(value.expressionState||'neutral');},
        dispose(){closed=true;abort?.abort();surface?.dispose?.();image.remove();label.remove();}};
    }});
  stage.setParticipants({...scope,characterIds:gathering.participants});
  } catch {
    settleFrame();
    try{stage?.dispose();}catch{}
    const fallback=host.ownerDocument.createElement('p');fallback.textContent='立绘没有加载出来，可以继续聊。';host.replaceChildren(fallback);
    stage={presentUtterance:async()=>({applied:false}),setSpeaking(){},dispose(){fallback.remove();}};
  }
  return {stage,scope,waitForFirstFrame,
    cue(characterId){if(!disposed)stage.cueSpeaker?.({...scope,characterId});},
    async present(record,u,live,{isCurrent=()=>true}={}){
      const d=record.snapshot.envelope.chat;
      if(disposed||!isCurrent()||!live||d.communication_channel!=='in_person'||d.gathering_id!==scope.sceneKey)return null;
      const value={...scope,requestId:record.requestId,utteranceIndex:u.utterance_index,characterId:u.character_id,
        expressionState:u.performance?.expression_state||'neutral',stageMotion:u.performance?.stage_motion||'none',live};
      const result=await stage.presentUtterance(value);
      return !disposed&&isCurrent()&&result?.applied!==false?value:null;
    },setSpeaking(value,speaking){if(value&&!disposed)stage.setSpeaking({...value,speaking:Boolean(speaking)});},
    stop(value){if(value&&!disposed)stage.setSpeaking({...value,speaking:false});},dispose(){disposed=true;settleFrame();stage.dispose();source?.dispose();}};
}

// A per-utterance lease. Failure/late artwork cannot delay text or reopen a mouth
// after typing finishes, a scene changes, or the view is disposed.
export function beginGroupPresentation(stage,record,utterance,live,current=()=>true){
  let closed=false,value=null,speechActive=false;
  const isCurrent=()=>!closed&&current();
  const stop=()=>{try{stage?.stop(value);}catch{}};
  const speak=()=>{try{if(value&&isCurrent())stage?.setSpeaking(value,speechActive);}catch{}};
  const done=Promise.resolve().then(()=>isCurrent()?stage?.present(record,utterance,live,{isCurrent}):null)
    .then(result=>{value=result;if(isCurrent())speak();else stop();return result;},()=>{stop();return null;});
  return {done,
    setSpeaking(speaking) {
      // Audio samples arrive faster than an expression changes. Avoid extra stage draws.
      if (!isCurrent() || speechActive === Boolean(speaking)) return;
      speechActive = Boolean(speaking);
      speak();
    },
    stop(){closed=true;speechActive=false;stop();}};
}
