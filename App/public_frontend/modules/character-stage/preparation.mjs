// Cooperative main-thread work. A microtask alone does not let input/rendering run.
export function yieldTask() {
  if (globalThis.scheduler?.yield) return globalThis.scheduler.yield();
  return yieldOrdinaryTask();
}
export function yieldOrdinaryTask() {
  if (typeof MessageChannel !== 'undefined') return new Promise(resolve => {
    const channel = new MessageChannel();
    channel.port1.onmessage = () => { channel.port1.close(); channel.port2.close(); resolve(); };
    channel.port2.postMessage(null);
  });
  return new Promise(resolve => setTimeout(resolve, 0));
}
export function consumeSteps(iterator) {
  let next; do { next = iterator.next(); } while (!next.done); return next.value;
}
// JSON assets contain plain objects/arrays only. Preserve own "__proto__" keys
// without invoking setters; unlike one structuredClone, this traversal can yield.
export function* cloneJsonSteps(value) {
  if (value === null || typeof value !== 'object') return value;
  const result = Array.isArray(value) ? [] : {}, stack = [[value,result]];
  while(stack.length) {
    const [source,target] = stack.pop();
    for(const key of Object.keys(source)) {
      const item=source[key], copy=item!==null&&typeof item==='object'?(Array.isArray(item)?[]:{}):item;
      Object.defineProperty(target,key,{value:copy,writable:true,enumerable:true,configurable:true});
      if(copy!==item)stack.push([item,copy]);
      yield;
    }
  }
  return result;
}
export class PreparationWork {
  constructor({signal, current=()=>true, yieldNow=yieldTask, now=()=>performance.now(), budgetMs=8, ordinaryYield=yieldOrdinaryTask, fairnessMs=24, report=()=>{}}={}) {
    Object.assign(this,{signal,current,yieldNow,now,budgetMs,ordinaryYield,fairnessMs,report});this.lastOrdinary=now();
  }
  check() { if(this.signal?.aborted||!this.current())throw new DOMException('Aborted','AbortError'); }
  async boundary(){
    this.check();
    // scheduler.yield continuation priority can starve normal network/message tasks.
    if(this.now()-this.lastOrdinary>=this.fairnessMs){await this.ordinaryYield();this.lastOrdinary=this.now();}
    else await this.yieldNow();
    this.check();
  }
  async run(label,action){
    await this.boundary();const start=this.now();
    try { const value=action();this.check();return value; }
    finally {this.report({label,ms:this.now()-start});}
  }
  async steps(label,iterator){
    try {
      await this.boundary();let start=this.now(),count=0;
      while(true){
        this.check();const next=iterator.next();count++;
        if(next.done){this.report({label,ms:this.now()-start,steps:count});return next.value;}
        if(this.now()-start>=this.budgetMs){
          this.report({label,ms:this.now()-start,steps:count});count=0;
          await this.boundary();start=this.now();
        }
      }
    }finally{iterator.return?.();}
  }
}
