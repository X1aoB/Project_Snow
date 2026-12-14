import config from './preview-config.mjs';
import { createAssetSource, verifiedBytes } from './modules/resources.mjs';
import { createWebGLRenderer } from './modules/webgl.mjs';
const root=new URL('./',location.href).href,output=document.getElementById('results'),host=document.getElementById('host');
const violations=[];document.addEventListener('securitypolicyviolation',e=>violations.push(e.effectiveDirective));
const manifest=JSON.parse(new TextDecoder().decode(await verifiedBytes(root,config)));
if(!manifest.developmentOnly||manifest.humanApproval)throw Error('private preview only');
const source=createAssetSource({root,characters:manifest.characters,allowDraft:true}),signal=new AbortController().signal;
const canvas=document.createElement('canvas');canvas.style.cssText='width:100%;height:100%';host.append(canvas);
const ids=manifest.characters.map(c=>c.characterId),rows=[];
let renderer;
const snapshot={characters:[]};
const load=names=>Promise.all(names.map(id=>source.load(id,1024,signal)));
try {
  renderer=await createWebGLRenderer({canvas,assets:await load(ids.slice(0,3)),signal,gathering:true,onLost(){throw Error('context_lost');}});
  renderer.draw(0,snapshot,2);const gl=canvas.getContext('webgl');
  await renderer.replaceAssets(await load(ids.slice(1,4)),{signal});
  const tileHeight=Math.round(600*canvas.clientHeight/canvas.clientWidth);
  const sheet=document.createElement('canvas');sheet.width=660;sheet.height=tileHeight*5;
  const ctx=sheet.getContext('2d');ctx.fillStyle='#202a38';ctx.fillRect(0,0,sheet.width,sheet.height);
  for(const [i,t] of [0,.125,.25,.375,.5].entries()){
    renderer.draw(i?.125:0,snapshot,2);const info=renderer.inspect();
    ctx.drawImage(canvas,0,i*tileHeight,600,tileHeight);ctx.fillStyle='white';ctx.font='12px sans-serif';ctx.fillText(`${t}s`,605,i*tileHeight+20);
    rows.push({kind:'frame',time:t,positions:info.positions,actors:info.actorCount,memory:info.memory,sameContext:canvas.getContext('webgl')===gl});
  }
  const a=document.createElement('a');a.download='roster-500ms.png';a.textContent='五个固定时间点 PNG';a.href=sheet.toDataURL();document.getElementById('downloads').append(a);
  // Three tours of all 22 actors, including a mid-transition re-entry at each tour end.
  for(let i=0;i<66;i++){
    const next=[0,1,2].map(n=>ids[(i+n+2)%ids.length]);
    await renderer.replaceAssets(await load(next),{signal});renderer.draw(.25,snapshot,3);
    if(i%22===21){const before=renderer.inspect().positions;await renderer.replaceAssets(await load(next.slice().reverse()),{signal});
      if(JSON.stringify(before)!==JSON.stringify(renderer.inspect().positions))throw Error('interruption_jump');}
    renderer.draw(.5,snapshot,3);const info=renderer.inspect();
    const ok=info.actorCount===3&&info.memory.withinBudget&&canvas.getContext('webgl')===gl;
    rows.push({kind:'replacement',i,ok,total:info.memory.totalBytes,textureBytes:info.textureBytes,actors:info.actorCount});
    if(!ok)throw Error('roster_residency');
    output.textContent=`连续换人 ${i+1}/66`;
  }
  output.textContent=JSON.stringify({rows,passed:rows.filter(r=>r.kind==='replacement'&&r.ok).length,violations,realPhone:false,humanApproval:false},null,2);
}catch(e){output.textContent=JSON.stringify({error:String(e.stack),rows,violations});}finally{renderer?.dispose();source.dispose();}
