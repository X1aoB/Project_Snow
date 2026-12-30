import test from "node:test";
import assert from "node:assert/strict";
import { recordAlerts } from "../../public_frontend/modules/ios-record-notices.mjs";

const session = "11111111-1111-4111-8111-111111111111";
const cursor = "0123456789ab.0";
const filtered = {
  quiet: { start: "00:00", end: "08:00", timeZone: "local", enabled: true },
  muted: ["room-a", "room-c"],
};

function device(reject = () => false) {
  const events = new Map(), calls = [], state = {
    storageAvailable: true, writerOwned: true, featurePreferences: {},
    account: { signed_in: true, session_id: session, records: {enabled: true} },
  };
  let enabled = false, ready = false, approve = async () => true, current = session;
  const host = {
    state, groupHistoryAvailable: () => true,
    groups: () => ({ rows: () => [
      {id:"room-c", muted:true, title:"never sent"}, {id:"room-b"}, {id:"room-a", muted:true},
    ] }),
    on(name, callback) { events.set(name, callback); return () => events.delete(name); },
    emit(name) { events.get(name)?.(); },
  };
  const client = recordAlerts({
    session: () => current,
    async send(body) {
      calls.push(body);
      if (reject(body)) return false;
      if (!Object.keys(body).length) return {enabled, ready, available: true};
      if (body.paused) ready = false;
      if (body.enabled === false) ready = enabled = false;
      if (enabled && body.cursor) ready = true;
      return true;
    },
    async prompt(body) {
      calls.push(body);
      return ready = enabled = await approve();
    },
  });
  const detach = client.attach(host);
  return { host, state, client, calls, events, detach, approve: fn => { approve = fn; },
    change(value) { current = state.account.session_id = value; host.emit("account-changed"); } };
}

test("record alerts are passive, opt-in per device and start only after a durable sync", async () => {
  const { client, calls, detach, events } = device();
  assert.equal(await client.toggle(true), false);
  for (const invalid of ["", "00.1", "0123456789ab.01", "0123456789ab.9223372036854775808", cursor + "&leak"])
    client.checkpoint(invalid, session);
  client.checkpoint(cursor, "other");
  assert.deepEqual(calls, [{filters:filtered}]);
  client.checkpoint(cursor, session);
  assert.deepEqual(calls.at(-1), {filters:filtered, cursor});
  assert.deepEqual(await client.read(), {enabled:false,ready:false,available:true,synced:true});
  assert.equal(await client.toggle(true), true);
  assert.deepEqual(calls.find(value => value.enabled), {enabled:true, filters:filtered, cursor});
  assert.equal(await client.toggle(false), true);
  detach();
  assert.equal(events.size, 0);
  assert.equal(await client.read(), null);
});

test("quiet changes reach the device and a pause, clear, or account change invalidates the watermark", async () => {
  const { host, state, client, calls, change } = device();
  client.checkpoint(cursor, session);
  assert.equal(await client.toggle(true), true);
  state.featurePreferences.viewPreferences = {quietHours: {enabled:true,start:"22:30",end:"07:00",timeZone:"Asia/Shanghai"}};
  host.emit("quiet-hours-changed");
  assert.deepEqual(calls.at(-1), {filters:{...filtered, quiet:state.featurePreferences.viewPreferences.quietHours}});
  host.emit("history-cleared");
  assert.deepEqual(calls.at(-1), {paused:true});
  assert.equal((await client.read()).synced, false);
  client.checkpoint(cursor, session);
  state.cloud = {paused:true};
  host.emit("cloud-changed");
  assert.deepEqual(calls.at(-1), {paused:true});
  state.account.records.enabled = false;
  host.emit("account-changed");
  assert.deepEqual(calls.at(-1), {enabled:false});
  state.account.records.enabled = true;
  state.cloud.paused = false;
  change("22222222-2222-4222-8222-222222222222");
  client.checkpoint(cursor, session);
  assert.equal(await client.toggle(true), false);
  change("");
  assert.equal(await client.read(), null);
});

test("a lost pause is retried and cannot hand off a previous account checkpoint", async () => {
  let fail = true;
  const { client, state, host, calls } = device(args => args.paused && fail);
  client.checkpoint(cursor, session);
  assert.equal(await client.toggle(true), true);
  client.handoff(session);
  assert.deepEqual(calls.at(-1), {handoff:session, filters:filtered, cursor});
  state.cloud = {paused:true};
  host.emit("cloud-changed");
  assert.equal((await client.read()).pending, true);
  assert.equal((await client.read()).ready, false);
  host.emit("phone-visibility");
  await Promise.resolve();
  assert.equal(calls.filter(row => row.paused).length, 2);
  client.handoff(session);
  assert.equal(calls.filter(row => row.handoff).length, 1);
  await Promise.resolve();
  fail = false;
  host.emit("native-notifications-changed");
  await Promise.resolve();
  state.cloud.paused = false;
  host.emit("cloud-changed");
  client.handoff(session);
  assert.equal((await client.read()).synced, false);
  assert.equal(calls.filter(row => row.handoff).length, 1);
  client.checkpoint(cursor, session);
  client.handoff(session);
  assert.equal(calls.filter(row => row.handoff).length, 2);
});

test("a failed explicit stop survives a sync and is never turned into re-consent", async () => {
  let fail = true;
  const { client, host, calls } = device(args => args.enabled === false && fail);
  client.checkpoint(cursor, session);
  assert.equal(await client.toggle(true), true);
  assert.equal(await client.toggle(false), false);
  assert.equal((await client.read()).pending, true);
  client.checkpoint("0123456789ab.1", session);
  client.handoff(session);
  assert.equal(calls.some(row => row.handoff), false);
  await Promise.resolve();
  fail = false;
  host.emit("phone-visibility");
  await Promise.resolve();
  assert.equal((await client.read()).enabled, false);
  assert.equal(calls.filter(row => row.enabled === true).length, 1);
});

test("a permission dialog cannot reactivate a previous account or accept a denied prompt", async () => {
  const { client, approve, change, calls } = device();
  client.checkpoint(cursor, session);
  approve(async () => false);
  assert.equal(await client.toggle(true), false);
  let respond;
  approve(() => new Promise(resolve => { respond = resolve; }));
  const choice = client.toggle(true);
  change("");
  const count = calls.length;
  respond(true);
  assert.equal(await choice, false);
  assert.equal(calls.length, count);
});
