// Real packaged MP4s, isolated loopback server and an intercepted Bilibili destination.
// Usage: node tests/verify-film.cjs <assembled candidate> <fresh evidence directory>
'use strict';
const assert = require('node:assert/strict');
const { chromium } = require('playwright');
const { createHash } = require('node:crypto');
const { readFileSync, writeFileSync, mkdirSync, realpathSync } = require('node:fs');
const { join, resolve } = require('node:path');
const { pathToFileURL } = require('node:url');
const pack = realpathSync(process.argv[2]);
const dest = resolve(process.argv[3]);
const external = 'https://www.bilibili.com/video/BV1zSUxzyEER/';
const sha = bytes => createHash('sha256').update(bytes).digest('hex');
const report = { site:sha(readFileSync(join(pack,'site.sha256'))), scenarios:[] };
const read = name => readFileSync(join(pack,'site',name));
const write = (name,data) => writeFileSync(join(dest,name),data,{flag:'wx'});

async function run(){
  const { startPreview } = await import(pathToFileURL(join(pack,'preview/server.mjs')).href);
  mkdirSync(dest);
  const b = await chromium.launch({channel:'chromium',args:[
    '--disable-background-networking','--no-proxy-server','--mute-audio',
    '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1']});
  const { server,url } = await startPreview({authorize:async()=>true});
  const origin = new URL(url).origin;
  const manifest = JSON.parse(readFileSync(join(pack,'mount.json')));
  const films = manifest.files.filter(f=>f.path.includes('/film/'));
  assert.equal(films.length,3);
  let auth;
  try{
    for(const f of films){
      const denied = await fetch(url+f.path.slice(5),{headers:{Range:'bytes=0-4'}});
      assert.equal(denied.status,403);
      await denied.body.cancel();
    }
    for(const [width,height] of [[1440,900],[390,844],[320,640],[568,320]]){
      const mobile=width<900;
      const c=await b.newContext({viewport:{width,height},hasTouch:mobile,isMobile:mobile,locale:'zh-CN',
        serviceWorkers:'block', reducedMotion:'reduce'});
      const p=await c.newPage();
      // Fix only network hints. Playback and the HTTP transfer remain real.
      await p.addInitScript(slow=>Object.defineProperty(navigator,'connection',{value:{
        effectiveType:slow?'3g':'4g',downlink:slow?2:12,saveData:false
      }}),mobile);
      p.setDefaultTimeout(12000);
      const errors=[],clicks=[],hits=[],row={width,height,errors,clicks,hits};
      const snap=async name=>write(width+'-'+name+'.png',await p.screenshot());
      if(auth)await c.addCookies(auth);
      p.on('pageerror',e=>errors.push(e.name));
      p.on('response',res=>{
        const u=new URL(res.url());
        if(u.pathname.includes('/film/')) hits.push([u.pathname.split('/').pop(),res.status()]);
      });
      // Never contact a third party. Fulfil only the explicit destination locally.
      await c.route(u=>u.origin!==origin,r=>{
        const q=r.request();
        if(q.url()!==external || q.headers().referer || q.headers().authorization || !q.isNavigationRequest()){
          errors.push('unexpected outbound request');return r.abort();
        }
        clicks.push(q.url());
        return r.fulfill({contentType:'text/html',body:'<!doctype html><title>isolated</title>'});
      });
      await p.goto(url);
      await p.locator('#trailer-slot button').waitFor();
      if(!auth){
        auth=await c.cookies();
        assert.equal(auth.length,2);
        for(const f of films.filter(f=>f.mime==='video/mp4')){
          const path=url+f.path.slice(5);
          const r=await c.request.get(path,{headers:{Range:'bytes=100-8191'}});
          assert.equal(r.status(),206);
          assert.equal(r.headers()['content-range'],'bytes 100-8191/'+f.bytes);
          assert.equal(r.headers()['content-type'],'video/mp4');
          assert.deepEqual(await r.body(),read(f.path.slice(5)).subarray(100,8192));
          const o=await c.request.get(path,{headers:{Range:'bytes='+f.bytes+'-'}});
          assert.equal(o.status(),416);
        }
      }
      const dialog=p.locator('#film-player'), trigger=p.locator('#trailer-slot button');
      const video=dialog.locator('video'), quality=dialog.locator('select'), link=dialog.locator('a');
      const close=dialog.locator('.film-bar button');
      assert.deepEqual(hits,[]);
      assert.equal(await p.locator('video').count(),0);
      assert.deepEqual(clicks,[]);
      const press=locator=>mobile ? locator.tap():locator.press('Enter');
      await press(trigger);
      await p.waitForFunction(()=>document.querySelector('video')?.currentTime>.32);
      const state=()=>video.evaluate(v=>({time:v.currentTime,width:v.videoWidth,height:v.videoHeight,
        frames:v.getVideoPlaybackQuality().totalVideoFrames,dropped:v.getVideoPlaybackQuality().droppedVideoFrames,
        audio:v.webkitAudioDecodedByteCount,paused:v.paused,inline:v.playsInline,controls:v.controls,
        duration:v.duration,muted:v.muted,rate:v.playbackRate}));
      row.initial=await state();
      assert.ok(row.initial.controls && row.initial.inline && !row.initial.paused && !row.initial.muted);
      assert.ok(row.initial.frames>1 && row.initial.audio>0);
      assert.equal(row.initial.width, mobile?1280:1920);
      assert.ok(Math.abs(row.initial.duration-206.133333)<.01);
      assert.equal(await link.textContent(),'在 B 站观看');
      assert.equal(await link.getAttribute('href'),external);
      assert.equal(await link.getAttribute('rel'),'noopener noreferrer');
      assert.equal(await link.getAttribute('target'),'_blank');
      assert.equal(await link.getAttribute('referrerpolicy'),'no-referrer');
      row.layout=await dialog.evaluate(d=>[...d.querySelectorAll('.film-bar h2,.film-bar a,select,.film-bar button,video')].map(el=>{
        const {x,y,width,height}=el.getBoundingClientRect();
        return {x,y,width,height};
      }));
      for(const [i,box] of row.layout.entries()){
        assert.ok(box.x>=-1&&box.y>=-1&&box.x+box.width<=width+1&&box.y+box.height<=height+1);
        if(i>=1&&i<=3)assert.ok(box.height>=40&&(row.layout[i-1].width<=1||box.x+.5>=row.layout[i-1].x+row.layout[i-1].width));
      }
      assert.deepEqual(clicks,[]);
      await snap('playing');
      await video.focus();
      await p.keyboard.press('Space');
      await p.waitForFunction(()=>document.querySelector('video').paused);
      await video.evaluate(v=>{v.currentTime=184;v.muted=true;v.playbackRate=1.25;});
      await p.waitForFunction(()=>{const v=document.querySelector('video');return !v.seeking&&v.readyState>=2;});
      const first=await quality.inputValue(), other=first==='720p'?'1080p':'720p';
      await quality.selectOption(other);
      await p.waitForFunction(()=>{const v=document.querySelector('video');return v.readyState>=2&&!v.seeking&&v.currentTime>183.9;});
      row.pausedSwitch=await state();
      assert.ok(row.pausedSwitch.paused && row.pausedSwitch.muted && row.pausedSwitch.rate===1.25);
      assert.ok(Math.abs(row.pausedSwitch.time-184)<.03 && row.pausedSwitch.width!==row.initial.width);
      await snap('credit');
      await video.focus();
      await p.keyboard.press('Space');
      await p.waitForFunction(()=>document.querySelector('video').currentTime>184.15);
      const before=(await state()).time;
      await quality.selectOption(first);
      await p.waitForFunction(t=>document.querySelector('video').currentTime>t+.15,before);
      row.playingSwitch=await state();
      assert.ok(!row.playingSwitch.paused && row.playingSwitch.time<before+2 && row.playingSwitch.width===row.initial.width);
      await video.evaluate(v=>v.requestFullscreen());
      await p.waitForFunction(()=>document.fullscreenElement?.tagName==='VIDEO');
      row.fullscreen=true;
      await snap('fullscreen');
      await p.evaluate(()=>document.exitFullscreen());
      await video.evaluate(v=>v.pause());
      const [popup]=await Promise.all([p.waitForEvent('popup'),press(link)]);
      await popup.waitForLoadState();
      assert.equal(await popup.evaluate(()=>window.opener===null && document.referrer===''),true);
      await popup.close();
      assert.deepEqual(clicks,[external]);
      await p.bringToFront();
      await video.evaluate(v=>v.play());
      const old=await video.elementHandle();
      if(mobile)await close.tap();else await p.keyboard.press('Escape');
      await dialog.waitFor({state:'hidden'});
      await p.waitForFunction(()=>!document.querySelector('video'));
      assert.ok(await old.evaluate(v=>v.paused && !v.hasAttribute('src') && !v.isConnected));
      assert.ok(await trigger.evaluate(t=>t===document.activeElement));
      const n=hits.filter(([f])=>f.endsWith('.mp4')).length;
      await p.goto(url+'#trailer');
      const cover=dialog.locator('.film-poster');
      await cover.waitFor();
      await cover.locator('img').evaluate(i=>i.decode());
      await p.waitForTimeout(400);
      assert.equal(await video.count(),0);
      assert.equal(hits.filter(([f])=>f.endsWith('.mp4')).length,n);
      await snap('poster');
      await press(cover);
      await p.waitForFunction(()=>document.querySelector('video')?.currentTime>.15);
      await close.click();
      await p.waitForFunction(()=>location.hash===''&&!document.querySelector('video'));
      if(width===1440){
        await p.route('**/*.mp4',r=>r.fulfill({status:403,body:'unavailable'}),{times:1});
        await trigger.click();
        await dialog.locator('.film-status:not([hidden])').waitFor();
        await dialog.locator('.film-status button').click();
        await p.waitForFunction(()=>document.querySelector('video')?.currentTime>.1);
        await close.click();
        row.manualRecovery=true;
      }
      assert.deepEqual(errors,[]);
      report.scenarios.push(row);
      console.log('PASS',width,JSON.stringify(row.initial));
      await c.close();
    }
  }finally{
    write('film.json',JSON.stringify(report,null,2));
    server.closeAllConnections();server.close();
    await b.close();
  }
}
run().catch(e=>{console.error(e.message.slice(0,400),e.stack?.match(/verify-film\.cjs:(\d+):/)?.[1]);process.exitCode=1;});
