"use strict";

// Unshipped integration test. Chromium cannot connect to the Internet. The only
// upstream is the synthetic loopback Site started by public_site.py.
const { app, session, protocol } = require("electron");
const fs = require("node:fs");
const path = require("node:path");
const os = require("node:os");
const { HOME } = require("../shell/policy.cjs");
const { createWindow, installSession } = require("../shell/window.cjs");
const { Resources, installResources } = require("../shell/resources.cjs");
const index = require("../generated/index.json");
const origin = process.argv.at(-1);
if (!/^http:\/\/127\.0\.0\.1:[1-9][0-9]{0,4}$/.test(origin)) app.exit(2);
const profile = fs.mkdtempSync(path.join(os.tmpdir(), "snow-combined-"));
app.setPath("userData", profile);
app.setPath("sessionData", profile);
app.commandLine.appendSwitch("host-resolver-rules", "MAP * ~NOTFOUND");
app.enableSandbox();
protocol.registerSchemesAsPrivileged([{ scheme:"snow-desktop", privileges:{ standard:true, secure:true } }]);
let step = 3;
const wait = ms => new Promise(resolve => setTimeout(resolve, ms));

async function run() {
  const site = session.fromPartition("synthetic");
  site.enableNetworkEmulation({ offline:true });
  const resources = new Resources(index, path.join(__dirname, "../generated/resident/resources.bin"), profile,
    () => { throw new Error("Unrequested repair"); });
  let controller;
  installSession(site, () => controller?.win);
  controller = createWindow(site, resources, true);
  const { win } = controller;
  const contents = win.webContents;
  const hooks = contents.debugger;
  const evaluate = script => contents.executeJavaScript(script);
  const result = { entry:false, login:false, line:false };
  await controller.recover("offline");
  const request = async params => {
    const { requestId, request } = params;
    const relative = request.url.slice(HOME.length);
    if (!request.url.startsWith(HOME) || request.method !== "GET" && !relative.startsWith("public/"))
      throw new Error("Unsupported fixture request");
    const response = await fetch(origin + "/" + relative, {
      method:request.method, redirect:"error", signal:AbortSignal.timeout(10000),
      ...(request.method === "GET" ? {} : {
        headers:{ "Content-Type":"application/json", "Origin":origin }, body:request.postData,
      }),
    });
    const headers = ["content-type", "content-security-policy"].filter(name => response.headers.has(name))
      .map(name => ({ name, value:response.headers.get(name) }));
    return hooks.sendCommand("Fetch.fulfillRequest", { requestId, responseCode:response.status,
      responseHeaders:headers, body:Buffer.from(await response.arrayBuffer()).toString("base64") });
  };
  const adapter = {
    attach: v => hooks.attach(v),
    sendCommand(method, args) {
      if (method === "Fetch.enable") args.patterns.push({ urlPattern: HOME + "*" });
      return hooks.sendCommand(method, args);
    },
    on(event, listener) {
      hooks.on(event, (source, method, params) => {
        if (method !== "Fetch.requestPaused") return;
        const resource = "/" + params.request.url.slice(HOME.length);
        if (resource === index.entry) result.entry = true;
        if (resources.entries.has(resource)) return listener(source, method, params);
        void request(params).catch(() => {
          void hooks.sendCommand("Fetch.failRequest", { requestId:params.requestId, errorReason:"Failed" }).catch(() => {});
        });
      });
    },
  };
  step = 4;
  await installResources({ debugger:adapter }, resources, () => { throw new Error("Repair failed"); });
  await hooks.sendCommand("Page.addScriptToEvaluateOnNewDocument", {
    source:`if(location.origin === "https://snow.xiaob.dev") localStorage.setItem("project-snow-public:welcome:2","seen");`,
  });
  async function until(script) {
    for (let tries = 0; tries < 100; tries++) {
      if (await evaluate(script)) return;
      await wait(100);
    }
    throw new Error("Fixture not ready");
  }
  await controller.connect();
  step = 5;
  await until(`!!document.querySelector('[data-tour=line]') && !!window.SnowDesktop`);
  await evaluate(`document.querySelector('[data-tour=line]').click()`);
  step = 6;
  await until(`document.querySelectorAll('dialog[open] [role=radio]').length >= 2 &&
    !!document.querySelector('dialog[open] input[aria-label="API Key"]')`);
  result.line = true;
  await controller.connect();
  step = 7;
  await until(`!!document.querySelector('[data-tour=user]')`);
  await evaluate(`document.querySelector('[data-tour=user]').click()`);
  step = 8;
  await until(`!!document.querySelector('.card-do button.primary')`);
  await evaluate(`document.querySelector('.card-do button.primary').click()`);
  step = 9;
  await until(`!!document.querySelector('dialog[open] input[type=email]')`);
  result.login = true;
  console.log(JSON.stringify({ ...result, ...resources.stats }));
  win.destroy();
  app.exit(0);
}

setTimeout(() => app.exit(step), 60000);
app.whenReady().then(run).catch(() => app.exit(step));
