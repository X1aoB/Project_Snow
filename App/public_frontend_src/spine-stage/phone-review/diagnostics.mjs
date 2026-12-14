// Local review telemetry only. Deliberately accepts no text, actor IDs, UA, URLs,
// credentials or arbitrary metadata; not connected to any product entry point.
const finite=n=>Number.isFinite(n)?n:null;
const percentile=(sorted,p)=>sorted.length?sorted[Math.min(sorted.length-1,Math.ceil(sorted.length*p)-1)]:null;
export function intervalSummary(values,targetFps=30) {
  const intervals=values.filter(n=>Number.isFinite(n)&&n>0),sorted=[...intervals].sort((a,b)=>a-b);
  const ms=intervals.reduce((a,b)=>a+b,0),bins=[20,40,60,100,Infinity].map(upper=>({upperMs:finite(upper),count:0}));
  for(const dt of intervals)bins.find(bin=>bin.upperMs===null||dt<=bin.upperMs).count++;
  return {intervals:intervals.length,foregroundMs:ms,fps:ms?intervals.length*1000/ms:null,
    p50Ms:percentile(sorted,.5),p95Ms:percentile(sorted,.95),p99Ms:percentile(sorted,.99),maxMs:sorted.at(-1)??null,
    overOneAndHalfPeriods:intervals.filter(ms=>ms>1500/targetFps).length,bins};
}
export class StageDiagnostics {
  constructor({mode='gathering',targetFps=30,dpr=1,cssWidth=0,cssHeight=0,packageHash='',realPhoneAttested=false,longTaskSupported=false}={}) {
    this.metadata={mode:mode==='single'?'single':'gathering',targetFps:targetFps===60?60:30,dpr:finite(dpr),cssWidth:finite(cssWidth),cssHeight:finite(cssHeight),
      packageHash:/^[a-f0-9]{64}$/.test(packageHash)?packageHash:null,realPhoneAttested:!!realPhoneAttested,longTaskSupported:!!longTaskSupported};
    this.intervals=[];this.last=null;this.hidden=false;this.hiddenAt=null;this.hiddenPeriods=[];this.framesWhileHidden=0;
    this.memory=[];this.swaps=[];this.swap=null;this.longTasks=[];this.preparation={};this.statuses=[];this.truncated=false;
  }
  frame(now,dt) {
    if(!(dt>0)||!Number.isFinite(now))return;
    if(this.hidden){this.framesWhileHidden++;return;}
    if(this.last!==null&&now>this.last){if(this.intervals.length<7200)this.intervals.push(now-this.last);else this.truncated=true;}
    this.last=now;
  }
  visibility(hidden,now) {
    this.last=null;
    if(hidden&&!this.hidden){this.hiddenAt=now;this.hiddenClosed=null;}
    if(!hidden&&this.hidden&&this.hiddenPeriods.length<20)this.hiddenPeriods.push({durationMs:Math.max(0,now-this.hiddenAt),mouthClosed:this.hiddenClosed});
    this.hidden=hidden;
  }
  inspect(value,now,dt=0) {
    if(this.hidden&&Array.isArray(value.animation))this.hiddenClosed=value.animation.every(a=>a.speaking===false);
    if(value.memory&&this.memory.length<180&&(!this.lastMemory||now-this.lastMemory>=1000)){
      const row={atMs:now};
      for(const key of ['textureBytes','decodedBytes','cacheBytes','encodedBytes','skeletonBytes','canvasBytes','bufferBytes','totalBytes','textureLimit','totalLimit'])row[key]=finite(value.memory[key]);
      row.withinBudget=value.memory.withinBudget===true;row.effectiveDpr=finite(value.surface?.effectiveDpr);
      row.width=finite(value.surface?.width);row.height=finite(value.surface?.height);row.peakTransientJsonBytes=finite(value.peakTransientJsonBytes);
      this.memory.push(row);this.lastMemory=now;
    }
    if(this.swap?.preparedAt!==undefined){
      if(this.swap.firstDrawAt===undefined){this.swap.firstDrawAt=now;this.swap.firstDt=dt;this.swap.firstElapsed=value.transition?.elapsed??null;}
      if(!value.transition){this.swap.finishedAt=now;this.swap=null;}
    }
  }
  requestSwap(now) {
    if(this.swap||this.swaps.length>=22)return false;
    this.swap={requestedAt:now,preparedAt:undefined,firstDrawAt:undefined,finishedAt:undefined,maxPreparationChunkMs:0};
    this.swaps.push(this.swap);return true;
  }
  fairness(value){if(this.swap)for(const key of ['ordinaryTaskMaxWaitMs','userBlockingMaxGapMs'])this.swap[key]=Number.isFinite(value[key])?Math.max(this.swap[key]??0,value[key]):(this.swap[key]??null);}
  prepared(now){if(this.swap)this.swap.preparedAt=now;}
  preparationChunk({label,ms}) {
    if(!['json_parse','json_worker_copy','sidecar_parse','texture_atlas','expression_prepare','transient_accounting','skeleton_structure','animation_parse','initial_pose','idle_bounds','retained_accounting','visible_bounds','controller','speech_mouth','texture_upload'].includes(label)||!Number.isFinite(ms)||ms<0)return;
    const row=this.preparation[label]||={chunks:0,totalMs:0,maxMs:0};row.chunks++;row.totalMs+=ms;row.maxMs=Math.max(row.maxMs,ms);
    if(this.swap)this.swap.maxPreparationChunkMs=Math.max(this.swap.maxPreparationChunkMs,ms);
  }
  longTask(start,ms){if(this.longTasks.length<1000&&Number.isFinite(start)&&Number.isFinite(ms)&&ms>=0)this.longTasks.push({startMs:start,durationMs:ms});}
  status({renderer,reason,visibleLimit}){
    if(this.statuses.length<100)this.statuses.push({renderer:renderer==='dynamic'?'dynamic':'static',
      visibleLimit:[1,2,3].includes(visibleLimit)?visibleLimit:null,
      reason:['initial','ready','disabled','reduced_motion','resource_failure','memory_budget','webgl_lost','performance'].includes(reason)?reason:'other'});
  }
  export(){
    const swaps=this.swaps.map(s=>({loadingMs:s.preparedAt===undefined?null:s.preparedAt-s.requestedAt,
      transitionMs:s.finishedAt===undefined||s.firstDrawAt===undefined?null:s.finishedAt-s.firstDrawAt,
      firstDt:s.firstDt??null,firstElapsed:s.firstElapsed??null,maxPreparationChunkMs:s.maxPreparationChunkMs,
      maxLongTaskMs:this.metadata.longTaskSupported?Math.max(0,...this.longTasks.filter(t=>t.startMs>=s.requestedAt&&(s.preparedAt===undefined||t.startMs<=s.preparedAt)).map(t=>t.durationMs)):null,
      ordinaryTaskMaxWaitMs:s.ordinaryTaskMaxWaitMs??null,userBlockingMaxGapMs:s.userBlockingMaxGapMs??null,
      completed:s.finishedAt!==undefined}));
    return structuredClone({schema:'project-snow-stage-phone-metrics-1',...this.metadata,startup:this.startup??null,
      acceptance:'not_evaluated',humanApproval:false,publishable:false,truncated:this.truncated,
      cadence:intervalSummary(this.intervals,this.metadata.targetFps),intervalsMs:this.intervals,
      background:{currentlyHidden:this.hidden,periods:this.hiddenPeriods,positiveFramesWhileHidden:this.framesWhileHidden},
      memoryEstimate:this.memory,preparation:this.preparation,swaps,longTasks:this.longTasks,statuses:this.statuses,
      limitations:['Memory is an estimate, not an OS/GPU allocation measurement.','Worker/transient/browser overhead is not an exact peak memory measurement.','No device attestation or automatic candidate acceptance.']});
  }
}
