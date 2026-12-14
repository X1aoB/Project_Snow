import {createCharacterStage} from './character-stage.mjs';
import {createApprovedSource} from './approved-source.mjs';

export function approvedStageOptions(options={}) {
  const root=options.root||new URL('/spine-stage/',location.origin).href;
  const source=createApprovedSource(root);
  return {source,options:{
    loadAssets:source.loadAssets,
    async createDynamic(args) {
      const [{createWebGLRenderer},runtime]=await Promise.all([
        import('./webgl.mjs'), import(new URL('spine-webgl-3.8.95.mjs',root).href)
      ]);
      return createWebGLRenderer({...args,spine:runtime.default});
    }
  }};
}

export function stageForDisplay({root,wardrobe}={}) {
  const stage=approvedStageOptions({root});
  if(wardrobe)stage.options.loadAssets=wardrobe.bind(stage.options.loadAssets);
  return stage;
}

export function mountSingleStage(host,{characterId,mobile=false,reducedMotion=false,onStatus,root,dynamicEnabled=true,wardrobe}) {
  const scope={sceneKey:'single-'+characterId,epoch:1},approved=dynamicEnabled?stageForDisplay({root,wardrobe}):null;
  const stage=createCharacterStage({host,characterIds:[characterId],mode:'single',channel:'in_person',mobile,dynamicEnabled,
    reducedMotion,onStatus,...approved?.options,mountStatic(){return {update(){},dispose(){}};}});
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
