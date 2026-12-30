// Synthetic native replies. The page components and injected document-start code are real.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";
import { setImmediate as tick } from "node:timers/promises";
import { registerHooks } from "node:module";
import { createIOSBridge } from "../../public_frontend/modules/ios-bridge.mjs";

const script = readFileSync(new URL("../Resources/WebBridge.js", import.meta.url), "utf8");
const ticket = "00000000-0000-4000-8000-000000000001";
const text = new Blob(["fixture"], { type: "text/plain;charset=utf-8" });
function fixture(handle = () => undefined) {
  const calls = [];
  const win = { location: new URL("https://snow.xiaob.dev/#home") };
  win.top = win;
  win.webkit = { messageHandlers: { projectSnowIOS: {
    async postMessage(message) {
      const { action, args } = message;
      calls.push(message);
      assert.equal(action, "export");
      assert.equal(message.v, 1);
      const reply = handle(args, win);
      if (reply !== undefined) return reply;
      return args.op === "begin" ? ticket : args.op === "finish" ? "saved" : true;
    },
  } } };
  runInNewContext(script, { window: win, location: win.location, Blob, btoa, atob, Response });
  return { win, calls, save: win.ProjectSnowIOS.saveFile, steps: () => calls.map(m => m.args.op) };
}

test("only a PNG can complete via the system share sheet and no recipient returns to the page", async () => {
  for (const [type, name, expected] of [["image/png", "图片.png", "shared"], ["text/plain", "恢复码.txt", "failed"],
    ["application/json", "备份.json", "failed"], ["application/octet-stream", "备份.snow", "failed"]]) {
    const { win, steps } = fixture(({ op }) => op === "finish" ? "shared" : undefined);
    const file = new Blob([new Uint8Array(65)], { type });
    assert.equal(await createIOSBridge(win).saveFile(file, name), expected);
    assert.deepEqual(steps(), expected === "shared" ? ["begin", "write", "finish"] : ["begin", "write", "finish", "abort"]);
  }
});

test("one approval, sequential bounded messages and one picker completion", async () => {
  const { calls, save, steps } = fixture();
  const payload = Buffer.concat([Buffer.alloc(8192, 0xff), Buffer.from("合成".repeat(1400))]);
  assert.equal(await save(new Blob([payload], { type: "text/plain" }), "记录 01.txt"), "saved");
  assert.deepEqual(steps(), ["begin", "write", "write", "write", "finish"]);
  assert.deepEqual({ ...calls[0].args }, { op: "begin", name: "记录 01.txt", mime: "text/plain", size: payload.length });
  const chunks = calls.slice(1, -1);
  assert.deepEqual(chunks.map(m => m.args.offset), [0, 8192, 16384]);
  assert(calls.slice(1).every(m => m.args.id === ticket));
  assert(calls.every(m => Buffer.byteLength(JSON.stringify(m.args).replaceAll("/", "\\/")) <= 24576));
  assert.deepEqual(Buffer.concat(chunks.map(m => Buffer.from(m.args.encoded, "base64"))), payload);
});

test("all product file types work, excessive and unsafe requests are refused before native", async () => {
  for (const [type, name] of [["application/json", "记录.json"], ["image/png", "图.png"],
    ["application/octet-stream", "记录.snow"], ["text/plain;charset=utf-8", "恢复码.txt"]]) {
    const { save } = fixture();
    assert.equal(await save(new Blob(["fixture"], { type }), name), "saved");
  }
  const { calls, save, win } = fixture();
  for (const name of ["../out.txt", "/x.txt", "bad\\path.txt", "x.txt\n", "a.json", "bad.exe", null]) {
    assert.equal(await save(text, name), "failed");
  }
  for (const type of ["text/html", "image/svg+xml", "application/javascript", "text/plain;charset=unknown"]) {
    assert.equal(await save(new Blob(["fixture"], { type }), "x.txt"), "failed");
  }
  class Large extends Blob { get size() { return 80 * 1024 * 1024 + 1; } }
  assert.equal(await save(new Large([], { type: "application/json" }), "x.json"), "failed");
  class Maximum extends Blob { get size() { return 80 * 1024 * 1024 + 51; } }
  class Excess extends Maximum { get size() { return super.size + 1; } }
  const sealed = { type: "application/octet-stream" };
  const boundary = fixture(() => "cancelled");
  assert.equal(await boundary.save(new Maximum([], sealed), "x.snow"), "cancelled");
  assert.deepEqual(boundary.steps(), ["begin"]);
  assert.equal(await save(new Excess([], sealed), "x.snow"), "failed");
  assert.equal(await save(new Blob([], { type: "text/plain" }), "x.txt"), "failed");
  assert.equal(await win.ProjectSnowIOS.call("export", { op: "begin" }), null);
  win.location.pathname = "/official/";
  assert.equal(await save(text, "x.txt"), "failed");
  assert.equal(calls.length, 0);
});

test("failure never becomes saved and a partial transfer is aborted", async () => {
  for (const [step, reply, status, order] of [
    ["begin", "cancelled", "cancelled", "begin"],
    ["begin", true, "failed", "begin"],
    ["write", false, "failed", "begin write abort"],
    ["finish", true, "failed", "begin write finish abort"],
    ["finish", "cancelled", "cancelled", "begin write finish"],
  ]) {
    const { save, steps } = fixture(({ op }) => op === step ? reply : undefined);
    assert.equal(await save(text, "fixture.txt"), status);
    assert.equal(steps().join(" "), order);
  }
  const broken = fixture(({ op }) => { if (op === "write") throw Error("disconnected"); });
  assert.equal(await broken.save(text, "fixture.txt"), "failed");
  assert.deepEqual(broken.steps(), ["begin", "write", "abort"]);
});

test("a pending save excludes overlapping requests and cannot complete on another page", async () => {
  let done;
  const { save, steps, win } = fixture(({ op }) => op === "finish" ? new Promise(r => { done = r; }) : undefined);
  const first = save(text, "first.txt");
  assert.equal(await save(text, "second.txt"), "failed");
  await tick();
  assert.deepEqual(steps(), ["begin", "write", "finish"]);
  win.location.search = "?moved";
  done("saved");
  assert.equal(await first, "failed");
  assert.deepEqual(steps(), ["begin", "write", "finish"]);
});

test("only the installed main document can receive a file", async () => {
  let forwarded = false;
  const {win} = fixture();
  const fake = {version: 1, call() {}, saveFile() { forwarded = true; }};
  const copy = { location: win.location, webkit: win.webkit, ProjectSnowIOS: fake };
  copy.top = copy;
  assert.equal(await createIOSBridge(copy).saveFile(text,"fixture.txt"), "failed");
  assert(!forwarded);
  const bridge = createIOSBridge(win);
  win.top = {};
  assert.equal(await bridge.saveFile(text,"fixture.txt"), "failed");
  win.top = win;
  win.location = new URL("https://other.test/");
  assert.equal(await bridge.saveFile(text,"fixture.txt"), "failed");
});

test("backups and offline notes wait for native completion, browser and Android retain their anchor", async t => {
  const frontend = new URL("../../public_frontend/", import.meta.url);
  const files = ["/ui/backup.js", "/ui/parts.js", "/ui/feedback.js", "/ui/backup-crypto.js"];
  const notices = [], downloads = [];
  let draft, submit, closed;
  const hooks = registerHooks({
    resolve(path, context, next) {
      if (files.includes(path)) return { url: new URL(path.slice(1), frontend).href, shortCircuit: true };
      if (["/modules/native-ios.mjs", "/ui/dom.js", "/ui/turnstile.js", "/modules/runtime.js", "/dialogue-context.js"].includes(path))
        return { url: "fixture:ui", shortCircuit: true };
      return next(path, context);
    },
    load(url, context, next) {
      if (url !== "fixture:ui") return next(url, context);
      return { format: "module", shortCircuit: true, source:
        "export const {ios,h,toast,sheet,ask,loadStyles,icon,humanToken,portableCopy,validateHistoryBackup,mergeDialogueReceipts}=globalThis.exportFixture;" };
    },
  });
  const originalTimer = globalThis.setTimeout;
  t.after(() => {
    hooks.deregister();
    delete globalThis.window;
    delete globalThis.document;
    delete globalThis.exportFixture;
    globalThis.setTimeout = originalTimer;
  });
  globalThis.exportFixture = {
    ios: { saveFile: (...args) => createIOSBridge(globalThis.window).saveFile(...args) },
    toast: v => notices.push(v), loadStyles() {}, portableCopy: v => v, validateHistoryBackup: v => v,
    sheet: () => ({ close() { closed = true; } }),
    h(tag, props) {
      if (tag === "textarea") draft = Object.assign(props, { focus() {} });
      if (tag === "button.btn.primary") submit = props.onclick;
      if (tag === "a") return { ...props, click() { downloads.push(props.download); }, remove() {} };
      return props;
    },
  };
  globalThis.document = { body: { append() {} } };
  const { exportAll } = await import("/ui/backup.js");
  const { openFeedback } = await import("/ui/feedback.js");
  const host = { exportHistory: () => ({}), storeAll: () => [], groups: () => null,
    groupHistoryAvailable: () => true, state: { storageAvailable: true, config: { offline_preview: true } } };
  let resolvePicker;
  globalThis.window = fixture(({ op }) => op === "finish" ? new Promise(r => { resolvePicker = r; }) : undefined).win;
  const pending = exportAll(host);
  await tick();
  assert.deepEqual(notices, []);
  resolvePicker("saved");
  await pending;
  assert.match(notices.pop(), /已保存备份/);
  globalThis.window = fixture(({ op }) => op === "finish" ? "cancelled" : undefined).win;
  await exportAll(host);
  assert.match(notices.pop(), /取消/);
  await openFeedback(host);
  draft.value = "fixture";
  await submit();
  assert(!closed && draft.value === "fixture");
  assert.match(notices.pop(), /取消/);
  let forwarded = false;
  globalThis.window = { ProjectSnowIOS: { saveFile() { forwarded = true; return "saved"; } } };
  await exportAll(host);
  assert.match(notices.pop(), /未确认/);
  assert.equal(downloads.length, 0);
  assert.equal(forwarded, false);
  globalThis.setTimeout = fn => fn();
  for (const win of [{}, { SnowPhone: {} }]) {
    globalThis.window = win;
    await exportAll(host);
    assert.match(notices.pop(), /已请求下载/);
  }
  assert.equal(downloads.length, 2);
  assert(downloads.every(name => name.endsWith(".json")));
});
