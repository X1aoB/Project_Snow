// Isolated tests for expired, corrupt, slow and superseded gallery requests.
// Set OFFICIAL_WEBKIT to the existing Playwright WebKit executable for a second-engine run.
const {before, after, test}=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync,writeFileSync}=require('node:fs');
const {join,resolve,relative,sep}=require('node:path');
const {chromium,webkit}=require('playwright');
const {createHash}=require('node:crypto');

const root=resolve(__dirname,'..');
const isWebKit=Boolean(process.env.OFFICIAL_WEBKIT);
const label=isWebKit?'webkit':'chromium';
const shell='https://appassets.androidplatform.net';
const csp="default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'";
const output=process.env.OFFICIAL_REVIEW_DIR;
const hash=data=>createHash('sha256').update(data).digest('hex');
const assets=new Map();
let browser,inventory,source;
before(async()=>{
  inventory=await import('../preview/inventory.mjs');
  source=inventory.readPins(readFileSync(join(root,'site.sha256'),'utf8'));
  for (const [name,pin] of source) {
    const data=readFileSync(join(root,'site',name));
    assert.equal(hash(data),pin,name);
    assets.set(name,data);
  }
  browser=await (isWebKit?webkit:chromium).launch(isWebKit ?
    {executablePath:process.env.OFFICIAL_WEBKIT,proxy:{server:'http://127.0.0.1:9'}} :
    {args:['--disable-background-networking','--host-resolver-rules=MAP * ~NOTFOUND']});
});
after(async()=>{await browser?.close();});

async function fixture(t,{native=false,width=1440,height=900,touch=width<1000,reduced=false,first,clock='paused'}={}){
  const origin=native?shell:'http://localhost:57426';
  const base=origin+'/official/';
  const allowed=new Set(native?inventory.viewerFiles:inventory.sourceFiles);
  const headers={'Cache-Control':'private, no-store','Referrer-Policy':'no-referrer',
    'X-Content-Type-Options':'nosniff','Content-Security-Policy':native?csp:csp+"; connect-src 'self'"};
  const ctx=await browser.newContext({viewport:{width,height},locale:'zh-CN',
    hasTouch:touch,isMobile:touch,offline:!isWebKit,serviceWorkers:'block',
    reducedMotion:reduced?'reduce':'no-preference'});
  const p=await ctx.newPage();
  p.setDefaultTimeout(8000);
  const faults=[],hits=[],rules=new Map(),holds=new Set();
  const pressed=el=>touch?el.tap():el.click();
  const control=selector=>p.locator(selector);
  const act=selector=>pressed(control(selector));
  const requests=key=>hits.filter(x=>x===key).length;
  const rule=(key,value)=>rules.set(key,value);
  if(first)rule('web-home',first);
  function hold(key){
    let release,notify;
    const pending=new Promise(done=>{release=done;});
    let timeout;
    const entered=new Promise((done,reject)=>{
      timeout=setTimeout(()=>reject(Error('Missing delayed gallery request')),8000);
      notify=()=>{clearTimeout(timeout);done();};
    });
    const item={entered,release:value=>{clearTimeout(timeout);release(value);holds.delete(item);}};
    holds.add(item);
    rule(key,()=>{notify();return pending;});
    return item;
  }
  async function snap(name) {
    if(!output)return;
    assert.ok(relative(resolve(root,'../..'),resolve(output)).startsWith('..'+sep));
    if(!await control('#viewer[open]').count())await position();
    const data=await p.screenshot();
    writeFileSync(join(output,label+'-'+name+'.png'),data,{flag:'wx'});
  }
  t.after(async()=>{
    for(const item of holds)item.release(403);
    await ctx.close();
    assert.deepEqual(faults,[]);
  });
  p.on('pageerror',e=>faults.push('page script '+e.name));
  p.on('popup',()=>faults.push('popup'));
  await ctx.routeWebSocket('**/*',s=>{faults.push('socket');s.close();});
  await ctx.route('**/*',async r=>{
    const req=r.request(),u=new URL(req.url());
    const name=u.pathname.slice('/official/'.length)||'index.html';
    const head=!native && req.method()==='HEAD' && ['stage.js','index.html'].includes(name);
    if(u.origin!==origin || !u.pathname.startsWith('/official/') || u.search || u.hash || !allowed.has(name) ||
       (!head && req.method()!=='GET') || req.headers().cookie || req.headers().authorization ||
       req.headers()['proxy-authorization']) {
      faults.push('request outside private fixture');return r.abort();
    }
    if(head)return r.fulfill({headers:{...headers,'X-Snow-Stage':'static'},body:''});
    const id=name.match(/^media\/screens\/([\w-]+)\.webp$/)?.[1];
    if(id)hits.push(id);
    const behavior=rules.get(id);
    const result=typeof behavior==='function'?await behavior():behavior;
    if(result==='abort')return r.abort('failed');
    if(typeof result==='number')return r.fulfill({status:result,headers,contentType:'text/plain',body:''});
    if(result==='corrupt')return r.fulfill({headers,contentType:'image/webp',body:'invalid image'});
    if(result==='wrong-shape')return r.fulfill({headers,contentType:'image/webp',body:assets.get('media/screens/android-home.webp')});
    return r.fulfill({headers,contentType:inventory.typeFor(name),body:assets.get(name)});
  });
  if(clock!=='real'){
    await p.clock.install({time:new Date('2027-03-21T09:00:00Z')});
    await p.clock.pauseAt(new Date('2027-03-21T09:01:00Z'));
  }
  await p.goto(base,{waitUntil:'domcontentloaded'});
  await control('html.enhanced').waitFor({state:'attached'});
  const metadata=await control('#gallery-slides').evaluate(el=>Array.from(
    el.content.querySelectorAll('div[data-slide]'),item=>({...item.dataset,title:item.textContent})));
  const order=metadata.map(item=>item.slide);
  const item=key=>metadata.find(entry=>entry.slide===key);
  assert.equal(order.length,native?7:12);
  assert.equal(await control('#gallery [data-slide], #gallery [data-chapter], #viewer [data-next], #viewer [data-prev]').count(),0);
  // Navigate via the real, focusable image or retry button. Never drive the inert catalogue.
  async function select(key) {
    const index=order.indexOf(key);
    let from=order.indexOf(await control('#gallery').getAttribute('data-current'));
    assert.ok(index>=0 && from>=0);
    await control('#gallery-open:enabled, #shot-feedback [data-image-retry]:visible').first().focus();
    if(index===0 || index===order.length-1)await p.keyboard.press(index?'End':'Home');
    else while(from!==index){
      await p.keyboard.press(from<index?'ArrowRight':'ArrowLeft');
      from+=from<index?1:-1;
    }
    assert.equal(await control('#gallery').getAttribute('data-current'),key);
  }
  const region=large=>large?'#viewer':'#gallery';
  const img=large=>large?'#large-shot':'#shot';
  const notice=large=>large?'#large-feedback':'#shot-feedback';
  const state=(value,large=false)=>control(region(large)+'[data-image-state="'+value+'"]').waitFor({state:'attached'});
  const settle=()=>clock==='paused'?p.clock.runFor(40):
    p.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
  async function position(){
    await control('#gallery-open').evaluate(el=>el.scrollIntoView({block:'center',behavior:'instant'}));
    await settle();
  }
  async function ready(key,large=false){
    await state('ready',large);
    const el=control(img(large));
    await el.waitFor();
    const decoded=await el.evaluate(async node=>{
      await node.decode();
      return {src:new URL(node.src).pathname,good:node.naturalWidth>0&&node.naturalHeight>0};
    });
    assert.deepEqual(decoded,{src:'/official/media/screens/'+key+'.webp',good:true});
    assert.equal(await control(notice(large)).isVisible(),false);
    assert.equal(await control('#gallery').getAttribute('data-current'),key);
    assert.equal(await control('#shot-title').textContent(),item(key).title);
  }
  async function noBroken(large=false){
    const el=control(img(large));
    assert.ok(await el.count()===0 || !await el.isVisible() || await el.evaluate(e=>+getComputedStyle(e).opacity===0));
    assert.equal(await control('#gallery img:visible, #viewer[open] img:visible').evaluateAll(all=>
      all.some(e=>e.complete&&!e.naturalWidth&&+getComputedStyle(e).opacity>0)),false);
  }
  async function failed(key,large=false){
    await state('error',large);
    await noBroken(large);
    const panel=control(notice(large));
    await panel.waitFor();
    const text=await panel.innerText();
    assert.match(text,/网络/);assert.match(text,/暂时不可用/);assert.doesNotMatch(text,/专属|配对/);
    assert.match(text,native?/返回终端/:/重试|重新加载/);
    const retry=panel.locator('[data-image-retry]');
    assert.equal(await retry.count(),1);
    assert.equal(await retry.isEnabled(),true);
    assert.equal(await panel.getAttribute('role'),'status');
    assert.equal(await panel.locator('a[href="#home"]').count(),native?0:1);
    if(large) {
      const opaque=await control('#viewer').evaluate(e=>{
        const c=getComputedStyle(e,'::backdrop').backgroundColor;
        return c.startsWith('rgb(')||c.endsWith(', 1)');
      });
      assert.ok(opaque,'The same preview message must not bleed through the viewer');
    }
    assert.equal(await control('#gallery').getAttribute('data-rotation'),'off');
    assert.equal(await control('#album-toggle, #gallery .timeline').count(),0);
    assert.equal(await control('#shot-title').textContent(),item(key).title);
    assert.equal(await control('#shot-summary').textContent(),item(key).summary);
    if(large)assert.ok((await control('#large-label').innerText()).includes(item(key).title));
    else assert.ok(await control('#gallery-open').isDisabled());
    assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),true);
    const fits=await panel.evaluate(el=>{
      const r=el.getBoundingClientRect(), b=el.querySelector('[data-image-retry]').getBoundingClientRect();
      return r.x>=-1&&r.right<=innerWidth+1&&el.scrollWidth<=el.clientWidth+1&&
        b.width>=40&&b.height>=36&&b.top>=r.top-1&&b.bottom<=r.bottom+1;
    });
    assert.ok(fits,'Readable, reachable fallback at '+width+'x'+height);
  }
  const retry=(large=false)=>act(notice(large)+' [data-image-retry]');
  const advance=async ms=>{await settle();await p.clock.fastForward(ms);await settle();};
  return {p,act,control,rule,requests,hold,hits,item,order,select,ready,failed,noBroken,state,position,retry,advance,snap,settle};
}

test(label+' Android 9 expiry: one failed request, native guidance, manual recovery resumes rotation',async t=>{
  const f=await fixture(t,{native:true,width:360,height:730});
  await f.position();
  await f.ready('web-home');
  f.rule('web-poll',403);
  await f.select('web-poll');
  await f.failed('web-poll');
  await f.position();
  await f.snap('native-expired');
  assert.equal(f.requests('web-poll'),1);
  const denied=f.hits.length;
  await f.advance(45000);
  assert.equal(f.hits.length,denied);
  assert.equal(await f.control('#viewer[open]').count(),0);
  f.rule('web-poll',undefined);
  await f.retry();
  await f.ready('web-poll');
  await f.snap('native-restored');
  assert.equal(f.requests('web-poll'),2);
  await f.control('#gallery[data-rotation=running]').waitFor({state:'attached'});
  await f.advance(3100);
  await f.ready('android-wardrobe');
});

test(label+' browser: initial rejection, keyboard retry, abort, bad bytes and selecting another picture',async t=>{
  const f=await fixture(t,{first:403,reduced:true});
  await f.position();
  await f.failed('web-home');
  await f.snap('first-error');
  f.rule('web-home',undefined);
  await f.control('#shot-feedback [data-image-retry]').focus();
  await f.p.keyboard.press('Enter');
  await f.ready('web-home');
  f.rule('android-group','abort');
  await f.select('android-group');
  await f.failed('android-group');
  await f.snap('interrupted');
  f.rule('android-group','corrupt');
  await f.retry();
  await f.failed('android-group');
  assert.equal(f.requests('android-group'),2);
  assert.equal(await f.control('#gallery').getAttribute('data-rotation'),'off');
  await f.select('android-chat');
  await f.ready('android-chat');
  assert.equal(f.requests('android-group'),2);
});

test(label+' delayed response keeps the correct caption and suppresses stale error and success',async t=>{
  const f=await fixture(t);
  await f.position();
  await f.ready('web-home');
  const late=f.hold('android-group');
  await f.select('android-group');
  await f.state('loading');
  await late.entered;
  await f.noBroken();
  assert.equal(await f.control('#shot-title').innerText(),'群聊');
  await f.advance(6800);
  assert.equal(f.requests('android-group'),1);
  assert.equal(await f.control('#shot-title').innerText(),'群聊');
  await f.snap('slow');
  await f.select('android-chat');
  await f.ready('android-chat');
  late.release(403);
  await f.advance(300);
  await f.ready('android-chat');
  const stale=f.hold('android-group');
  await f.select('android-group');
  await f.state('loading');
  await stale.entered;
  f.rule('web-face',503);
  await f.select('web-face');
  await f.failed('web-face');
  stale.release();
  await f.advance(300);
  await f.failed('web-face');
});

test(label+' timeout and double activation do not create automatic retries or overwrite a later selection',async t=>{
  const f=await fixture(t,{width:390,height:844});
  await f.position();
  await f.ready('web-home');
  const slow=f.hold('android-chat');
  await f.select('android-chat');
  await f.state('loading');
  await slow.entered;
  await f.advance(13000);
  await f.failed('android-chat');
  assert.equal(f.requests('android-chat'),1);
  await f.snap('timeout');
  slow.release(403);
  await f.advance(200);
  const retry=f.hold('android-chat');
  await f.control('#shot-feedback [data-image-retry]').evaluate(el=>{el.click();el.click();el.click();});
  await f.state('loading');
  await retry.entered;
  await f.advance(200);
  assert.equal(f.requests('android-chat'),2);
  retry.release();
  await f.ready('android-chat');
  await f.advance(15000);
  await f.ready('android-wardrobe');
  assert.equal(f.requests('android-chat'),2);
});

for(const [native,width,height] of [[false,1440,900],[true,320,640],[true,568,320]]){
  test(label+' viewer failure and recovery '+width+'×'+height,async t=>{
    const f=await fixture(t,{native,width,height,reduced:true});
    await f.position();
    await f.ready('web-home');
    await f.act('#gallery-open');
    await f.ready('web-home',true);
    f.rule('android-home',403);
    await f.p.keyboard.press('ArrowRight');
    await f.failed('android-home',true);
    await f.snap('large-expired-'+width);
    const count=f.hits.length;
    await f.advance(25000);
    assert.equal(f.hits.length,count);
    f.rule('android-home',undefined);
    await f.retry(true);
    await f.ready('android-home',true);
    await f.snap('large-restored-'+width);
    const key=native?'web-poll':'android-chat';
    f.rule(key,'abort');
    await f.p.keyboard.press('ArrowRight');
    await f.failed(key,true);
    await f.control('#large-feedback [data-image-retry]').focus();
    await f.p.keyboard.press('ArrowLeft');
    await f.ready('android-home',true);
    assert.equal(await f.control('#viewer [data-close]:focus').count(),1);
    await f.act('#viewer [data-close]');
    await f.control('#viewer').waitFor({state:'hidden'});
    await f.ready('android-home');
    assert.equal(await f.control('#gallery').getAttribute('data-rotation'),'running');
    const denied=f.requests(key);
    await f.advance(3100);
    await f.ready(native?'android-wardrobe':'android-group');
    assert.equal(f.requests(key),denied);
  });
}

test(label+' viewer closes on a rejected frame without implicit retry, foreground action restores it',async t=>{
  const f=await fixture(t,{native:true,width:390,height:844});
  await f.position();
  await f.ready('web-home');
  await f.act('#gallery-open');
  await f.ready('web-home',true);
  f.rule('android-home',403);
  await f.p.keyboard.press('ArrowRight');
  await f.failed('android-home',true);
  const n=f.requests('android-home');
  await f.p.keyboard.press('Escape');
  await f.control('#viewer').waitFor({state:'hidden'});
  await f.failed('android-home');
  await f.control('#shot-feedback [data-image-retry]:focus').waitFor();
  await f.advance(7000);
  assert.equal(f.requests('android-home'),n);
  await f.p.keyboard.press('ArrowRight');
  await f.ready('web-poll');
  assert.equal(await f.control('#gallery-open:focus').count(),1);
  await f.p.keyboard.press('ArrowRight');
  await f.ready('android-wardrobe');
  assert.equal(f.requests('android-home'),n);
});

test(label+' denied viewer can close to the home anchor without a new navigation',async t=>{
  const f=await fixture(t,{width:390,height:844,reduced:true});
  await f.position();
  await f.ready('web-home');
  await f.act('#gallery-open');
  await f.ready('web-home',true);
  f.rule('android-home',401);
  await f.p.keyboard.press('ArrowRight');
  await f.failed('android-home',true);
  const n=f.hits.length;
  await f.act('#large-feedback a[href="#home"]');
  await f.control('#viewer').waitFor({state:'hidden'});
  await f.p.waitForFunction(()=>location.hash==='#home' && scrollY<2);
  assert.equal(f.hits.length,n);
  assert.equal(f.p.context().pages().length,1);
});

test(label+' delayed viewer response cannot replace a later picture after closing',async t=>{
  const f=await fixture(t,{native:true,width:360,height:730,reduced:true});
  await f.position();
  await f.ready('web-home');
  await f.act('#gallery-open');
  await f.ready('web-home',true);
  const late=f.hold('android-home');
  await f.p.keyboard.press('ArrowRight');
  await f.state('loading',true);
  await late.entered;
  await f.noBroken(true);
  await f.act('#viewer [data-close]');
  await f.control('#viewer').waitFor({state:'hidden'});
  await f.p.keyboard.press('ArrowRight');
  await f.ready('web-poll');
  late.release(403);
  await f.advance(12600);
  await f.ready('android-activities');
  assert.equal(f.requests('android-home'),1);
});

test(label+' second touch on a busy retry does not penetrate the overlay or open the viewer',async t=>{
  const f=await fixture(t,{native:true,width:390,height:844});
  await f.position();
  await f.ready('web-home');
  f.rule('web-poll',403);
  await f.select('web-poll');
  await f.failed('web-poll');
  await f.position();
  const retry=f.hold('web-poll');
  const b=await f.control('#shot-feedback [data-image-retry]').boundingBox();
  const tap=()=>f.p.touchscreen.tap(b.x+b.width/2,b.y+b.height/2);
  await tap();
  await f.state('loading');
  await retry.entered;
  await tap();
  await f.advance(320);
  assert.equal(f.requests('web-poll'),2);
  assert.equal(await f.control('#viewer[open]').count(),0);
  retry.release();
  await f.ready('web-poll');
  assert.equal(await f.control('#viewer[open]').count(),0);
});

test(label+' a late failure during automatic playback stops additional requests until a person acts',async t=>{
  const f=await fixture(t,{native:true,width:360,height:730});
  await f.position();
  await f.ready('web-home');
  await f.control('#gallery[data-rotation=running]').waitFor({state:'attached'});
  f.rule('android-home',403);
  await f.advance(3150);
  await f.failed('android-home');
  const n=f.hits.length;
  await f.advance(60000);
  assert.equal(f.hits.length,n);
  assert.equal(f.requests('android-home'),1);
  await f.select('web-poll');
  await f.ready('web-poll');
  assert.equal(await f.control('#gallery').getAttribute('data-rotation'),'running');
  await f.advance(15000);
  await f.ready('web-home');
  await f.advance(3000);
  await f.ready('web-poll');
  assert.equal(f.requests('android-home'),1);
  f.rule('android-home',undefined);
  await f.select('web-home');
  await f.select('android-home');
  await f.ready('android-home');
  await f.advance(18000);
  await f.ready('web-home');
  await f.advance(3000);
  await f.ready('android-home');
  // An in-memory decoded resource can satisfy the next turn without another HTTP request.
  assert.ok(f.requests('android-home')>=2);
});

const webOrder=['web-home','android-home','android-chat','android-group','web-face','web-gathering',
  'web-poll','android-wardrobe','web-map','web-scenery','android-activities','web-journal'];
const nativeOrder=['web-home','android-home','web-poll','android-wardrobe','web-map','web-scenery','android-activities'];
async function presented(f,key,large=false,reduced=true) {
  await f.ready(key,large);
  const item=f.item(key);
  const source=item.chapter+' · '+item.source;
  assert.match(item.chapter,/^(通讯器|见面与小聚|基地日常)$/);
  assert.match(item.source,/^(网页端|手机端)$/);
  assert.equal(await f.control('#shot-summary').textContent(),item.summary);
  assert.equal(await f.control('#shot-source').textContent(),source);
  if(large)assert.equal(await f.control('#large-label').textContent(),item.title+'　'+source);
  const el=f.control(large?'#large-shot':'#shot');
  assert.equal(await el.getAttribute('alt'),item.alt);
  const shape=await el.evaluate(node=>{
    const style=getComputedStyle(node), r=node.getBoundingClientRect(), frame=node.parentElement.getBoundingClientRect();
    return {width:node.naturalWidth,height:node.naturalHeight,
      centered:Math.abs((r.x+r.right)-(frame.x+frame.right))<2 &&
        Math.abs((r.y+r.bottom)-(frame.y+frame.bottom))<2 && r.width>0 && r.height>0,
      fit:style.objectFit,position:style.objectPosition,
      still:style.animationName==='none'&&style.transitionDuration.split(',').every(d=>!parseFloat(d))};
  });
  assert.deepEqual([shape.width,shape.height],key.startsWith('android-')?[780,1688]:[1920,1200]);
  assert.ok(shape.centered && shape.fit==='contain' && shape.position==='50% 50%','Centered, uncropped frame');
  if(reduced)assert.ok(shape.still,'No transition under reduced motion');
}
async function controlledTime(p) {
  const start=await p.evaluate(()=>Date.now());
  return async ms=>{
    const delta=ms-(await p.evaluate(()=>Date.now())-start);
    assert.ok(delta>=0,'Clock cannot move backwards');
    if(delta)await p.clock.fastForward(delta);
  };
}

for(const native of [false,true]){
  test(label+' eager first image and two complete three-second loops '+(native?'Android 9':'web'),async t=>{
    const f=await fixture(t,{native,width:native?320:1280,height:native?640:800,reduced:true,clock:'paused'});
    const at=await controlledTime(f.p), order=native?nativeOrder:webOrder;
    assert.equal(await f.control('#album-toggle, #album-prev, #album-next, #count, .album-controls, .timeline, #gallery-open span').count(),0);
    assert.equal(await f.control('#shot').getAttribute('loading'),'eager');
    assert.deepEqual(f.order,order);
    assert.equal(await f.control('#gallery button:visible').count(),1);
    assert.equal(await f.control('#gallery-open img').count(),1);
    assert.equal(await f.p.evaluate(()=>scrollY===0 && document.querySelector('#shot').getBoundingClientRect().top>=innerHeight),true);
    await presented(f,order[0]);
    assert.deepEqual(f.hits,[order[0]]);
    await at(2999);
    assert.deepEqual(f.hits,[order[0]]);
    for(let n=1;n<=2*order.length;n++){
      await at(3000*n);
      const key=order[n%order.length];
      await presented(f,key);
      const chapter=['web-home','android-home','android-chat','android-group'].includes(key)?
        '通讯器':['web-face','web-gathering','web-poll','android-wardrobe'].includes(key)?'见面与小聚':'基地日常';
      assert.equal(f.item(key).chapter,chapter);
      assert.equal(await f.control('#gallery').getAttribute('data-rotation'),'running');
      if(n===order.length){
        assert.equal(await f.p.evaluate(()=>scrollY),0);
        assert.deepEqual([...new Set(f.hits)],order);
        await f.position();
      }
    }
    assert.equal(await f.control('#viewer[open]').count(),0);
  });
}

test(label+' hover, keyboard focus, scrolling and the large viewer keep the original beat',async t=>{
  const f=await fixture(t,{reduced:true,clock:'paused'});
  const at=await controlledTime(f.p);
  await f.position();
  await at(2200);
  await f.control('#gallery-open').hover();
  await f.select('android-group');
  await f.control('#gallery-open').focus();
  await presented(f,'android-group');
  await at(2999);
  await f.ready('android-group');
  await at(3000);
  await presented(f,'web-face');
  assert.equal(await f.control('#gallery-open:focus').count(),1);
  await f.p.evaluate(()=>scrollTo({top:0,behavior:'instant'}));
  await at(6000);
  await presented(f,'web-gathering');
  assert.equal(await f.control('#gallery-open:focus').count(),1);
  await at(8500);
  await f.act('#gallery-open');
  await presented(f,'web-gathering',true);
  await f.control('#viewer [data-close]').focus();
  await at(9000);
  await presented(f,'web-poll',true);
  await presented(f,'web-poll');
  assert.equal(await f.control('#viewer [data-close]:focus').count(),1);
  await at(11700);
  await f.p.keyboard.press('Escape');
  await f.control('#viewer').waitFor({state:'hidden'});
  await at(12000);
  await presented(f,'android-wardrobe');
  assert.equal(await f.control('#gallery-open:focus').count(),1);
});

test(label+' touch and manual changes never restart the clock, even with page motion paused',async t=>{
  const f=await fixture(t,{native:true,width:390,height:844,clock:'paused'});
  const at=await controlledTime(f.p);
  await f.act('#motion-toggle');
  assert.equal(await f.control('html.moving').count(),0);
  await at(2100);
  await f.select('web-poll');
  await presented(f,'web-poll');
  await f.select('android-wardrobe');
  await presented(f,'android-wardrobe');
  await at(3000);
  await presented(f,'web-map');
  await f.act('#gallery-open');
  await presented(f,'web-map',true);
  await at(5700);
  await f.p.keyboard.press('ArrowRight');
  await presented(f,'web-scenery',true);
  await at(6000);
  await presented(f,'android-activities',true);
  await f.act('#viewer [data-close]');
  await f.control('#viewer').waitFor({state:'hidden'});
  // Playwright WebKit has no swipe primitive. Feed just the touch coordinates
  // used by the handler in addition to real taps above.
  const swipe=(x,y)=>f.control('.shot-frame').evaluate((el,[x,y])=>{
    for(const [name,touches,changedTouches] of [
      ['touchstart',[{clientX:180,clientY:100}],[]],
      ['touchend',[],[{clientX:x,clientY:y}]]
    ])el.dispatchEvent(Object.assign(new Event(name,{bubbles:true,cancelable:true}),{touches,changedTouches}));
  },[x,y]);
  await swipe(190,250);
  await presented(f,'android-activities');
  await at(8900);
  await swipe(300,100);
  await presented(f,'web-scenery');
  await at(9000);
  await presented(f,'android-activities');
});

test(label+' hidden time and throttled timers jump to one frame without fetching intermediate slides',async t=>{
  const f=await fixture(t,{reduced:true,clock:'paused'});
  const at=await controlledTime(f.p);
  await f.ready('web-home');
  await at(1700);
  await f.p.evaluate(()=>{
    Object.defineProperty(document,'hidden',{configurable:true,value:true});
    document.dispatchEvent(new Event('visibilitychange'));
  });
  await f.p.clock.runFor(6*3000);
  await at(36*3000+14500);
  assert.deepEqual(f.hits,['web-home']);
  await f.p.evaluate(()=>{
    delete document.hidden;
    document.dispatchEvent(new Event('visibilitychange'));
    window.dispatchEvent(new Event('pageshow'));
  });
  await f.ready('web-face');
  assert.deepEqual(f.hits,['web-home','web-face']);
  await at(36*3000+15000);
  await f.ready('web-gathering');
  await at(36*3000+27000);
  await f.ready('web-scenery');
  assert.deepEqual(f.hits,['web-home','web-face','web-gathering','web-scenery']);
  await at(36*3000+27000+12*3000);
  assert.equal(f.hits.length,4);
});

test(label+' unexpected image dimensions stop playback before the viewer can open',async t=>{
  const f=await fixture(t,{first:'wrong-shape',reduced:true});
  await f.failed('web-home');
  await f.advance(37000);
  assert.deepEqual(f.hits,['web-home']);
  assert.equal(await f.control('#viewer[open]').count(),0);
  f.rule('web-home',undefined);
  await f.retry();
  await f.ready('web-home');
  await f.advance(3100);
  await f.ready('android-home');
});

test(label+' no requests or spin when every Android 9 image has failed',async t=>{
  const f=await fixture(t,{native:true,width:360,height:740,reduced:true,clock:'paused',first:403});
  await f.failed('web-home');
  for(const key of nativeOrder.slice(1)){
    f.rule(key,403);
    await f.control('#shot-feedback [data-image-retry]:visible, #gallery-open:enabled').first().focus();
    await f.p.keyboard.press('ArrowRight');
    await f.failed(key);
  }
  const n=f.hits.length;
  await f.p.clock.fastForward(86400000);
  assert.equal(f.hits.length,n);
  f.rule('android-activities',undefined);
  await f.retry();
  await f.ready('android-activities');
  const restored=f.hits.length;
  await f.p.clock.runFor(24000);
  await f.ready('android-activities');
  assert.equal(f.hits.length,restored);
});

test(label+' real-time gallery renders three visibly distinct consecutive images without user input',async t=>{
  const f=await fixture(t,{width:390,height:844,reduced:true,clock:'real'});
  await f.position();
  const samples=[],times=[];
  for(const key of webOrder.slice(0,3)){
    await f.control('#gallery[data-current="'+key+'"]').waitFor({state:'attached'});
    await presented(f,key);
    times.push(await f.p.evaluate(()=>performance.now()));
    const bytes=await f.control('#gallery-open').screenshot();
    samples.push(hash(bytes));
    if(output)writeFileSync(join(output,label+'-realtime-'+key+'.png'),bytes,{flag:'wx'});
  }
  if(output)writeFileSync(join(output,label+'-realtime.json'),JSON.stringify({
    engine:label,frames:webOrder.slice(0,3),sha256:samples,observedMs:times
  },null,2)+'\n',{flag:'wx'});
  assert.equal(new Set(samples).size,3);
  assert.ok(times[1]-times[0]>1400 && Math.abs(times[2]-times[1]-3000)<1000);
});

test(label+' offscreen first request has a deadline and late success cannot bypass manual recovery',async t=>{
  let release;
  const pending=new Promise(done=>{release=done;});
  t.after(()=>release());
  const f=await fixture(t,{first:()=>pending,reduced:true});
  const at=await controlledTime(f.p);
  await f.state('loading');
  assert.deepEqual(f.hits,['web-home']);
  await at(11999);
  await f.state('loading');
  await at(12000);
  await f.failed('web-home');
  release();
  await at(80000);
  await f.failed('web-home');
  assert.deepEqual(f.hits,['web-home']);
  await f.select('android-home');
  await f.ready('android-home');
  await f.advance(3100);
  await f.ready('android-chat');
  assert.equal(f.requests('web-home'),1);
});

test(label+' a decoder failure specific to the large frame is not retried after leaving the dialog',async t=>{
  const f=await fixture(t,{native:true,width:390,height:844,reduced:true});
  await f.position();
  await f.ready('web-home');
  // Browsers reuse a decoded preview for the large image without another GET.
  // Deliver the large node's own error before that cache hit completes.
  await f.p.evaluate(()=>{
    const observer=new MutationObserver(()=>{
      observer.disconnect();
      document.querySelector('#large-shot').dispatchEvent(new Event('error'));
    });
    observer.observe(document.querySelector('.large-frame'),{childList:true});
  });
  await f.act('#gallery-open');
  await f.failed('web-home',true);
  const n=f.requests('web-home');
  await f.act('#viewer [data-close]');
  await f.control('#viewer').waitFor({state:'hidden'});
  await f.failed('web-home');
  await f.advance(60000);
  assert.equal(f.requests('web-home'),n);
  await f.select('android-home');
  await f.ready('android-home');
  await f.advance(6*3000);
  await f.ready('android-home');
  assert.equal(f.requests('web-home'),n);
});

for (const width of [390, 1440]) {
  test(label+' paired steps, outgoing fade and protected failures at '+width,async t=>{
    const f=await fixture(t,{width,height:width===390?844:900});
    await f.position();
    await f.ready('web-home');
    assert.equal(await f.control('.shot-detail').isVisible(),width===390);
    for (const [before,after] of [['android-home','android-chat'],['web-gathering','web-poll'],['web-map','web-scenery']]) {
      await f.select(before);
      await f.ready(before);
      const count=f.requests(before);
      await f.select(after);
      await f.ready(after);
      assert.equal(f.requests(before),count,'no second request for the example on the left');
      assert.equal(await f.control('.flow-image img').getAttribute('src'),'./media/screens/'+before+'.webp');
      assert.ok(await f.control('.flow-start svg').isVisible());
      const layout=await f.p.evaluate(()=>{
        const box=s=>document.querySelector(s).getBoundingClientRect();
        const a=box('.flow-image'),b=box('#shot'),arrow=box('.flow-start svg');
        const vertical=a.bottom<b.top;
        return {vertical,ordered:vertical?a.bottom<=arrow.top+1 && arrow.bottom<=b.top+1:
          a.right<=arrow.left+1 && arrow.right<=b.left+1};
      });
      assert.equal(layout.vertical,width===390);
      assert.ok(layout.ordered,'arrow separates both images');
      const opacity=await f.control('.screen').evaluate(el=>{
        const animation=el.getAnimations()[0];
        animation.pause();
        const duration=animation.effect.getTiming().duration;
        return [0,.05,.5,.95].map(t=>{
          animation.currentTime=duration*t;
          return Number(getComputedStyle(el).opacity);
        });
      });
      assert.ok(opacity[0]===0 && opacity[1]>0 && opacity[1]<opacity[2] && opacity[2]===1 && opacity[3]<1 && opacity[3]>0);
    }
    // A new document makes this the first attempt at the second image.
    // Reassigning an already decoded URL need not issue an HTTP request.
    const denied=await fixture(t,{width,height:width===390?844:900});
    await denied.ready('web-home');
    denied.rule('android-chat',403);
    await denied.select('android-home');
    await denied.ready('android-home');
    await denied.select('android-chat');
    await denied.failed('android-chat');
    assert.equal(denied.requests('android-chat'),1);
    assert.equal(await denied.control('.flow-image img').count(),0);
    assert.ok(await denied.control('.shot-detail').isHidden());
    assert.equal(await denied.control('.screen').evaluate(el=>getComputedStyle(el).opacity),'1');
  });
}
