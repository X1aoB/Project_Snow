// Local metrics only; priority support is explicit, never inferred from timer beats.
export function monitorTaskFairness({scheduler=globalThis.scheduler,now=()=>performance.now()}={}){
  const abort=new AbortController();let stopped=false,lastNormal=now(),lastUrgent=lastNormal,normalMax=0,urgentMax=0,timer;
  const supported=typeof scheduler?.postTask==='function';
  const normal=()=>{if(stopped)return;const at=now();normalMax=Math.max(normalMax,at-lastNormal);lastNormal=at;timer=setTimeout(normal,0);};
  const urgent=()=>{if(stopped)return;const at=now();urgentMax=Math.max(urgentMax,at-lastUrgent);lastUrgent=at;
    void scheduler.postTask(urgent,{priority:'user-blocking',delay:4,signal:abort.signal}).catch(()=>{});};
  timer=setTimeout(normal,0);if(supported)void scheduler.postTask(urgent,{priority:'user-blocking',signal:abort.signal}).catch(()=>{});
  return {stop(){if(!stopped){const at=now();normalMax=Math.max(normalMax,at-lastNormal);urgentMax=Math.max(urgentMax,at-lastUrgent);
    stopped=true;clearTimeout(timer);abort.abort();}
    return {ordinaryTaskMaxWaitMs:normalMax,userBlockingMaxGapMs:supported?urgentMax:null,userBlockingSupported:supported};}};
}
