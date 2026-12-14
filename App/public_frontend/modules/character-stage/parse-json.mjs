export async function parseAssetJson(bytes, work, workerFactory = typeof Worker === 'undefined' ? null :
  () => new Worker(new URL('./parse-worker.mjs',import.meta.url),{type:'module'})) {
  if(!workerFactory)return work.run('json_parse',()=>JSON.parse(new TextDecoder().decode(bytes)));
  // Cache retains its verified bytes; transfer a private copy only.
  const copy=await work.run('json_worker_copy',()=>bytes.slice());
  return new Promise((resolve,reject)=>{
    let worker,timer,done=false;
    const finish=(error,value)=>{
      if(done)return;done=true;clearTimeout(timer);worker?.terminate();work.signal?.removeEventListener('abort',aborted);
      if(error)reject(error);else resolve(value);
    };
    const aborted=()=>finish(new DOMException('Aborted','AbortError'));
    try {
      work.check();worker=workerFactory();
      timer=setTimeout(()=>finish(Error('stage_json_worker_timeout')),12000);
      work.signal?.addEventListener('abort',aborted,{once:true});
      worker.onmessage=event=>{
        try {work.check();if(event.data.error)throw Error(event.data.error);finish(null,event.data.value);}
        catch(error){finish(error);}
      };
      worker.onerror=()=>finish(Error('stage_json_worker'));
      worker.onmessageerror=()=>finish(Error('stage_json_worker_message'));
      worker.postMessage(copy.buffer,[copy.buffer]);
    }catch(error){finish(error);}
  });
}
