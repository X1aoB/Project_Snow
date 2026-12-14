"""Exercise the shipped single-stage wrapper under local failure and preference changes."""
import json
from pathlib import Path
import argparse
import threading
from playwright.sync_api import sync_playwright
from serve_spine_motion_review import APP,server_for

PROBE="""async ({id,scenario})=>{
  const {mountSingleStage}=await import('/modules/character-stage/product.mjs');
  const original=HTMLCanvasElement.prototype.getContext;
  if(scenario==='no_webgl')HTMLCanvasElement.prototype.getContext=function(type,...args){return type==='webgl'?null:original.call(this,type,...args);};
  if(scenario==='slow_frames'){
    const raf=requestAnimationFrame.bind(window);let time=performance.now();
    window.requestAnimationFrame=cb=>raf(()=>cb(time+=150));
  }
  const statuses=[],host=document.querySelector('#stage'),art=document.querySelector('#static');
  const stage=mountSingleStage(host,{characterId:id,dynamicEnabled:scenario!=='disabled',onStatus(v){statuses.push(v);art.hidden=v.renderer==='dynamic';}});
  const wait=async(test)=>{const start=performance.now();while(!test()){
    if(performance.now()-start>25000)throw Error('fallback_timeout '+JSON.stringify(statuses));await new Promise(r=>setTimeout(r,24));
  }};
  const expected={reduced:'reduced_motion',disabled:'disabled',no_webgl:'resource_failure',corrupt:'resource_failure',lost:'webgl_lost',slow_frames:'performance'};
  try{
    await stage.present({requestId:'fixture',expressionState:'happy'});stage.setSpeaking(true);stage.setSpeaking(false);
    if(scenario==='lost'){
      await wait(()=>statuses.some(v=>v.renderer==='dynamic'));
      host.querySelector('canvas').getContext('webgl').getExtension('WEBGL_lose_context').loseContext();
    }
    await wait(()=>statuses.some(v=>v.reason===expected[scenario]));
    return {scenario,statuses,staticVisible:!art.hidden,readable:document.querySelector('#text').textContent==='合成台词',canvasCount:host.querySelectorAll('canvas').length};
  }finally{stage.dispose();}
}"""

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('output',type=Path);p.add_argument('--assets',type=Path,required=True);p.add_argument('--port',type=int,default=8897)
    args=p.parse_args();args.output.mkdir(parents=True,exist_ok=False)
    server=server_for(args.assets,APP/'runtime/spine-motion/2026.12.03.01',args.port);origin=f'http://127.0.0.1:{server.server_port}'
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start();rows=[]
    try:
        with sync_playwright() as p:
            browser=p.chromium.launch(args=['--enable-gpu','--use-angle=d3d11'])
            cid=next(iter(json.loads((args.assets/'public/index.json').read_bytes())['characters']))
            for scenario in ['disabled','reduced','no_webgl','corrupt','lost','slow_frames']:
                context=browser.new_context(reduced_motion='reduce' if scenario=='reduced' else 'no-preference')
                context.route('**/*',lambda route:route.continue_() if route.request.url.startswith((origin+'/','data:')) else route.abort())
                context.route(origin+'/probe',lambda route:route.fulfill(content_type='text/html',body='<!doctype html><meta charset=utf-8><div id="stage" style="width:300px;height:420px"></div><p id="static">静态立绘</p><p id="text">合成台词</p>'))
                if scenario=='corrupt':context.route('**/objects/*.json',lambda route:route.fulfill(content_type='application/json',body='{}'))
                page=context.new_page();page.goto(origin+'/probe')
                try:rows.append(page.evaluate(PROBE,dict(id=cid,scenario=scenario)))
                except Exception as e:rows.append(dict(scenario=scenario,error=str(e)))
                context.close()
            browser.close()
    finally:server.shutdown();server.server_close()
    (args.output/'fallbacks.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding='utf8')
    if any(row.get('error') or not row['staticVisible'] or not row['readable'] or row['canvasCount'] for row in rows):raise SystemExit(1)
