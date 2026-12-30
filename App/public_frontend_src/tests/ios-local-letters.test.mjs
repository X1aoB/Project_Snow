import test from "node:test";
import assert from "node:assert/strict";
import { setImmediate as tick } from "node:timers/promises";
import { attachLocalLetters } from "../../public_frontend/modules/ios-local-letters.mjs";
import { createIOSBridge } from "../../public_frontend/modules/ios-bridge.mjs";

const one = { signed_in: true, history_scope: "a".repeat(64), session_id: "1b75131e-12ef-4314-8a64-c9236ea5bc07" };
const two = { ...one, history_scope: "b".repeat(64), session_id: "1b75131e-22ef-4314-8a64-c9236ea5bc07" };
const line = { provider: "demo", model: "one", expiresAt: Date.now() + 86400000,
  retention: "24h", credential: "a".repeat(136) };
const off = { available: true, enabled: false, expiresAt: 0, pending: false, reason: "off" };
const on = { ...off, enabled: true, expiresAt: line.expiresAt, reason: "ready" };
const clock = { start: "01:30", end: "07:40", enabled: true, timeZone: "Asia/Shanghai" };
const shown = () => true;
const defer = () => { let finish; return { wait: new Promise(ok => { finish = ok; }), finish }; };

function client() {
  const listeners = new Map(), calls = [];
  const data = { server: { known: true, enabled: false, available: false }, status: off, line, visible: true };
  const offer = { enabled: true, notice_version: "device-letter-cost-1", inbox_days: 30 };
  const state = {
    account: one, writerOwned: true, storageAvailable: true, model: line.model, provider: line.provider,
    credential: line.credential, credentialRetention: line.retention, credentialExpiresAt: line.expiresAt,
    featurePreferences: { viewPreferences: { quietHours: { ...clock } } },
    config: { accounts: { enabled: true }, proactive_messages: { enabled: true,
      letters: { enabled: true, device: offer } } },
  };
  const host = {
    state, constants: { ACCOUNT_LINE: "acct1.", SUBSCRIPTION_PROVIDER: "subscription", LOCAL_DEMO_SESSION: "preview" },
    on(name, handler) { listeners.set(name, handler); return () => listeners.delete(name); },
    emit(name) { listeners.get(name)?.(); }, configured: () => true, foreground: () => data.visible,
    background: { view: () => data.server, refresh: async () => data.busy ? data.busy.wait : data.server }
  };
  const close = attachLocalLetters(host, {
    session: () => one.session_id, readLine: async () => data.line,
    async send(body) {
      calls.push(body);
      if (body.enabled === true) {
        if (data.prompt) return data.prompt.wait;
        if (data.decline) return false;
        data.status = on;
      } else if (body.enabled === false) {
        data.status = data.offline ? { ...off, pending: true, reason: "pending" } : off;
        if (data.offline) return false;
      } else if (body.quiet) {
        data.status = { ...on, pending: true, reason: "clock" };
      } else return data.status;
      return true;
    }
  });
  return { host, state, data, api: host.deviceLetters, calls, close, offer,
    approvals: () => calls.filter(body => body.enabled === true) };
}

test("initialization, notification access and a foreground transition never authorize a purchase", async () => {
  const { host, calls, close, api } = client();
  await tick();
  for (const name of ["account-changed", "phone-visibility", "native-notifications-changed"]) host.emit(name);
  await tick();
  assert.equal(api.view().canStart, true);
  assert.ok(calls.length && calls.every(x => !Object.keys(x).length));
  close();
  assert.equal(host.deviceLetters, undefined);
  const size = calls.length;
  host.emit("quiet-hours-changed");
  assert.equal(await api.enable(shown), false);
  assert.equal(calls.length, size);
});

test("a declined prompt stays off; a real opt-in sends only the flag and clock", async () => {
  const { api, data, approvals, calls } = client();
  await tick();
  data.decline = true;
  assert.equal(await api.enable(shown), false);
  assert.equal(api.view().enabled, false);
  data.decline = false;
  assert.ok(await api.enable(shown));
  assert.ok(api.view().enabled);
  assert.deepEqual(approvals(), Array(2).fill({ enabled: true, quiet: clock }));
  assert.equal(await api.enable(shown), false);
  assert.equal(approvals().length, 2);
  assert.ok(await api.stop());
  assert.equal(api.view().enabled, false);
  assert.equal(calls.filter(x => x.enabled === false).length, 1);
});

for (const [reason, prevent] of Object.entries({
  "shared worker active": c => { c.data.server.enabled = true; },
  "unknown account permission": c => { c.data.server.known = false; },
  "account revoke in progress": c => { c.data.server.pendingStop = true; },
  "preview": c => { c.state.config.local_connected = true; },
  "account transfer": c => { c.state.account = two; },
  "history lock": c => { c.state.writerOwned = false; },
  "no storage": c => { c.state.storageAvailable = false; },
  "signed out": c => { c.state.account = null; },
  "suspended": c => { c.data.visible = false; },
  "master disabled": c => { c.state.featurePreferences.proactivePreferences = { enabled: false }; },
  "preview line": c => { c.state.credential = "preview"; },
  "subscription": c => { c.state.provider = "subscription"; },
  "not retained": c => { c.state.credentialRetention = "tab"; },
  "hosted": c => { c.state.credential = "acct1.fixture"; },
  "expired": c => { c.state.credentialExpiresAt = Date.now() - 1; },
  "stale envelope": c => { c.data.line = { ...line, credential: "b".repeat(136) }; },
  "other device model": c => { c.data.line = { ...line, model: "two" }; },
  "missing keychain receipt": c => { c.data.line = null; },
  "changed notice": c => { c.offer.notice_version = "new"; },
  "changed retention": c => { c.offer.inbox_days = 90; },
  "disabled release": c => { c.offer.enabled = false; },
})) {
  test("never ask for a new grant with " + reason, async () => {
    const c = client();
    await tick();
    prevent(c);
    assert.equal(await c.api.enable(shown), false);
    assert.equal(c.approvals().length, 0);
  });
}

test("the same visible line, clock and page must still be active after the account read", async () => {
  for (const change of [c => { c.state.model = "two"; }, c => { c.data.visible = false; },
    c => { c.state.featurePreferences.viewPreferences.quietHours.enabled = false; },
    c => { c.data.server.enabled = true; }, c => c.close()]) {
    const c = client();
    await tick();
    c.data.busy = defer();
    const grant = c.api.enable(shown);
    assert.ok(c.api.view().changing);
    change(c);
    c.data.busy.finish(c.data.server);
    assert.equal(await grant, false);
    assert.equal(c.approvals().length, 0);
  }
});

test("double tap, cancellation and a late native callback never retry a grant", async () => {
  const { api, data, approvals } = client();
  await tick();
  data.prompt = defer();
  const grant = api.enable(shown);
  await tick();
  assert.equal(await api.enable(shown), false);
  assert.ok(await api.stop());
  data.prompt.finish(true);
  assert.equal(await grant, false);
  assert.equal(api.view().enabled, false);
  assert.equal(approvals().length, 1);
});

test("a changed clock is paused, confirmed separately and never renewed by a wake", async () => {
  const { api, data, approvals, state, host, calls } = client();
  await tick();
  assert.ok(await api.enable(shown));
  state.featurePreferences.viewPreferences.quietHours.end = "08:55";
  host.emit("quiet-hours-changed");
  host.emit("preferences-changed");
  await tick();
  assert.equal(api.view().reason, "clock");
  assert.ok(api.view().pending);
  host.emit("phone-visibility");
  await tick();
  assert.equal(approvals().length, 1);
  assert.equal(calls.filter(x => x.quiet && x.enabled === undefined).length, 1);
  assert.ok(await api.enable(shown, true));
  assert.equal(approvals()[1].quiet.end, "08:55");
  data.offline = true;
  assert.equal(await api.stop(), false);
  assert.ok(api.view().pending);
  assert.equal(await api.enable(shown), false);
});

test("an invalid native status cannot be interpreted as off or available", async () => {
  const { data, api } = client();
  await tick();
  for (const bad of [null, [], { ...off, enabled: 1 }, { ...off, secret: true }, { ...off, reason: "not-a-reason" }]) {
    data.status = bad;
    assert.equal((await api.refresh()).known, false);
    assert.equal(api.view().canStart, false);
  }
});

function nativeFixture() {
  const calls = [], win = new EventTarget();
  Object.assign(win, { top: win, location: { href: "https://snow.xiaob.dev/" },
    webkit: { messageHandlers: { projectSnowIOS: { postMessage() {} } } },
    ProjectSnowIOS: { version: 1, localLetters: true, async call(action, body) {
      calls.push([action, body.operation || body.enabled, body.line?.model]);
      return true;
    } } });
  return { calls, ios: createIOSBridge(win) };
}

test("two same-turn model changes reach the vault in order even if the original model wins", async () => {
  const { calls, ios } = nativeFixture();
  assert.ok(await ios.session(one));
  await ios.saveLine(line);
  await Promise.all([ios.saveLine({ ...line, model: "two" }), ios.saveLine(line)]);
  assert.deepEqual(calls.filter(([type]) => type === "vault").map(row => row[2]), ["one", "two", "one"]);
});

test("clearing immediately cancels a stale save even when a new model is chosen", async () => {
  const { calls, ios } = nativeFixture();
  assert.ok(await ios.session(one));
  const stale = ios.saveLine(line);
  const clearing = ios.clearLine();
  const final = ios.saveLine({ ...line, model: "new" });
  assert.deepEqual(await Promise.all([stale, clearing, final]), [false, true, true]);
  assert.deepEqual(calls.filter(([type]) => type === "vault"), [["vault","clear",undefined],["vault","save","new"]]);
});

test("A → B → A in one turn cannot leave the original installation armed", async () => {
  const { calls, ios } = nativeFixture();
  assert.ok(await ios.session(one));
  await Promise.all([ios.session(two), ios.session(one)]);
  assert.deepEqual(calls.map(([action, value]) => [action,value]),
    [["session", undefined], ["localLetters", false], ["session", undefined]]);
  await ios.leave();
  assert.deepEqual(calls.slice(-2).map(row => row[0]), ["localLetters", "session"]);
});
