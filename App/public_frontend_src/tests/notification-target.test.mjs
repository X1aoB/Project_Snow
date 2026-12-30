import assert from "node:assert/strict";
import { test } from "node:test";
import { letterTarget, openPhoneLetter } from "../../public_frontend/modules/notification-target.mjs";

const event = "8cb5b63b-b5df-4b2e-acb4-b189808b365a";
const request = "a505b767-f5a4-4ed9-84d9-eba77ff80102";
const message = "proactive:" + request;
const tap = Object.freeze({ kind: "thread", room: "actor", eventId: event, remote: true });
const row = { role: "assistant", source: "letter", status: "sent", id: message, characterId: "actor", requestId: request };
function fixture() {
  const path = [], viewed = [];
  const item = { event_id: event, message_id: message, room: tap.room, kind: tap.kind };
  const host = {
    state: { account: { session_id: "session", signed_in: true }, historyEpoch: 4 },
    characterById: id => id === "actor" || id === "other",
    async v2(url, options) {
      path.push(url);
      assert.equal(options.method, "GET");
      assert.deepEqual(options.headers, { "X-Snow-Record-Session": "session" });
      assert.equal(options.cache, "no-store");
      return item;
    },
    background: { pull: async force => { path.push("inbox"); return force; } },
    async storeGet(table, id) {
      path.push(table);
      assert.equal(id, message);
      return row;
    },
    go: name => viewed.push(name), openCharacter: id => viewed.push(id),
  };
  return {host, path, item, viewed};
}

test("a receipt is read without generation, history scans or provider details", async () => {
  const {host, path, viewed} = fixture();
  await openPhoneLetter(host, tap, () => true);
  assert.deepEqual(path, ["/notifications/events/" + event + "?message=1", "inbox", "messages"]);
  assert.deepEqual(viewed, ["actor"]);
});

for (const [kind, prepare] of Object.entries({
  "replaced event": f => { f.item.event_id = request; },
  "group on the account channel": f => { f.item.kind = "group"; },
  "missing id on older server": f => { delete f.item.message_id; },
  "mismatched address": f => { f.item.room = "other"; },
  "invalid prefix": f => { f.item.message_id = "ordinary:" + request; },
  "incomplete pull": f => { f.host.background.pull = async () => false; },
  "expired": f => { f.host.v2 = async () => { throw Error("expired"); }; },
  "missing local message": f => { f.host.storeGet = async () => undefined; },
  "different local thread": f => { f.host.storeGet = async () => ({...row, characterId:"other"}); },
  "different request": f => { f.host.storeGet = async () => ({...row, requestId:event}); },
  "manual message": f => { f.host.storeGet = async () => ({...row, source:"chat"}); },
  "failed message": f => { f.host.storeGet = async () => ({...row, status:"failed"}); },
  "player message": f => { f.host.storeGet = async () => ({...row, role:"user"}); },
})) {
  test("an old thread cannot stand in for the tapped message: " + kind, async () => {
    const f = fixture();
    prepare(f);
    await openPhoneLetter(f.host, tap, () => true);
    assert.deepEqual(f.viewed, ["list"]);
    assert.ok(f.path.filter(path => path === "inbox").length <= 1);
  });
}

test("malformed taps cannot query even public endpoints", async () => {
  for (const override of [{eventId:""}, {eventId:"../account"}, {eventId:[event]}, {remote:false}, {kind:"group"}]) {
    const f = fixture();
    await openPhoneLetter(f.host, {...tap, ...override}, () => true);
    assert.deepEqual(f.path, []);
    assert.deepEqual(f.viewed, ["list"]);
  }
});

test("switching accounts, clearing and navigating cannot redirect the current screen", async () => {
  for (const field of ["account", "historyEpoch", "changingAccount"]) {
    const {host} = fixture();
    host.background.pull = async () => { host.state[field] = null; return true; };
    if (field === "changingAccount")
      host.background.pull = async () => { host.state.changingAccount = true; return true; };
    assert.equal(await letterTarget(host, event, () => true), null);
  }
  const f = fixture();
  let current = true;
  f.host.storeGet = async () => { current = false; return row; };
  await openPhoneLetter(f.host, tap, () => current);
  assert.deepEqual(f.viewed, []);
});
