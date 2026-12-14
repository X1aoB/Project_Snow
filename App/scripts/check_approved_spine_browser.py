"""Opt-in local WebGL checks using an installed Chromium and a sealed art package."""
import argparse
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
from pathlib import Path
import re
import threading
from urllib.parse import urlsplit, unquote

from playwright.sync_api import sync_playwright

APP = Path(__file__).resolve().parents[1]
HTML = b'<!doctype html><meta charset=utf-8><div id="stage" style="position:relative;width:400px;height:540px"></div>'
PROBE = """async ({mode,ids,root,mobile,state,sampleFrames,cold})=>{
  const [{createCharacterStage},{approvedStageOptions}]=await Promise.all([
    import('/modules/character-stage/character-stage.mjs'),import('/modules/character-stage/product.mjs')
  ]);
  const statuses=[],host=document.querySelector('#stage'),a=approvedStageOptions({root}),scope={sceneKey:'test',epoch:1};
  const {monitorTaskFairness}=await import('/modules/character-stage/task-fairness.mjs');
  let renderer,prepared=null,delivery=null,sent=null,frames=null;
  const startupProbe=monitorTaskFairness();
  const stage=createCharacterStage({...a.options,host,mode,characterIds:ids,channel:'in_person',mobile,
    dynamicEnabled:true,onStatus:v=>statuses.push(v),mountStatic:()=>({update(){},dispose(){}}),
    async createDynamic(args){renderer=await a.options.createDynamic(args);
      const draw=renderer.draw.bind(renderer);
      renderer.draw=(dt,...rest)=>{if(frames&&dt>0)frames.push(performance.now());return draw(dt,...rest);};
      const prepare=renderer.prepareAsset.bind(renderer),replace=renderer.replaceAssets.bind(renderer);
      renderer.prepareAsset=async asset=>{
        const probe=monitorTaskFairness();
        try{return await prepare(asset);}finally{
          const sample=probe.stop();
          if(!prepared)prepared=sample;
          else for(const k of ['ordinaryTaskMaxWaitMs','userBlockingMaxGapMs'])prepared[k]=Math.max(prepared[k],sample[k]);
        }
      };
      renderer.replaceAssets=async(...values)=>{
        const probe=monitorTaskFairness();
        try{await replace(...values);}finally{delivery={...probe.stop(),deliveryMs:performance.now()-sent};}
      };
      return renderer;}});
  try{
    stage.setParticipants({...scope,characterIds:ids});
    const until=async(predicate,ms=30000)=>{const start=performance.now();while(!predicate()){if(performance.now()-start>ms)throw Error('browser_timeout:'+JSON.stringify(statuses));await new Promise(r=>setTimeout(r,20));}};
    await until(()=>statuses.some(v=>['dynamic'].includes(v.renderer)||['resource_failure','memory_budget','webgl_lost'].includes(v.reason)));
    if(!host.querySelector('canvas'))throw Error('stage_fallback:'+JSON.stringify(statuses));
    const startup=startupProbe.stop();
    const spec={...scope,requestId:'synthetic',utteranceIndex:0,characterId:ids[0],expressionState:state,stageMotion:'lean_in',live:true};
    await stage.presentUtterance(spec);stage.setSpeaking({...spec,speaking:true});
    // Full diagnostics include synchronous driver queries and scans of every bone.
    // During the timed warm-up, observe the actual preparation promise instead.
    if(ids.length>3&&!cold)await until(()=>prepared!==null,20000);
    await until(()=>renderer.inspect().animation[0].expression===state||statuses.at(-1).renderer==='static');
    if(statuses.at(-1).renderer==='static')throw Error('state_fallback:'+statuses.at(-1).reason);
    stage.setSpeaking({...spec,speaking:false});
    const initial=renderer.inspect();
    let pacing=null;
    if(sampleFrames){
      frames=[];await new Promise(r=>setTimeout(r,1250));
      pacing={samples:frames.length,fps:frames.length<2?null:(frames.length-1)*1000/(frames.at(-1)-frames[0])};frames=null;
    }
    let swap=null;
    if(ids.length>3){
      if(!cold)await until(()=>renderer.inspect().warmReady,20000);
      const next={...spec,requestId:'another',characterId:ids[cold?4:3],expressionState:'neutral',stageMotion:'none'};
      const prewarmed=renderer.inspect().warmCharacterId===next.characterId;
      sent=performance.now();await stage.presentUtterance(next);
      await until(()=>delivery,5000);
      swap={prewarmed,preparation:prepared,delivery,work:renderer.inspect().preparation.map(({characterId,maxChunkMs,labels})=>({characterId,maxChunkMs,labels}))};

    }
    const gl=host.querySelector('canvas').getContext('webgl');
    const gpu=gl.getExtension('WEBGL_debug_renderer_info');
    return {mode,mobile,statuses,startup,nativeInitialization:initial.startup,actors:initial.actorCount,textureBytes:initial.textureBytes,
      totalBytes:initial.memory.totalBytes,viewport:initial.surface.width+'x'+initial.surface.height,
      renderer:gpu?gl.getParameter(gpu.UNMASKED_RENDERER_WEBGL):null,pacing,swap};
  }finally{startupProbe.stop();stage.dispose();a.source.dispose();}
}"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package",type=Path)
    parser.add_argument("output",type=Path)
    parser.add_argument("--port",type=int,default=8893)
    parser.add_argument("--limit",type=int,default=22)
    parser.add_argument("--frames",action="store_true",help="Measure actual Chromium draws after expression load")
    parser.add_argument("--software",action="store_true")
    parser.add_argument("--cold",action="store_true",help="Request a fifth actor outside the warm slot")
    parser.add_argument("--fairness",action="store_true",help="Measure desktop prefetch and delivery for every fourth-slot actor")
    args=parser.parse_args()
    if args.port!=8863 and args.port<8870:
        parser.error("Use port 8863 or 8870+")
    public=(args.package/"public").resolve()
    csp=re.search(r'Content-Security-Policy "([^"]+)"',(APP/'infra/Caddyfile').read_text(encoding='utf8')).group(1)
    ids=list(json.loads((public/'index.json').read_bytes())['characters'])
    mimetypes.add_type('text/javascript','.mjs')
    class Handler(SimpleHTTPRequestHandler):
        def log_message(self,*args):pass
        def end_headers(self):
            self.send_header('Content-Security-Policy',csp)
            super().end_headers()
        def do_GET(self):
            if self.path=='/':
                self.send_response(200);self.send_header('content-type','text/html');self.end_headers();self.wfile.write(HTML)
                return
            return super().do_GET()
        def translate_path(self,raw):
            path=unquote(urlsplit(raw).path)
            for prefix,base in (('/spine-stage/',public),('/modules/',APP/'public_frontend/modules')):
                if path.startswith(prefix):
                    target=(base/path[len(prefix):]).resolve()
                    if target.is_relative_to(base.resolve()) and target.is_file():return str(target)
            return str(public/'missing')
    args.output.mkdir(parents=True,exist_ok=False)
    class LocalServer(ThreadingHTTPServer):
        def handle_error(self,request,client_address):
            import sys
            if not isinstance(sys.exc_info()[1], (ConnectionError,BrokenPipeError)):
                raise sys.exc_info()[1]
    server=LocalServer(('127.0.0.1',args.port),Handler)
    server.daemon_threads=True
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    origin=f'http://127.0.0.1:{args.port}'
    rows=[]
    try:
        with sync_playwright() as p:
            browser=p.chromium.launch(args=['--use-angle=swiftshader','--enable-unsafe-swiftshader'] if args.software else ['--enable-gpu','--use-angle=d3d11'])
            context=browser.new_context(viewport={'width':1000,'height':750},reduced_motion='no-preference')
            context.route('**/*',lambda route:route.continue_() if route.request.url.startswith((origin+'/','data:')) else route.abort())
            for mode in (['gathering'] if args.fairness or args.cold else ['single','gathering']):
                for n in range(min(len(ids),args.limit)):
                    roster=[ids[n]] if mode=='single' else [ids[(n+j)%len(ids)] for j in range(5 if args.cold else 4 if n==0 or args.fairness else 3)]
                    page=context.new_page()
                    row=dict(characterId=ids[n],mode=mode)
                    try:
                        page.goto(origin)
                        row.update(page.evaluate(PROBE,dict(mode=mode,ids=roster,root=origin+'/spine-stage/',mobile=mode=='gathering' and not (args.fairness or args.cold),state='amused',sampleFrames=args.frames,cold=args.cold)))
                    except Exception as exc:row.update(error=str(exc)[:800])
                    finally:page.close()
                    rows.append(row)
                    print(n,mode,row.get('error') or 'ready',flush=True)
                    (args.output/'browser.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding='utf8')
            browser.close()
    finally:server.shutdown();server.server_close()
    if any(row.get('error') for row in rows):raise SystemExit(1)
    if args.fairness:
        for row in rows:
            prep=row['swap']['preparation'];delivery=row['swap']['delivery']
            if (not prep or not delivery or any(sample['userBlockingMaxGapMs'] is None or sample['userBlockingMaxGapMs']>50
                    for sample in (prep,delivery)) or prep['ordinaryTaskMaxWaitMs']>100 or delivery['deliveryMs']>300):
                raise SystemExit(2)
if __name__=='__main__':main()
