import {verifiedBytes,dataImage} from '/modules/character-stage/resources.mjs';
import {createCharacterStage} from '/modules/character-stage/character-stage.mjs';
import {approvedStageOptions} from '/modules/character-stage/product.mjs';
import {monitorTaskFairness} from '/modules/character-stage/task-fairness.mjs';
import {StageDiagnostics} from './diagnostics.mjs';

if(!['localhost','127.0.0.1'].includes(location.hostname))throw Error('loopback_only');
const $=id=>document.getElementById(id),root=new URL('./',location.href).href,runs=[],issues=[],cspReports=[];
let fairnessProbe, startupProbe;
let stage,source,renderer,metrics,observer,interval,deadline,epoch=0,turn=0,nextSpeaker=3,lastInspect=0,currentMode;
const supported=typeof PerformanceObserver!=='undefined'&&PerformanceObserver.supportedEntryTypes.includes('longtask');
let config,manifest;
function issue(code){if(issues.length<50)issues.push(code);}
document.addEventListener('securitypolicyviolation',event=>{
  const directive=['script-src-elem','script-src','style-src-elem','style-src-attr','img-src','worker-src','connect-src','default-src'].includes(event.effectiveDirective)?event.effectiveDirective:'other';
  issue('csp:'+directive);
  if(cspReports.length<20)cspReports.push({directive,blockedType:event.blockedURI==='inline'?'inline':'other',
    sourceKind:event.sourceFile===location.href?'document':event.sourceFile?.startsWith(root)?'local_file':'external_or_injected',
    line:Number.isFinite(event.lineNumber)?event.lineNumber:null,column:Number.isFinite(event.columnNumber)?event.columnNumber:null});
});
window.addEventListener('error',()=>issue('window_error'));
window.addEventListener('unhandledrejection',()=>issue('unhandled_rejection'));
function renderReport(){if(metrics)$('results').textContent=JSON.stringify(metrics.export(),null,2);}
function stop(){
  if(startupProbe){if(metrics)metrics.startup=startupProbe.stop();startupProbe=null;}
  if(fairnessProbe){metrics?.fairness(fairnessProbe.stop());fairnessProbe=null;}
  clearInterval(interval);clearTimeout(deadline);observer?.disconnect();observer=null;
  stage?.dispose();source?.dispose();stage=source=renderer=null;
  if(metrics){runs.push(metrics.export());metrics=null;$('results').textContent=JSON.stringify(runs.at(-1),null,2);}
  $('start').disabled=false;$('stop').disabled=true;$('swap').disabled=true;$('export').disabled=!runs.length;
}
function mountStatic({host,characterId}){
  const abort=new AbortController(),character=manifest.characters.find(c=>c.characterId===characterId);
  const label=document.createElement('span');label.textContent=character.label;host.append(label);
  void verifiedBytes(root,character.neutral,abort.signal).then(bytes=>dataImage(bytes,'image/webp',abort.signal)).then(image=>{
    if(!abort.signal.aborted){image.alt=character.label;host.replaceChildren(image);}
  }).catch(()=>{});
  return {update(){},dispose(){abort.abort();host.replaceChildren();}};
}
function start(){
  if(stage)stop();if(runs.length>=10){$('status').textContent='已记录 10 轮，请先导出。';return;}
  const runEpoch=++epoch;turn=0;nextSpeaker=3;lastInspect=0;currentMode=$('mode').value;
  const at=manifest.characters.findIndex(c=>c.characterId===$('character').value);
  const ids=Array.from({length:currentMode==='single'?1:22},(_,i)=>manifest.characters[(at+i)%22].characterId);
  const active=new StageDiagnostics({mode:currentMode,dpr:devicePixelRatio,cssWidth:$('host').clientWidth,cssHeight:$('host').clientHeight,
    packageHash:config.sha256,realPhoneAttested:$('physical').checked,longTaskSupported:supported});metrics=active;
  startupProbe=monitorTaskFairness();
  active.visibility(document.hidden,performance.now());
  if(supported){observer=new PerformanceObserver(list=>{for(const task of list.getEntries())active.longTask(task.startTime,task.duration);});observer.observe({type:'longtask',buffered:false});}
  const approved=approvedStageOptions();source=approved.source;
  const prefetch=new Map();
  stage=createCharacterStage({host:$('host'),mode:currentMode,characterIds:manifest.characters.map(c=>c.characterId),mobile:true,
    channel:'in_person',dynamicEnabled:true,mountStatic,loadAssets:approved.options.loadAssets,
    createDynamic:async options=>{
      const actual=await approved.options.createDynamic({...options,onPreparation:r=>active.preparationChunk(r)});
      if(epoch===runEpoch&&metrics===active)renderer=actual;
      return {...actual,async prepareAsset(asset){
          const probe=monitorTaskFairness();
          try{return await actual.prepareAsset(asset);}
          finally{prefetch.set(asset.characterId,probe.stop());}
        },async replaceAssets(...args){await actual.replaceAssets(...args);
        for(const asset of args[0])if(prefetch.has(asset.characterId)){
          active.fairness(prefetch.get(asset.characterId));prefetch.delete(asset.characterId);
        }if(fairnessProbe){active.fairness(fairnessProbe.stop());fairnessProbe=null;}active.prepared(performance.now());},
        draw(dt,snapshot,dpr){actual.draw(dt,snapshot,dpr);const now=performance.now();active.frame(now,dt);
          if(active.swap||document.hidden||now-lastInspect>=1000){active.inspect(actual.inspect(),now,dt);lastInspect=now;}
          if(!active.swap&&metrics===active&&currentMode==='gathering')$('swap').disabled=false;}};
    },onStatus:status=>{
      if(startupProbe && (status.renderer==="dynamic" || !["loading","initial"].includes(status.reason))){active.startup=startupProbe.stop();startupProbe=null;}
      active.status(status);if(metrics===active){
        $('status').textContent=status.renderer==='dynamic'?`正在记录（${status.visibleLimit} 位）：保持前台，按步骤切换后台和换人。`:`静态状态：${status.reason}`;
        if(status.renderer!=='dynamic'){$('swap').disabled=true;renderer=null;}
      }
    }});
  stage.setParticipants({sceneKey:'phone-local-review',epoch:runEpoch,characterIds:ids});
  $('start').disabled=true;$('stop').disabled=false;$('swap').disabled=true;$('export').disabled=true;
  interval=setInterval(renderReport,2000);deadline=setTimeout(()=>{if(metrics===active){stop();$('status').textContent='已记录 120 秒并停止，可开始下一轮或导出。';}},120000);
  $('swap').onclick=async()=>{
    if(!stage||!renderer||!active.requestSwap(performance.now()))return;
    $('swap').disabled=true;fairnessProbe=monitorTaskFairness();
    await stage.presentUtterance({sceneKey:'phone-local-review',epoch:runEpoch,characterId:ids[nextSpeaker++%22],
      requestId:'synthetic-phone-test',utteranceIndex:++turn,expressionState:'neutral',stageMotion:'none',live:true});
  };
}
document.addEventListener('visibilitychange',()=>metrics?.visibility(document.hidden,performance.now()));
$('start').addEventListener('click',start);$('stop').addEventListener('click',()=>{stop();$('status').textContent='本轮已停止，记录保留在本页，可开始下一轮。';});
$('export').addEventListener('click',()=>{
  const value={schema:'project-snow-stage-phone-session-1',createdAt:new Date().toISOString(),packageHash:config.sha256,
    humanApproval:false,publishable:false,runs,issues,cspReports};
  const url=URL.createObjectURL(new Blob([JSON.stringify(value,null,2)+'\n'],{type:'application/json'}));
  const link=document.createElement('a');link.href=url;link.download='project-snow-ks3-local.json';link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
  $('status').textContent='已生成 JSON 下载。请保留此文件，回到本对话交回。';
});
window.addEventListener('pagehide',()=>{stop();});
try{
  const response=await fetch('./phone-config.json',{credentials:'omit'});
  if(!response.ok)throw Error('phone_config_missing');
  config=await response.json();
  await verifiedBytes(new URL('/spine-stage/',location.href).href,config.index);
  manifest=config;
  if(manifest.characters.length!==22)throw Error('phone_roster_incomplete');
  for(const character of manifest.characters){const option=document.createElement('option');option.value=character.characterId;option.textContent=`${character.gameId} ${character.label}`;$('character').append(option);}
  $('start').disabled=false;$('status').textContent='本机包已核对。尚未开始测量，准备好后点开始。';
  // Explicit desktop harness for checking this page's own controls; never a
  // phone run or an acceptance receipt, and never used in the ordinary URL.
  if(new URL(location.href).searchParams.get('smoke')==='1'){
    const until=async predicate=>{const end=performance.now()+15000;while(!predicate()){
      if(performance.now()>end)throw Error('smoke_timeout');await new Promise(r=>setTimeout(r,50));
    }};
    $('physical').checked=false;$('mode').value='gathering';start();
    await until(()=>$('swap').disabled===false);await $('swap').onclick();
    await until(()=>metrics?.swaps[0]?.finishedAt!==undefined);stop();
    $('results').textContent=JSON.stringify({desktopSmoke:true,realPhone:false,humanApproval:false,runs,issues,cspReports},null,2);
    document.body.dataset.complete='true';
  }
}catch{issue('preview_unavailable');$('status').textContent='本机预览包不可用；请按操作文档重建后重试。';}
