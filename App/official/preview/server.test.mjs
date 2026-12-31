import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { link, mkdir, mkdtemp, rm, symlink, writeFile } from 'node:fs/promises';
import { request } from 'node:http';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';
import { startPreview } from './server.mjs';

const bytes = Buffer.from('synthetic-preview-0123456789');
const feed = {
  version: '2.1.0', package: 'com.projectsnow.mobile', code: 13, debuggable: false,
  apk_bytes: bytes.length, sha256: createHash('sha256').update(bytes).digest('hex'),
  signer_sha256: '503d1b127919245b48662d0a325fb4db5f5905fb2e5fb15f905112795d4ad5ce',
};
const current = '/downloads/android/current.json';
const name = 'Xiaoji-2.1.0-13.apk';
const apk = '/downloads/android/' + name;
const navigation = { 'sec-fetch-dest': 'document', 'sec-fetch-mode': 'navigate', 'sec-fetch-site': 'none' };

async function fixture(t) {
  const dir = await mkdtemp(join(tmpdir(), 'official-'));
  const siteDir = join(dir, 'site');
  const androidDir = join(dir, 'package');
  await mkdir(join(siteDir, 'media'), { recursive: true });
  await mkdir(androidDir);
  t.after(() => rm(dir, { recursive: true, force: true, maxRetries: 3 }));
  await writeFile(join(siteDir, 'index.html'), '<title>Preview</title>');
  await writeFile(join(siteDir, 'media', 'mia.webp'), bytes);
  await writeFile(join(siteDir, 'media', 'unlisted.webp'), bytes);
  await writeFile(join(siteDir, 'main.js'), '/* test */');
  await writeFile(join(siteDir, 'access.css'), '/* test */');
  await writeFile(join(siteDir, 'icon.svg'), '<svg/>');
  await writeFile(join(siteDir, '.backup.html'), 'hidden');
  await writeFile(join(dir, 'private.html'), 'private');
  await writeFile(join(androidDir, name), bytes);
  const setManifest = overrides => writeFile(join(androidDir, 'release.json'),
    JSON.stringify({ ...feed, signed_schemes: [2, 3], head: 'private', url: '/not-used', ...overrides }));
  await setManifest();
  async function launch(withPackage = true, authorize = async () => true, autoConfirm = true) {
    const { server, hasAndroid } = await startPreview({
      siteDir, androidDir: withPackage ? androidDir : undefined, authorize,
    });
    t.after(() => server.close());
    assert.equal(server.address().address, '127.0.0.1');
    const port = server.address().port;
    // Raw request paths must reach the server unnormalized for traversal tests.
    const raw = (path, headers = {}, method = 'GET') => new Promise((resolve, reject) => {
      const req = request({ hostname: '127.0.0.1', port, path, headers, method, agent: false }, res => {
        const parts = [];
        res.on('data', part => parts.push(part));
        res.on('end', () => resolve({ status: res.statusCode, headers: res.headers, body: Buffer.concat(parts) }));
      });
      req.on('error', reject);
      req.end();
    });
    if (!autoConfirm) return { get: raw, hasAndroid };
    const welcome = await raw('/official/', navigation);
    const cookie = welcome.headers['set-cookie'][0].split(';')[0];
    const get = (path, headers = {}, method) => raw(path, { cookie, ...headers }, method);
    return { get, hasAndroid };
  }
  return { dir, siteDir, androidDir, setManifest, launch };
}

test('only the browser with the pending cookie can enter after terminal approval', async t => {
  const { launch } = await fixture(t);
  let confirm;
  let requestId;
  const { get } = await launch(true, id => new Promise(resolve => { confirm = resolve; requestId = id; }), false);
  for (const path of ['/official/', '/official/main.js', current, apk]) {
    assert.equal((await get(path + '?authorized=true')).status, 403);
  }
  const welcome = await get('/official/', navigation);
  assert.equal(welcome.status, 200);
  assert.ok(welcome.body.toString().includes(String(requestId)));
  const cookies = welcome.headers['set-cookie'];
  assert.equal(cookies.length, 2);
  for (const value of cookies) {
    assert.ok(value.includes('HttpOnly; SameSite=Strict'));
    assert.ok(!welcome.body.toString().includes(value.split(';')[0].split('=')[1]));
  }
  const cookie = cookies[0].split(';')[0];
  assert.equal((await get('/official/', navigation)).status, 403);
  assert.equal((await get(current, { cookie })).status, 403);
  confirm(true);
  assert.equal((await get(current, { cookie })).status, 200);
  assert.equal((await get('/official/', { cookie })).status, 200);
  assert.equal((await get(apk, { cookie })).status, 200);
  assert.equal((await get('/official/', navigation)).status, 403);
  assert.equal((await get(apk, { cookie: 'id=' + requestId })).status, 403);
  const other = await launch(true, null, false);
  assert.equal((await other.get('/official/', { ...navigation, cookie })).status, 403);
  assert.equal((await other.get(apk, { cookie })).status, 403);
});

test('rejected requests cannot auto-renew or read site files and downloads', async t => {
  const { launch } = await fixture(t);
  const { get } = await launch(true, async () => false, false);
  const welcome = await get('/official/', navigation);
  const cookie = welcome.headers['set-cookie'][0].split(';')[0];
  assert.equal((await get('/official/', { ...navigation, 'sec-fetch-site': 'same-origin', cookie })).status, 403);
  assert.equal((await get('/official/index.html', { cookie })).status, 403);
  assert.equal((await get(current, { cookie })).status, 403);
  assert.equal((await get(apk, { cookie })).status, 403);
});

test('only site assets are served and play is unavailable', async t => {
  const { launch } = await fixture(t);
  const { get, hasAndroid } = await launch(false);
  assert.equal(hasAndroid, false);
  assert.match((await get('/')).body.toString(), /未接入专属游玩服务/);
  const standalone = await get('/', {}, 'HEAD');
  assert.equal(standalone.status, 200);
  assert.equal(standalone.headers['x-snow-preview'], undefined);
  assert.equal((await get('/official')).headers.location, '/official/');
  assert.equal((await get('/official/')).body.toString(), '<title>Preview</title>');
  for (const [file, mime] of [['media/mia.webp', 'image/webp'], ['main.js', 'text/javascript'],
    ['access.css', 'text/css']]) {
    const response = await get('/official/' + file + '?v=1');
    assert.equal(response.status, 200);
    assert.equal(response.headers['content-type'].split(';')[0], mime);
    assert.equal(response.headers['cache-control'], 'no-store');
    assert.equal(response.headers['x-content-type-options'], 'nosniff');
    assert.equal(response.headers['access-control-allow-origin'], undefined);
  }
  assert.equal((await get(current)).status, 404);
  assert.equal((await get(apk)).status, 404);
});

test('refuses untrusted authority, browser origin, traversal, aliases, links and write methods', async t => {
  const { dir, siteDir, launch } = await fixture(t);
  await link(join(dir, 'private.html'), join(siteDir, 'access.js'));
  await writeFile(join(dir, 'web-map.webp'), 'private');
  await symlink(dir, join(siteDir, 'media', 'screens'), 'junction');
  const { get } = await launch();
  for (const headers of [{ host: 'untrusted.invalid' }, { origin: 'null' },
    { referer: 'https://untrusted.invalid/' }, { 'sec-fetch-site': 'cross-site' },
    { 'sec-fetch-site': 'same-site' }]) {
    assert.equal((await get(apk, headers)).status, 403);
  }
  assert.equal((await get('/official/', {}, 'POST')).status, 405);
  for (const path of ['/official/../private.html', '/official/%2e%2e/private.html',
    '/official/%252e%252e/private.html', '/official/..%5cprivate.html', '/official/a%2Fb.html',
    '/official/a%00.html', '/official/CON.html', '/official/.backup.html', '/official/%80.html',
    '/official/index.html:other.html', '/official/media/', '/official/access.js',
    '/official/icon.svg', '/official/media/unlisted.webp', '/official/media/screens/web-map.webp',
    '/official/%6dain.js', '/downloads/android/release.json', '/downloads/android/',
    '/downloads/android/Xiaoji-2.0.0-1.apk', '/preview/server.mjs', '/api/']) {
    const res = await get(path);
    assert.equal(res.status, 404, path);
    assert.equal(res.body.length, 0);
  }
});

test('maps only the exact release feed and verified file with content lengths and byte ranges', async t => {
  const { launch } = await fixture(t);
  const { get, hasAndroid } = await launch();
  assert.equal(hasAndroid, true);
  const manifest = await get(current);
  assert.equal(manifest.status, 200);
  assert.deepEqual(JSON.parse(manifest.body), feed);
  assert.equal(manifest.headers['cache-control'], 'no-store');
  const head = await get(apk, {}, 'HEAD');
  assert.equal(head.status, 200);
  assert.equal(head.body.length, 0);
  assert.equal(Number(head.headers['content-length']), bytes.length);
  assert.equal(head.headers['content-type'], 'application/vnd.android.package-archive');
  assert.equal(head.headers['content-disposition'], 'attachment; filename="' + name + '"');
  assert.deepEqual((await get(apk)).body, bytes);
  const part = await get(apk, { range: 'bytes=2-5' });
  assert.equal(part.status, 206);
  assert.equal(part.headers['content-range'], 'bytes 2-5/' + bytes.length);
  assert.deepEqual(part.body, bytes.subarray(2, 6));
  assert.deepEqual((await get(apk, { range: 'bytes=-3' })).body, bytes.subarray(-3));
  assert.equal((await get(apk, { range: 'bytes=1000-' })).status, 416);
});

test('bad metadata or bytes leave the website up with no downloadable package', async t => {
  const { androidDir, launch, setManifest } = await fixture(t);
  for (const overrides of [{ package: 'other' }, { signer_sha256: '0'.repeat(64) }, { debuggable: true },
    { code: '13' }, { code: 12 }, { version: '2.0.0', code: 13 }, { code: 2100000001 }, { signed_schemes: [2] }, { version: '../2' },
    { apk_bytes: 0 }, { apk_bytes: bytes.length + 1 }, { sha256: 'f'.repeat(64) }]) {
    await setManifest(overrides);
    const { get, hasAndroid } = await launch();
    assert.equal(hasAndroid, false);
    assert.equal((await get(current)).status, 404);
    assert.equal((await get(apk)).status, 404);
    assert.equal((await get('/official/')).status, 200);
  }
  await setManifest();
  await writeFile(join(androidDir, name), Buffer.alloc(bytes.length));
  assert.equal((await launch()).hasAndroid, false);
});

test('file changes and manifest replacement invalidate both endpoints without restarting', async t => {
  const { androidDir, launch, setManifest } = await fixture(t);
  const a = await launch();
  assert.equal((await a.get(current)).status, 200);
  await setManifest({ head: 'updated-source' });
  assert.equal((await a.get(current)).status, 404);
  assert.equal((await a.get(apk)).status, 404);
  const b = await launch();
  assert.equal((await b.get(current)).status, 200);
  await writeFile(join(androidDir, name), Buffer.from('changed'));
  assert.equal((await b.get(current)).status, 404);
  assert.equal((await b.get(apk)).status, 404);
});
