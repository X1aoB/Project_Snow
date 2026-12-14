import test from 'node:test';
import assert from 'node:assert/strict';
import {Worker as NodeWorker} from 'node:worker_threads';
import {PreparationWork,cloneJsonSteps,consumeSteps} from '../spine-stage/preparation.mjs';
import {parseAssetJson} from '../spine-stage/parse-json.mjs';
import {retainedBytes,retainedByteSteps} from '../spine-stage/memory.mjs';

test('cooperative JSON clone preserves assets, own special keys and independent nested arrays',async()=>{
  const input=JSON.parse('{"__proto__":{"value":1},"bones":[{"n":"root"}],"empty":[],"nil":null}');
  const before=JSON.stringify(input);let turns=0;
  const work=new PreparationWork({budgetMs:0,yieldNow:async()=>{turns++;}});
  const cloned=await work.steps('clone',cloneJsonSteps(input));
  assert.deepEqual(cloned,structuredClone(input));assert.equal(JSON.stringify(input),before);
  assert.equal(Object.getPrototypeOf(cloned),Object.prototype);assert.ok(turns>5);
  cloned.bones[0].n='changed';assert.equal(input.bones[0].n,'root');
  assert.deepEqual(consumeSteps(cloneJsonSteps(input)),structuredClone(input));
});

test('cooperative graph accounting keeps cycle, alias, typed-array, set and excluded GL semantics',async()=>{
  const bytes=new Uint8Array(13),root={a:bytes,b:bytes,texture:{unused:'large'},values:new Set([4,'x']),items:[true,null,'ab']};root.self=root;
  // Object overhead 32; key+pointer 74; one typed array 45; set 32+16+8+18;
  // array 24+24+4+20. Repeated references and null add no payload.
  assert.equal(retainedBytes(root),297);
  const work=new PreparationWork({budgetMs:0,yieldNow:async()=>{}});
  assert.equal(await work.steps('graph',retainedByteSteps(root)),297);
});

test('JSON parsing uses a terminating worker, transfers only a private copy and leaves verified bytes reusable',async()=>{
  const input={bones:Array.from({length:30000},(_,i)=>({name:'bone'+i,x:i}))};
  const bytes=new TextEncoder().encode(JSON.stringify(input)),before=bytes.slice();let terminated=0,started=0;
  const workerURL=new URL('../spine-stage/parse-worker.mjs',import.meta.url).href;
  const factory=()=>{
    started++;
    const raw=new NodeWorker(`const {parentPort}=require('node:worker_threads');global.self={postMessage:v=>parentPort.postMessage(v)};
      import(${JSON.stringify(workerURL)}).then(()=>parentPort.on('message',data=>self.onmessage({data})));`,{eval:true});
    const wrapper={postMessage:(...a)=>raw.postMessage(...a),terminate(){terminated++;void raw.terminate();}};
    raw.on('message',data=>wrapper.onmessage?.({data}));raw.on('error',error=>wrapper.onerror?.(error));return wrapper;
  };
  let beats=0;const timer=setInterval(()=>beats++,1);
  try{assert.deepEqual(await parseAssetJson(bytes,new PreparationWork(),factory),input);}
  finally{clearInterval(timer);}
  assert.equal(started,1);assert.equal(terminated,1);assert.ok(beats>0);assert.deepEqual(bytes,before);
});

test('worker abort terminates work and cannot publish a late skeleton',{timeout:2000},async()=>{
  const abort=new AbortController();let worker,terminated=0,post;
  const ready=new Promise(resolve=>post=resolve);
  const promise=parseAssetJson(new Uint8Array([123,125]),new PreparationWork({signal:abort.signal}),()=>worker={
    postMessage(){post();},terminate(){terminated++;}});
  const reached=await Promise.race([ready.then(()=>true),promise.then(()=>false)]);
  assert.equal(reached,true,'parse must start the worker before producing a skeleton');
  abort.abort();await assert.rejects(promise,{name:'AbortError'});
  worker.onmessage({data:{value:{late:true}}});assert.equal(terminated,1);
});

test('yield boundary checks ownership again and closes a cancelled iterator',async()=>{
  let current=true,closed=false,executed=false;
  const work=new PreparationWork({current:()=>current,yieldNow:async()=>{current=false;}});
  await assert.rejects(work.run('late',()=>executed=true),{name:'AbortError'});assert.equal(executed,false);
  current=true;
  const iterator=(function*(){try{yield;yield;}finally{closed=true;}})();iterator.next();
  await assert.rejects(work.steps('late',iterator),{name:'AbortError'});
  assert.equal(closed,true);
});
