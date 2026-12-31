// Verify a freshly assembled, private 33-file site using its own loopback server.
// No user profile or external address is opened. APK checks have a separate input and gate.
'use strict';
const assert = require('node:assert/strict');
const { createHash } = require('node:crypto');
const { once } = require('node:events');
const { readFileSync, mkdirSync, writeFileSync, realpathSync } = require('node:fs');
const { isAbsolute, dirname, basename, join, resolve, relative, sep } = require('node:path');
const { pathToFileURL } = require('node:url');
const { chromium } = require('playwright');
const source = resolve(__dirname,'..');
const hash = data => createHash('sha256').update(data).digest('hex');
const fresh = (base,file) => {
  const delta = relative(base,file);
  return isAbsolute(delta) || delta.startsWith('..'+sep);
};
const pathFor = f => '/official/'+f.path.slice(5);
let check = 'input';
const report = { mode:'private', shots:[], scenarios:[] };

async function run() {
  assert.equal(process.argv.length,4);
  const pack = realpathSync(process.argv[2]);
  const output = resolve(process.argv[3]);
  const dest = join(realpathSync(dirname(output)),basename(output));
  assert.ok([pack,resolve(source,'../..')].every(root=>fresh(root,dest)));
  const read = name=>readFileSync(join(pack,name));
  const { sourcePlan, formatPins } = await import('../assemble.mjs');
  const { files, full } = await sourcePlan();
  const mount = JSON.parse(read('mount.json'));
  assert.equal(read('site.sha256').toString(),full);
  assert.equal(mount.siteSHA256,hash(full));
  assert.deepEqual(mount.files,files);
  assert.equal(mount.totalBytes,files.reduce((n,e)=>n+e.bytes,0));
  assert.equal(read('android9.sha256').toString(),formatPins(files.filter(f=>f.android9)));
  for (const name of ['preview/files.mjs','preview/gate.mjs','preview/server.mjs','preview/inventory.mjs',
    'stage/assets.json','film/assets.json','preview/双击预览.cmd']) {
    assert.equal(hash(read(name)),hash(readFileSync(join(source,name))));
  }
  assert.equal(hash(read('provenance.json')),'03bb5a6237f8fec01ba0931b018c5f9edaa8bee3eeff30d4bd797fe12dcb0649');
  const { startPreview } = await import(pathToFileURL(join(pack,'preview/server.mjs')).href);
  report.siteSHA256=mount.siteSHA256;
  report.totalBytes=mount.totalBytes;
  mkdirSync(dest);
  const write=(name,data)=>writeFileSync(join(dest,name),data,{flag:'wx'});
  const hardware=process.env.OFFICIAL_GPU==='1';
  const browser=await chromium.launch({channel:hardware?'chromium':undefined,
    args:['--disable-background-networking','--no-proxy-server',
      '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1',
      ...(hardware?['--enable-gpu']:['--enable-unsafe-swiftshader','--use-angle=swiftshader'])]});
  report.requestedRenderer=hardware?'hardware':'SwiftShader';
  report.browser=browser.version();
  let approve,number;
  let instance;
  try {
    instance=await startPreview({authorize:id=>new Promise(done=>{number=id;approve=done})});
    const {hasStage,hasAndroid,url,server}=instance;
    assert.equal(server.address().address,'127.0.0.1');
    assert.ok(hasStage && !hasAndroid);
    const origin=new URL(url).origin;
    const routes=new Set(['/official/',...files.map(pathFor)]);
    const blocked=[...routes,'/downloads/android/current.json','/downloads/android/Xiaoji-2.0.0-9.apk'];
    check='gate';
    let grants;
    for (const path of blocked) {
      for(const method of ['GET','HEAD']){
        const r=await fetch(origin+path,{method,redirect:'manual'});
        assert.equal(r.status,403);
        assert.equal(r.headers.get('cache-control'),'no-store');
        assert.equal(r.headers.get('set-cookie'),null);
        assert.ok((await r.arrayBuffer()).byteLength<256);
      }
    }
    report.unauthorized=2*blocked.length;

    async function scenario(width,height,mode,walk) {
      const reduced=mode==='reduced', mobile=width<1000;
      const c=await browser.newContext({locale:'zh-CN',viewport:{width,height},hasTouch:mobile,
        isMobile:mobile,serviceWorkers:'block',reducedMotion:reduced?'reduce':'no-preference'});
      const issues=[],hits=[];
      const label=width+'-'+mode;
      check=label+' startup';
      const snap=async (p,id)=>{
        const file=label+'-'+id+'.png';
        const image=await p.screenshot();
        write(file,image);
        report.shots.push({file,sha256:hash(image),bytes:image.length});
      };
      try {
        if(grants)await c.addCookies(grants);
        const p=await c.newPage();
        p.setDefaultTimeout(15000);
        if (mode==='no-webgl') await p.addInitScript(()=>Object.defineProperty(window,'WebGLRenderingContext',{value:undefined}));
        const press=locator=>mobile?locator.tap():locator.click();
        await c.routeWebSocket('**/*',w=>{issues.push('unexpected socket');w.close();});
        await c.route('**/*',r=>{
          const q=r.request(),u=new URL(q.url());
          if(u.origin!==origin || !routes.has(u.pathname) || u.search || u.hash ||
              q.headers().referer || !['HEAD','GET'].includes(q.method())) {
            issues.push('unexpected request');
            return r.abort();
          }
          hits.push([q.method(),u.pathname]);
          return r.continue();
        });
        p.on('pageerror',e=>issues.push(e.name));
        p.on('response',r=>{if(!r.ok())issues.push('unexpected HTTP status');});
        p.on('console',m=>{if(m.type()==='error')issues.push('console error');});
        await p.goto(url);
        if(!grants){
          assert.ok((await p.locator('body>b').textContent())===String(number));
          const pending=await c.request.get(url+'media/stage/mia.json',{maxRedirects:0});
          assert.equal(pending.status(),403);
          await pending.dispose();
          approve(true);
          await p.locator('#access').waitFor({state:'attached'});
          grants=await c.cookies();
          assert.ok(grants.length===2 && grants.every(x=>x.httpOnly && x.sameSite==='Strict'));
        }
        await p.waitForLoadState('load');
        assert.equal(await p.evaluate(()=>document.cookie===''),true);
        const stage=p.locator('#character-stage');
        if(mode==='moving'){
          await p.locator('#character-stage[data-ready=true][data-character=mia]').waitFor();
        } else {
          if(!reduced)await p.waitForFunction(()=>performance.getEntriesByType('resource').some(r=>r.initiatorType==='script' && r.name.endsWith('/stage.js')));
          await p.waitForLoadState('networkidle');
          assert.equal(await stage.locator('canvas').count(),0);
          assert.equal(await stage.locator('[data-stage-still]').isVisible(),true);
          assert.equal(hits.some(([,path])=>path.includes('/media/stage/')),false);
          if(reduced) assert.equal(hits.some(([,path])=>path.endsWith('/stage.js') || path.endsWith('stage.css')),false);
        }
        const initial=await p.evaluate(()=>[...performance.getEntriesByType('navigation'),
          ...performance.getEntriesByType('resource')].map(r=>({path:new URL(r.name).pathname,
            initiator:r.initiatorType,bytes:r.encodedBodySize,ms:Math.round(r.duration)})));
        const bytes=initial.reduce((n,r)=>n+r.bytes,0);
        assert.ok(bytes>0 && bytes<=3500*1024);
        assert.equal(initial.some(r=>/\/(?:tess|fenny)\./.test(r.path)),false);
        if(mode==='moving'){
          const first=initial.filter(r=>r.path.includes('/media/stage/'));
          assert.equal(first.length,4);
          assert.equal(first.reduce((n,f)=>n+f.bytes,0),2290568);
        }
        await snap(p,mode==='moving'?'hero':'still');
        const item={label,width,height,bytes,initial,issues};
        check=label+' positions';
        const record=async ()=>{
          const m=await p.evaluate(()=>{
            const box=q=>{const {x,y,width,height}=document.querySelector(q).getBoundingClientRect();return {x,y,width,height}};
            return {width:document.documentElement.scrollWidth,buttons:box('.actions'),film:box('#trailer-slot'),
              stage:box('#character-stage'),hero:box('#home')};
          });
          const separated=(a,b)=>a.x+a.width<=b.x||a.x>=b.x+b.width||a.y+a.height<=b.y||a.y>=b.y+b.height;
          assert.ok(m.width<=width && m.film.y+m.film.height<=height+1 && m.film.y>m.stage.y+.41*m.stage.height);
          assert.ok(separated(m.film,m.buttons));
          return m;
        };
        item.positions=await record();
        if(reduced){
          check=label+' manual opt-in';
          const toggle=p.locator('#motion-toggle');
          assert.equal(await toggle.getAttribute('aria-label'),'仅播放本页角色演出');
          assert.equal(await toggle.getAttribute('aria-disabled'),null);
          assert.equal(await toggle.getAttribute('aria-pressed'),'false');
          assert.ok(await toggle.isEnabled());
          await press(toggle);
          await p.locator('#character-stage[data-ready][data-character=mia]').waitFor();
          assert.equal(await toggle.getAttribute('aria-label'),'暂停本页角色演出');
          assert.equal(await toggle.getAttribute('aria-pressed'),'true');
          assert.equal(await p.locator('html.moving').count(),0);
          assert.equal(await p.locator('html[data-stage-motion]').count(),1);
          assert.equal(await p.evaluate(()=>document.getAnimations().some(a=>
            a.playState==='running' && a.effect.getTiming().iterations===Infinity)),false);
          await snap(p,'manual-on');
          await press(toggle);
          assert.equal(await toggle.getAttribute('aria-pressed'),'false');
          assert.equal(await p.locator('html[data-stage-motion]').count(),0);
          await press(toggle);
          assert.equal(await toggle.getAttribute('aria-pressed'),'true');
          const actorPayloads=()=>hits.filter(([,path])=>path.includes('/media/stage/'));
          assert.equal(actorPayloads().length,4);
          await p.reload();
          await p.waitForLoadState('networkidle');
          assert.equal(await toggle.getAttribute('aria-pressed'),'false');
          assert.equal(await stage.locator('canvas').count(),0);
          assert.equal(actorPayloads().length,4);
          assert.equal(await p.locator('#gallery').getAttribute('data-rotation'),'running');
          await snap(p,'after-reload');
          item.reduced={manualOnly:true,paused:true,reloadedStatic:true,requests:actorPayloads().length};
        }
        if(mode==='moving' && walk){
          check=label+' motion';
          assert.equal(await p.locator('#stage-picker, #stage-name, .stage-arrow').count(),0);
          for(const key of ['fenny','tess','mia']){
            await p.locator('#character-stage[data-character="'+key+'"]').waitFor({timeout:16000});
            await record();
            if(key==='mia') {
              assert.equal(await stage.getAttribute('data-phase'),'emotion_idle');
              assert.equal(await p.locator('.stage-hello').isVisible(),false);
            }
          }
          check=label+' gallery';
          // Use the actual anchor. A forced "center" scroll also centers the
          // top scroll margin and would deliberately misalign the viewport.
          if (await p.locator('#nav-toggle').isVisible()) await press(p.locator('#nav-toggle'));
          await press(p.locator('#site-nav [href="#gallery"]'));
          await p.locator('#gallery.arrived').waitFor({state:'attached'});
          await p.waitForFunction(()=>Math.abs(document.querySelector('#play').getBoundingClientRect().top)<=1);
          await p.locator('#gallery[data-rotation=running]').waitFor();
          assert.equal(await p.locator('#gallery button:visible').count(),1);
          assert.equal(await p.locator('#gallery a:visible, #gallery progress, #gallery [data-slide]').count(),0);
          const settle=async()=>p.evaluate(async()=>{
            await document.querySelector('#shot').decode();
            // Capture the readable plateau, before the outgoing fade hands off to the next slot.
            const screen = document.querySelector('.screen');
            await Promise.all(document.getAnimations().filter(a=>a.effect.target!==screen && a.effect.getTiming().iterations!==Infinity)
              .map(a=>a.finished.catch(()=>{})));
            const fade=screen.getAnimations()[0];
            if(fade && fade.currentTime < 340)await new Promise(resolve=>setTimeout(resolve,360-fade.currentTime));
          });
          await settle();
          // Observe thirteen consecutive images on the actual clock. The
          // first frame repeats after a complete cycle, with no manual trigger.
          const ordered=await p.locator('#gallery-slides').evaluate(el=>
            Array.from(el.content.querySelectorAll('[data-slide]'),item=>item.dataset.slide));
          assert.equal(ordered.length,12);
          const gallery=p.locator('#gallery');
          const start=ordered.indexOf(await gallery.getAttribute('data-current'));
          assert.ok(start>=0);
          const ticks=await p.evaluateHandle(()=>{
            const panel=document.querySelector('#gallery');
            const changes=[];
            const watch=new MutationObserver(()=>changes.push({key:panel.dataset.current,ms:Math.round(performance.now())}));
            watch.observe(panel,{attributes:true,attributeFilter:['data-current']});
            return {changes,watch};
          });
          item.pictures=[];
          for(let i=1;i<=ordered.length+1;i++){
            const key=ordered[(start+i)%ordered.length];
            check=label+' real-time '+key;
            await p.locator('#gallery[data-image-state=ready][data-current="'+key+'"]').waitFor({timeout:7000});
            const picture=await p.locator('#shot').evaluate(async img=>{
              await img.decode();
              const box=img.getBoundingClientRect(), css=getComputedStyle(img);
              const prev=img.closest('[data-flow]')?.querySelector('.flow-image').getBoundingClientRect();
              const frame=img.closest('.shot-frame').getBoundingClientRect();
              return {center:(Math.min(prev?.left??box.left,box.left)+Math.max(prev?.right??box.right,box.right))/2,target:document.documentElement.clientWidth/2,
                middle:frame.top+frame.height/2,verticalTarget:innerHeight/2,
                fit:css.objectFit,pos:css.objectPosition,width:Math.min(box.width,box.height*img.naturalWidth/img.naturalHeight),
                visible:css.visibility==='visible' && box.top>=-1 && box.bottom<=innerHeight+1 && box.width>0};
            });
            assert.ok(picture.visible);
            assert.ok(Math.abs(picture.center-picture.target)<=1,JSON.stringify(picture));
            assert.ok(Math.abs(picture.middle-picture.verticalTarget)<=2,JSON.stringify(picture));
            assert.equal(picture.fit,'contain');
            assert.equal(picture.pos,'50% 50%');
            if(mobile && key.startsWith('android-'))assert.ok(picture.width>=.55*width);
            await settle();
            assert.equal(await p.locator('#shot').getAttribute('src'),'./media/screens/'+key+'.webp');
            await snap(p,i===ordered.length+1?key+'-repeat':key);
            const pixels=await p.locator('#shot').screenshot({timeout:2000});
            assert.equal(await gallery.getAttribute('data-current'),key);
            item.pictures.push({key,...picture,renderedSHA256:hash(pixels)});
          }
          item.changes=await ticks.evaluate(({watch,changes})=>{watch.disconnect();return changes;});
          await ticks.dispose();
          assert.deepEqual(item.changes.map(c=>c.key),item.pictures.map(f=>f.key));
          assert.equal(new Set(item.pictures.slice(0,12).map(p=>p.renderedSHA256)).size,12);
          assert.equal(item.pictures[0].key,item.pictures.at(-1).key);
          const gaps=item.changes.slice(1).map((c,i)=>c.ms-item.changes[i].ms);
          assert.ok(gaps.every(n=>Math.abs(n-3000)<600),gaps.join(','));
          assert.ok(Math.abs(item.changes.at(-1).ms-item.changes[0].ms-36000)<700);
          item.interval={minMs:Math.min(...gaps),maxMs:Math.max(...gaps),cycleMs:item.changes.at(-1).ms-item.changes[0].ms};
          await press(p.locator('#gallery-open'));
          await p.locator('#viewer[open][data-image-state=ready]').waitFor();
          await p.locator('#large-shot').evaluate(img=>img.decode());
          assert.equal(await p.locator('#viewer button:visible').count(),1);
          await snap(p,'large');
          await press(p.locator('#viewer [data-close]'));
          await p.locator('#viewer').waitFor({state:'hidden'});
          await p.locator('#guide').evaluate(el=>el.scrollIntoView({block:'start',behavior:'instant'}));
          await press(p.locator('#guide summary').filter({hasText:'API'}));
          await settle();
          await snap(p,'faq');
          await p.locator('#author-title').evaluate(el=>el.scrollIntoView({block:'center',behavior:'instant'}));
          await settle();
          assert.equal(await p.locator('.author-links a').count(),0);
          assert.equal(await p.locator('[data-profile]').count(),3);
          await snap(p,'author');
        }
        if (report.scenarios.length===0){
          check='all named resources';
          for(const file of files) {
            const r=await c.request.get(origin+pathFor(file),{maxRedirects:0});
            assert.equal(r.status(),200);
            const h=r.headers();
            assert.equal(h['content-type'],file.mime);
            assert.equal(+h['content-length'],file.bytes);
            assert.equal(h['x-content-type-options'],'nosniff');
            assert.equal(h['cache-control'],'no-store');
            assert.equal(h['referrer-policy'],'no-referrer');
            assert.equal(h['cross-origin-resource-policy'],'same-origin');
            assert.equal(h['x-dns-prefetch-control'],'off');
            assert.equal(h['access-control-allow-origin'],undefined);
            assert.doesNotMatch(h['content-security-policy'],/unsafe|https?:|blob:|data:/);
            assert.equal(hash(await r.body()),file.sha256);
            await r.dispose();
          }
          const hidden=['mount.json','provenance.json','site.sha256','android9.sha256','media/stage/index.html',
            'stage/assets.json','preview/server.mjs','media/stage/Mia.json','media/stage/spine-webgl-3.8.95.mjs.bak'];
          for(const name of hidden){
            const r=await c.request.get(url+name,{maxRedirects:0});
            assert.equal(r.status(),404);await r.dispose();
          }
          report.protectedPaths=files.length;
          report.hiddenPaths=hidden.length;
        }
        check=label+' network';
        assert.deepEqual(issues,[]);
        item.requests=hits.length;
        report.scenarios.push(item);
        console.log('PASS '+label+' startup '+bytes+' bytes');
      } finally {await c.close();}
    }
    await scenario(1440,900,'moving',true);
    await scenario(1280,720,'moving',false);
    await scenario(1200,600,'moving',false);
    await scenario(360,740,'moving',false);
    await scenario(390,844,'moving',true);
    await scenario(320,640,'moving',false);
    await scenario(568,320,'moving',false);
    await scenario(844,390,'moving',false);
    await scenario(1440,900,'no-webgl',false);
    await scenario(390,844,'reduced',false);
  } finally {
    if(instance){
      const ended=once(instance.server,'close');
      instance.server.close();
      instance.server.closeAllConnections();
      await ended;
    }
    await browser.close();
  }
  report.result='PASS';
  report.closed=true;
  write('assembled-report.json',JSON.stringify(report,null,2)+'\n');
}
run().catch(e=>{
  console.error('FAILED',check,e.code||e.name,'line',e.stack?.match(/verify-assembled\.cjs:(\d+):/)?.[1]);
  if(e.code==='ERR_ASSERTION' && e.message.startsWith('{"center"'))console.error(e.message);
  process.exitCode=1;
});
