import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";
import { setImmediate as tick } from "node:timers/promises";
import { createIOSBridge } from "../../public_frontend/modules/ios-bridge.mjs";

const source = readFileSync(new URL("../Resources/WebBridge.js", import.meta.url), "utf8");
const id = "77777777-8888-4444-aabb-123456789012";
const account = { signed_in: true, history_scope: "d".repeat(64), session_id: id };
function app({ address = "https://snow.xiaob.dev/", embedded = false, reply = () => true } = {}) {
  const win = new EventTarget(), calls = [];
  win.location = new URL(address);
  win.top = embedded ? {} : win;
  win.webkit = { messageHandlers: { projectSnowIOS: { async postMessage(body) {
    calls.push(body);
    return reply(body, win);
  } } } };
  runInNewContext(source, { window: win, location: win.location, atob, Response });
  return { win, calls, bridge: createIOSBridge(win) };
}

test("only record checkpoints and local alert filters may cross the iOS bridge", async () => {
  const { win, calls } = app();
  const call = body => win.ProjectSnowIOS.call("records", body);
  const cursor = "fedcba987654.1";
  const filters = { muted: ["group-1"], quiet: { enabled: true, start: "23:00", end: "07:00", timeZone: "Asia/Shanghai" } };
  const accepted = [{}, { enabled: false }, { paused: true }, { filters }, { filters, cursor },
                    { enabled: true, filters, cursor }, { handoff: id, filters, cursor }];
  for (const data of accepted) assert.equal(await call(data), true);
  for (const data of [{ cursor }, { enabled: true }, { paused: false }, { filters, cursor, text: "hidden" },
    { filters, cursor, handoff: "bad" }, { filters, cursor, handoff: id, enabled: true },
    { filters, cursor: "fedcba987654.9223372036854775808" }, { filters, cursor: cursor + "&read=true" },
    { filters: { ...filters, muted: ["invalid/name"] } }, { filters: { ...filters, quiet: { ...filters.quiet, start: "99:99" } } },
    { filters: { ...filters, sender: "no" } }, { filters, cursor, enabled: false }, { url: "https://example.invalid/" }]) {
    assert.equal(await call(data), null);
  }
  assert.equal(calls.length, accepted.length);
  assert.deepEqual(calls.map(item => item.args), accepted);
  win.location.pathname = "/privacy/";
  assert.equal(await call({}), null);
  assert.equal(calls.length, accepted.length);
});

test("handoff requires a foreground checkpoint and is dropped on history clear or logout", async () => {
  const { bridge, win, calls } = app();
  const hooks = new Map(), accountState = {...account, records:{ enabled:true }};
  const host = {
    state:{account:accountState, storageAvailable:true, writerOwned:true}, groupHistoryAvailable:()=>true,
    foreground:()=>true, on:(name, cb)=>{hooks.set(name,cb);return ()=>hooks.delete(name);},
    emit:(name)=>hooks.get(name)?.(),
  };
  assert.equal(await bridge.session(accountState), true);
  const close = bridge.connectUI(host, {blocked:()=>false,suspend:()=>{}});
  const pause = async ticket => {
    win.dispatchEvent(new CustomEvent("projectsnow:ios",{ detail:{type:"pause", handoff:ticket} }));
    await tick();
    return calls.filter(row=>row.action==="records" && row.args.handoff).length;
  };
  assert.equal(await pause(id), 0);
  bridge.records.checkpoint("fedcba987654.1", id);
  assert.equal(await pause("bad"), 0);
  assert.equal(await pause(id), 1);
  host.emit("history-cleared");
  assert.equal(await pause(id), 1);
  bridge.records.checkpoint("fedcba987654.2", id);
  await bridge.leave();
  assert.equal(await pause(id), 1);
  close();
});

test("the actual document-start script only exposes a fixed interface on a first-party product page", async () => {
  for (const scenario of [{ address: "https://snow.xiaob.dev/privacy/" }, { address: "https://snow.invalid/" },
    { address: "https://snow.xiaob.dev/?account=a" }, { embedded: true }]) {
    const { win } = app(scenario);
    assert.equal(win.ProjectSnowIOS, undefined);
  }
  const { win, calls } = app();
  assert.ok(Object.isFrozen(win.ProjectSnowIOS));
  assert.throws(() => { win.ProjectSnowIOS = {}; });
  for (const operation of ["fetch", "pickImage", "device_token", "openURL", "eval"]) {
    assert.equal(await win.ProjectSnowIOS.call(operation), null);
  }
  assert.equal(calls.length, 0);
  win.location.pathname = "/official/";
  assert.equal(await win.ProjectSnowIOS.call("ready"), null);
  assert.equal(calls.length, 0);
});

test("a pending event is released after the new account has an authenticated listener", async () => {
  let bound = false, mail = true;
  const { bridge, calls } = app({ reply({ action, args }, win) {
    if (action === "session") bound = args.session_id === id;
    if (action === "ready" && bound && mail) {
      mail = false;
      win.dispatchEvent(new CustomEvent("projectsnow:ios", { detail: { type: "arrival", eventId: id } }));
    }
    return true;
  } });
  const rooms = [];
  bridge.listen({
    async v2(path, request) {
      assert.equal(path, "/notifications/events/" + id);
      assert.equal(request.headers["X-Snow-Record-Session"], id);
      return { event_id: id, kind: "group", room: "fixture" };
    },
    openRoom: destination => rooms.push(destination),
  });
  assert.equal(await bridge.session(account), true);
  await tick();
  assert.deepEqual(rooms, [{ kind: "group", room: "fixture" }]);
  assert.deepEqual(calls.map(item => [item.v, item.action]), [[1, "ready"], [1, "session"], [1, "ready"]]);
});

test("notice status and single-time reminders use disjoint, strictly typed payloads", async () => {
  const state = { permission: "allowed", registration: "revoking", reminder: true };
  const { win, calls } = app({ reply: ({ action }) => action === "noticeState" ? state : true });
  const { call } = win.ProjectSnowIOS;
  assert.deepEqual(await call("noticeState", {}), state);
  const plans = [{ enabled: true }, { at: Date.now() + 90000 }, { at: 0 }, { enabled: false }];
  for (const args of plans) assert.equal(await call("reminder", args), true);
  assert.deepEqual(JSON.parse(JSON.stringify(calls)), [
    { v: 1, action: "noticeState", args: {} },
    ...plans.map(args => ({ v: 1, action: "reminder", args })),
  ]);
  calls.length = 0;
  for (const args of [{}, { at: -1 }, { at: false }, { at: "0" }, { at: NaN }, { at: 1.8 },
    { at: Number.MAX_SAFE_INTEGER + 1 }, { enabled: 1 }, { enabled: "true" }, { enabled: true, at: 0 },
    { at: 50, title: "fixture" }, { session_id: id }, { device_token: "fixture" }]) {
    assert.equal(await call("reminder", args), false);
  }
  assert.equal(await call("noticeState", { enabled: true }), null);
  assert.deepEqual(calls, []);
});

test("notice commands refuse late replies across navigation and cannot send from a different page", async () => {
  for (const [action, args, unavailable] of [["noticeState", {}, null], ["reminder", { enabled: true }, false]]) {
    const { win, calls } = app({ reply(_body, window) {
      window.location.pathname = "/privacy/";
      return true;
    } });
    assert.equal(await win.ProjectSnowIOS.call(action, args), unavailable);
    assert.equal(await win.ProjectSnowIOS.call(action, args), unavailable);
    assert.equal(calls.length, 1);
  }
  const { win } = app({ reply: () => "true" });
  assert.equal(await win.ProjectSnowIOS.call("reminder", { enabled: true }), false);
});

test("clear beats a queued save and a stale read, even when a session leaves the same turn", async () => {
  let release;
  const { bridge, calls } = app({ reply({ args }) {
    if (args.operation === "load") return new Promise(resolve => { release = resolve; });
    return true;
  } });
  const line = { credential: "q".repeat(120), provider: "test", model: "synthetic",
    retention: "24h", expiresAt: Date.now() + 60000 };
  await bridge.session(account);
  const saved = bridge.saveLine(line);
  await bridge.clearLine();
  assert.equal(await saved, false);
  const stalled = bridge.loadLine();
  await tick();
  const clear = bridge.clearLine();
  const left = bridge.leave();
  release(line);
  assert.equal(await clear, true);
  await left;
  assert.equal(await stalled, null);
  assert.deepEqual(calls.filter(item => item.action === "vault").map(item => item.args.operation),
    ["clear", "load", "clear"]);
});

test("resident data round-trips as a Response or a CSP-compatible static image with no fetch fallback in native", async () => {
  const { bridge, calls } = app({ reply({ args }) {
    if (args.path.endsWith(".png")) return { mime: "image/png", base64: "YQ==" };
    if (args.path.endsWith(".json")) return { mime: "application/json", base64: "e30=" };
    return { mime: "text/javascript", base64: "Yg==" };
  } });
  const response = await bridge.asset("/wardrobe/objects/demo.json");
  assert.equal(response.headers.get("Content-Type"), "application/json");
  assert.equal(response.headers.get("Content-Length"), "2");
  assert.deepEqual(await response.json(), {});
  assert.equal(await bridge.image("/shared/brand/logo.png"), "data:image/png;base64,YQ==");
  assert.equal(await bridge.asset("/media/fake.webp"), null);
  assert.equal(await bridge.asset("/assets/%2e%2e/private.json"), null);
  assert.equal(calls.length, 3);
});

test("parallel resource consumers wait for the local byte reader", async () => {
  let concurrent = 0, peak = 0;
  const { bridge } = app({ async reply() {
    concurrent++;
    peak = Math.max(peak, concurrent);
    await tick();
    concurrent--;
    return { mime: "image/png", base64: "YQ==" };
  } });
  const result = await Promise.all(Array.from({ length: 8 }, (_, i) => bridge.image("/assets/" + i + ".png")));
  assert.ok(result.every(url => url === "data:image/png;base64,YQ=="));
  assert.equal(peak, 1);
});

test("local notices require a standalone random ticket and no caller supplied route", async () => {
  const { win, calls } = app();
  const take = args => win.ProjectSnowIOS.call("takeNotice", args);
  for (const args of [{}, null, [], {ticket:[]}, {ticket:"wrong"}, {ticket:id, room:"room"},
    {ticket:id, kind:"group"}, {ticket:id, cursor:"fedcba987654.1"}, {eventId:id}])
    assert.equal(await take(args), null);
  assert.equal(calls.length, 0);
  assert.equal(await take({ticket:id}), true);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].action, "takeNotice");
  assert.deepEqual(Object.keys(calls[0].args), ["ticket"]);
});

test("device letter bridge only conveys a preference or an explicit native consent request", async () => {
  const state = {available:true, enabled:false, pending:true, expiresAt:0, reason:"pending"};
  const { win, calls } = app({ reply:({args})=>Object.keys(args).length ? true : state });
  assert.equal(win.ProjectSnowIOS.localLetters, true);
  assert.throws(() => { win.ProjectSnowIOS.localLetters = false; });
  const call = args => win.ProjectSnowIOS.call("localLetters", args);
  const quiet = { enabled:true, start:"22:30", end:"06:00", timeZone:"local" };
  assert.deepEqual(await call({}), state);
  const accepted = [{ enabled:false }, { enabled:true, quiet }, { quiet },
    { quiet:{...quiet, enabled:false, timeZone:"Asia/Shanghai"} }];
  for (const args of accepted) assert.equal(await call(args), true);
  assert.deepEqual(JSON.parse(JSON.stringify(calls.map(body=>body.args))), [{}, ...accepted]);
  calls.length = 0;
  for (const args of [null, [], true, { enabled:true }, { enabled:0 }, { enabled:false, quiet },
    { enabled:true, quiet, model:"fixture" }, { quiet, request_id:id }, { quiet, credential:"bad" },
    { quiet, provider:"fixture" }, { quiet, permit:"bad" }, { quiet, operation:"send" },
    { quiet:{ ...quiet, timeZone:"no/such" } }, { quiet:{ ...quiet, session_id:id } },
    { quiet:{ ...quiet, enabled:1 } }, { quiet:{ ...quiet, start:"24:00" } }, { quiet:{ ...quiet, end:"22:30" } }])
    assert.equal(await call(args), false);
  assert.equal(calls.length, 0);
  for (const operation of ["challenge","consent","send","revoke","clock","receipt"])
    assert.equal(await win.ProjectSnowIOS.call(operation, {}), null);
  assert.equal(calls.length, 0);
});

test("device letter state rejects unrecognized fields and replies received after navigation", async () => {
  const status = {available:true, enabled:true, pending:false, expiresAt:42, reason:"ready"};
  for (const broken of [{expiresAt:-1}, {enabled:1}, {reason:"other"}, {nonce:"bad"}, {model:"fixture"}]) {
    const { win } = app({ reply:()=>({...status,...broken}) });
    assert.equal(await win.ProjectSnowIOS.call("localLetters", {}), null);
  }
  const { win } = app({ reply:(_, host)=>{host.location.pathname="/official/"; return true;} });
  assert.equal(await win.ProjectSnowIOS.call("localLetters", {enabled:false}), false);
});

async function opened({ kind = "thread", stamp = Date.now(), patch = {}, scenario = "" } = {}) {
  const cursor = "fedcba987654.9007199254740993";
  const data = kind === "list" ? { kind } : { kind, room:"one", created_ms:stamp, cursor };
  const { bridge, calls, win } = app({ reply: ({ action }) =>
    action === "takeNotice" ? scenario === "forged" ? null : data : true });
  const hooks = new Map(), opened = [], state = { account:{ ...account, records:{ enabled:true } },
    storageAvailable:true, writerOwned:true, historyEpoch:4 };
  const row = { characterId:"one", id:"synthetic", createdAt:stamp, role:"assistant", status:"sent",
    contentBlocks:[{ type:"sticker" }], ...(kind === "group" ? { groupId:"one", role:"character",
      status:"final", createdAt:new Date(stamp).toISOString(), requestId:"request", utteranceIndex:0, id:"request:0" } : {}),
    ...patch };
  const group = { rows:() => [{ id:"one", muted:scenario === "muted" }], client:{ store:{
    database:"project-snow-public-groups", state:async () => ({ groups:[{groupId:"one"}], messages:[row] })
  } } };
  let reloads = 0, reads = 0, syncs = 0;
  const host = {
    state, foreground:()=>true, busy:()=>false, editingComposer:()=>false, storageName:name=>name,
    groupHistoryAvailable:()=>true, groups:()=>group, characterById:name=>name === "one",
    on(name, cb) { hooks.set(name, cb); return () => hooks.delete(name); }, emit:name=>hooks.get(name)?.(),
    openGroup:name=>opened.push("group:" + name), openCharacter:name=>opened.push("thread:" + name),
    go:name=>opened.push(name),
  };
  const openDB = async () => ({
    name: scenario === "other-db" ? "other" : "project-snow-public",
    transaction(name, mode) {
      assert.equal(name, "messages"); assert.equal(mode, "readonly"); reads++;
      const tx = { objectStore:()=>({ index:index=>({ getAll(key, count) {
        assert.equal(index, "by_character_created");
        assert.deepEqual(key, ["one", stamp]); assert.equal(count, 2);
        queueMicrotask(() => tx.oncomplete());
        return {result:scenario === "duplicate" ? [row,row] : [row]};
      } }) }) };
      return tx;
    },
  });
  await bridge.session(account);
  const stop = bridge.connectUI(host, {
    suspend:()=>{}, blocked:()=>false, historyVersion:()=>state.historyEpoch-reloads, openDB,
    async syncRecords(ready) {
      syncs++;
      assert.ok(ready());
      state.historyEpoch++;
      if (scenario !== "cleared") reloads++;
      if (scenario === "signed-out") await bridge.leave();
      if (scenario === "route") host.emit("route-changed");
      if (scenario !== "no-ack") bridge.records.checkpoint(
        scenario === "old" ? "fedcba987654.9007199254740992" :
        scenario === "reset" ? "123456789abc.9007199254740994" : cursor, id);
      return scenario !== "failed";
    }
  });
  bridge.records.checkpoint(cursor, id);
  const emit = detail => win.dispatchEvent(new CustomEvent("projectsnow:ios",{ detail }));
  emit({ type:"arrival", ticket:id, room:"forged" });
  emit({ type:"arrival", ticket:id, eventId:id });
  emit({ type:"arrival", ticket:id });
  emit({ type:"arrival", ticket:id });
  await tick();
  stop();
  assert.equal(calls.filter(c => c.action === "takeNotice").length, 1);
  // Reading a device grant on wake never authorizes a paid action. The
  // signed-out case also revokes the departing session's permission.
  const grants = calls.filter(c => c.action === "localLetters");
  assert.deepEqual(grants.map(c => ({...c.args})), scenario === "signed-out" ? [{enabled:false}] : [{}]);
  assert.ok(calls.every(c => ["session","ready","records","takeNotice","localLetters"].includes(c.action)));
  return {opened, syncs, reads};
}

test("a fresh local ticket opens only a verified incoming record in the exact room", async () => {
  assert.deepEqual(await opened(), {opened:["thread:one"], syncs:1, reads:1});
  assert.deepEqual(await opened({kind:"group"}), {opened:["group:one"], syncs:1, reads:0});
  assert.deepEqual(await opened({kind:"list"}), {opened:["list"], syncs:0, reads:0});
  assert.deepEqual(await opened({scenario:"forged"}), {opened:[], syncs:0, reads:0});
  assert.deepEqual(await opened({stamp:Date.now()-7*3600000}), {opened:["list"], syncs:0, reads:0});
  for (const scenario of ["failed","no-ack","old","reset","other-db","duplicate"])
    assert.deepEqual((await opened({scenario})).opened, ["list"], scenario);
  for (const scenario of ["signed-out","route","cleared"])
    assert.deepEqual((await opened({scenario})).opened, [], scenario);
});

test("same room alone, muted groups and invalid incoming rows cannot authorize a direct opening", async () => {
  for (const patch of [{createdAt:1}, {characterId:"other"}, {role:"user"}, {status:"pending"}, {partial:true},
    {source:"letter"}, {createdAtEstimated:true}, {channel:"in_person"}, {imported:true}, {contentBlocks:[]}])
    assert.deepEqual((await opened({patch})).opened, ["list"]);
  for (const patch of [{status:"partial"}, {role:"assistant"}, {groupId:"other"}, {id:"request:1"}, {utteranceIndex:-1}])
    assert.deepEqual((await opened({kind:"group", patch})).opened, ["list"]);
  assert.deepEqual((await opened({kind:"group", scenario:"muted"})).opened, ["list"]);
});
