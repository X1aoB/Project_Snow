// Offline acceptance of the same-origin Web and the two Android viewer contracts.
// Supply a verified local private package. No browser profile or live credentials.
'use strict';
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const { execFileSync } = require('node:child_process');
const { createHash } = require('node:crypto');
const { readFileSync, mkdirSync, writeFileSync, realpathSync } = require('node:fs');
const { resolve, join, dirname, basename, relative, isAbsolute, sep } = require('node:path');
const official = resolve(__dirname,'..');
const base = '839eb4e972b70b1faa526661538ba66264e66e18';
const gateway = 'ca04105c28056e68367481be02f99f7afd0e835c';
const android = 'ac15c4f74025b36bcf5a1b7b72a1ad258acf3b83';
const legacy = '01427867fe0d0a1d14c65de66d5bf90c678fca64';
const webOrigin = 'https://snow.xiaob.dev';
const shellOrigin = 'https://appassets.androidplatform.net';
const shellUA = 'Mozilla/5.0 (Linux; Android 14; wv) AppleWebKit/537.36 Version/4.0 Chrome/136.0 Mobile Safari/537.36';
const stageUA = shellUA+' XiaojiOfficialStage/1';
const filmUA = shellUA+' XiaojiOfficialFilm/1 XiaojiOfficialStage/1';
const sha = data=>createHash('sha256').update(data).digest('hex');
const git = id=>execFileSync('git',['show',id],{cwd:official,encoding:'utf8'});
let step = 'input check';

async function run(){
  assert.equal(process.argv.length,4,'Pass the assembled official directory and a new review output directory');
  const pack=realpathSync(process.argv[2]), output=resolve(process.argv[3]);
  const dest=join(realpathSync(dirname(output)),basename(output));
  for (const folder of [pack,resolve(official,'../..')]) {
    const rel=relative(folder,dest);
    assert.ok(isAbsolute(rel)||rel.startsWith('..'+sep));
  }
  const {sourcePlan,formatPins}=await import('../assemble.mjs');
  const {stageFiles,filmFiles}=await import('../preview/inventory.mjs');
  const {files,full}=await sourcePlan();
  const manifest=JSON.parse(readFileSync(join(pack,'mount.json')));
  assert.equal(manifest.access,'private');
  assert.equal(manifest.siteSHA256,sha(full));
  assert.deepEqual(manifest.files,files);
  assert.equal(readFileSync(join(pack,'site.sha256'),'utf8'),full);
  assert.equal(readFileSync(join(pack,'android9.sha256'),'utf8'),formatPins(files.filter(f=>f.android9)));
  const old=new Map(git(base+':App/official/full-site.sha256').trim().split('\n').map(row=>row.split('  ').reverse()));
  const shellFiles=files.filter(f=>!filmFiles.includes(f.path.slice(5)));
  assert.deepEqual([...old.keys()],shellFiles.map(f=>f.path));
  assert.equal(readFileSync(join(pack,'android-stage.sha256'),'utf8'),formatPins(shellFiles));
  const privateFiles=files.filter(f=>stageFiles.includes(f.path.slice(5)));
  assert.equal(privateFiles.length,8);
  for(const item of privateFiles)assert.equal(item.sha256===old.get(item.path),!item.path.endsWith('.webp'));
  const site=new Map(shellFiles.map(f=>{
    const data=readFileSync(join(pack,f.path));
    assert.equal(sha(data),f.sha256);
    assert.equal(data.length,f.bytes);
    return ['/official/'+f.path.slice(5),{...f,data}];
  }));
  const caddy=git(gateway+':App/infra/owner-access.caddy');
  const targets=caddy.slice(caddy.indexOf('@unlisted not expression'),caddy.indexOf('respond @unlisted'));
  const routes=Array.from(targets.matchAll(/'(\/official\/[^']*)'/g),m=>m[1]).sort();
  assert.deepEqual(routes,['/official/',...site.keys()].sort());
  const csp=caddy.match(/header @site Content-Security-Policy "([^"]+)"/)[1];
  for(const dir of ['script-src','style-src','connect-src','img-src'])assert.ok(csp.includes(dir+" 'self'"));
  assert.doesNotMatch(csp,/unsafe|https?:|blob:|data:/);
  assert.match(caddy,/@script path \*\.js \*\.mjs\s+header @script Content-Type "text\/javascript; charset=utf-8"/);
  assert.match(caddy,/@stage_data path \/official\/media\/stage\/\*\.json\s+header @stage_data Content-Type "application\/json; charset=utf-8"/);
  assert.match(caddy,/@webp path \*\.webp\s+header @webp Content-Type image\/webp/);
  const kt=git(legacy+':App/mobile/android/app/src/release/java/com/projectsnow/mobile/OfficialPage.kt');
  const nativeCSP=kt.match(/"Content-Security-Policy" to "([^"]+)"/)[1];
  assert.ok(kt.includes('const val ORIGIN = "'+shellOrigin+'"'));
  const release=git(android+':App/mobile/android/app/src/release/java/com/projectsnow/mobile/OfficialPage.kt');
  assert.ok(release.includes('const val CAPABILITY = "XiaojiOfficialFilm/1 XiaojiOfficialStage/1"'));
  assert.ok(release.includes('const val TRAILER = Portal.SITE + "/official/#trailer"'));
  const expandedCSP=release.match(/"Content-Security-Policy" to "([^"]+)"/)[1];
  assert.ok(expandedCSP.includes("connect-src 'self'") && !expandedCSP.includes('media-src'));
  assert.ok(!nativeCSP.includes('connect-src'));
  const report={
    siteSHA256:manifest.siteSHA256,base,gateway,legacy,android,policy:{csp,nativeCSP,expandedCSP},
    mode:'Offline Chromium, exact GET mapping, synthetic viewer capabilities, no live requests',
    protectedRoutes:routes,scenarios:[],
  };
  mkdirSync(dest);
  const save=(name,data)=>writeFileSync(join(dest,name),data,{flag:'wx'});
  const browser=await chromium.launch({args:['--disable-background-networking','--no-proxy-server',
    '--host-resolver-rules=MAP * ~NOTFOUND','--use-angle=swiftshader','--enable-unsafe-swiftshader']});
  report.engine=browser.version();
  async function viewer(label,{native=false,expanded=false,agent,low=false,locked=false,reduced=false}={}){
    step=label;
    const origin=native?shellOrigin:webOrigin;
    const narrow=native||low;
    const legacyOnly=native&&!expanded;
    const allow=[...site].filter(([,f])=>!legacyOnly||f.android9).map(([p])=>p);
    const policy=native?(expanded?expandedCSP:nativeCSP):csp;
    const ctx=await browser.newContext({offline:true,serviceWorkers:'block',acceptDownloads:false,
      locale:'zh-CN',reducedMotion:reduced?'reduce':'no-preference',isMobile:narrow,hasTouch:narrow,
      viewport:narrow?{width:390,height:754}:{width:1280,height:720},
      ...(native?{userAgent:agent||shellUA}:{})});
    const p=await ctx.newPage();
    p.setDefaultTimeout(12000);
    const seen=[],errors=[],shots=[];
    const snap=async key=>{
      const file=label+'-'+key+'.png',png=await p.screenshot();
      save(file,png);
      shots.push({file,sha256:sha(png)});
    };
    try{
      p.on('pageerror',e=>errors.push(e.name));
      p.on('download',()=>errors.push('unexpected download'));
      p.on('popup',()=>errors.push('unexpected window'));
      await ctx.routeWebSocket('**/*',s=>{errors.push('socket');s.close();});
      await ctx.route('**/*',r=>{
        const req=r.request(),u=new URL(req.url());
        const key=u.pathname==='/official/'?'/official/index.html':u.pathname;
        const item=site.get(key);
        if(u.origin!==origin||u.search||u.hash||req.method()!=='GET'||!item||!allow.includes(key)||
          req.headers().referer||req.headers().authorization||req.headers().cookie||
          (native&&(req.isNavigationRequest()!==(u.pathname==='/official/')))){
          errors.push('outside contract');
          return r.abort();
        }
        seen.push(key);
        const deny=locked && key.includes('/media/stage/');
        return r.fulfill({status:deny?403:200,contentType:deny?'text/plain':item.mime,
          body:deny?Buffer.from('restricted'):item.data,headers:{'Content-Security-Policy':policy,
            'Cache-Control':'private, no-store','X-Content-Type-Options':'nosniff','Referrer-Policy':'no-referrer'}});
      });
      await p.addInitScript(({low})=>{
        if(low)for(const prop of ['hardwareConcurrency','deviceMemory'])
          Object.defineProperty(navigator,prop,{value:2});
        window.blockedDirectives=[];
        document.addEventListener('securitypolicyviolation',e=>window.blockedDirectives.push(e.effectiveDirective));
      },{low});
      if(!locked)await p.clock.install();
      await p.goto(origin+'/official/');
      assert.equal(await p.evaluate(()=>document.cookie==='' && !window.SnowNative),true);
      const stage=p.locator('#character-stage');
      const slides=await p.locator('#gallery-slides').evaluate(el=>
        [...el.content.querySelectorAll('[data-slide]')].map(s=>s.dataset.slide));
      assert.equal(slides.length,legacyOnly?7:12);
      if(native){
        const slot=p.locator('#trailer-slot');
        assert.equal(await slot.locator('a').count(),Number(agent===filmUA));
        if(agent===filmUA){
          assert.equal(await slot.locator('a').getAttribute('href'),webOrigin+'/official/#trailer');
          assert.equal(await slot.locator('a').getAttribute('target'),null);
          await slot.locator('a').evaluate(el=>el.addEventListener('click',e=>{
            e.preventDefault();el.dataset.trusted=String(e.isTrusted);
          },{once:true}));
          await slot.locator('a').tap();
          assert.equal(await slot.locator('a').getAttribute('data-trusted'),'true');
        }else assert.match(await slot.innerText(),/snow\.xiaob\.dev\/official\/#trailer/);
        assert.equal(await p.locator('.author-links a').count(),0);
        assert.equal(await p.locator('.author-links [data-profile]').count(),3);
      }
      if(reduced){
        const toggle=p.locator('#motion-toggle');
        assert.equal(await toggle.getAttribute('aria-pressed'),'false');
        assert.ok(!seen.some(key=>key.includes('/stage')));
        assert.equal(await stage.locator('canvas').count(),0);
        if(legacyOnly){
          assert.equal(await toggle.getAttribute('aria-disabled'),'true');
          assert.equal(await toggle.getAttribute('aria-label'),'当前仅支持静态角色预览');
        }else{
          assert.equal(await toggle.getAttribute('aria-disabled'),null);
          assert.equal(await toggle.getAttribute('aria-label'),'仅播放本页角色演出');
          await toggle.tap();
          assert.equal(await toggle.getAttribute('aria-pressed'),'true');
          assert.equal(await p.locator('html.moving').count(),0);
        }
      }
      if(!legacyOnly&&!locked){
        for(const [i,id] of ['mia','fenny','tess','mia'].entries()){
          assert.equal(await p.locator('#stage-picker, #stage-name, .stage-arrow').count(),0);
          await p.locator('#character-stage[data-ready][data-character="'+id+'"]').waitFor();
          await stage.locator('canvas').evaluate(el=>Promise.all(el.getAnimations().map(a=>a.finished.catch(()=>{}))));
          assert.equal(await stage.locator('canvas:visible').count(),1);
          assert.equal(await stage.locator('[data-stage-still]').isVisible(),false);
          if(i===3)assert.equal(await stage.getAttribute('data-phase'),'emotion_idle');
          if(i<3)await snap(id);
        }
        for(const file of privateFiles){
          const path='/official/'+file.path.slice(5);
          assert.equal(seen.filter(v=>v===path).length,1,path);
        }
      } else {
        if(locked)await p.waitForFunction(()=>performance.getEntriesByType('resource')
          .some(r=>r.name.includes('/media/stage/')));
        await p.waitForLoadState('networkidle');
        assert.equal(await stage.locator('canvas').count(),0);
        assert.ok(await stage.locator('[data-stage-still]').isVisible());
        if(legacyOnly)assert.ok(!seen.some(key=>key.includes('/stage')));
        await snap('still');
      }
      if(!locked){
        // Freeze only the keyboard inventory walk. The real-time gallery runs
        // independently on the assembled preview in verify-assembled.cjs.
        await p.clock.pauseAt(new Date(await p.evaluate(()=>Date.now())+3000));
        await p.locator('#gallery[data-image-state=ready]').waitFor();
        const opener=p.locator('#gallery-open');
        await opener.focus();
        for(const [i,key] of slides.entries()){
          step=label+' '+key;
          await p.keyboard.press(i?'ArrowRight':'Home');
          await p.locator('#gallery[data-current="'+key+'"][data-image-state=ready]').waitFor();
          assert.equal(await p.locator('#shot').getAttribute('src'),'./media/screens/'+key+'.webp');
        }
        assert.deepEqual([...new Set(seen)].sort(),allow.sort());
      }else{
        const count=seen.filter(key=>key.includes('/media/stage/')).length;
        assert.ok(count>0);
        await p.waitForTimeout(3400);
        assert.equal(seen.filter(key=>key.includes('/media/stage/')).length,count);
        assert.equal(await stage.locator('canvas').count(),0);
      }
      assert.deepEqual(await p.evaluate(()=>window.blockedDirectives),[]);
      assert.deepEqual(errors,[]);
      report.scenarios.push({label,marked:expanded,slides:slides.length,seen:[...new Set(seen)].sort(),
        GETs:seen.length,privateGETs:seen.filter(key=>key.includes('/media/stage/')).length,errors,shots});
      console.log('PASS',label,new Set(seen).size,'distinct resources, all GET,',slides.length,'pictures');
    }finally{await ctx.close();}
  }
  try{
    await viewer('web-desktop');
    await viewer('web-phone-2gb',{low:true});
    await viewer('viewer-film',{native:true,agent:filmUA,expanded:true});
    await viewer('viewer-v9',{native:true});
    await viewer('viewer-unknown',{native:true,agent:stageUA+'0'});
    await viewer('viewer-expanded',{native:true,agent:stageUA,expanded:true,low:true});
    await viewer('viewer-reduced-v9',{native:true,reduced:true});
    await viewer('viewer-reduced-expanded',{native:true,agent:stageUA,expanded:true,reduced:true});
    await viewer('viewer-denied',{native:true,agent:stageUA,expanded:true,locked:true});
  }finally{await browser.close();}
  report.result='PASS';
  save('viewer-report.json',JSON.stringify(report,null,2)+'\n');
}
run().catch(e=>{
  console.error('FAILED',step,e.code||e.name,'line',e.stack?.match(/verify-viewers\.cjs:(\d+):/)?.[1]);
  process.exitCode=1;
});
