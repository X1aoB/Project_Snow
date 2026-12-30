"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const os = require("node:os");
const test = require("node:test");
const { ORIGIN, Resources, localPath } = require("../shell/resources.cjs");
const { sha } = require("../shell/manifest.cjs");
const { writePack } = require("../tools/pack.cjs");

const code = Buffer.from("export default true;");
const entry = "/app." + sha(code).slice(0, 16) + ".js";
const art = Buffer.from("synthetic");
const url = "/media/2026.12/example.webp";

test("temporary pack locks do not re-read assets or overwrite any existing output", t => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "snow-pack-lock-"));
  t.after(() => fs.rmSync(root, { recursive: true, force: true, maxRetries: 3 }));
  const dest = path.join(root, "new");
  const rename = fs.renameSync;
  const busy = Object.assign(new Error("busy"), { code: "EPERM" });
  let attempts = 0;
  t.mock.method(fs, "renameSync", (from, to) => {
    if (!attempts++) throw busy;
    return rename(from, to);
  });
  const build = () => writePack(dest, "a".repeat(40), entry, [[entry, code], [url, art]]);
  if (process.platform === "win32") {
    build();
    assert.equal(attempts, 2);
  } else {
    assert.throws(build, busy);
    assert.equal(attempts, 1);
    fs.mkdirSync(dest);
  }
  assert.throws(build, /fresh generated/);
});

function fixture(t, transport) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "snow-resident-"));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const dir = path.join(root, "pack");
  writePack(dir, "a".repeat(40), entry, [[entry, code], [url, art]]);
  const index = JSON.parse(fs.readFileSync(path.join(dir, "index.json")));
  const file = path.join(dir, "resident/resources.bin");
  const cache = path.join(root, "repairs");
  const create = () => new Resources(index, file, cache, transport);
  return { file, cache, create };
}

test("only exact GETs can use the installed bytes", t => {
  const { entries } = fixture(t).create();
  const check = (value = ORIGIN + url, method = "GET", headers = {}, resourceType = "Image") =>
    localPath({ request: { url:value, method, headers }, resourceType }, entries);
  assert.equal(check(), url);
  assert.equal(check(ORIGIN + entry), entry);
  for (const value of [ORIGIN + "/public/v1/account", ORIGIN + url + "?version=1",
    ORIGIN + url + "#a", ORIGIN + "/../" + url, ORIGIN + ".example" + url,
    "https://user@snow.xiaob.dev" + url, "http://snow.xiaob.dev" + url])
    assert.equal(check(value), undefined);
  assert.equal(check(undefined, "POST"), undefined);
  assert.equal(check(undefined, "GET", { rAnGe: "bytes=0-" }), undefined);
  assert.equal(check(undefined, "GET", {}, "Document"), undefined);
});

test("local first, coalesced per-object repair, no application credentials, offline reuse", async t => {
  let requests = 0, offline = false;
  const { create, file, cache } = fixture(t, async (value, options) => {
    requests++;
    assert.equal(offline, false);
    assert.equal(value, ORIGIN + url);
    assert.deepEqual([options.method, options.redirect, options.credentials, options.referrerPolicy],
      ["GET", "error", "omit", "no-referrer"]);
    assert.equal(options.headers, undefined);
    return new Response(art);
  });
  const resources = create();
  assert.deepEqual(await resources.get(entry), code);
  assert.deepEqual(await resources.get(url), art);
  assert.equal(await resources.get("/unknown"), null);
  assert.equal(requests, 0);
  fs.truncateSync(file, code.length);
  const rows = await Promise.all([resources.get(url), resources.get(url), resources.get(entry)]);
  assert.deepEqual(rows, [art, art, code]);
  assert.equal(requests, 1);
  assert.deepEqual(fs.readdirSync(cache), [sha(art)]);
  offline = true;
  const nextLaunch = create();
  assert.deepEqual(await nextLaunch.get(url), art);
  assert.equal(nextLaunch.stats.reused, 1);
  fs.writeFileSync(path.join(cache, sha(art)), Buffer.alloc(art.length));
  await assert.rejects(nextLaunch.get(url), /repair/);
  assert.equal(nextLaunch.stats.failed, 1);
  assert.deepEqual(fs.readFileSync(file), code);
});

test("no unverified fallback or automatic retry for corrupt, redirected, oversized or missing assets", async t => {
  const bad = [new Response(Buffer.alloc(art.length)), new Response(art.subarray(1)),
    new Response(Buffer.alloc(art.length + 1)), new Response(art, { status: 206 }),
    { status: 200, redirected: true }, new Error("offline")];
  for (const response of bad) {
    let calls = 0;
    const { create, file, cache } = fixture(t, async () => {
      calls++;
      if (response instanceof Error) throw response;
      return response;
    });
    fs.writeFileSync(file, Buffer.alloc(code.length + art.length));
    const resources = create();
    await assert.rejects(resources.get(url), /repair/);
    assert.equal(fs.existsSync(cache), false);
    resources.remaining = 0;
    await assert.rejects(resources.get(entry), /repair/);
    assert.equal(calls, 1);
  }
});

test("failed interception releases a partial attachment and never subscribes to APIs", async t => {
  const { EventEmitter } = require("node:events");
  const { installResources } = require("../shell/resources.cjs");
  const hooks = new EventEmitter();
  let attached = false;
  hooks.attach = () => { attached = true; };
  hooks.isAttached = () => attached;
  hooks.detach = () => { attached = false; hooks.emit("detach"); };
  hooks.sendCommand = async (name, options) => {
    assert.equal(name, "Fetch.enable");
    assert.deepEqual(options.patterns.map(item => item.urlPattern), [ORIGIN + entry, ORIGIN + url]);
    throw new Error("synthetic interruption");
  };
  await assert.rejects(installResources({ debugger:hooks }, fixture(t).create(), () => {}),
    /synthetic interruption/);
  assert.equal(attached, false);
  assert.equal(hooks.listenerCount("message"), 0);
});
