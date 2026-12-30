import assert from "node:assert/strict";
import { test } from "node:test";
import { setImmediate as tick } from "node:timers/promises";
import { speechTimeline } from "../../public_frontend/modules/speech-timeline.js";
import { createIOSBridge, ios } from "../../public_frontend/modules/ios-bridge.mjs";

const a = { signed_in: true, session_id: "12345678-1234-4567-8123-123456789012", history_scope: "a".repeat(64) };
const b = { ...a, history_scope: "b".repeat(64), session_id: "22345678-1234-4567-8123-123456789012" };
const eventId = "73adefd1-1234-4567-8123-123456789012";
const line = () => ({ credential: "x".repeat(152), provider: "test", model: "demo", retention: "2h", expiresAt: Date.now() + 3600000 });

test("a wardrobe digest mismatch or cancelled transfer cannot commit stale bytes", async () => {
  const { win, bridge, calls } = fixture();
  const path = "/wardrobe/stills/a.webp", target = "https://snow.xiaob.dev" + path;
  const controller = new AbortController(), signal = controller.signal;
  const verify = async response => {
    const bytes = await response.text();
    if (bytes !== "fixture") throw new Error("stale");
    return bytes;
  };
  assert.equal(await bridge.expression(target, verify, signal), "fixture");
  assert.deepEqual(calls, [["asset", path]]);
  for (const invalid of [target + "?v", target + "#key", "https://other.test" + path,
    "/wardrobe/%2e%2e/" + path, "/wardrobe/../a.webp", "/public/account"]) {
    assert.equal(await bridge.expression(invalid, verify, signal), null);
  }
  assert.equal(calls.length, 1);
  win.ProjectSnowIOS.asset = async () => new Response("superseded");
  assert.equal(await bridge.expression(path, verify, signal), null);
  let finish;
  win.ProjectSnowIOS.asset = () => new Promise(resolve => { finish = resolve; });
  let touched = false;
  const pending = bridge.expression(path, () => { touched = true; }, signal);
  controller.abort();
  try { assert.equal(await pending, null); }
  finally { finish(new Response("late")); }
  await tick();
  assert.equal(touched, false);
  assert.equal(await bridge.expression(path, verify, signal), null);
});

function fixture(href = "https://snow.xiaob.dev/#home") {
  const win = new EventTarget(), calls = [], lines = new Map();
  win.location = { href };
  win.top = win;
  win.webkit = { messageHandlers: { projectSnowIOS: { postMessage() {} } } };
  let owner = null;
  win.ProjectSnowIOS = {
    version: 1,
    async call(action, args) {
      calls.push([action, args]);
      if (action === "session") owner = args.history_scope ?? args.guest;
      if (action === "vault") {
        if (args.operation === "save") lines.set(owner, args.line);
        if (args.operation === "load") return lines.get(owner);
        if (args.operation === "clear") lines.delete(owner);
      }
      return true;
    },
    async asset(path) { calls.push(["asset", path]); return new Response("fixture"); },
    async image(path) { calls.push(["image", path]); return "data:image/png;base64,YQ=="; },
  };
  return {
    win, calls, bridge: createIOSBridge(win),
    emit: detail => win.dispatchEvent(new CustomEvent("projectsnow:ios", { detail })),
  };
}

test("native route loss and pause only park audio, a resume hint never initiates playback", () => {
  const { win, bridge, calls, emit } = fixture();
  const events = [];
  const host = { state: {}, on: () => () => {}, emit() {} };
  const stop = bridge.connectUI(host, { blocked: () => false, suspend: flag => events.push(flag) });
  win.projectSnowVoice = {
    interrupt: () => events.push("hold"),
    hush: () => assert.fail("must retain current playback"),
    resume: () => assert.fail("user action is required")
  };
  emit({ type: "audio", state: "interrupted" });
  emit({ type: "audio", state: "resumeAvailable" });
  emit({ type: "audio", state: "routeLost" });
  emit({ type: "pause" });
  emit({ type: "resume" });
  stop();
  emit({ type: "audio", state: "interrupted" });
  assert.deepEqual(events, ["hold", "hold", true, "hold", false]);
  assert.equal(calls.some(([action]) => action === "audio"), false);
});

test("a cached, paused clip is not abandoned by the slow synthesis deadline", async () => {
  const timers = new Map();
  const track = speechTimeline(() => assert.fail("hold must not stop a clip"), {
    setTimeout(task, ms) { timers.set(ms, task); return ms; },
    clearTimeout(ms) { timers.delete(ms); }
  });
  assert.deepEqual([...timers.keys()], [4000, 25000]);
  track.hold();
  assert.equal(timers.size, 0);
  assert.equal(track.done, false);
  assert.equal(track.waiting, true);
  const clock = { currentTime: 2.5 };
  track.start(clock, 0, 8);
  assert.equal(await track.ready, true);
  const offset = track.offset("一二三四五六七八");
  assert.ok(offset > 0 && offset < 8);
  track.hold();
  assert.equal(track.offset("一二三四五六七八"), offset);
  clock.currentTime = 6.5;
  assert.ok(track.offset("一二三四五六七八") > offset);
  track.finish();
  assert.equal(track.done, true);
});

test("the native bell and settings share one device value, never an IndexedDB toggle", async () => {
  const { win, calls, bridge, emit } = fixture();
  const original = win.ProjectSnowIOS.call;
  let enabled = false, changes = 0;
  win.ProjectSnowIOS.call = async (action, args) => {
    if (action !== "notifications") return original(action, args);
    if (!Object.keys(args).length) return { enabled };
    if (typeof args.enabled !== "boolean") return false;
    enabled = args.enabled;
    return true;
  };
  assert.equal(await bridge.notificationState(), null);
  assert.equal(await bridge.session(a), true);
  bridge.listen({ notifications: () => changes++ });
  assert.equal(await bridge.notificationState(), false);
  assert.equal(await bridge.notifications(true), true);
  assert.equal(await bridge.notificationState(), true);
  enabled = false;
  emit({type:"notifications",enabled:true});
  assert.equal(changes, 0);
  emit({type:"notifications"});
  assert.equal(changes, 1);
  assert.equal(await bridge.notificationState(), false);
  assert.equal(calls.some(([type]) => type === "vault"), false);
  await bridge.leave();
  assert.equal(await bridge.notificationState(), null);
  assert.equal(await bridge.notifications(true), false);
  emit({type:"notifications"});
  assert.equal(changes, 1);
});

test("a stale native confirmation cannot update the next account", async () => {
  const { win, bridge } = fixture();
  await bridge.session(a);
  const original = win.ProjectSnowIOS.call;
  let resolve;
  win.ProjectSnowIOS.call = (action, args) => action === "notifications"
    ? new Promise(done => { resolve = done; }) : original(action, args);
  const confirmation = bridge.notifications(true);
  assert.equal(await bridge.session(b), true);
  resolve(true);
  assert.equal(await confirmation, false);
});

test("outside the app and on untrusted pages, every feature is inert", async () => {
  assert.equal(ios.available, false);
  assert.equal(await ios.session(a), false);
  assert.equal(await ios.loadLine(), null);
  assert.equal(await ios.update(), false);
  for (const url of ["http://snow.xiaob.dev/", "https://snow.xiaob.dev.evil.invalid/",
      "https://snow.xiaob.dev:9999/", "https://snow.xiaob.dev/?x=1", "https://snow.xiaob.dev/privacy/",
      "https://snow.xiaob.dev/official/", "https://fixture@snow.xiaob.dev/", "file:///index.html"]) {
    const { bridge, calls } = fixture(url);
    assert.equal(bridge.available, false);
    assert.equal(await bridge.saveLine(line()), false);
    assert.equal(await bridge.session(a), false);
    assert.equal(await bridge.audio(true), false);
    assert.deepEqual(calls, []);
  }
  const { win, bridge } = fixture();
  win.top = {};
  assert.equal(bridge.available, false);
  win.top = win;
  win.webkit = undefined;
  assert.equal(bridge.available, false);
});

test("vault partitions retained envelopes by identity and rejects tab, hosted, malformed and expired lines", async () => {
  const { calls, bridge } = fixture();
  assert.equal(await bridge.saveLine(line()), false);
  assert.equal(await bridge.session({ ...a, email: "fixture@example.invalid", account: { arbitrary: true } }), true);
  assert.deepEqual(calls[0], ["session", { history_scope: a.history_scope, session_id: a.session_id }]);
  const saved = line();
  for (const invalid of [{ retention: "tab" }, { credential: "acct1." + "x".repeat(128) },
      { expiresAt: 1 }, { provider: "codex_subscription" }, { api_key: "forbidden" },
      { provider: "relay", relayBase: "https://example.invalid/v1?x=y", relayHost: "example.invalid" }]) {
    assert.equal(await bridge.saveLine({ ...saved, ...invalid }), false);
  }
  assert.equal(calls.length, 1);
  const relay = { ...saved, provider: "relay", relayBase: "https://example.invalid/v1", relayHost: "example.invalid" };
  assert.equal(await bridge.saveLine(relay), true);
  assert.deepEqual(await bridge.loadLine(), relay);
  assert.equal(await bridge.session(b), true);
  assert.equal(await bridge.loadLine(), null);
  assert.equal(await bridge.session(a), true);
  assert.deepEqual(await bridge.loadLine(), relay);
  assert.equal(await bridge.clearLine(), true);
  assert.equal(await bridge.loadLine(), null);
  assert.equal(await bridge.session({ signed_in: false }, ":" + "c".repeat(32)), true);
  assert.equal(await bridge.notifications(true), false);
  assert.equal(await bridge.session({ ...a, account: { purge_after_ms: 1 } }), false);
  assert.equal(await bridge.saveLine(saved), false);
});

test("an in-flight vault read cannot escape account handover", async () => {
  const { win, bridge } = fixture();
  await bridge.session(a);
  const call = win.ProjectSnowIOS.call;
  let release;
  win.ProjectSnowIOS.call = (action, args) => action === "vault"
    ? new Promise(resolve => { release = resolve; }) : call(action, args);
  const pending = bridge.loadLine();
  await tick();
  const next = bridge.session(b);
  release(line());
  assert.equal(await pending, null);
  assert.equal(await next, true);
  await bridge.leave();
  assert.equal(await bridge.notifications(true), false);
});

test("notification clicks resolve against the active inbox, deduplicate and recheck after awaits", async () => {
  const { bridge, emit } = fixture();
  await bridge.session(a);
  let release, requests = 0;
  const opened = [];
  const stop = bridge.listen({
    v2: async (path, options) => {
      requests++;
      assert.equal(path, "/notifications/events/" + eventId);
      assert.equal(options.method, "GET");
      assert.deepEqual(options.headers, { "X-Snow-Record-Session": requests === 1 ? a.session_id : b.session_id });
      assert.equal(options.redirect, "error");
      assert.equal(options.cache, "no-store");
      if (requests === 1) return new Promise(resolve => { release = resolve; });
      return { event_id: eventId, kind: "thread", room: "test", extra: "ignored" };
    },
    openRoom: room => opened.push(room),
  });
  const click = { type: "arrival", eventId };
  emit({ ...click, room: "other" });
  emit({ ...click, eventId: "../room" });
  emit(click);
  emit(click);
  assert.equal(requests, 1);
  await bridge.session(b);
  release({ event_id: eventId, room: "old", kind: "thread" });
  await tick();
  assert.deepEqual(opened, []);
  emit(click);
  await tick();
  assert.deepEqual(opened, [{ kind: "thread", room: "test" }]);
  stop();
  emit({ ...click, eventId: a.session_id });
  assert.equal(requests, 2);
});

for (const interruption of ["none", "route", "history", "logout", "pause", "busy", "dialog", "disposed"]) {
  test("native notification cannot take over a different conversation after " + interruption, async () => {
    const { bridge, emit, win } = fixture();
    assert.equal(await bridge.session(a), true);
    const opened = [], lifecycle = [], read = Promise.withResolvers(), messages = Promise.withResolvers();
    let route, suspended = false, blocked = false, busy = false;
    const state = { account: a, historyEpoch: 0 };
    win.projectSnowVoice = { hush: () => lifecycle.push("quiet") };
    const host = {
      state, v2: () => read.promise, busy: () => busy, foreground: () => !suspended,
      on: (key, f) => {
        if (key === "route-changed") { route = f; return () => { route = null; }; }
        assert.ok(["account-changed", "preferences-changed", "group-changed", "group-speech-changed",
          "quiet-hours-changed", "cloud-changed", "history-cleared", "phone-visibility",
          "native-notifications-changed"].includes(key));
        return () => {};
      },
      emit: key => lifecycle.push(key), editingComposer: () => false, go: route => opened.push(route),
      characterById: () => true, openCharacter: id => opened.push(id),
      background: { pull: async force => { assert.ok(force); return true; } },
      storeGet: (table, key) => {
        assert.equal(table, "messages");
        assert.equal(key, "proactive:" + eventId);
        return messages.promise;
      }
    };
    const stop = bridge.connectUI(host, { blocked: () => blocked, suspend: flag => { suspended = flag; } });
    emit({ type: "arrival", eventId });
    if (interruption === "route") route();
    read.resolve({event_id: eventId, kind:"thread", room:"test", message_id:"proactive:" + eventId});
    await tick();
    if (interruption === "history") state.historyEpoch++;
    if (interruption === "logout") await bridge.leave();
    if (interruption === "busy") busy = true;
    if (interruption === "dialog") blocked = true;
    if (interruption === "disposed") stop();
    if (interruption === "pause") {
      emit({type:"pause"}); assert.equal(suspended, true);
      emit({type:"resume"}); assert.equal(suspended, false);
      assert.ok(lifecycle.includes("quiet"));
    }
    messages.resolve({ id: "proactive:" + eventId, requestId: eventId, characterId: "test",
      source: "letter", role: "assistant", status: "sent" });
    await tick();
    assert.deepEqual(opened, interruption === "none" ? ["test"] : []);
    if (interruption === "route") assert.deepEqual(lifecycle, []);
    if (interruption !== "disposed") stop();
    assert.equal(route, null);
  });
}

test("malformed or unconfirmed receipts fall back to inbox and cannot navigate", async () => {
  const { bridge, emit } = fixture();
  await bridge.session(a);
  const seen = [];
  for (const item of [null, { event_id: a.session_id, kind: "group", room: "a" },
      { event_id: eventId, kind: "group", room: "https://example.invalid/" }]) {
    bridge.listen({ v2: () => item, openRoom: () => seen.push("bad"), inbox: () => seen.push("list") });
    emit({ type: "arrival", eventId });
    await tick();
  }
  assert.deepEqual(seen, ["list", "list", "list"]);
});

test("a wardrobe thumbnail uses the exact same-origin public path even when absolute", async () => {
  const { bridge, calls, win } = fixture();
  const origin = "https://snow.xiaob.dev";
  const path = "/wardrobe/2026.12.13.3/objects/" + "a".repeat(64) + ".webp";
  win.ProjectSnowIOS.image = async key => {
    calls.push(["image", key]);
    return "data:image/webp;base64,YQ==";
  };
  for (const url of ["//snow.xiaob.dev" + path, "https://other.example" + path,
      origin + ".example" + path, origin + "@" + "other.example" + path,
      origin + "/../media/id.webp", origin + "//media/id.webp", origin + "/media/%2e/id.webp",
      origin + path + "?v", origin + path + "#v", origin + "/public/v2/account", origin + "/assets/app.js"]) {
    assert.equal(await bridge.image(url), null);
  }
  assert.equal(await bridge.asset(origin + path), null);
  assert.deepEqual(calls, []);
  assert.equal(await bridge.image(origin + path), "data:image/webp;base64,YQ==");
  assert.deepEqual(calls, [["image", path]]);
});

test("audio and app lifecycle events are finite; only allowlisted local images and data are read", async () => {
  const { bridge, emit, calls } = fixture("https://snow.xiaob.dev/index.html#messages");
  const events = [];
  bridge.listen({ audio: state => events.push(state), pause: () => events.push("away"), resume: () => events.push("back") });
  for (const state of ["interrupted", "unknown", "routeLost", "resumeAvailable"]) emit({ type: "audio", state });
  emit({ type: "pause" });
  emit({ type: "resume" });
  assert.deepEqual(events, ["interrupted", "routeLost", "resumeAvailable", "away", "back"]);
  assert.equal(await bridge.audio(true), true);
  assert.equal(await bridge.audio("true"), false);
  assert.equal(await bridge.update(), true);
  const n = calls.length;
  for (const path of ["/assets/../other.webp", "/assets/a.js", "/assets/a.webp?x", "/public/v2/account",
      "/media/%2e.webp", "/assets/a.css", "/assets/b.json#hash", "/assets/a.svg", "/assets//x.png"]) {
    assert.equal(await bridge.asset(path), null);
  }
  assert.equal(calls.length, n);
  assert.equal(await (await bridge.asset("/spine-stage/demo.a1.json")).text(), "fixture");
  assert.equal(await bridge.image("/shared/brand/xiaoji-icon-192.png"), "data:image/png;base64,YQ==");
});
