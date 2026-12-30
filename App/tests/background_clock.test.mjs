import test from "node:test";
import assert from "node:assert/strict";
import { accountLetters } from "../public_frontend/modules/background-letters.mjs";

const session = "00000000-0000-0000-0000-000000000001";
const path = "/letters/background";
const tick = () => new Promise(resolve => setImmediate(resolve));
function fixture() {
  const hours = { timeZone: "UTC", enabled: true, start: "00:00", end: "08:00" };
  const state = {
    account: { signed_in: true, session_id: session, line: true },
    config: { accounts: { enabled: true }, proactive_messages: { letters: { background: {
      enabled: true, notice_version: "background-letter-cost-1" } } } },
    writerOwned: true, storageAvailable: true, historyEpoch: 0,
    credential: "acct1.synthetic", featurePreferences: { viewPreferences: { quietHours: hours } }
  };
  const grant = { enabled: true, provider: "synthetic", model: "fixture", worker_available: true,
    expires_ms: Date.now() + 86400000, clock_scope: "a".repeat(64), clock_revision: "1".repeat(64),
    zone: "UTC", quiet: "00:00-08:00" };
  const store = new Map(), events = [], alerts = [], posts = [], listeners = new Map();
  const listen = (name, fn) => listeners.set(name, fn);
  const emit = name => { events.push(name); listeners.get(name)?.(); };
  Object.defineProperty(globalThis, "navigator", { value: { onLine: true }, configurable: true });
  globalThis.window = { addEventListener: listen, setInterval() {} };
  globalThis.document = { addEventListener: listen };
  const host = {
    state, on: listen, emit, foreground: () => true, configured: () => true,
    constants: { ACCOUNT_LINE: "acct1." }, banner: text => alerts.push(text),
    storeGet: async (_, key) => structuredClone(store.get(state.account.session_id + key)),
    saveFeatureState: async (key, value) => store.set(state.account.session_id + key, structuredClone(value)),
    async v2(url, request) {
      if (!navigator.onLine) throw Error("offline");
      assert.equal(request.headers["X-Snow-Record-Session"], state.account.session_id);
      assert.equal(request.headers["X-Snow-Letter-Clock"], "1");
      if (url === path && !request.method) return { ...grant };
      posts.push([url, JSON.parse(request.body)]);
      assert.equal(url, path + "/clock");
      assert.deepEqual(posts.at(-1)[1], { clock_scope: grant.clock_scope, expected_revision: grant.clock_revision });
      if (host.before) await host.before();
      grant.quiet = request.headers["X-Snow-Quiet"] || "";
      grant.zone = request.headers["X-Snow-Time-Zone"];
      grant.clock_revision = (posts.length + 1).toString().repeat(64);
      if (host.after) await host.after();
      return { ...grant };
    }
  };
  const open = () => accountLetters(host, { owner: () => "synthetic", bridge() {}, idle: () => false });
  return { open, host, grant, hours, state, events, emit, alerts, posts, store };
}

test("same-zone offline edits survive restart and online catch-up without a new approval", async () => {
  const f = fixture(), first = f.open();
  await first.refresh(true);
  navigator.onLine = false;
  f.hours.start = "21:00";
  await first.clockChanged(true);
  assert.equal(first.view().pendingQuiet, true);
  assert.equal(f.posts.length, 0);
  const resumed = f.open();
  resumed.install();
  await tick();
  assert.equal(resumed.view().pendingQuiet, true);
  navigator.onLine = true;
  f.emit("online");
  await tick();
  assert.equal(f.grant.quiet, "21:00-08:00");
  assert.equal(resumed.view().pendingQuiet, false);
  assert.equal(f.posts.length, 1);
  assert.equal(f.events.filter(e => e === "background-clock-changed").length, 3);
  assert.doesNotMatch(JSON.stringify([...f.store.values()]), /acct1|credential|provider|session|nonce/);
});

test("failed POST retries only after reading, committed POST with lost response is not replayed", async () => {
  for (const when of ["before", "after"]) {
    const f = fixture(), letters = f.open();
    await letters.refresh(true);
    f.hours.enabled = false;
    f.host[when] = () => { throw Error("network"); };
    await letters.clockChanged(true);
    assert.equal(letters.view().pendingQuiet, true);
    delete f.host[when];
    await letters.refresh(true);
    assert.equal(f.grant.quiet, "");
    assert.equal(f.posts.length, when === "before" ? 2 : 1);
    assert.equal(letters.view().pendingQuiet, false);
  }
});

test("replacement, revocation, expiry or another device's edit invalidate pending work", async () => {
  for (const change of [{ clock_scope: "b".repeat(64), clock_revision: "3".repeat(64) },
    { enabled: false }, { expires_ms: Date.now() + 1000 }, { clock_revision: "2".repeat(64), quiet: "23:00-07:00" }]) {
    const f = fixture(), letters = f.open();
    await letters.refresh(true);
    navigator.onLine = false;
    f.hours.start = "21:00";
    await letters.clockChanged(true);
    assert.equal(letters.view().pendingQuiet, true);
    if (change.expires_ms) for (const row of f.store.values()) row.expires = Date.now() - 1;
    Object.assign(f.grant, change);
    navigator.onLine = true;
    await letters.refresh(true);
    assert.equal(letters.view().pendingQuiet, false);
    assert.equal(f.posts.length, 0);
    assert.equal(f.alerts.length, 1);
  }
});

test("a conflict between GET and POST stops retries and explains why", async () => {
  const f = fixture(), letters = f.open();
  await letters.refresh(true);
  f.hours.start = "20:00";
  f.host.before = () => { throw Object.assign(Error("background_clock_changed"), { httpStatus: 409 }); };
  await letters.clockChanged(true);
  assert.equal(letters.view().pendingQuiet, false);
  await letters.refresh(true);
  assert.equal(f.posts.length, 1);
  assert.equal(f.alerts.length, 1);
});

test("switching accounts while an edit is in flight never writes to the new account", async () => {
  const f = fixture(), letters = f.open();
  await letters.refresh(true);
  f.hours.start = "21:00";
  let release;
  f.host.after = () => new Promise(done => { release = done; });
  const editing = letters.clockChanged(true);
  await tick();
  assert.equal(letters.view().pendingQuiet, true);
  f.state.account.session_id = session.replace(/1$/, "2");
  letters.sync();
  release();
  await editing;
  assert.equal(letters.view().pendingQuiet, false);
  assert.equal(f.store.size, 1);
  assert.equal(f.posts.length, 1);
  assert.equal(f.alerts.length, 0);
});
