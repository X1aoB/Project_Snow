import assert from 'node:assert/strict';
import { test } from 'node:test';

test('the iOS stage verifies local art and falls back to the same origin only for a bad or missing file', async t => {
  const origin = 'https://snow.xiaob.dev';
  const win = new EventTarget();
  win.top = win;
  win.location = new URL(origin + '/');
  win.webkit = { messageHandlers: { projectSnowIOS: { postMessage() {} } } };
  const image = new Uint8Array([85, 0, 133, 13, 25]);
  const paths = [], network = [];
  let local = image;
  win.ProjectSnowIOS = {
    version: 1, call() {},
    async asset(path) { paths.push(path); return local && new Response(local); }
  };
  const real = globalThis.fetch;
  globalThis.window = win;
  globalThis.location = win.location;
  globalThis.fetch = async (url, options) => {
    network.push(url);
    assert.equal(options.credentials, 'same-origin');
    assert.equal(options.redirect, 'error');
    return new Response(image);
  };
  t.after(() => { delete globalThis.window; delete globalThis.location; globalThis.fetch = real; });
  const { sha256, verifiedBytes } = await import('../../public_frontend/modules/character-stage/resources.mjs');
  const file = { bytes: image.length, sha256: await sha256(image), path: 'one/actor.webp' };
  const base = origin + '/spine-stage/';
  assert.deepEqual(await verifiedBytes(base, file), image);
  assert.deepEqual(paths, ['/spine-stage/one/actor.webp']);
  assert.deepEqual(network, []);
  for (local of [new Uint8Array(image.length), image.slice(1), null]) {
    assert.deepEqual(await verifiedBytes(base, file), image);
  }
  assert.deepEqual(network, Array(3).fill(base + file.path));
  await assert.rejects(verifiedBytes(base, { ...file, path: '../actor.webp' }), /stage_asset_path/);
  assert.equal(paths.length, 4);
  assert.equal(network.length, 3);
  local = image;
  win.ProjectSnowIOS.asset = () => new Promise(() => {});
  assert.deepEqual(await verifiedBytes(base, file, undefined, { timeout: 20 }), image);
  assert.equal(network.length, 4);
  const active = new AbortController();
  const pending = verifiedBytes(base, file, active.signal);
  active.abort();
  await assert.rejects(pending, { name: 'AbortError' });
  assert.equal(network.length, 4);
  const signal = AbortSignal.abort();
  await assert.rejects(verifiedBytes(base, file, signal), { name: 'AbortError' });
  assert.equal(paths.length, 4);
});
