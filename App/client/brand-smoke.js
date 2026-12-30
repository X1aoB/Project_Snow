"use strict";

// Real Electron, a fresh profile and synthetic responses. The offline network
// emulator and resolver block any traffic if an interception is missing.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const os = require("node:os");
const { app, protocol, session, nativeImage } = require("electron");
const { HOME, LOCAL, profile } = require("./shell/policy.cjs");
const { ICON_PATH } = require("./shell/pages.cjs");
const { createWindow, installSession } = require("./shell/window.cjs");
const { Resources, installResources } = require("./shell/resources.cjs");
const { writePack } = require("./tools/pack.cjs");
const { sha } = require("./shell/manifest.cjs");
const { version } = require("./package.json");

const root = fs.mkdtempSync(path.join(os.tmpdir(), "snow-electron-"));
const state = profile(root);
const preview = path.join(root, "project-snow-desktop", "preview-canary");
fs.mkdirSync(state, { recursive: true });
fs.writeFileSync(preview, "untouched");
app.setPath("userData", state);
app.setPath("sessionData", state);
app.commandLine.appendSwitch("host-resolver-rules", "MAP * ~NOTFOUND");
app.enableSandbox();
protocol.registerSchemesAsPrivileged([{ scheme: "snow-desktop", privileges: { standard: true, secure: true } }]);

function fixture() {
  const code = Buffer.from("document.title = 'synthetic app';");
  const entry = "/app." + sha(code).slice(0, 16) + ".js";
  const rollback = Buffer.from("document.title = 'previous app';");
  const old = "/app." + sha(rollback).slice(0, 16) + ".js";
  const art = Buffer.from("synthetic asset");
  const dir = path.join(root, "generated");
  writePack(dir, "f".repeat(40), entry, [[entry, code], [old, rollback], ["/media/fixture/asset.webp", art]]);
  const index = JSON.parse(fs.readFileSync(path.join(dir, "index.json")));
  const resources = new Resources(index, path.join(dir, "resident/resources.bin"), path.join(root, "cache"),
    () => { throw new Error("Unexpected network repair"); });
  return { resources, entry, old };
}

// Broaden interception only in this unshipped fixture. Production receives
// exactly the index patterns, and never handles the page or API responses.
function syntheticSite(hooks, entry, old) {
  const counts = { writes: 0, entry: 0, privacy: 0 };
  const adapter = {
    attach: value => hooks.attach(value),
    sendCommand(method, args) {
      if (method === "Fetch.enable") args.patterns.push({ urlPattern: HOME + "*" });
      return hooks.sendCommand(method, args);
    },
    on(event, listener) {
      hooks.on(event, (source, method, params) => {
        if (method !== "Fetch.requestPaused") return listener(source, method, params);
        const { url } = params.request;
        if (![HOME, HOME + "privacy/"].includes(url) && !url.startsWith(HOME + "public/"))
          return listener(source, method, params);
        let body, type;
        if (url === HOME || url === HOME + "privacy/") {
          if (url === HOME) counts.entry++; else counts.privacy++;
          type = "text/html";
          body = url === HOME ? `<title>loading</title><script type="module" src="${counts.entry === 2 ? old : entry}"></script>
            <input type="file" accept="image/png"><a href="/privacy/">privacy</a>` : "<title>privacy</title>";
        } else {
          counts.writes++;
          type = "application/json";
          body = JSON.stringify({ method: params.request.method, success: true });
        }
        void hooks.sendCommand("Fetch.fulfillRequest", {
          requestId: params.requestId, responseCode: 200, body: Buffer.from(body).toString("base64"),
          responseHeaders: [
            { name: "Content-Type", value: type },
            { name: "Content-Security-Policy", value: "default-src 'none'; script-src 'self'; connect-src 'self'" },
          ],
        });
      });
    },
  };
  return { counts, adapter };
}

async function run() {
  assert.equal(nativeImage.createFromPath(ICON_PATH).isEmpty(), false);
  const browser = session.fromPartition("persist:site-v1");
  browser.enableNetworkEmulation({ offline: true });
  const { resources, entry, old } = fixture();
  let controller;
  installSession(browser, () => controller?.win);
  controller = createWindow(browser, resources, true);
  const { win, recover } = controller;
  const contents = win.webContents;
  const evaluate = script => contents.executeJavaScript(script);
  await recover("offline");
  const identity = await evaluate(`({
    title: document.title,
    logoLoaded: document.querySelector("img").naturalWidth === 1024,
    noNode: typeof require === "undefined" && typeof process === "undefined",
    isolated: !window.SnowDesktop && !window.SnowNative,
    retry: document.querySelector("a").href
  })`);
  assert.match(identity.title, /小吉终端/);
  assert.ok(identity.logoLoaded && identity.noNode && identity.isolated);
  assert.equal(identity.retry, HOME);
  if (process.env.PROJECT_SNOW_SMOKE_SCREENSHOT) {
    await evaluate("document.fonts.ready.then(() => true)");
    await new Promise(resolve => setTimeout(resolve, 500));
    fs.writeFileSync(process.env.PROJECT_SNOW_SMOKE_SCREENSHOT, (await contents.capturePage()).toPNG());
  }
  const { adapter, counts } = syntheticSite(contents.debugger, entry, old);
  await installResources({ debugger: adapter }, resources, () => assert.fail("Unexpected repair"));
  const opened = new Promise(resolve => contents.once("did-finish-load", resolve));
  await evaluate("document.querySelector('a').click()");
  await opened;
  assert.equal(contents.getURL(), HOME);
  assert.equal(win.webContents.isDevToolsOpened(), false);
  assert.equal(await evaluate("document.title"), "synthetic app");
  assert.deepEqual(await evaluate("window.SnowDesktop"), { v: 1, platform:process.platform, version });
  assert.equal(await evaluate("Object.isFrozen(SnowDesktop) && !window.SnowNative && !window.SnowPhone && !window.require && !window.process"), true);
  assert.equal(await evaluate("localStorage.length"), 0);
  assert.equal(await evaluate("Notification.requestPermission()"), "denied");
  assert.equal(await evaluate("window.open('https://outside.test/') === null"), true);
  assert.equal(await evaluate("fetch('/media/fixture/asset.webp').then(r => r.text())"), "synthetic asset");
  for (const route of ["v2/account/login", "v1/byok/session", "v2/upload"]) {
    assert.deepEqual(await evaluate(`fetch("/public/${route}", {
      method:"POST", credentials:"same-origin", headers:{"Content-Type":"application/json"}, body:"{}"
    }).then(r => r.json())`), { success:true, method:"POST" });
  }
  assert.equal(await evaluate(`(() => {
    const file = new File([new Uint8Array([1,2,3])],"fixture.png",{type:"image/png"});
    const picker = document.querySelector("input"), data = new DataTransfer();
    data.items.add(file); picker.files = data.files;
    return picker.files.length === 1 && picker.files[0].size === 3 && !picker.files[0].path;
  })()`), true);
  assert.deepEqual(resources.stats, { hits:2, reused:0, repaired:0, failed:0 });
  await evaluate("localStorage.setItem('synthetic', 'saved')");
  const store = `new Promise((resolve, reject) => {
    const opened = indexedDB.open("synthetic-preview-boundary", 4);
    opened.onupgradeneeded = () => opened.result.createObjectStore("app_state").put("kept", "fixture");
    opened.onsuccess = () => {
      const db = opened.result;
      const value = db.transaction("app_state").objectStore("app_state").get("fixture");
      value.onsuccess = () => { db.close(); resolve([db.version, value.result]); };
      value.onerror = opened.onerror = reject;
    };
  })`;
  assert.deepEqual(await evaluate(store), [4, "kept"]);
  await evaluate("location.href='https://outside.test/'");
  await new Promise(resolve => setTimeout(resolve, 100));
  assert.equal(contents.getURL(), HOME);
  await win.loadURL(HOME + "privacy/");
  assert.equal(await evaluate("typeof window.SnowDesktop"), "undefined");
  await controller.connect();
  assert.equal(await evaluate("localStorage.getItem('synthetic')"), "saved");
  assert.equal(await evaluate("document.title"), "previous app");
  assert.deepEqual(await evaluate(store), [4, "kept"]);
  await controller.connect();
  assert.equal(await evaluate("document.title"), "synthetic app");
  assert.deepEqual(await evaluate(store), [4, "kept"]);
  assert.deepEqual(counts, { writes:3, entry:3, privacy:1 });
  assert.equal(fs.readFileSync(preview, "utf8"), "untouched");
  await recover("interrupted");
  assert.equal(contents.getURL(), LOCAL + "/interrupted");
  // A broken static interceptor must enter local recovery and be restored on
  // retry. Return a synthetic service outage for the document, with no egress.
  browser.protocol.handle("https", () => new Response("unavailable", { status:503 }));
  controller = createWindow(browser, resources, true);
  win.destroy();
  assert.equal(await controller.prepare(), true);
  const second = controller.win.webContents;
  const localReady = path => new Promise(resolve => {
    function ready() {
      if (second.getURL() !== LOCAL + path) return;
      second.off("did-finish-load", ready);
      resolve();
    }
    second.on("did-finish-load", ready);
  });
  const interrupted = localReady("/interrupted");
  second.debugger.detach();
  await interrupted;
  const offline = localReady("/offline");
  await controller.connect();
  await offline;
  assert.equal(second.debugger.isAttached(), true);
  controller.win.destroy();
  console.log(JSON.stringify({ status:"ok", electron:process.versions.electron, ...identity,
    synthetic:counts, local:resources.stats }));
}

const deadline = setTimeout(() => { console.error("Desktop fixture timed out"); app.exit(1); }, 30000);
app.whenReady().then(run).then(() => {
  clearTimeout(deadline);
  app.exit(0);
}).catch(error => {
  console.error(error.stack);
  app.exit(1);
});
