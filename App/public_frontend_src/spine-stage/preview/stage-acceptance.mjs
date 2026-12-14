import { createCharacterStage } from './modules/character-stage.mjs';
import { createWebGLRenderer } from './modules/webgl.mjs';
import { createAssetSource } from './modules/resources.mjs';

const delay = ms => new Promise(resolve=>setTimeout(resolve,ms));
async function until(predicate) { const end=performance.now()+15000; while(!predicate()) { if(performance.now()>end)throw Error('acceptance_timeout'); await delay(20); } }
export async function acceptance({root,characters,source,host,results}) {
  const ids=characters.slice(0,5).map(c=>c.characterId), rows=[];
  const mountStatic=({host})=>{const el=document.createElement('div');el.textContent='synthetic fallback';host.append(el);return {update(){},dispose(){el.remove();}};};
  for(const kind of ['disabled','text','reduced','webgl_off','resource_hash','context_lost','old','new','old_again']) {
    results.textContent=`候选检查：${kind}`;host.replaceChildren();let loads=0,factories=0,renderer,last;
    const broken=kind==='resource_hash'?createAssetSource({root,characters:characters.map(c=>({...c,skeleton:{...c.skeleton,sha256:'0'.repeat(64)}}))}):null;
    const stage=createCharacterStage({host,mode:'single',characterIds:ids,mountStatic,
      dynamicEnabled:!['disabled','old','old_again'].includes(kind),channel:kind==='text'?'text':'in_person',reducedMotion:kind==='reduced',
      loadAssets:async(...a)=>{loads++;return (broken||source).load(...a);},
      createDynamic:async options=>{factories++;if(kind==='webgl_off')options.canvas.getContext=()=>null;renderer=await createWebGLRenderer(options);return renderer;},
      onStatus:s=>{last=s;}});
    stage.setParticipants({sceneKey:kind,epoch:1,characterIds:[ids[0]]});
    await until(()=>last?.reason!=='initial');
    if(kind==='context_lost') {host.querySelector('canvas').getContext('webgl').getExtension('WEBGL_lose_context').loseContext();await until(()=>last.reason==='webgl_lost');}
    const zero=['disabled','text','reduced','old','old_again'].includes(kind);
    rows.push({kind,status:last,loads,factories,ok:kind==='new'?last.renderer==='dynamic':last.renderer==='static'&&(!zero||(loads===0&&factories===0))});
    stage.dispose();broken?.dispose();
  }
  results.textContent='手机宽度 30 FPS / 三人预算：前台采样 12 秒';host.replaceChildren();host.classList.add('mobile');
  let draws=0,last,renderer,first=0,lastTime=0;
  const stage=createCharacterStage({host,mode:'gathering',mobile:true,characterIds:ids,mountStatic,dynamicEnabled:true,channel:'in_person',loadAssets:source.load,
    createDynamic:async o=>{renderer=await createWebGLRenderer(o);return {dispose:()=>renderer.dispose(),draw(dt,s,dpr){renderer.draw(dt,s,dpr);if(dt>0){draws++;lastTime=performance.now();first ||= lastTime;}}};},onStatus:s=>last=s});
  stage.setParticipants({sceneKey:'performance',epoch:1,characterIds:ids});await until(()=>last?.reason==='ready');
  await delay(12000);const before=draws,end=lastTime;stage.pause();await delay(250);const during=draws;stage.resume();await delay(250);
  const stats={sample:'desktop Chromium at mobile width; not physical phone',frames:before,fps:before>1?(before-1)/((end-first)/1000):0,
    pausedDraws:during-before,memory:renderer.inspect().memory,status:last};
  stage.dispose();
  const result={rows,passed:rows.filter(r=>r.ok).length,failed:rows.filter(r=>!r.ok).length,performance:stats,
    limits:['WebGL-off injects null canvas context; context loss uses actual extension','old/new/old is the isolated adapter lifecycle, not product integration','real phone and approved A candidate pending']};
  results.textContent=JSON.stringify(result,null,2);return result;
}
