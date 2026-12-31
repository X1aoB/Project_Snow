// Explicit integration check against pinned, read-only inputs. No live origins.
const assert = require('node:assert/strict');
const { execFileSync } = require('node:child_process');
const { createHash } = require('node:crypto');
const { readFileSync } = require('node:fs');
const { extname, join } = require('node:path');
const { chromium } = require('playwright');

const web = '00b14ed336e6a7449b142e719e3bcb8c6cd5fe2c';
const mobile = '01427867fe0d0a1d14c65de66d5bf90c678fca64';
const bundle = '9fd346b8246679154805a1b2043e68e371a04890bebfa75466cdf834d03bb09a';
const dir = join(__dirname, '..');
const digest = bytes => createHash('sha256').update(bytes).digest('hex');
const mime = {
  '.html':'text/html; charset=utf-8', '.css':'text/css', '.js':'text/javascript',
  '.mjs':'text/javascript', '.json':'application/json', '.woff2':'font/woff2',
  '.png':'image/png', '.webp':'image/webp', '.svg':'image/svg+xml', '.ico':'image/x-icon',
};
const site = new Map();
for (const line of readFileSync(join(dir,'site.sha256'),'utf8').trimEnd().split(/\r?\n/)) {
  const [hash, name] = line.split('  ');
  assert.match(name, /^site\/[\w/-]+\.[a-z]+$/);
  const data = readFileSync(join(dir,name));
  assert.equal(digest(data),hash,name);
  site.set(name==='site/index.html' ? '/official/' : name.replace('site/','/official/'),data);
}
assert.equal(site.size,22);

function front(root) {
  const manifest = JSON.parse(readFileSync(join(root,'frontend-bundle-manifest.json')));
  assert.equal(manifest.source_commit,web);
  assert.equal(manifest.identity.bundle_sha256,bundle);
  assert.equal(digest(JSON.stringify(manifest.files)),bundle);
  const files = new Map();
  for (const item of manifest.files) {
    const name = item.path.replace(/^(?:public_frontend|frontend)/,'');
    const data = readFileSync(join(root,item.path));
    assert.equal(digest(data),item.sha256,item.path);
    files.set(name==='/index.html' ? '/' : name,data);
  }
  return files;
}

// Load the actual JS hooks injected by the pinned native viewer. Its request
// interception and system toolbar are outside the scope of a browser check.
function viewerSource() {
  const path = 'App/mobile/android/app/src/release/java/com/projectsnow/mobile/OfficialPage.kt';
  const text = execFileSync('git',['show',mobile+':'+path],{cwd:dir,encoding:'utf8'});
  const constant = name => text.split('const val '+name+' = """')[1].split('"""')[0];
  return {
    close:constant('CLOSE_LAYER'), enter:constant('RETURN_LINK'),
    origin:text.match(/const val ORIGIN = "([^"]+)"/)[1],
    csp:text.match(/"Content-Security-Policy" to "([^"]+)"/)[1],
  };
}

async function isolated(browser, origin, mobileView, dispatch, check) {
  const context = await browser.newContext({
    offline:true, serviceWorkers:'block', hasTouch:mobileView, isMobile:mobileView,
    locale:'zh-CN', timezoneId:'Asia/Shanghai', reducedMotion:mobileView?'no-preference':'reduce',
    viewport:mobileView ? {width:390,height:754} : {width:1366,height:768},
  });
  const issues = [], hits = new Set();
  const page = await context.newPage();
  page.setDefaultTimeout(7000);
  page.on('pageerror',error=>issues.push(error.name));
  page.on('console',message=>{if (message.type()==='error') issues.push('console error');});
  page.on('download',()=>issues.push('unexpected download'));
  await context.routeWebSocket('**/*', socket=>{issues.push('socket');socket.close();});
  await context.route('**/*', async route=>{
    const req=route.request(), url=new URL(req.url()), path=url.pathname;
    const reply = (data,headers={})=>route.fulfill({
      body:data, contentType:mime[extname(path)] || mime['.html'], headers,
    });
    if (url.origin===origin && !url.search) {
      hits.add(path);
      const result=dispatch(route,req.method(),path,reply);
      if (result) return result;
    }
    issues.push('request outside fixture');
    return route.abort();
  });
  try {
    await check(page,hits);
    assert.equal(context.pages().length,1);
    assert.deepEqual(issues,[]);
  } finally {
    await context.close();
  }
}

async function roundTrip(browser,root) {
  const files=front(root);
  const origin='http://localhost:57426';
  const requests=[];
  const fixtures={
    '/public/v1/config':{app_version:'2.0.0',accounts:{enabled:false},providers:[]},
    '/public/v1/characters':{characters:[{character_id:'1234567890ab',display_name:'测试'}]},
    '/public/v1/build-info':{app_version:'2.0.0'},
  };
  await isolated(browser,origin,false,(route,method,path,reply)=>{
    if (path==='/') requests.push(method);
    if (method==='HEAD' && path==='/official/index.html') return route.fulfill({status:200,body:''});
    if (method==='HEAD' && path==='/')
      return route.fulfill({status:200,headers:{'X-Snow-Preview':'integrated-v1','Cache-Control':'no-store'}});
    if (method==='POST' && path==='/public/v1/presence/resolve')
      return route.fulfill({json:{state_package:Buffer.from('{"presence":{}}').toString('base64url')}});
    if (method!=='GET') return;
    if (site.has(path)) return reply(site.get(path));
    if (files.has(path)) return reply(files.get(path));
    if (Object.hasOwn(fixtures,path)) return route.fulfill({json:fixtures[path]});
  },async (page,hits)=>{
    await page.addInitScript(()=>localStorage.setItem('project-snow-public:welcome:2','seen'));
    await page.clock.setFixedTime(new Date('2027-03-21T17:30:00+08:00'));
    const greet=page.getByRole('button',{name:'和小吉打招呼'});
    await page.goto(origin+'/');
    await greet.click();
    assert.ok(hits.has('/app.d5b4db52fe7918f4.js'));
    assert.equal(await page.locator('.xiaoji-sheet h2').innerText(),'晚上好，分析员');
    await page.getByRole('link',{name:'去官网看看'}).click();
    await page.waitForURL(origin+'/official/');
    assert.deepEqual(requests,['GET']);
    await page.locator('button[data-web]').click();
    await page.locator('#access a[href="/"]').waitFor();
    assert.match(await page.locator('#access-status').innerText(),/模拟线路.*真实 API Key.*临时体验记录/);
    await page.locator('#access a[href="/"]').click();
    await page.waitForURL(origin+'/');
    await greet.click();
    await page.getByRole('link',{name:'去官网看看'}).click();
    await page.waitForURL(origin+'/official/');
    assert.deepEqual(requests,['GET','HEAD','GET']);
  });
}

async function embedded(browser) {
  const shell=viewerSource();
  const {viewerFiles}=await import('../preview/inventory.mjs');
  const allowed=new Set(viewerFiles.map(p=>p==='index.html'?'/official/':'/official/'+p));
  assert.equal(allowed.size,15);
  assert.ok([...allowed].every(p=>site.has(p)&&site.get(p).length<4194304));
  let handled=0;
  await isolated(browser,shell.origin,true,(route,method,path,reply)=>{
    if (method!=='GET') return;
    if (allowed.has(path)) return reply(site.get(path),{
      'Cache-Control':'private, no-store','Content-Security-Policy':shell.csp,
      'Referrer-Policy':'no-referrer','X-Content-Type-Options':'nosniff',
    });
    if (path==='/' && route.request().isNavigationRequest()) {
      ++handled;
      return route.fulfill({status:204});
    }
  },async (page,hits)=>{
    await page.clock.install({time:new Date('2027-03-21T08:00:00Z')});
    await page.clock.pauseAt(new Date('2027-03-21T08:01:00Z'));
    await page.goto(shell.origin+'/official/');
    assert.equal(await page.evaluate(()=>typeof window.SnowNative),'undefined');
    const back=()=>page.evaluate(shell.close);
    await page.evaluate(shell.enter);
    await page.locator('#nav-toggle').tap();
    await page.locator('#site-nav.open').waitFor();
    assert.equal(await back(),true);
    assert.equal(await back(),false);
    await page.locator('button[data-android]').tap();
    const dialog=page.locator('#access[open]');
    assert.match(await dialog.innerText(),/检查应用更新/);
    assert.match(await dialog.innerText(),/返回终端/);
    assert.equal(await dialog.locator('a').count(),0);
    assert.equal(await back(),true);
    await dialog.waitFor({state:'hidden'});
    assert.deepEqual(await page.locator('#gallery-slides').evaluate(el=>[
      el.content.querySelectorAll('[data-slide]').length,el.content.querySelectorAll('[data-extended]').length,
    ]),[7,0]);
    assert.equal(await page.locator('#character-stage canvas, .author-links a, #gallery [data-extended]').count(),0);
    assert.equal(await page.locator('[data-stage-still]').isVisible(),true);
    assert.equal(await page.locator('.author-links [data-profile]').count(),3);
    assert.equal(await page.locator('#local-line-info').isVisible(),false);
    assert.ok(await page.locator('.author-links [data-profile]>span').evaluateAll(
      spans=>spans.every(span=>getComputedStyle(span).userSelect!=='none')));
    const gallery=page.locator('#gallery-open');
    await gallery.focus();
    const expected=['web-home','android-home','web-poll','android-wardrobe','web-map','web-scenery','android-activities'];
    await page.keyboard.press('Home');
    for (const [index,key] of expected.entries()) {
      if(index) await page.keyboard.press('ArrowRight');
      await page.locator('#gallery[data-current="'+key+'"][data-image-state=ready]').waitFor();
      assert.equal(await page.locator('#shot').getAttribute('src'),'./media/screens/'+key+'.webp');
      assert.equal(await page.locator('#gallery button:visible').count(),1);
    }
    assert.deepEqual([...hits].sort(),[...allowed].sort());
    await page.locator('#gallery-open').tap();
    assert.equal(await back(),true);
    assert.equal(await back(),false);
    await page.locator('footer a[href="#home"]').tap();
    await page.waitForFunction(()=>window.scrollY<2);
    const play=page.locator('button[data-web]');
    await play.evaluate(button=>button.click());
    assert.match(await dialog.innerText(),/返回终端/);
    assert.equal(handled,0);
    assert.equal(await back(),true);
    const [response]=await Promise.all([page.waitForResponse(shell.origin+'/'),play.tap()]);
    assert.equal(response.status(),204);
    assert.equal(handled,1);
  });
}

async function main() {
  if (!process.argv[2]) throw Error('Pass the verified 2.0.0 formal front-2 ui directory.');
  const browser=await chromium.launch({args:['--disable-background-networking','--host-resolver-rules=MAP * ~NOTFOUND']});
  try {
    await roundTrip(browser,process.argv[2]);
    console.log('PASS 2.0.0 formal front-2 greeting, same-tab site, HEAD and game round trip');
    await embedded(browser);
    console.log('PASS Android 9 source hooks, exactly 15 viewer files, seven screenshots, selectable author addresses and native controls');
  } finally {
    await browser.close();
  }
}
main().catch(error=>{
  console.error(error.name + ': ' + error.message.split('\n')[0]);
  const line = error.stack?.match(/verify-handoffs\.cjs:(\d+):/);
  if (line) console.error('Check line ' + line[1] + ' in the local verification script.');
  process.exitCode=1;
});
