// Compare two sealed mounts with real RAF and real GPU draws. Never accesses a live host.
'use strict';
const { chromium } = require('playwright');
const { readFileSync, writeFileSync, mkdirSync } = require('node:fs');
const { join } = require('node:path');
const { createHash } = require('node:crypto');
const assert=require('node:assert/strict');
const [base,candidate,dest]=process.argv.slice(2);
const digest=data=>createHash('sha256').update(data).digest('hex');
const origin='https://snow.xiaob.dev';
const policy="default-src 'none'; frame-ancestors 'none'; script-src 'self'; connect-src 'self'; img-src 'self'; media-src 'self'; style-src 'self'; object-src 'none'; base-uri 'none'; form-action 'none'";
async function run(){
  mkdirSync(dest);
  const browser=await chromium.launch({channel:'chromium',args:['--enable-gpu','--disable-background-networking',
    '--no-proxy-server','--host-resolver-rules=MAP * ~NOTFOUND','--mute-audio']});
  const report={browser:browser.version(),rows:[]};
  try{
    for(const [tag,path] of [['before',base],['after',candidate]]){
      const manifest=JSON.parse(readFileSync(join(path,'mount.json')));
      assert.equal(manifest.siteSHA256,digest(readFileSync(join(path,'site.sha256'))));
      const files=new Map();
      for(const item of manifest.files){
        if(item.path.includes('media/film/'))continue;
        const body=readFileSync(join(path,item.path));
        assert.equal(digest(body),item.sha256);
        files.set('/official/'+item.path.slice(5),{body,contentType:item.mime});
      }
      assert.equal(files.size,30);
      for(const [width,height,dpr] of [[1440,900,1],[390,844,3]]){
        const c=await browser.newContext({viewport:{width,height},deviceScaleFactor:dpr,hasTouch:dpr>1,isMobile:dpr>1,
          locale:'zh-CN',offline:true,serviceWorkers:'block',reducedMotion:'no-preference'});
        const p=await c.newPage();
        const faults=[];
        p.on('pageerror',e=>faults.push(e.name));
        await c.route('**/*',r=>{
          const u=new URL(r.request().url());
          const file=files.get(u.pathname==='/official/'?'/official/index.html':u.pathname);
          if(u.origin!==origin||!file||r.request().method()!=='GET'){faults.push('unexpected');return r.abort();}
          return r.fulfill({...file,headers:{'Content-Security-Policy':policy,'X-Content-Type-Options':'nosniff','Cache-Control':'no-store'}});
        });
        await p.addInitScript(()=>{
          const raf=window.requestAnimationFrame.bind(window),trace=window.trace={clock:[],draw:[],images:[]};
          let stamp=-1,last=-1;
          window.requestAnimationFrame=fn=>raf(t=>{stamp=t;fn(t);});
          function watch(t){trace.clock.push(t);raf(watch);}
          raf(watch);
          for(const ctor of [WebGLRenderingContext,WebGL2RenderingContext]){
            const draw=ctor.prototype.drawElements;
            ctor.prototype.drawElements=function(...args){
              const ret=draw.apply(this,args);
              if(last!==stamp && this.canvas.parentElement?.id==='character-stage'){
                last=stamp;trace.draw.push(stamp);
              }
              return ret;
            };
            const upload=ctor.prototype.texImage2D;
            ctor.prototype.texImage2D=function(...args){
              if(args.at(-1)?.width)trace.images.push(args.at(-1).width);
              return upload.apply(this,args);
            };
          }
        });
        await p.goto(origin+'/official/');
        const row={tag,width,height,dpr,manifest:manifest.siteSHA256,shots:[],faults};
        const snap=async name=>{
          const file=tag+'-'+width+'-'+name+'.png';
          const image=await p.screenshot({path:join(dest,file)});
          row.shots.push({file,sha:digest(image)});
        };
        await p.locator('#character-stage[data-character=mia]').waitFor();
        await p.waitForTimeout(500);
        await snap('hello');
        const active=await p.evaluate(async()=>{
          const canvas=document.querySelector('#character-stage canvas'),gl=canvas.getContext('webgl');
          const ext=gl.getExtension('WEBGL_debug_renderer_info');
          const start=performance.now();
          await new Promise(r=>setTimeout(r,4500));
          const end=performance.now();
          function measure(arr){
            const a=arr.filter(t=>t>=start&&t<end);
            const gaps=a.slice(1).map((t,i)=>t-a[i]).sort((a,b)=>a-b);
            return {frames:a.length,fps:+(a.length*1000/(end-start)).toFixed(1),p95:+gaps[Math.floor(gaps.length*.95)].toFixed(1)};
          }
          return {gpu:ext?gl.getParameter(ext.UNMASKED_RENDERER_WEBGL):'masked',buffer:[canvas.width,canvas.height],
            texture:Math.max(...trace.images),draw:measure(trace.draw),raf:measure(trace.clock),phase:canvas.parentElement.dataset.phase};
        });
        assert.equal(active.texture,tag==='before'?1024:2048);
        assert.ok(active.draw.frames>=active.raf.frames*.94);
        Object.assign(row,active);
        await snap('mia');
        for(const actor of ['fenny','tess']){
          await p.locator('#character-stage[data-character="'+actor+'"]').waitFor({timeout:16000});
          await p.waitForTimeout(1300);await snap(actor);
        }
        assert.deepEqual(faults,[]);
        assert.equal(new Set(row.shots.map(s=>s.sha)).size,4);
        console.log(tag,width,active.buffer,active.texture,active.draw,active.raf);
        report.rows.push(row);
        await c.close();
      }
    }
  }finally{
    writeFileSync(join(dest,'stage.json'),JSON.stringify(report,null,2));
    await browser.close();
  }
}
run().catch(e=>{console.error(e.message.slice(0,200),e.stack?.match(/measure-stage\.cjs:(\d+):/)?.[1]);process.exitCode=1;});
