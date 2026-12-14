import config from './preview-config.mjs';
import { createAssetSource, verifiedBytes } from './modules/resources.mjs';
import { createWebGLRenderer } from './modules/webgl.mjs';
const root=new URL('./',location.href).href;
const manifest=JSON.parse(new TextDecoder().decode(await verifiedBytes(root,config)));
if(!manifest.developmentOnly||manifest.humanApproval)throw Error('private preview only');
const source=createAssetSource({root,characters:manifest.characters,allowDraft:true});
const host=document.getElementById('scene-stage');
const output=document.createElement('pre');output.id='layout-results';output.style.cssText='position:fixed;right:0;bottom:0;z-index:999;max-width:50%;max-height:45%;overflow:auto;background:#fff;font:12px monospace';document.body.append(output);
const rows=[];
try{
  for(const count of [1,3]){
    const canvas=document.createElement('canvas');canvas.style.cssText='position:absolute;inset:0;width:100%;height:100%;pointer-events:none';host.append(canvas);
    const signal=new AbortController().signal;let renderer;
    try{
      const tier=innerWidth<600||count===3?1024:2048;
      const assets=await Promise.all(manifest.characters.slice(0,count).map(c=>source.load(c.characterId,tier,signal)));
      renderer=await createWebGLRenderer({canvas,assets,signal,gathering:count===3,mobile:innerWidth<600,onLost(){}});
      for(const dpr of [1,2,3]){
        renderer.draw(0.8,{characters:[]},dpr);
        const {memory,surface,peakTransientJsonBytes,contextAttributes}=renderer.inspect();
        rows.push({viewport:[innerWidth,innerHeight],css:[canvas.clientWidth,canvas.clientHeight],count,tier,dpr,surface,memory,peakTransientJsonBytes,contextAttributes,ok:memory.withinBudget});
      }
    }finally{renderer?.dispose();canvas.remove();}
  }
  output.textContent=JSON.stringify({fixture:'Original product DOM and CSS, app scripts removed; gathering uses the same surface provisionally',rows},null,2);
}catch(error){output.textContent=JSON.stringify({error:String(error.stack),rows});}finally{source.dispose();}
