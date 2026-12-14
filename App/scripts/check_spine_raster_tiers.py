"""Compare the product's 1024 and 2048 pixel output on the same pose and canvas."""
import argparse
import json
from pathlib import Path
import threading

from playwright.sync_api import sync_playwright
from serve_spine_motion_review import APP,server_for

PROBE="""async ({id,state})=>{
  const [{createApprovedSource},{createWebGLRenderer},{default:spine}]=await Promise.all([
    import('/modules/character-stage/approved-source.mjs'),import('/modules/character-stage/webgl.mjs'),import('/spine-stage/spine-webgl-3.8.95.mjs')]);
  const parent=document.body;
  parent.replaceChildren();
  const source=createApprovedSource(),abort=new AbortController(),images=[];let mouthChanged=0,mouthRestored=true;
  try{
    for(const tier of [2048,1024]){
      const canvas=document.createElement('canvas');canvas.style.cssText='width:300px;height:480px;pointer-events:none';parent.append(canvas);
      const asset=await source.loadAssets(id,tier,abort.signal);
      const r=await createWebGLRenderer({canvas,spine,assets:[asset],signal:abort.signal,reviewClock:true,onLost(){}});
      try{
        const snapshot={paused:false,reviewTime:0,characters:[{characterId:id,expressionState:state,stageMotion:'none',eventKey:'check',live:true,speaking:false}]};
        const start=performance.now();
        do{
          r.draw(0,snapshot,1);
          if(r.inspect().animation[0].expression===state)break;
          if(performance.now()-start>30000)throw Error('expression_timeout');
          await new Promise(resolve=>setTimeout(resolve,16));
        }while(true);
        snapshot.reviewTime=.65;r.draw(0,snapshot,1);
        const gl=canvas.getContext('webgl'),buf=new Uint8Array(canvas.width*canvas.height*4);
        gl.readPixels(0,0,canvas.width,canvas.height,gl.RGBA,gl.UNSIGNED_BYTE,buf);images.push(buf);
        if(tier===1024){
          const get=()=>{r.draw(0,snapshot,1);const data=new Uint8Array(buf.length);gl.readPixels(0,0,canvas.width,canvas.height,gl.RGBA,gl.UNSIGNED_BYTE,data);return data;};
          for(const t of [.12,.32,.65,1.05]){
            snapshot.reviewTime=t;snapshot.characters[0].speaking=false;const closed=get();
            snapshot.characters[0].speaking=true;const open=get();
            snapshot.characters[0].speaking=false;const returned=get();
            let count=0;for(let i=0;i<closed.length;i++){if(closed[i]!==open[i])count++;if(closed[i]!==returned[i])mouthRestored=false;}
            mouthChanged=Math.max(mouthChanged,count);
          }
          snapshot.reviewTime=.65;r.draw(0,snapshot,1);
        }
        const screenshot=document.createElement('img');screenshot.src=canvas.toDataURL('image/png');screenshot.alt=tier+' 像素';parent.append(screenshot);
      }finally{r.dispose();canvas.remove();}
    }
    const [a,b]=images,hist=new Uint32Array(256);
    let visible=0,difference=0,first=0,second=0;
    for(let i=0;i<a.length;i+=4){
      if(a[i+3]>15)first++;if(b[i+3]>15)second++;
      if(Math.max(a[i+3],b[i+3])<=15)continue;
      visible++;
      for(let j=0;j<4;j++){const d=Math.abs(a[i+j]-b[i+j]);hist[d]++;difference+=d;}
    }
    let cumulative=0,p99=0;
    for(let i=0;i<256;i++){cumulative+=hist[i];if(cumulative>=visible*4*.99){p99=i;break;}}
    const hashes=await Promise.all(images.map(async raw=>{
      const digest=await crypto.subtle.digest('SHA-256',raw);return Array.from(new Uint8Array(digest),b=>b.toString(16).padStart(2,'0')).join('');
    }));
    return {hashes,visible,mouthChanged,mouthRestored,mae:difference/(visible*4),p99,coverageDelta:Math.abs(first-second)/visible};
  }finally{abort.abort();source.dispose();}
}"""


def reference_actor():
    # Treat low-resolution GL pixels as a normalized UV texture on an original-size logical page.
    # The real Spine 3.8 atlas parser then handles all trim, offsets, mesh UV and rotations.
    source=(APP/'public_frontend/modules/character-stage/approved-actor.mjs').read_text(encoding='utf8')
    start=source.index('export function restoreRegions(')
    end=source.index('function speechAnimation',start)
    source=source[:start]+"function restoreRegions(atlas){for(const r of atlas.regions)r.name=r.name.trim();}\n"+source[end:]
    binding='aliases.set(name,pool.get(id).texture);'
    if source.count(binding)!=1:raise RuntimeError('Reference texture adapter needs review')
    return source.replace(binding, """const logical=Object.create(pool.get(id).texture);
        logical.getImage=()=>({width:page.sourceSize[0],height:page.sourceSize[1]});
        aliases.set(name,logical);""")


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('output',type=Path);p.add_argument('--port',default=8896,type=int)
    p.add_argument('--assets',type=Path,default=APP/'runtime/spine-approved/2026.12.03.05')
    args=p.parse_args();args.output.mkdir(parents=True,exist_ok=False)
    server=server_for(args.assets,APP/'runtime/spine-motion/2026.12.03.01',args.port)
    origin=f'http://127.0.0.1:{args.port}'
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start();rows=[]
    try:
        with sync_playwright() as p:
            browser=p.chromium.launch(args=['--enable-gpu','--use-angle=d3d11']);ctx=browser.new_context(viewport={'width':700,'height':520})
            ctx.route('**/*',lambda route:route.continue_() if route.request.url.startswith((origin+'/','data:')) else route.abort())
            ctx.route(origin+'/probe',lambda route:route.fulfill(content_type='text/html',body='<!doctype html><meta charset=utf-8><body>'))
            for id_ in json.loads((args.assets/'public/index.json').read_bytes())['characters']:
                page=ctx.new_page();page.goto(origin+'/probe')
                ref=ctx.new_page()
                ref.route('**/approved-actor.mjs',lambda route:route.fulfill(content_type='text/javascript',body=reference_actor()))
                ref.goto(origin+'/probe')
                for state in ['neutral','amused']:
                    metrics=page.evaluate(PROBE,dict(id=id_,state=state))
                    original=ref.evaluate(PROBE,dict(id=id_,state=state))
                    rows.append(dict(characterId=id_,state=state,referenceHashes=original['hashes'],**metrics))
                page.screenshot(path=str(args.output/(id_+'.png')))
                (args.output/'tiers.json').write_text(json.dumps(rows,indent=2),encoding='utf8')
                page.close();ref.close()
            browser.close()
    finally:server.shutdown();server.server_close()
    if len(rows)!=44 or any(r['visible']<1000 or r['hashes']!=r['referenceHashes'] or not r['mouthRestored'] or bool(r['mouthChanged'])!=(r['characterId'] not in ['8d5b5c3912bb','25b23cb64398']) for r in rows):
        raise SystemExit('Shipped raster differs from normalized original-atlas UV reference. Inspect tiers.json.')
if __name__=='__main__':main()
