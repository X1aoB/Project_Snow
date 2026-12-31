// Isolated acceptance tests. No application server, user profile or production calls.
const { test, before, after } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync, readdirSync, existsSync, lstatSync } = require('node:fs');
const { join, relative, sep } = require('node:path');
const { pathToFileURL } = require('node:url');
const { createHash } = require('node:crypto');
const { chromium } = require('playwright');

const dir = join(__dirname, '..');
const site = join(dir, 'site');
const chapters = {
  messages: ['web-home', 'android-home', 'android-chat', 'android-group'],
  meeting: ['web-face', 'web-gathering', 'web-poll', 'android-wardrobe'],
  daily: ['web-map', 'web-scenery', 'android-activities', 'web-journal'],
};
const slides = Object.values(chapters).flat();
const chapterLabels = {messages:'通讯器', meeting:'见面与小聚', daily:'基地日常'};
const authors = ['https://xiaob.dev/','https://space.bilibili.com/91372056','https://github.com/X1aoB'];
function labelFor(key) {
  const chapter=Object.keys(chapters).find(group=>chapters[group].includes(key));
  return chapterLabels[chapter]+' · '+(key.startsWith('android-')?'手机端':'网页端');
}

async function currentFrame(page,key) {
  const gallery=page.locator('#gallery[data-image-state=ready]');
  await gallery.waitFor({state:'attached'});
  const img=page.locator('#shot');
  assert.equal(await img.getAttribute('src'),'./media/screens/'+key+'.webp');
  assert.equal(await gallery.getAttribute('data-current'),key);
  assert.equal(await page.locator('#shot-source').innerText(),labelFor(key));
  assert.ok(await img.evaluate(el=>el.complete && el.naturalWidth>0 && el.naturalHeight>0));
}

async function pictureGeometry(page, selector, key) {
  const rect=await page.locator(selector).evaluate(async img=>{
    await img.decode();
    const css=getComputedStyle(img);
    const paired=img.closest('[data-flow]');
    const box=img.getBoundingClientRect();
    const left=paired?.querySelector('.flow-image').getBoundingClientRect();
    if(left && (left.left<0 || left.right>innerWidth || left.bottom>box.top+1 && left.right>box.left+1)) throw Error('Pair collision');
    const scale=Math.min(box.width/img.naturalWidth,box.height/img.naturalHeight);
    return { fit:css.objectFit, position:css.objectPosition, x:(Math.min(left?.left??box.left,box.left)+Math.max(left?.right??box.right,box.right))/2,
      center:document.documentElement.clientWidth/2, height:innerHeight,
      natural:img.naturalWidth/img.naturalHeight, drawn:scale*img.naturalWidth,
      transformed:css.transform, overflow:document.documentElement.scrollWidth>innerWidth };
  });
  assert.equal(rect.fit,'contain');
  assert.equal(rect.position,'50% 50%');
  assert.equal(rect.transformed,'none');
  assert.equal(rect.overflow,false);
  assert.ok(Math.abs(rect.x-rect.center)<=1,'picture center '+JSON.stringify(rect));
  assert.ok(Math.abs(rect.natural-(key.startsWith('web-')?1.6:390/844))<.01,key);
  const width=2*rect.center;
  if(width<=430 && rect.height>=560 && key.startsWith('android-')) {
    assert.ok(rect.drawn>=Math.min(width*.55,rect.height*.25)-1,'phone picture too small '+JSON.stringify(rect));
  }
}
const approved = ['index.html', 'main.css', 'main.js', 'access.css', 'access.js', 'stage.css', 'stage.js',
  'media/mia.webp', 'media/xiaoji.png', 'media/summit.webp',
  ...slides.map(key => 'media/screens/' + key + '.webp')];
const files = root => readdirSync(root, { recursive: true }).filter(f =>
  !lstatSync(join(root, f)).isDirectory()).map(f => f.split(sep).join('/'));
const first = page => page.locator('h1').first();
const desktop = {width: 1440, height: 900};
let browser, server, url, authorization;

before(async () => {
  const { startPreview } = await import('../preview/server.mjs');
  browser = await chromium.launch();
  ({server, url} = await startPreview({ authorize: async () => true }));
});
after(async () => {
  await browser?.close();
  server?.closeAllConnections();
  server?.close();
});

test('exact private mount, no binaries beyond the approved still images', () => {
  assert.deepEqual(files(site).sort(), approved.slice().sort());
  const pins = approved.slice().sort().map(name => {
    const digest = createHash('sha256').update(readFileSync(join(site,name))).digest('hex');
    return digest + '  site/' + name;
  });
  assert.deepEqual(readFileSync(join(dir,'site.sha256'),'utf8').trimEnd().split(/\r?\n/), pins);
  const html = readFileSync(join(site, 'index.html'), 'utf8');
  assert.match(html,/欢迎回家，<em>分析员！<\/em>/);
  assert.doesNotMatch(html,/专属|配对|再坐五分钟|stage-picker|stage-name|仅限获准|尚未公开发布/);
  assert.match(html,/角色声音.*自己的阿里云百炼.*抽一个/);
  assert.match(html,/试听和合成新语音会消耗你自己的百炼额度/);
  assert.doesNotMatch(html, /<script(?![^>]+\bsrc=)|<style\b|\son\w+\s*=|<iframe|<video|<audio|(?:src|href)="https?:\/\//i);
  for (const name of approved) assert.ok(lstatSync(join(site, name)).isFile());
  const art = readFileSync(join(dir, 'ART.md'), 'utf8');
  for (const name of ['media/mia.webp', 'media/xiaoji.png', 'media/summit.webp']) {
    const digest = createHash('sha256').update(readFileSync(join(site, name))).digest('hex');
    assert.ok(art.includes(digest + '  ' + name), name);
  }
  for (const name of ['main.js', 'access.js', 'stage.js']) {
    const script = readFileSync(join(site, name), 'utf8');
    assert.doesNotMatch(script, /document\.cookie|sessionStorage|indexedDB|serviceWorker|sendBeacon|eval\(/);
  }
});

// The public source export contains only the film inventory. The private
// editorial archive has its own offline layout and timing tests.
if (files(join(dir, 'film')).length === 1) {
  test('published film inventory matches the reviewed release and excludes private drafts', () => {
    assert.deepEqual(files(join(dir, 'film')), ['assets.json']);
    const { files: media } = JSON.parse(readFileSync(join(dir, 'film', 'assets.json'), 'utf8'));
    assert.deepEqual(media.map(item => item.path), [
      'site/media/film/1080p.mp4', 'site/media/film/720p.mp4', 'site/media/film/poster.webp',
    ]);
    const pins = readFileSync(join(dir, 'full-site.sha256'), 'utf8').trimEnd().split(/\r?\n/);
    assert.deepEqual(pins.filter(line => line.includes('  site/media/film/')),
      media.map(item => item.sha256 + '  ' + item.path));
    assert.ok(media.every(item => Number.isSafeInteger(item.bytes) && item.bytes > 0 && /^[a-f0-9]{64}$/.test(item.sha256)));
    assert.ok(!pins.some(line => /\.(md|txt|cmd)$/i.test(line)));
  });
} else test('archived storyboard remains an offline 12-shot, 75-second draft with no embedded music', async t => {
  const film = join(dir, 'film');
  const pick = ending => join(film, files(film).find(name => name.endsWith(ending)));
  const md = readFileSync(pick('.md'), 'utf8');
  const html = readFileSync(pick('.html'), 'utf8');
  assert.doesNotMatch(html, /<(script|audio|video|iframe|embed|link|img)\b/i);
  const shots = [...md.matchAll(/^### (\d{2})\s+(\d\d):(\d\d)–(\d\d):(\d\d)/gm)];
  assert.equal(shots.length, 12);
  let time = 0;
  for (const [i, shot] of shots.entries()) {
    const [, id, a, b, c, d] = shot.map(Number);
    assert.equal(id, i+1);
    assert.equal(time, a * 60 + b);
    time = c * 60 + d;
    assert.ok(time > a * 60 + b);
  }
  assert.equal(time, 75);
  const page = await browser.newPage({offline: true, javaScriptEnabled: false, viewport:{width:320,height:700}});
  t.after(() => page.close());
  const requests = [];
  page.on('request', req => requests.push(req.url().split(':')[0]));
  await page.goto(pathToFileURL(pick('.html')).href);
  assert.deepEqual(requests, ['file']);
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 320);
  const body = await page.locator('body').innerText();
  for (const token of ['TheFatRat & Laura Brehm', '再坐五分钟', '1.4.1', '2.0.0', '接着聊', 'Android', '授权']) {
    assert.ok(body.includes(token) && md.includes(token), token);
  }
});

test('unapproved requests never receive site files, feed or APK', async () => {
  const {fullFiles}=await import('../preview/inventory.mjs');
  for (const name of ['/official/', ...fullFiles.map(p=>'/official/'+p),
    '/downloads/android/current.json', '/downloads/android/Xiaoji-2.0.0-9.apk']) {
    const r = await fetch(new URL(name, url), {redirect:'manual'});
    assert.equal(r.status, 403, name);
    assert.match(r.headers.get('cache-control'), /no-store/);
    assert.equal(r.headers.has('access-control-allow-origin'), false);
    await r.body?.cancel();
  }
});

// The synthetic gate issues only HttpOnly cookies. Keep them in this test process.
async function approval() {
  const context = await browser.newContext({serviceWorkers:'block'});
  try {
    const page = await context.newPage();
    await context.route('**/*', r => new URL(r.request().url()).origin === new URL(url).origin
      ? r.continue() : r.abort());
    await page.goto(url);
    await page.locator('#access').waitFor({state:'attached',timeout:6000});
    const cookies = await context.cookies();
    assert.equal(cookies.length, 2);
    assert.ok(cookies.every(c=>c.httpOnly && c.sameSite==='Strict'));
    assert.equal(await page.evaluate(()=>document.cookie),'');
    return cookies;
  } finally {
    await context.close();
  }
}

async function open(t, viewport, {file=false, touch=false, scripts=true, reduced=false, clock=false}={}) {
  const context = await browser.newContext({ viewport, hasTouch:touch, isMobile:touch, offline:file,
    serviceWorkers:'block', javaScriptEnabled:scripts, locale:'zh-CN',
    reducedMotion: reduced ? 'reduce' : 'no-preference' });
  if (!file) await context.addCookies(await (authorization ??= approval()));
  const page = await context.newPage();
  page.setDefaultTimeout(6000);
  if (clock) {
    await page.clock.install({time:new Date('2027-03-21T08:00:00Z')});
    await page.clock.pauseAt(new Date('2027-03-21T08:01:00Z'));
  }
  const faults = [], hits = new Set();
  const allowed = new URL(url);
  const target = file ? pathToFileURL(join(site, 'index.html')).href : url;
  await context.route('**/*', route => {
    const address = new URL(route.request().url());
    if ((file && address.protocol === 'file:') || (!file && address.origin === allowed.origin)) {
      return route.continue();
    }
    faults.push('external request');
    return route.abort();
  });
  page.on('pageerror', e => faults.push(e.name));
  page.on('response', r => {
    const p = new URL(r.url()).pathname;
    if (r.status() >= 400) faults.push([p.split('/').pop(), r.status()]);
    if (!file) hits.add(p);
  });
  page.on('console', m => {
    if (m.type() === 'error') faults.push('console error');
  });
  t.after(async () => {
    await context.close();
    assert.deepEqual(faults, []);
  });
  await page.goto(target);
  await first(page).waitFor();
  await page.waitForLoadState('load');
  assert.equal((await first(page).innerText()).replace(/\s/g, ''), '小吉终端');
  assert.match(await page.locator('meta[name=description]').getAttribute('content'), /欢迎回家，分析员！/);
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
  assert.equal(await page.locator('img:not([alt])').count(), 0);
  assert.equal(await page.locator('a[href^="#"]').evaluateAll(links =>
    links.every(link => !!document.getElementById(link.hash.slice(1)))), true);
  if (!file) assert.equal(await page.evaluate(() => document.cookie), '');
  assert.equal(await page.evaluate(() => new Set([...document.querySelectorAll('[id]')].map(el=>el.id)).size
    === document.querySelectorAll('[id]').length), true);
  assert.ok([...hits].every(p=>p.startsWith('/official/')), 'eager request outside the official mount');
  return page;
}

const snap = async (page, label) => {
  const root = process.env.OFFICIAL_REVIEW_DIR;
  if (!root) return;
  assert.ok(existsSync(root) && relative(join(dir,'..','..'),root).startsWith('..'));
  const png = await page.screenshot({animations:'disabled'});
  require('node:fs').writeFileSync(join(root,label+'.png'),png,{flag:'wx'});
};

for (const [width,height,touch] of [[320,640,true],[390,844,true],[768,1024,true],
  [568,320,true],[844,390,true],[1280,720,false],[1440,900,false],[1920,1080,false]]) {
  test('layout and isolated entry at ' + width + '×' + height, async t => {
    const p = await open(t, {width,height}, {touch,reduced:true});
    const web = p.locator('button[data-web]').first(), app = p.locator('button[data-android]').first();
    for (const cta of [web,app]) {
      assert.ok(await cta.isEnabled());
      const rect = await cta.boundingBox();
      assert.ok(rect && rect.x >= 0 && rect.x+rect.width <= width+1 && rect.height >= 42);
      assert.ok(rect.y > 0 && rect.y + rect.height <= height, 'CTA outside initial viewport');
    }
    const running = await p.evaluate(() => document.getAnimations().filter(a =>
      a.playState==='running' && a.effect.getTiming().iterations===Infinity).length);
    assert.equal(running, 0);
    const geometry=await p.evaluate(()=>{
      const rect=sel=>document.querySelector(sel).getBoundingClientRect();
      const trailer=rect('#trailer-slot'), portrait=rect('[data-stage-still]'), buttons=rect('.actions');
      const clean=trailer.top>=buttons.bottom||trailer.bottom<=buttons.top||
        trailer.left>=buttons.right||trailer.right<=buttons.left;
      return {clean,belowChest:trailer.top>portrait.y+.41*portrait.height,
        inFrame:trailer.top>=0&&trailer.bottom<=innerHeight+1&&trailer.left>=0&&trailer.right<=innerWidth+1};
    });
    assert.deepEqual(geometry,{clean:true,belowChest:true,inFrame:true});
    assert.equal(await p.locator('#gallery').getAttribute('data-rotation'),'running');
    assert.equal(await p.locator('#album-toggle,#count,.timeline,.album-controls,#album-prev,#album-next,#gallery-open :not(img)').count(),0);
    assert.equal(await p.locator('#gallery-open img').count(),1);
    assert.equal(await p.locator('#character-stage canvas').count(),0);
    await snap(p, 'home-'+width);
    if (touch) await web.tap();
    else { await web.focus(); await p.keyboard.press('Enter'); }
    const dialog = p.locator('#access[open]');
    await dialog.waitFor();
    await p.waitForFunction(()=>document.querySelector('#access-status').textContent.includes('未接入'));
    assert.match(await dialog.innerText(), /本地|预览/);
    assert.equal(await dialog.locator('a[href="/"]').count(), 0);
    await p.keyboard.press('Escape');
    await dialog.waitFor({state:'hidden'});
    assert.ok(await web.evaluate(el => document.activeElement===el));
    assert.equal(p.url(), url);
  });
}

test('offline file and JavaScript-disabled previews stay readable', async t => {
  const bare = await open(t, desktop, {file:true,scripts:false});
  assert.ok(await bare.locator('body').innerText().then(body=>body.includes('小聚')));
  assert.equal(await bare.locator('button[data-web]:enabled, button[data-android]:enabled').count(), 0);
  assert.equal(await bare.locator('#shot').getAttribute('src'),'./media/screens/web-home.webp');
  assert.equal(await bare.locator('#shot').evaluate(el=>el.complete && el.naturalWidth>0),true);
  assert.ok((await bare.locator('#shot-title').innerText()).length>0);
  assert.equal(await bare.locator('#gallery button:enabled:visible,#gallery a:visible').count(),0);
  const page = await open(t, desktop, {file:true});
  await page.locator('button[data-android]').first().click();
  const dialogue = page.locator('#access[open]');
  assert.match(await dialogue.innerText(), /离线|文件|本地/);
  assert.equal(await dialogue.locator('a[download]').count(), 0);
});

test('a marked W04 loopback preview can return to the same tab, plain preview cannot', async t => {
  const page = await open(t,desktop,{reduced:true});
  const route = new URL('/',url);
  const calls = [];
  await page.route(route.href, r=>{
    const method=r.request().method();
    calls.push(method);
    if (method==='HEAD') return r.fulfill({status:200,headers:{
      'X-Snow-Preview':'integrated-v1','Cache-Control':'no-store'
    }});
    return r.fulfill({contentType:'text/html; charset=utf-8',body:'<!doctype html><meta charset="utf-8"><a href="/official/">小吉</a>'});
  });
  const entry=page.locator('[data-web]').first();
  await entry.click();
  const back=page.locator('#access[open] a[href="/"]');
  await back.waitFor();
  assert.match(await page.locator('#access-status').innerText(), /模拟线路.*不用填真实 API Key.*清除临时体验记录/);
  assert.deepEqual(calls,['HEAD']);
  await back.click();
  await page.waitForURL(route.href);
  assert.deepEqual(calls,['HEAD','GET']);
  assert.equal(page.context().pages().length,1);
  await page.getByRole('link',{name:'小吉'}).click();
  await page.waitForURL(url);
  await entry.waitFor();
  assert.deepEqual(calls,['HEAD','GET']);
  assert.equal(await page.evaluate(()=>document.cookie),'');
});

test('only the picture is clickable, all three groups have concise matching captions', async t=>{
  const page=await open(t,desktop,{reduced:true,clock:true});
  await enterAlbum(page);
  const gallery=page.locator('#gallery');
  const text=await gallery.textContent();
  assert.doesNotMatch(text,/合成测试数据|未做真机验收|前一轮|适配预览|第 [89] 版|新版预览/);
  assert.equal(await gallery.locator('[data-slide],[data-chapter],.chapter-body,.album-note,progress,[role=progressbar]').count(),0);
  assert.deepEqual(await gallery.locator('button:visible,a:visible,[role=button]:visible').evaluateAll(elements=>elements.map(el=>el.id)),['gallery-open']);
  const list=await page.locator('#gallery-slides').evaluate(el=>[...el.content.querySelectorAll('[data-slide]')].map(item=>({
    key:item.dataset.slide, group:item.dataset.chapter, source:item.dataset.source, alt:item.dataset.alt,
    summary:item.dataset.summary,title:item.textContent.trim()
  })));
  assert.deepEqual(list.map(row=>row.key),slides);
  for (const [i,row] of list.entries()) {
    if(i)await page.clock.fastForward(3000);
    const key=row.key;
    await currentFrame(page,key);
    assert.equal(row.group+' · '+row.source,labelFor(key));
    assert.equal((await page.locator('#shot-title').innerText()).trim(),row.title);
    assert.equal((await page.locator('#shot-summary').innerText()).trim(),row.summary);
    assert.ok(row.summary && row.title && row.alt);
    assert.equal(await page.locator('#shot').getAttribute('alt'),row.alt);
    assert.doesNotMatch(row.summary,/合成测试|真机验收|前一轮|适配预览|第 [89] 版|新版预览/);
    await pictureGeometry(page,'#shot',key);
  }
});

test('centered phone pictures stay large and proportional with one stable caption area',async t=>{
  const p=await open(t,{width:390,height:844},{touch:true,reduced:true,clock:true});
  for (const [width,height] of [[390,844],[360,740],[320,640],[568,320],[768,1024],[1280,720],[1440,900]]) {
    await p.setViewportSize({width,height});
    await enterAlbum(p);
    let previous;
    for (const key of slides) {
      await currentFrame(p,key);
      await pictureGeometry(p,'#shot',key);
      const frame=await p.locator('#gallery').boundingBox();
      if(previous)assert.ok(Math.abs(previous.height-frame.height)<=1,'unstable frame '+key+' at '+width);
      previous=frame;
      await p.clock.fastForward(3000);
    }
  }
});

test('the full picture supports keyboard navigation with just one close control',async t=>{
  const page=await open(t,desktop,{reduced:true,clock:true});
  await enterAlbum(page);
  const opener=page.locator('#gallery-open');
  await opener.focus();
  await page.keyboard.press('Enter');
  const viewer=page.locator('#viewer[open]');
  await viewer.waitFor();
  for (const key of slides) {
    await page.locator('#viewer[data-image-state=ready]').waitFor({state:'attached'});
    await currentFrame(page,key);
    assert.equal(await viewer.locator('button:visible').count(),1);
    assert.ok(await viewer.locator('[data-close]').isVisible());
    const label=await viewer.locator('#large-label').innerText();
    assert.ok(label.includes(await page.locator('#shot-title').textContent()));
    assert.ok(label.includes(labelFor(key)));
    assert.doesNotMatch(label,/\d+\s*\/\s*\d+/);
    await pictureGeometry(page,'#large-shot',key);
    await page.keyboard.press('ArrowRight');
  }
  await currentFrame(page,slides[0]);
  await page.keyboard.press('ArrowLeft');
  await currentFrame(page,slides.at(-1));
  await page.keyboard.press('Escape');
  await viewer.waitFor({state:'hidden'});
  assert.ok(await opener.evaluate(el=>document.activeElement===el));
});

test('mobile navigation and motion controls work with touch', async t => {
  const p = await open(t,{width:390,height:844},{touch:true,clock:true});
  const motion = p.locator('#motion-toggle');
  assert.equal(await motion.getAttribute('aria-pressed'),'true');
  await motion.tap();
  assert.equal(await motion.getAttribute('aria-pressed'),'false');
  await p.locator('#nav-toggle').tap();
  const gallery = p.locator('#site-nav a[href="#gallery"]');
  await gallery.tap();
  assert.equal(new URL(p.url()).hash,'#gallery');
  assert.equal(await p.locator('#nav-toggle').getAttribute('aria-expanded'),'false');
  await currentFrame(p,'web-home');
  const opener = p.locator('#gallery-open');
  await opener.scrollIntoViewIfNeeded();
  const {x, y, width, height} = await opener.boundingBox();
  const cdp = await p.context().newCDPSession(p);
  const swipe = (type,ratio) => cdp.send('Input.dispatchTouchEvent', {type,
    touchPoints: ratio ? [{x:x+width*ratio, y:y+height/2}] : []});
  await swipe('touchStart',.77);
  await swipe('touchMove',.47);
  await swipe('touchMove',.27);
  await swipe('touchEnd');
  const changed=p.locator('#shot[src$="android-home.webp"]');
  await changed.waitFor();
  await changed.evaluate(img=>img.decode());
  await p.locator('#gallery[data-image-state=ready]').waitFor({state:'attached'});
  await p.clock.runFor(60);
  assert.equal(await p.locator('#viewer[open]').count(),0);
  await cdp.detach();
  // Tapping the picture is the sole normal zoom affordance.
  await opener.tap();
  const viewer = p.locator('#viewer[open]');
  await viewer.waitFor();
  assert.equal(await viewer.locator('#large-shot').getAttribute('src'),await changed.evaluate(img=>img.src));
  assert.equal(await viewer.locator('button:visible').count(),1);
  await viewer.locator('[data-close]').tap();
  await viewer.waitFor({state:'hidden'});
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
});

async function enterAlbum(p) {
  const panel=p.locator('#gallery');
  await p.locator('#gallery-open').evaluate(el=>el.scrollIntoView({block:'center',behavior:'instant'}));
  await p.locator('#gallery[data-rotation=running][data-image-state=ready]').waitFor({state:'attached'});
  return panel;
}

test('the gallery starts before scrolling and keeps three-second slots across chapters',async t=>{
  const p=await open(t,desktop,{clock:true});
  await currentFrame(p,slides[0]);
  await p.clock.fastForward(2999);
  await currentFrame(p,slides[0]);
  await p.clock.fastForward(1);
  await currentFrame(p,slides[1]);
  const panel=await enterAlbum(p);
  await p.locator('#gallery-open').hover();
  assert.ok(await panel.evaluate(el=>el.matches(':hover')));
  for (const key of [...slides.slice(2),slides[0]]) {
    await p.clock.fastForward(3000);
    await currentFrame(p,key);
    assert.equal(await panel.getAttribute('data-rotation'),'running');
    assert.equal(await panel.locator('figcaption').getAttribute('aria-live'),'off');
  }
  await p.mouse.move(4,2);
  await p.clock.fastForward(3000);
  await currentFrame(p,slides[1]);
});

for(const touch of [true,false]) {
  test((touch?'touch':'mouse')+' selections and zoom keep the existing clock',async t=>{
    const p=await open(t,touch?{width:390,height:844}:desktop,{touch,clock:true});
    const panel=await enterAlbum(p);
    const press=button=>touch?button.tap():button.click();
    await p.clock.fastForward(2400);
    await panel.locator('#gallery-open').focus();
    for (const key of ['android-home','android-chat','android-group']) {
      await p.keyboard.press('ArrowRight');
      await currentFrame(p,key);
    }
    await p.clock.fastForward(599);
    await currentFrame(p,'android-group');
    await p.clock.fastForward(1);
    await currentFrame(p,'web-face');
    await press(panel.locator('#gallery-open'));
    const viewer=p.locator('#viewer[open][data-image-state=ready]');
    await viewer.waitFor();
    await p.clock.fastForward(3000);
    await viewer.waitFor();
    await currentFrame(p,'web-gathering');
    assert.ok(await viewer.locator('#large-shot').evaluate(el=>el.src.endsWith('/web-gathering.webp') && el.naturalWidth>0));
    await p.clock.fastForward(1950);
    await press(viewer.locator('[data-close]'));
    await p.locator('#viewer').waitFor({state:'hidden'});
    await p.clock.fastForward(1050);
    await currentFrame(p,'web-poll');
  });
}

test('keyboard focus, reduced motion and an off-screen album keep switching without effects',async t=>{
  const p=await open(t,desktop,{clock:true});
  const panel=await enterAlbum(p);
  await panel.locator('#gallery-open').focus();
  await p.keyboard.press('ArrowRight');
  await currentFrame(p,'android-home');
  await p.emulateMedia({reducedMotion:'reduce'});
  await p.locator('#motion-toggle[aria-pressed=false]').waitFor({state:'attached'});
  await p.clock.fastForward(3000);
  await currentFrame(p,'android-chat');
  assert.equal(await p.locator('#shot').evaluate(el=>el.getAnimations().length),0);
  assert.equal(await p.evaluate(()=>document.activeElement.id),'gallery-open');
  await p.evaluate(()=>window.scrollTo({top:0,behavior:'instant'}));
  await p.clock.fastForward(9000);
  await currentFrame(p,'web-gathering');
  assert.equal(await p.evaluate(()=>window.scrollY),0);
});

test('the three verified author destinations are user-activated only, with no referrer and no prefetch',async t=>{
  const origin='https://snow.xiaob.dev';
  const context=await browser.newContext({offline:true,serviceWorkers:'block',reducedMotion:'reduce'});
  t.after(()=>context.close());
  const {typeFor}=await import('../preview/inventory.mjs');
  const unexpected=[];
  const p=await context.newPage();
  p.on('pageerror',()=>unexpected.push('script error'));
  await context.route('**/*',route=>{
    const r=route.request(),u=new URL(r.url());
    const name=u.pathname.slice('/official/'.length)||'index.html';
    if (u.origin!==origin || r.method()!=='GET' || !u.pathname.startsWith('/official/') ||
        u.search || !approved.includes(name)) {
      unexpected.push('outside manifest');
      return route.abort();
    }
    return route.fulfill({contentType:typeFor(name),body:readFileSync(join(site,name))});
  });
  await p.goto(origin+'/official/');
  await p.locator('#jump-author').click();
  const links=await p.locator('.author-links a').evaluateAll(all=>all.map(a=>({
    href:a.href,target:a.target,rel:a.rel,referrer:a.referrerPolicy,address:a.querySelector('span').textContent,
  })));
  assert.deepEqual(links,authors.map(href=>({href,target:'_blank',rel:'noopener noreferrer',
    referrer:'no-referrer',address:href})));
  assert.equal(await p.locator('#local-line-info').isVisible(),false);
  assert.equal(await p.locator('[rel~="prefetch"],[rel~="preconnect"],[rel~="dns-prefetch"]').count(),0);
  assert.equal(await p.locator('meta[http-equiv="x-dns-prefetch-control"]').getAttribute('content'),'off');
  assert.deepEqual(unexpected,[]);
});

test('a reduced-motion page offers an explicit performance, a static mount reports the missing stage once',async t=>{
  const page=await open(t,desktop,{reduced:true});
  const toggle=page.locator('#motion-toggle');
  const paths=[];
  page.on('request',req=>{const name=new URL(req.url()).pathname;if(name.includes('/stage'))paths.push([req.method(),name]);});
  assert.ok(await toggle.isEnabled());
  assert.equal(await toggle.getAttribute('aria-pressed'),'false');
  assert.equal(await toggle.getAttribute('aria-label'),'仅播放本页角色演出');
  assert.equal(await page.evaluate(()=>performance.getEntriesByType('resource')
    .some(r=>new URL(r.name).pathname.includes('/stage'))),false);
  await toggle.focus();
  await page.keyboard.press('Space');
  await page.locator('#motion-toggle[aria-disabled=true]').waitFor();
  assert.equal(await toggle.getAttribute('aria-label'),'当前仅支持静态角色预览');
  assert.equal(await toggle.getAttribute('aria-pressed'),'false');
  assert.equal(await page.locator('html.moving,html[data-stage-motion],#character-stage canvas').count(),0);
  await page.keyboard.press('Space');
  assert.ok(await page.locator('[data-stage-still]').isVisible());
  assert.deepEqual(paths,[['HEAD','/official/stage.js']]);
  await page.emulateMedia({reducedMotion:'no-preference'});
  await page.locator('html.moving').waitFor({state:'attached'});
  assert.equal(await toggle.getAttribute('aria-disabled'),null);
  assert.equal(await toggle.getAttribute('aria-label'),'暂停动效');
  await toggle.click();
  assert.equal(await page.locator('html.moving').count(),0);
  assert.deepEqual(paths,[['HEAD','/official/stage.js']]);
});

test('motion preference changes live, source checkout keeps its static portrait', async t => {
  const page = await open(t,desktop);
  const toggle = page.locator('#motion-toggle');
  const moving = () => page.evaluate(() => document.getAnimations().filter(a =>
    a.playState==='running' && a.effect.getTiming().iterations===Infinity).length);
  const figure = page.locator('img[src$="/mia.webp"]');
  const box = await figure.boundingBox();
  assert.ok(await moving()>0);
  await page.mouse.move(1250,380);
  assert.deepEqual(await figure.boundingBox(),box);
  assert.equal(await figure.evaluate(el=>el.getAnimations().length),0);
  await page.emulateMedia({reducedMotion:'reduce'});
  await page.waitForFunction(()=>document.querySelector('#motion-toggle').getAttribute('aria-pressed')==='false');
  assert.equal(await moving(),0);
  await page.emulateMedia({reducedMotion:'no-preference'});
  await page.waitForFunction(()=>document.querySelector('#motion-toggle').getAttribute('aria-pressed')==='true');
  await toggle.focus();
  await page.keyboard.press('Space');
  assert.equal(await moving(),0);
});

test('phone-only setup explains the compatible base URL without turning examples into links', async t => {
  const p = await open(t, {width:320, height:640}, {touch:true, reduced:true});
  const help = p.locator('#guide details').filter({has:p.locator('summary', {hasText:'API'})});
  await help.locator('summary').tap();
  const text = await help.innerText();
  assert.match(text, /手机.*自己的 API Key.*无需连接电脑.*我的 → 通讯线路.*服务商.*填入 Key.*选好模型/);
  assert.match(text, /基础地址.*https:\/\/api\.example\.com\/v1.*保留 \/v1.*不用加 \/chat\/completions/);
  assert.match(text, /密钥和聊天内容会经过中转站/);
  assert.match(text, /「消息」.*收到回复.*群聊或小聚/);
  assert.match(text, /Codex 订阅.*需要电脑.*功能开放.*一次性代码.*电脑的连接器.*别把代码发给别人/);
  assert.match(text, /可能消耗额度.*按所选线路计费/);
  assert.equal(await help.locator('a, input, button, p:empty').count(), 0);
  assert.deepEqual(await help.locator('code').allTextContents(), [
    'https://api.example.com/v1', '/v1', '/chat/completions'
  ]);
  for (const width of [320, 360, 390]) {
    await p.setViewportSize({width, height:640});
    assert.ok(await help.evaluate(el => el.scrollWidth <= el.clientWidth &&
      document.documentElement.scrollWidth <= innerWidth), 'guide fits '+width+' px');
  }
});

test('only the first picture loads initially, guide and gameplay links reach their targets', async t => {
  const p=await open(t,desktop,{reduced:true});
  const startup = await p.evaluate(()=>[
    ...performance.getEntriesByType('navigation'),...performance.getEntriesByType('resource')
  ].map(r=>({file:new URL(r.name).pathname.split('/').pop(),bytes:r.encodedBodySize})));
  const bytes = startup.reduce((n,r)=>n+r.bytes,0);
  assert.ok(bytes>0 && bytes<=1250*1024, 'startup byte budget');
  assert.deepEqual(startup.filter(entry=>slides.some(key=>entry.file===key+'.webp')).map(entry=>entry.file),['web-home.webp']);
  t.diagnostic('Initial transfer body size at 1440×900, in bytes: '+bytes);
  await p.locator('#site-nav a[href="#gallery"]').click();
  assert.equal(new URL(p.url()).hash,'#gallery');
  await p.locator('#gallery-open').waitFor();
  const fee = p.locator('#guide summary').filter({hasText:'API'});
  const guide = await p.locator('#guide').textContent();
  assert.match(guide,/小吉教程」查看每个按钮怎么用/);
  assert.doesNotMatch(await p.locator('body').textContent(),/认路/);
  for (const action of ['小吉教程','现在同步','通讯线路','小聚回忆','角色手账','活动手账','从手机文件更新','通知权限','语音']) {
    assert.ok(guide.includes(action),action);
  }
  await fee.focus();
  await p.keyboard.press('Enter');
  assert.match(await p.locator('#guide details[open]').allInnerTexts().then(v=>v.join('')), /额度|计费/);
  assert.equal(await p.locator('#trailer, [href="#trailer"], #trailer-slot :is(button,a,video,iframe,audio)').count(),0);
  assert.match(await p.locator('#home .hero-stage #trailer-slot').innerText(),/snow\.xiaob\.dev\/official\/#trailer/);
  assert.doesNotMatch(await p.locator('#home').innerText(), /暂未发布/);
  assert.equal(await p.locator('#play #gallery [data-chapter]').count(),0);
  assert.equal(await p.locator('#guide summary').count(),9);
  const macHelp = p.locator('#guide details').filter({hasText:'在 Mac 上怎么安装和更新'});
  await macHelp.locator('summary').click();
  const macText = await macHelp.innerText();
  assert.match(macText,/关于本机.*Apple 芯片版.*Intel 版.*DMG.*应用程序.*重新下载/);
  assert.match(macText,/未经过 Apple 公证.*Safari.*添加到程序坞/);
  assert.match(guide, /Safari.*添加到主屏幕/);
  assert.match(guide, /海姆圈.*世界圈/);
  assert.match(await p.locator('#local-line-info').innerText(), /模拟线路.*不用填真实 API Key.*清除临时体验记录/);
  assert.equal(await p.locator('.author-links a').count(),0);
  assert.deepEqual(await p.locator('.author-links [data-profile]>span').allTextContents(),authors);
  await p.locator('#jump-author').click();
  assert.ok(await p.locator('#author-title').evaluate(el=>document.activeElement===el));
  await p.locator('footer a[href="#home"]').click();
  assert.equal(new URL(p.url()).hash,'#home');
});
