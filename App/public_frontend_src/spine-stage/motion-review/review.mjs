import {createApprovedSource} from '/modules/character-stage/approved-source.mjs';
import {createWebGLRenderer} from '/modules/character-stage/webgl.mjs';
import spine from '/spine-stage/spine-webgl-3.8.95.mjs';
if(!['localhost','127.0.0.1'].includes(location.hostname))throw Error('loopback_only');
const $=id=>document.getElementById(id), table=await (await fetch('motions.json')).json(), source=createApprovedSource();
for(const [id,ch] of Object.entries(table))$('actor').add(new Option(ch.name,id));
let owner=0,abort,renderers=[],frame=null,time=0;
function pause(){cancelAnimationFrame(frame);frame=null;}
function paint(){
  const id=$('actor').value,m=$('motion').value, v={characterId:id,expressionState:'neutral',eventKey:'compare',live:true,stageMotion:m};
  for(const r of renderers)r.draw(0,{paused:false,characters:[v],reviewTime:time},devicePixelRatio);
  $('seek').value=time;
}
async function load(){
  const rev=++owner;pause();abort?.abort();abort=new AbortController();
  const signal=abort.signal;
  renderers.forEach(r=>r.dispose());renderers=[];time=0;
  for(const id of ['play','pause','seek'])$(id).disabled=true;
  $('status').textContent='载入立绘…';
  try{
    const id=$('actor').value,asset=await source.loadAssets(id,1024,signal);
    const entry=table[id],canvases=[...document.querySelectorAll('canvas')];
    for(let i=0;i<2;i++){
      // A released WebGL context cannot be reused for another actor.
      const canvas=canvases[i].cloneNode();canvases[i].replaceWith(canvas);
      const r=await createWebGLRenderer({canvas,spine,assets:[asset],signal,onLost:pause,reviewMotions:i?entry.motions:null,reviewClock:true});
      if(owner!==rev){r.dispose();return;}renderers.push(r);
    }
    for(const id of ['play','pause','seek'])$(id).disabled=false;
    $('status').textContent='两侧共用同一播放时间。';paint();
  }catch(e){if(rev===owner)$('status').textContent='立绘未能载入。请核对本机素材版本。';}
}
$('actor').onchange=load;$('motion').onchange=()=>{pause();time=0;paint();};
$('pause').onclick=pause;$('seek').oninput=()=>{pause();time=Number($('seek').value);paint();};
$('play').onclick=()=>{pause();const start=performance.now();function step(now){time=Math.min(1,(now-start)/1000);paint();if(time<1)frame=requestAnimationFrame(step);}frame=requestAnimationFrame(step);};
addEventListener('pagehide',()=>{++owner;pause();abort?.abort();renderers.forEach(r=>r.dispose());source.dispose();},{once:true});
await load();
