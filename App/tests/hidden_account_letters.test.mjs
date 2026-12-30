import test from "node:test";
import assert from "node:assert/strict";
import { accountLetters } from "../public_frontend/modules/background-letters.mjs";

const id = "00000000-0000-0000-0000-000000000001";
const nextTurn = () => new Promise(resolve => setImmediate(resolve));

function hiddenWindow() {
  let tick;
  Object.defineProperty(globalThis, "navigator", { value: { onLine: true }, configurable: true });
  globalThis.window = { addEventListener() {}, setInterval(fn, interval) {
    assert.equal(interval, 90000);
    tick = fn;
  } };
  globalThis.document = { hidden: true, addEventListener() {} };
  const requests = [], commits = [], cursors = [];
  const feature = { enabled: true, notice_version: "background-letter-cost-1" };
  const state = {
    account: { signed_in: true, session_id: id, line: true, owner: "one" },
    config: { accounts: { enabled: true }, proactive_messages: { letters: { background: feature } } },
    historyEpoch: 0, storageAvailable: true, writerOwned: true
  };
  const host = {
    state, foreground: () => false, emit() {}, on() {}, characterById: () => true, storeGet: async () => null,
    constants: { ACCOUNT_LINE: "acct1." },
    saveFeatureState: async (key, value) => cursors.push([key, value]),
    async v2(path, options) {
      requests.push({ path, options });
      if (host.before) await host.before();
      return { items: [{ seq: 1, request_id: id, message_id: "proactive:" + id,
        character_id: "fixture", created_ms: Date.now(), source: "letter", status: "completed",
        content_blocks: [{ type: "message", text: "fixture" }] }], high_watermark: 2, more: false };
    }
  };
  const letters = accountLetters(host, {
    owner: () => state.account.owner, idle: () => !host.busy, bridge() {},
    commit: async (item, cursor, valid) => { if (valid()) commits.push(cursor); }
  });
  letters.install();
  return { host, state, feature, requests, commits, cursors, tick };
}

test("the hidden interval neither runs a native receiver twice nor bypasses writer and account gates", async () => {
  for (const block of [
    f => { f.host.nativeNotifications = () => true; },
    f => { f.host.phoneLetters = {}; window.SnowPhone = { accountLetters: true }; },
    () => { window.SnowNative = {}; }, () => { navigator.onLine = false; },
    f => { f.feature.enabled = false; }, f => { f.state.config.accounts.enabled = false; },
    f => { f.state.writerOwned = false; }, f => { f.state.storageAvailable = false; },
    f => { f.state.changingAccount = true; }, f => { f.state.account.signed_in = false; },
    f => { f.host.busy = true; }, f => { f.state.account.line = false; }
  ]) {
    const f = hiddenWindow();
    block(f);
    f.tick();
    await nextTurn();
    assert.deepEqual(f.requests, []);
  }
});

test("a late hidden page cannot write after owner, login, writer, or history changes", async () => {
  for (const change of [
    f => { f.state.account.owner = "two"; },
    f => { f.state.account.session_id = id.replace(/1$/, "2"); },
    f => { f.state.historyEpoch++; }, f => { f.state.writerOwned = false; },
    f => { f.state.changingAccount = true; }, f => { f.host.busy = true; }
  ]) {
    const f = hiddenWindow();
    f.host.before = () => change(f);
    f.tick();
    await nextTurn();
    assert.equal(f.requests.length, 1);
    const { path, options } = f.requests[0];
    assert.equal(path, "/letters/inbox?after=0");
    assert.equal(options.method, undefined);
    assert.equal(options.body, undefined);
    assert.deepEqual(options.headers, { "X-Snow-Record-Session": id });
    assert.deepEqual(f.commits, []);
    assert.deepEqual(f.cursors, []);
  }
});
