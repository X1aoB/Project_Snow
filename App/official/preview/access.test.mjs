import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { createRequire } from 'node:module';
import { after, before, test } from 'node:test';
import { runInNewContext } from 'node:vm';

const script = readFileSync(new URL('../site/access.js', import.meta.url), 'utf8');
const css = readFileSync(new URL('../site/access.css', import.meta.url), 'utf8');
const sha = bytes => createHash('sha256').update(bytes).digest('hex');

test('incremental SHA-256 matches node:crypto across padding boundaries and irregular chunks', () => {
  // Evaluate the exact implementation without adding a test export to the public page.
  const implementation = script.slice(script.indexOf('const K = new Uint32Array'), script.lastIndexOf('})();'));
  const Sha256 = runInNewContext(implementation + '\nSha256');
  for (const size of [0, 1, 55, 56, 63, 64, 65, 119, 120, 127, 128, 129, 1024 * 1024 + 317]) {
    const bytes = Buffer.alloc(size);
    for (let i = 0; i < size; i++) bytes[i] = (i * 147 + 73) % 256;
    for (const steps of [[size || 1], [1, 3, 53, 64, 66, 11, 257, 8319]]) {
      const digest = new Sha256();
      let cursor = 0;
      for (let i = 0; cursor < size; i++) {
        const next = cursor + steps[i % steps.length];
        digest.update(bytes.subarray(cursor, next));
        cursor = next;
      }
      assert.equal(digest.hex(), sha(bytes), 'bytes ' + size);
    }
  }
});

// Isolated Chromium context. All documents are fulfilled in memory. Only the
// synthetic Windows package test permits HEAD and GET on its loopback socket.
const chromium = createRequire(import.meta.url)('playwright').chromium;
const content = Array.from({ length: 513 }, (_, i) => (37 * i) % 256);
const manifest = {
  version: '2.0.0', code: 12, package: 'com.projectsnow.mobile', debuggable: false,
  signer_sha256: '503d1b127919245b48662d0a325fb4db5f5905fb2e5fb15f905112795d4ad5ce',
  apk_bytes: content.length, sha256: sha(Buffer.from(content)), url: 'https://untrusted.invalid/',
};
const current = '/downloads/android/current.json';
const apk = '/downloads/android/Xiaoji-2.0.0-12.apk';
const windowsFile = 'Xiaoji-2.1.0-win32-x64-unsigned.exe';
const windowsPath = '/downloads/desktop/test/' + windowsFile;
const windowsMetadata = {
  'Content-Type': 'application/vnd.microsoft.portable-executable',
  'Content-Disposition': 'attachment; filename=' + windowsFile,
  'Content-Length': String(content.length),
  'X-Snow-Windows-Test': '2.1.0 win32-x64 unsigned ' + content.length + ' ' + manifest.sha256,
};
const viewerEntry = 'https://appassets.androidplatform.net/official/';
let browser;
before(async () => { browser = await chromium.launch(); });
after(async () => { await browser?.close(); });

async function pageFor(t, options = {}) {
  if (options.loopback) assert.match(options.loopback, /^http:\/\/127\.0\.0\.1:[0-9]+$/);
  const context = await browser.newContext({
    viewport: { width: 320, height: 590 }, serviceWorkers: 'block', offline: !options.loopback,
  });
  t.after(() => context.close());
  const page = await context.newPage();
  page.setDefaultTimeout(3500);
  const errors = [];
  page.on('pageerror', error => errors.push(error.name));
  t.after(() => assert.deepEqual(errors, []));
  const stub = '<!doctype html><meta charset="UTF-8"><link rel="stylesheet" href="/access.css">' +
    '<button disabled data-web>Web</button>' +
    (options.platforms
      ? '<button disabled data-android data-platforms><svg><use></use></svg><span>下载与安装<small>安卓 · iOS · 电脑</small></span></button>'
      : '<button disabled data-android>Android</button>') +
    '<dialog id="access" aria-labelledby="access-title" data-web-policy="public" data-android-policy="public"></dialog>' +
    '<script defer src="/access.js"></script>';
  const host = options.loopback || (options.mode === 'integrated' ? 'http://snow-preview-9327.localhost:9327' :
    options.mode === 'local' ? 'http://127.0.0.1:9327' : 'https://official.invalid');
  // Only shadow the location binding for a synthetic trusted, virtual or file case.
  // Keep the real document, requests and loaded resources isolated from production.
  const origin = options.mode === 'viewer' ? viewerEntry :
    options.mode === 'file' ? 'file:///' : 'https://snow.xiaob.dev';
  const adapted = ['integrated', 'local', 'unknown'].includes(options.mode) ? script :
    '(function(location) {\n' + script + '\n})(window.testAddress);';
  await context.route('**/*', route => {
    const address = new URL(route.request().url());
    if (address.origin !== host) {
      errors.push('unexpected origin');
      return route.abort();
    }
    if (options.loopback && address.pathname + address.search === windowsPath &&
        ['HEAD', 'GET'].includes(route.request().method())) {
      return route.continue();
    }
    if (address.pathname === '/access.css') return route.fulfill({ contentType: 'text/css', body: css });
    if (address.pathname === '/access.js') return route.fulfill({ contentType: 'text/javascript', body: adapted });
    if (options.nested && address.pathname === '/official/') {
      return route.fulfill({ contentType: 'text/html', body: '<iframe src="/child"></iframe>' });
    }
    if (address.pathname === '/official/' || (options.nested && address.pathname === '/child')) {
      return route.fulfill({ contentType: 'text/html', body: stub });
    }
    errors.push('unexpected request');
    return route.abort();
  });
  await page.addInitScript(({ content, manifest, options, origin }) => {
    window.testAddress = new URL(origin);
    window.testAddress.assign = path => { window.navigation = path; };
    window.plan = { ...options, manifest };
    window.recorded = [];
    window.result = { commits: 0, aborted: 0, bytes: 0, bridges: 0, revoked: 0 };
    Object.defineProperty(navigator, 'onLine', { get: () => !window.plan.offline });
    if (options.bridge) window.SnowNative = { postMessage: () => window.result.bridges++ };
    if (options.forbidBridge) Object.defineProperty(window, 'SnowNative', {
      get() { throw new Error('The virtual site cannot inspect native APIs'); },
    });
    if (options.webview) Object.defineProperty(navigator, 'userAgent', { value: 'Android 12; wv) Version/4.0' });
    const revoke = URL.revokeObjectURL;
    URL.revokeObjectURL = address => { window.result.revoked++; revoke(address); };
    window.showSaveFilePicker = options.picker ? async settings => {
      window.result.suggestedName = settings.suggestedName;
      return {
        createWritable: async () => new WritableStream({
          write(chunk) { window.result.bytes += chunk.length; },
          close() { window.result.commits++; },
          abort() { window.result.aborted++; },
        }),
      };
    } : undefined;

    const fetchLocal = window.fetch.bind(window);
    window.fetch = async (path, init) => {
      const { mode, cache, credentials, redirect, referrerPolicy, signal } = init;
      const call = { path, mode, method: init.method, cache, credentials, redirect, referrerPolicy, aborted: false };
      window.recorded.push(call);
      signal.addEventListener('abort', () => { call.aborted = true; });
      if (path === '/') {
        if (window.plan.holdPlay) await new Promise((resolve, reject) => {
          window.finishPlay = resolve;
          if (window.plan.timeout) signal.addEventListener('abort', () => reject(new DOMException('', 'AbortError')));
        });
        if (window.plan.error) throw new TypeError();
        const headers = window.plan.marker ? { 'X-Snow-Preview': window.plan.marker } : {};
        const result = new Response(null, { status: window.plan.status || 200, headers });
        if (window.plan.redirected) Object.defineProperty(result, 'redirected', { value: true });
        return result;
      }
      if (path.endsWith('.dmg')) {
        if (window.plan.holdMac) await new Promise(resolve => { (window.macQueue ??= []).push(resolve); });
        if (window.plan.error) throw new TypeError();
        const headers = window.plan.mac?.[path];
        const response = new Response(null, { status: window.plan.status || (headers ? 200 : 404), headers: headers || {} });
        if (window.plan.redirected) Object.defineProperty(response, 'redirected', { value: true });
        return response;
      }
      if (path.endsWith('.exe')) {
        if (window.plan.loopback) return fetchLocal(path, init);
        if (window.plan.holdWindows) await new Promise(resolve => { window.releaseWindows = resolve; });
        if (window.plan.error) throw new TypeError();
        const response = new Response(null, {
          status: window.plan.status || (window.plan.windows ? 200 : 404),
          headers: window.plan.windows || {},
        });
        if (window.plan.redirected) Object.defineProperty(response, 'redirected', { value: true });
        return response;
      }
      const isApk = path.endsWith('.apk');
      const status = isApk ? window.plan.apkStatus : window.plan.status;
      if (status) return Response.json({ code: 'site_waiting' }, { status });
      if (!isApk) {
        const response = Response.json(window.plan.manifest);
        if (window.plan.redirected) Object.defineProperty(response, 'redirected', { value: true });
        if (window.plan.holdFeed) await new Promise(resolve => { window.releaseFeed = resolve; });
        return response;
      }

      const headers = { 'Content-Type': 'application/vnd.android.package-archive' };
      if (window.plan.length) headers['Content-Length'] = String(window.plan.length);
      const bytes = Uint8Array.from(content);
      if (window.plan.damage) bytes[7] ^= 1;
      const stream = new ReadableStream({
        start(controller) {
          controller.enqueue(bytes.subarray(0, 9));
          if (window.plan.hold) return;
          controller.enqueue(bytes.subarray(9, window.plan.short ? -1 : undefined));
          if (window.plan.extra) controller.enqueue(Uint8Array.of(1));
          controller.close();
        },
      });
      return new Response(stream, { headers });
    };
  }, { content, manifest, options, origin });
  await page.goto(host + '/official/?public=1&authorized=true');
  return options.nested ? page.frames()[1] : page;
}

const android = page => page.locator('[data-android]').click();
const click = (page, name) => page.getByRole('button', { name, exact: true }).click();
const wait = (page, text) => page.locator('#access[open] h2').filter({ hasText: text }).waitFor();
const requests = page => page.evaluate(() => window.recorded);

test('public navigation enters same-origin root once without pairing or a fetch', async t => {
  const p = await pageFor(t);
  await p.locator('[data-web]').click();
  assert.equal(await p.evaluate(() => window.navigation), '/');
  assert.equal(await p.locator('#access[open]').count(), 0);
  assert.deepEqual(await requests(p), []);
});

test('only a user-triggered local HEAD with the exact approved W04 marker offers same-window play', async t => {
  const p = await pageFor(t, { mode: 'local', marker: 'integrated-v1' });
  assert.deepEqual(await requests(p), []);
  await p.locator('[data-web]').click();
  await wait(p, '本地整合预览');
  assert.match(await p.locator('#access-status').innerText(), /已接模拟线路，不用填真实 API Key.*关闭本机预览后会清除临时体验记录/);
  const link = p.locator('#access a');
  assert.equal(await link.getAttribute('href'), '/');
  assert.equal(await link.getAttribute('target'), null);
  assert.deepEqual(await requests(p), [{
    path: '/', method: 'HEAD', mode: 'same-origin', credentials: 'same-origin',
    cache: 'no-store', redirect: 'error', referrerPolicy: 'no-referrer', aborted: false,
  }]);
  await click(p, '关闭');
  for (const bad of [{ marker: '' }, { marker: 'Integrated-v1' }, { marker: 'integrated-v1x' },
    { status: 204 }, { status: 401 }, { status: 403 }, { status: 503 }, { redirected: true }, { error: true }]) {
    await p.evaluate(bad => Object.assign(window.plan, {
      marker: 'integrated-v1', status: 200, redirected: false, error: false, ...bad,
    }), bad);
    await p.locator('[data-web]').click();
    await p.locator('#access .access-status').filter({ hasText: '未接入' }).waitFor();
    assert.doesNotMatch(await p.locator('#access-status').innerText(), /已接模拟线路/);
    assert.equal(await p.locator('#access a').count(), 0);
    await click(p, '关闭');
  }
});

test('loopback play probe times out and a late response cannot replace the Android dialog', async t => {
  const p = await pageFor(t, { mode: 'local', marker: 'integrated-v1', holdPlay: true, timeout: true });
  await p.locator('[data-web]').click();
  await p.locator('#access .access-status').filter({ hasText: '未接入' }).waitFor({ timeout: 5000 });
  assert.equal((await requests(p))[0].aborted, true);
  assert.equal(await p.locator('#access a').count(), 0);
  await click(p, '关闭');
  await p.evaluate(() => { window.plan.timeout = false; });
  await p.locator('[data-web]').click();
  await p.keyboard.press('Escape');
  assert.equal((await requests(p))[1].aborted, true);
  await android(p);
  await wait(p, 'Android 2.0.0');
  await p.evaluate(() => window.finishPlay());
  await wait(p, 'Android 2.0.0');
  assert.equal(await p.locator('#access a').count(), 0);
});

test('file, unknown and offline contexts cannot navigate or request a package', async t => {
  for (const options of [{ mode: 'file' }, { mode: 'unknown' }, { offline: true }]) {
    const p = await pageFor(t, options);
    await p.locator('[data-web]').click();
    assert.equal(await p.locator('#access a').count(), 0);
    await p.keyboard.press('Escape');
    await android(p);
    assert.equal(await p.locator('#access a').count(), 0);
    assert.deepEqual(await requests(p), []);
  }
});

test('Android bridge and WebView use the built-in update instructions without a bridge call', async t => {
  for (const options of [{ bridge: true }, { webview: true }]) {
    const p = await pageFor(t, options);
    await android(p);
    assert.match(await p.locator('#access').innerText(), /我的 → 手机通知与应用更新/);
    if (options.webview) assert.match(await p.locator('#access').innerText(), /系统浏览器/);
    if (options.bridge) assert.match(await p.locator('#access').innerText(), /请返回小吉终端/);
    assert.deepEqual(await requests(p), []);
    assert.equal(await p.evaluate(() => window.result.bridges), 0);
  }
});

test('Android 9th build virtual document directs both CTAs to native controls without touching a bridge', async t => {
  for (const webview of [true, false]) {
    const p = await pageFor(t, { mode: 'viewer', webview, forbidBridge: true });
    for (const hash of ['', '#home', '#play', '#gallery', '#guide', '#trailer']) {
      await p.evaluate(hash => { window.testAddress.hash = hash; }, hash);
      await android(p);
      const dialog = p.locator('#access[open]');
      const text = await dialog.innerText();
      assert.match(text, /顶部的「检查应用更新」/);
      assert.match(text, /「返回终端」/);
      assert.doesNotMatch(text, /系统浏览器|我的 →/);
      assert.equal(await dialog.locator('a, button:not([data-close])').count(), 0);
      await click(p, '关闭');
    }
    // Without the native capture hook, web play must only provide a safe hint.
    await p.locator('[data-web]').click();
    await wait(p, '返回终端');
    assert.match(await p.locator('#access').innerText(), /顶部的「返回终端」/);
    assert.equal(await p.locator('#access a').count(), 0);
    assert.deepEqual(await requests(p), []);
  }
});

test('other WebViews, lookalike URLs and child documents keep the ordinary WebView guidance', async t => {
  const p = await pageFor(t, { mode: 'viewer', webview: true });
  for (const url of [
    viewerEntry.replace('https:', 'http:'), viewerEntry.replace('.net/', '.net.invalid/'),
    viewerEntry.replace('.net/', '.net:8443/'), viewerEntry.replace('://', '://invalid@'),
    viewerEntry + 'index.html', viewerEntry + '?', viewerEntry + '?app=1', viewerEntry + '#other',
  ]) {
    await p.evaluate(url => { window.testAddress.href = url; }, url);
    await android(p);
    await wait(p, '请使用系统浏览器');
    assert.doesNotMatch(await p.locator('#access').innerText(), /顶部|返回终端/);
    await click(p, '关闭');
  }
  assert.deepEqual(await requests(p), []);
  const nested = await pageFor(t, { mode: 'viewer', webview: true, nested: true });
  assert.equal(await nested.evaluate(() => window !== window.top), true);
  await android(nested);
  await wait(nested, '请使用系统浏览器');
  assert.deepEqual(await requests(nested), []);
});

test('server authorization and release availability are checked at both endpoints', async t => {
  const p = await pageFor(t);
  for (const status of [401, 403, 503, 404, 410]) {
    const message = [404, 410].includes(status) ? '暂未发布' : '暂时无法下载';
    for (const stage of ['status', 'apkStatus']) {
      await p.evaluate(({ stage, status }) => {
        Object.assign(window.plan, { status: 0, apkStatus: 0, [stage]: status });
      }, { stage, status });
      await android(p);
      if (stage === 'apkStatus') await click(p, '下载安装包');
      await wait(p, message);
      assert.equal(await p.locator('#access [download]').count(), 0);
      await click(p, '关闭');
    }
  }
});

test('malformed, oversized and redirected feeds never enable download', async t => {
  const p = await pageFor(t);
  for (const bad of [{ code: '12' }, { code: 13 }, { version: '2.1.0', code: 12 }, { version: '2.1.0', code: 14 }, { code: 0 }, { code: 2100000001 }, { package: 'example' },
    { version: '../x' }, { version: '2.0.1' }, { debuggable: true }, { sha256: 'F'.repeat(64) },
    { signer_sha256: '0'.repeat(64) }, { apk_bytes: 0 }, { apk_bytes: 805306369 },
    { padding: 'X'.repeat(16385) }, { redirected: true }]) {
    await p.evaluate(({ bad, manifest }) => {
      window.plan.manifest = { ...manifest, ...bad };
      window.plan.redirected = bad.redirected;
    }, { bad, manifest });
    await android(p);
    await wait(p, '校验未通过');
    await click(p, '关闭');
  }
  assert.ok((await requests(p)).every(call => call.path === current));
});

test('only an explicit click fetches a derived APK URL and a verified Blob is revoked on close', async t => {
  const p = await pageFor(t, { mode: 'local' });
  assert.deepEqual(await requests(p), []);
  await android(p);
  await wait(p, 'Android 2.0.0');
  assert.match(await p.locator('#access').innerText(), /本地候选/);
  assert.deepEqual((await requests(p)).map(call => call.path), [current]);
  await click(p, '下载安装包');
  await wait(p, '校验通过');
  const calls = await requests(p);
  assert.deepEqual(calls.map(call => call.path), [current, apk]);
  for (const call of calls) {
    assert.equal(call.cache, 'no-store');
    assert.equal(call.mode, 'same-origin');
    assert.equal(call.credentials, 'same-origin');
    assert.equal(call.redirect, 'error');
    assert.equal(call.referrerPolicy, 'no-referrer');
  }
  const link = p.locator('#access [download]');
  assert.equal(await link.getAttribute('download'), 'Xiaoji-2.0.0.apk');
  assert.match(await link.getAttribute('href'), /^blob:/);
  assert.ok(await p.locator('#access').evaluate(el => el.scrollWidth <= el.clientWidth));
  await p.keyboard.press('Escape');
  assert.equal(await link.count(), 0);
  assert.equal(await p.evaluate(() => window.result.revoked), 1);
});

test('streaming writes commit only on matching bytes, including after retry', async t => {
  const p = await pageFor(t, { picker: true });
  for (const bad of [{ length: 400 }, { damage: true }, { short: true }, { extra: true }]) {
    await p.evaluate(bad => Object.assign(window.plan, {
      length: 0, damage: false, short: false, extra: false, ...bad,
    }), bad);
    await android(p);
    await click(p, '下载安装包');
    await wait(p, '校验未通过');
    assert.equal(await p.evaluate(() => window.result.commits), 0);
    await click(p, '关闭');
  }
  await p.evaluate(() => { window.plan.extra = false; window.plan.damage = true; });
  await android(p);
  await click(p, '下载安装包');
  await wait(p, '校验未通过');
  await p.evaluate(() => { window.plan.damage = false; });
  await click(p, '重新检查');
  await click(p, '下载安装包');
  await wait(p, '安装包已保存');
  const result = await p.evaluate(() => window.result);
  assert.equal(result.commits, 1);
  assert.equal(result.suggestedName, 'Xiaoji-2.0.0.apk');
  assert.ok(result.aborted >= 3);
});

test('cancel or close aborts writes and late completions cannot replace another dialog', async t => {
  const p = await pageFor(t, { picker: true, hold: true });
  await android(p);
  await click(p, '下载安装包');
  await p.locator('#access progress').waitFor();
  await click(p, '取消下载');
  await wait(p, '已取消下载');
  assert.equal((await requests(p)).at(-1).aborted, true);
  await click(p, '重新检查');
  await click(p, '下载安装包');
  await p.locator('#access progress').waitFor();
  await p.keyboard.press('Escape');
  assert.equal((await requests(p)).at(-1).aborted, true);
  assert.equal(await p.evaluate(() => window.result.commits), 0);
  await p.evaluate(() => { window.plan.holdFeed = true; });
  await android(p);
  await click(p, '关闭');
  await p.locator('[data-web]').click();
  await p.evaluate(() => window.releaseFeed());
  assert.equal(await p.evaluate(() => window.navigation), '/');
  assert.equal(await p.locator('#access[open]').count(), 0);
});

test('public channel follows the signed feed across codes 10, 11 and 12 without automatic download', async t => {
  for (const code of [10, 11, 12]) {
    const p = await pageFor(t);
    await p.evaluate(n => { window.plan.manifest.code = n; }, code);
    await android(p);
    await wait(p, 'Android 2.0.0');
    assert.deepEqual((await requests(p)).map(r => r.path), [current]);
    assert.doesNotMatch(await p.locator('#access').innerText(), /预览|专属|获准|配对|第\s*\d+\s*版/);
    await click(p, '下载安装包');
    await wait(p, '校验通过');
    const expected = 'Xiaoji-2.0.0-' + code + '.apk';
    assert.equal(await p.locator('a[download]').getAttribute('download'), 'Xiaoji-2.0.0.apk');
    assert.equal((await requests(p)).at(-1).path, '/downloads/android/' + expected);
  }
});

test('2.1 device picker is offline until an explicit platform request and checks the exact APK', async t => {
  const p = await pageFor(t, { platforms: true });
  await p.evaluate(() => Object.assign(window.plan.manifest, { version: '2.1.0', code: 13 }));
  await android(p);
  await wait(p, '下载与安装');
  assert.ok(await p.locator('#access').evaluate(n => n.scrollWidth <= n.clientWidth));
  assert.equal(await p.getByRole('button', { name: /macOS.*Apple 芯片版.*Intel 版/ }).count(), 1);
  await p.getByRole('button', { name: /iPhone 与 iPad/ }).click();
  await wait(p, '添加到主屏幕');
  assert.match(await p.locator('#access-status').innerText(), /Safari.*终端首页.*分享.*添加到主屏幕/);
  assert.deepEqual(await requests(p), []);
  await click(p, '选择其他设备');
  await p.getByRole('button', { name: /Android.*APK/ }).click();
  await wait(p, 'Android 2.1.0');
  assert.deepEqual((await requests(p)).map(r => r.path), [current]);
  await click(p, '下载安装包');
  await wait(p, '校验通过');
  assert.deepEqual((await requests(p)).map(r => r.path), [current, '/downloads/android/Xiaoji-2.1.0-13.apk']);
  assert.equal(await p.locator('a[download]').getAttribute('download'), 'Xiaoji-2.1.0.apk');
});

const windows = p => p.getByRole('button', { name: /^Windows/ }).click();
const winDownload = '下载安装包（EXE）';

test('Windows shows the ordinary download action after one verified HEAD and transfers only on click', async t => {
  // Test both the header check and the browser's native download on real loopback.
  const hits = [];
  const server = createServer((request, response) => {
    hits.push([request.method, request.url]);
    if (!['HEAD', 'GET'].includes(request.method) || request.url !== windowsPath) {
      return response.writeHead(404).end();
    }
    response.writeHead(200, windowsMetadata).end(Buffer.from(content));
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  t.after(() => { server.closeAllConnections(); server.close(); });
  const loopback = 'http://127.0.0.1:' + server.address().port;
  const p = await pageFor(t, { platforms: true, windows: windowsMetadata, loopback });
  const downloads = [];
  p.on('download', item => downloads.push(item.suggestedFilename()));
  await android(p);
  assert.deepEqual(await requests(p), []);
  await windows(p);
  await p.getByRole('link', { name: winDownload, exact: true }).waitFor();
  assert.deepEqual(await requests(p), [{
    path: windowsPath, method: 'HEAD', mode: 'same-origin', credentials: 'same-origin',
    cache: 'no-store', redirect: 'error', referrerPolicy: 'no-referrer', aborted: false,
  }]);
  const dialog = p.locator('#access');
  assert.match(await dialog.innerText(), /小吉终端.*2\.1\.0.*Windows 版.*64 位系统.*1 MB/s);
  assert.doesNotMatch(await dialog.innerText(), /风险|警告|未签名|测试版|未知发布者|隔离|SHA-256|我已了解/);
  assert.ok(await dialog.evaluate(n => n.scrollWidth <= n.clientWidth));
  const link = dialog.locator('a[download]');
  assert.equal(await link.count(), 1);
  assert.equal(await link.innerText(), winDownload);
  assert.equal(await link.evaluate(n => n === document.activeElement), true);
  assert.equal(await link.getAttribute('href'), windowsPath);
  assert.equal(await link.getAttribute('download'), windowsFile);
  assert.equal(await link.getAttribute('target'), null);
  assert.deepEqual(downloads, []);
  assert.deepEqual(hits, [['HEAD', windowsPath]]);
  const [download] = await Promise.all([p.waitForEvent('download'), link.click()]);
  assert.equal(download.suggestedFilename(), windowsFile);
  assert.equal(download.url(), loopback + windowsPath);
  const chunks = [];
  for await (const chunk of await download.createReadStream()) chunks.push(chunk);
  assert.equal(sha(Buffer.concat(chunks)), manifest.sha256);
  assert.deepEqual(hits, [['HEAD', windowsPath], ['GET', windowsPath]]);
  await click(p, '关闭');
  assert.equal(await link.count(), 0);
  await android(p);
  await windows(p);
  await p.getByRole('link', { name: winDownload, exact: true }).waitFor();
  assert.equal(await link.count(), 1);
  assert.deepEqual(downloads, [windowsFile]);
  await click(p, '选择其他设备');
  await p.getByRole('button', { name: /macOS/ }).click();
  await noMac(p);
  assert.equal(await dialog.locator('a').count(), 0);
  assert.deepEqual((await requests(p)).map(r => [r.path, r.method]), [[windowsPath, 'HEAD'], [windowsPath, 'HEAD'], ...macPaths.map(path => [path, 'HEAD'])]);
});

test('missing or mismatched Windows test pins show progress only, never a release or external URL', async t => {
  const p = await pageFor(t, { platforms: true });
  const marker = windowsMetadata['X-Snow-Windows-Test'];
  for (const bad of [{ windows: null }, { status: 403 }, { status: 503 }, { status: 206 },
    { redirected: true }, { error: true }, { headers: { 'Content-Length': '0' } },
    { headers: { 'Content-Type': 'text/html' } }, { headers: { 'Content-Encoding': 'gzip' } },
    { headers: { 'Content-Range': 'bytes 0-2/513' } }, { headers: { 'Content-Disposition': 'attachment' } },
    ...['', 'https://test.invalid/', marker.replace('2.1.0', '2.0.0'), marker.replace('unsigned', 'signed'),
      marker.replace('win32-x64', 'darwin-x64'), marker.replace('513', '512'), marker.slice(0, -1),
      marker.replace(manifest.sha256, '0'.repeat(64))].map(value => ({ headers: { 'X-Snow-Windows-Test': value } }))]) {
    await p.evaluate(options => Object.assign(window.plan, options),
      { status: 0, error: false, redirected: false, windows: { ...windowsMetadata, ...bad.headers }, ...bad });
    await android(p);
    await windows(p);
    await wait(p, 'Windows 版正在准备中');
    assert.equal(await p.locator('#access a').count(), 0);
    assert.equal(await p.getByText(winDownload, { exact: true }).count(), 0);
    await click(p, '关闭');
  }
  assert.ok((await requests(p)).every(r => r.path === windowsPath && r.method === 'HEAD'));
});

test('only the integrated port-scoped preview with an exact marker may show the same Windows link', async t => {
  for (const plan of [{}, { marker: 'integrated-v2' }, { marker: 'integrated-v1', redirected: true },
    { marker: 'integrated-v1', status: 403 }, { marker: 'integrated-v1', available: true }]) {
    const p = await pageFor(t, { platforms: true, windows: windowsMetadata, mode: 'integrated', ...plan });
    await android(p);
    await windows(p);
    if (plan.available) await p.getByRole('link', { name: winDownload, exact: true }).waitFor();
    else await wait(p, 'Windows 版正在准备中');
    assert.deepEqual((await requests(p)).map(r => [r.path, r.method]),
      plan.available ? [['/', 'HEAD'], [windowsPath, 'HEAD']] : [['/', 'HEAD']]);
    assert.equal(await p.locator('#access a[download]').count(), plan.available ? 1 : 0);
  }
  const p = await pageFor(t, { platforms: true, windows: windowsMetadata, mode: 'integrated',
    marker: 'integrated-v1', holdPlay: true });
  await android(p);
  await windows(p);
  await p.locator('#access-status').filter({ hasText: '正在读取版本信息' }).waitFor();
  await click(p, '选择其他设备');
  await p.evaluate(() => window.finishPlay());
  await wait(p, '下载与安装');
  assert.deepEqual((await requests(p)).map(r => [r.path, r.aborted]), [['/', true]]);
  assert.equal(await p.locator('#access a').count(), 0);
});

test('Windows stays off in generic or embedded previews and discards late responses', async t => {
  for (const mode of [{ mode: 'local' }, { mode: 'unknown' }, { mode: 'file' }, { webview: true },
    { offline: true }, { nested: true }]) {
    const p = await pageFor(t, { platforms: true, windows: windowsMetadata, ...mode });
    await android(p);
    if (['unknown', 'file'].includes(mode.mode)) {
      await wait(p, mode.mode === 'file' ? '离线文件预览' : '当前地址无法下载');
      assert.equal(await p.getByRole('button', { name: /^Windows/ }).count(), 0);
    } else {
      await windows(p);
      await wait(p, 'Windows 版正在准备中');
    }
    assert.equal(await p.locator('#access a').count(), 0);
    assert.deepEqual(await requests(p), []);
  }
  const p = await pageFor(t, { platforms: true, windows: windowsMetadata, holdWindows: true });
  await android(p);
  await windows(p);
  await p.locator('#access-status').filter({ hasText: '正在读取版本信息' }).waitFor();
  await click(p, '选择其他设备');
  await p.evaluate(() => window.releaseWindows());
  await wait(p, '下载与安装');
  assert.equal((await requests(p))[0].aborted, true);
  assert.equal(await p.locator('#access a').count(), 0);
});

test('iOS guide enters the actual root, native Android keeps its own update flow', async t => {
  const p = await pageFor(t, { platforms: true });
  await android(p);
  await p.getByRole('button', { name: /iPhone 与 iPad/ }).click();
  await click(p, '进入网页端');
  assert.equal(await p.evaluate(() => window.navigation), '/');
  assert.deepEqual(await requests(p), []);
  const native = await pageFor(t, { platforms: true, mode: 'viewer' });
  await android(native);
  await wait(native, '在应用内检查更新');
  assert.deepEqual(await requests(native), []);
});

test('a port-scoped localhost still requires the integrated preview marker', async t => {
  const p = await pageFor(t, { mode: 'integrated', platforms: true });
  await p.locator('[data-web]').click();
  await wait(p, '本地官网预览');
  await p.getByText(/未接入可用的游玩服务/).waitFor();
  assert.equal(await p.locator('#access a').count(), 0);
  await click(p, '关闭');
  await p.evaluate(() => { window.plan.marker = 'integrated-v1'; });
  await android(p);
  await p.getByRole('button', { name: /iPhone 与 iPad/ }).click();
  await click(p, '进入网页端');
  await wait(p, '本地整合预览');
  assert.equal(await p.locator('#access a').getAttribute('href'), '/');
  assert.deepEqual((await requests(p)).map(r => [r.method, r.path]), [['HEAD','/'],['HEAD','/']]);
});

const macPaths = ['arm64', 'x64'].map(arch => '/downloads/desktop/Xiaoji-2.1.0-darwin-' + arch + '.dmg');
const mac = Object.fromEntries(macPaths.map((path, i) => [path, {
  'Content-Type': 'application/x-apple-diskimage',
  'Content-Disposition': 'attachment; filename=' + path.split('/').at(-1),
  'Content-Length': ['426472962', '432057960'][i],
}]));
const chooseMac = p => p.getByRole('button', { name: /^macOS/ }).click();
const noMac = p => p.locator('#access-status').filter({ hasText: '暂时没有可下载的安装包' }).waitFor();

test('Mac offers the two exact manual downloads after HEAD, never a feed or confirmation', async t => {
  for (const extra of [{}, { mode: 'integrated', marker: 'integrated-v1' }]) {
    const p = await pageFor(t, { platforms: true, mac, ...extra });
    await android(p);
    assert.deepEqual(await requests(p), []);
    await chooseMac(p);
    const dialog = p.locator('#access'), links = dialog.locator('a[download]');
    await links.nth(1).waitFor();
    assert.deepEqual(await links.allTextContents(), ['Apple 芯片版 · 427 MB', 'Intel 版 · 433 MB']);
    assert.deepEqual(await links.evaluateAll(items => items.map(n => [n.getAttribute('href'), n.download])),
      macPaths.map(path => [path, path.split('/').at(-1)]));
    assert.ok(await links.first().evaluate(n => document.activeElement === n));
    assert.ok(await dialog.evaluate(n => n.scrollWidth <= n.clientWidth));
    assert.doesNotMatch(await dialog.innerText(), /警告|风险|确认下载|我已了解|测试版/);
    assert.deepEqual(await requests(p), (extra.mode ? ['/', ...macPaths] : macPaths).map(path => ({
      path, method: 'HEAD', cache: 'no-store', redirect: 'error', mode: 'same-origin',
      credentials: 'same-origin', referrerPolicy: 'no-referrer', aborted: false,
    })));
    await click(p, '选择其他设备');
    assert.equal(await links.count(), 0);
    await p.getByRole('button', { name: /iPhone 与 iPad/ }).click();
    await wait(p, '添加到主屏幕');
    assert.equal(await dialog.locator('.mac-builds').count(), 0);
  }
});

test('Mac never substitutes a different architecture for a withdrawn or invalid image', async t => {
  const p = await pageFor(t, { platforms: true });
  await android(p);
  for (const bad of [null, { 'Content-Length': '432057960' }, { 'Content-Type': 'text/html' },
    { 'Content-Disposition': mac[macPaths[1]]['Content-Disposition'] }, { 'Content-Encoding': 'gzip' },
    { 'Content-Range': 'bytes 0-4/426472962' }]) {
    const invalid = bad && { ...mac[macPaths[0]], ...bad };
    await p.evaluate(m => { window.plan.mac = m; }, { ...mac, [macPaths[0]]: invalid });
    await chooseMac(p);
    await p.locator('#access-status').filter({ hasText: 'Apple 芯片版暂不可用' }).waitFor();
    const links = p.locator('#access a');
    assert.equal(await links.count(), 1);
    assert.equal(await links.getAttribute('href'), macPaths[1]);
    await click(p, '选择其他设备');
  }
  for (const state of [{ status: 206 }, { redirected: true }, { error: true }]) {
    await p.evaluate(patch => Object.assign(window.plan, { status: 200, redirected: false, error: false }, patch), state);
    await chooseMac(p);
    await noMac(p);
    assert.equal(await p.locator('#access a').count(), 0);
    await click(p, '选择其他设备');
  }
  await click(p, '关闭');
});

test('Mac checks preview trust, respects embedded and offline modes, ignores late results', async t => {
  for (const extra of [{ mode: 'integrated' }, { mode: 'local' }, { webview: true }, { nested: true }, { offline: true }]) {
    const p = await pageFor(t, { platforms: true, mac, ...extra });
    await android(p);
    await chooseMac(p);
    await noMac(p);
    assert.equal(await p.locator('#access a').count(), 0);
    assert.deepEqual((await requests(p)).map(r => r.path), extra.mode === 'integrated' ? ['/'] : []);
  }
  const p = await pageFor(t, { platforms: true, mac, holdMac: true });
  await android(p);
  await chooseMac(p);
  await p.waitForFunction(() => window.macQueue?.length === 2);
  await click(p, '选择其他设备');
  await p.evaluate(() => window.macQueue.forEach(release => release()));
  await wait(p, '下载与安装');
  assert.ok((await requests(p)).every(r => r.aborted));
  assert.equal(await p.locator('#access a').count(), 0);
});
