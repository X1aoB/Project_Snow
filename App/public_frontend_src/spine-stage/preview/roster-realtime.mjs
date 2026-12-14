// Native requestAnimationFrame and monotonic wall time; no fixed-step renderer.
import config from './preview-config.mjs';
import { createAssetSource, verifiedBytes } from './modules/resources.mjs';
import { createWebGLRenderer } from './modules/webgl.mjs';
import { createCharacterStage } from './modules/character-stage.mjs';
const root=new URL('./',location.href).href;
const output=document.querySelector('#results'),host=document.querySelector('#host');
const violations=[];document.addEventListener('securitypolicyviolation',e=>violations.push(e.effectiveDirective));
const manifest=JSON.parse(new TextDecoder().decode(await verifiedBytes(root,config)));
if(!manifest.developmentOnly||manifest.humanApproval)throw Error('private_preview_only');
const source=createAssetSource({root,characters:manifest.characters,allowDraft:true});
const ids=manifest.characters.map(c=>c.characterId),rows=[],scope={sceneKey:'realtime',epoch:1};
let ready,renderer,committedAt=null,transitionDone,blockMs=Number(new URL(location.href).searchParams.get('block')||0);
const prepared=new Promise(resolve=>ready=resolve),completed=new Promise(resolve=>transitionDone=resolve);
const stage=createCharacterStage({host,mode:'gathering',characterIds:ids,channel:'in_person',dynamicEnabled:true,
  mountStatic:()=>({update(){},dispose(){}}),loadAssets:(id,tier,signal)=>source.load(id,tier,signal),
  async createDynamic(options){
    renderer=await createWebGLRenderer(options);ready();
    return {...renderer,
      async replaceAssets(assets,options){
        const start=performance.now();while(performance.now()-start<blockMs){} // controlled slow-device fault
        await renderer.replaceAssets(assets,options);committedAt=performance.now();
      },
      draw(dt,snapshot,dpr){
        renderer.draw(dt,snapshot,dpr);
        if(committedAt!==null){const info=renderer.inspect();rows.push({wallMs:performance.now()-committedAt,dt,
          elapsed:info.transition?.elapsed??0.5,position:info.positions.find(x=>x.characterId===ids[0])?.position??-1,
          actorCount:info.actorCount});if(!info.transition)transitionDone();}
      }
    };
  }});
try{
  stage.setParticipants({...scope,characterIds:ids.slice(0,4)});await prepared;
  await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
  const start=performance.now();
  await stage.presentUtterance({...scope,requestId:'realtime-1',utteranceIndex:0,characterId:ids[3],expressionState:'neutral',stageMotion:'none',live:true});
  await Promise.race([completed,new Promise((_,reject)=>setTimeout(()=>reject(Error('native_raf_timeout')),5000))]);
  const first=rows.find((r,i)=>i>0),last=rows.at(-1);
  const advancingFrames=rows.filter(r=>r.dt>0).length,maxAnimationDt=Math.max(0,...rows.map(r=>r.dt));
  // Two callbacks a second apart must not masquerade as a smooth 0.5 s transition.
  const passed=!!first&&first.dt===0&&first.position===0&&last.wallMs>=480&&last.wallMs<650
    &&advancingFrames>=8&&maxAnimationDt<=0.1;
  output.textContent=JSON.stringify({passed,blockMs,loadWallMs:committedAt-start,first,last,rows,violations,nativeRAF:true,
    advancingFrames,maxAnimationDt,visibility:document.visibilityState,focused:document.hasFocus(),
    realPhone:false,humanApproval:false},null,2);
}catch(error){output.textContent=JSON.stringify({passed:false,error:String(error.message),rows,violations});}
finally{stage.dispose();source.dispose();
  await fetch('/results',{method:'POST',headers:{'Content-Type':'application/json'},body:output.textContent});
  document.body.dataset.complete='true';}
