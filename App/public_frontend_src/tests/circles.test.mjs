import test from "node:test";
import assert from "node:assert/strict";
import { autoAvailable, autoClient, checkAuto, clockFor, quietNow, sameLine } from "../../public_frontend/modules/heim-auto.mjs";
import { checkCircle, circleClient, circleEnabled, circleNames, circleClock, DAY_MS, expiresAt, hasNewPosts, noteSeen } from "../../public_frontend/modules/circles.mjs";

const uid = "12345678-1234-1234-1234-123456789012";
const user = { nickname: "同名玩家", player_id: "wp_012345abcdef" };
const base = { created_ms: 20, text: "<span>合成正文</span>", liked: false, like_count: 0, comment_count: 0 };
const heimPost = { ...base, post_id: uid, author: "player", character_id: "", liked_by: [] };
const worldPost = { ...base, post_id: "wo_" + "a".repeat(32), author: user, mine: false };
const page = (items, extra) => ({ unread: 0, items, next_before: null, ...extra });
const state = () => ({ account: { signed_in: true, session_id: "one" },
  config: { heim_circle: { enabled: true }, world_circle: { enabled: true } } });

test("old or anonymous sessions never mount either space", () => {
  for (const name of ["heim", "world"]) {
    for (const changes of [{ config: {} }, { changingAccount: 1 }, { account: {} },
      { account: { signed_in: true } }, { account: { session_id: "one" } }]) {
      const current = { ...state(), ...changes };
      assert.equal(circleEnabled(current, name), false);
      assert.throws(() => circleClient({ state: current }, name), /sign_in_required/);
    }
  }
  assert.equal(circleEnabled(state(), "feed"), false);
});

test("reject a mixed response in full, including crossed IDs and dangling replies", () => {
  const feed = (kind, rows, extra) => checkCircle(kind, "feed", {}, page(rows, extra));
  feed("heim", [heimPost]);
  feed("world", [worldPost], { me: null });
  for (const row of [worldPost, { ...heimPost, post_id: worldPost.post_id },
    { ...heimPost, character_id: "second-player" }, { ...heimPost, author: user }]) {
    assert.throws(() => feed("heim", [heimPost, row]), /invalid_response/);
  }
  for (const row of [heimPost, { ...worldPost, character_id: "role" },
    { ...worldPost, author: { ...user, player_id: uid } }, { ...worldPost, post_id: uid }]) {
    assert.throws(() => feed("world", [worldPost, row], { me: null }), /invalid_response/);
  }
  const tree = { ...worldPost, comments: [{ ...worldPost, comment_id: "wc_" + "b".repeat(32),
    reply_to: "wc_" + "c".repeat(32) }] };
  const validate = () => checkCircle("world", "detail", { post_id: worldPost.post_id }, { unread: 0, me: user, post: tree });
  assert.throws(validate, /invalid_response/);
  tree.comments[0].reply_to = null;
  validate();
  tree.comments[0].character_id = "role";
  assert.throws(validate, /invalid_response/);
  assert.throws(() => feed("world", [worldPost], {}), /invalid_response/);
  assert.throws(() => feed("heim", [heimPost], { me: user }), /invalid_response/);
});

test("session binding rejects a late success and never rewrites the account header", async () => {
  const sent = [], host = { state: state() };
  let release;
  host.v2 = (path, options) => { sent.push({ path, ...options }); return new Promise(resolve => { release = resolve; }); };
  const api = circleClient(host, "heim");
  const late = api.request("feed");
  host.state.account.session_id = "two";
  release(page([heimPost]));
  await assert.rejects(late, /record_session_changed/);
  await assert.rejects(api.request("post", { request_id: uid, text: "样本" }), /record_session_changed/);
  assert.equal(sent.length, 1);
  assert.equal(sent[0].cache, "no-store");
  assert.equal(sent[0].redirect, "error");
  assert.equal(sent[0].path, "/heim/feed");
  assert.deepEqual(sent[0].headers, { "X-Snow-Record-Session": "one" });
  api.destroy();
  assert.equal(sent[0].signal.aborted, true);
});

test("only Heim has a one-shot pending identifier, no profile, API key or body in storage", async () => {
  const memory = new Map();
  const host = { state: state(), localPreferences: { getItem: key => memory.get(key),
    setItem: (key, value) => memory.set(key, value), removeItem: key => memory.delete(key) },
    v2: () => assert.fail("no network request allowed") };
  const personal = circleClient(host, "heim");
  assert.throws(() => personal.remember("bad"));
  personal.remember(uid);
  assert.deepEqual([...memory.values()], [uid]);
  assert.throws(() => personal.remember(uid), /heim_unresolved/);
  await assert.rejects(personal.request("blocks"), /invalid_response/);
  const world = circleClient(host, "world");
  assert.equal(world.pending(), "");
  await assert.rejects(world.request("generate"), /invalid_response/);
  await assert.rejects(world.request("receipt"), /invalid_response/);
  assert.throws(() => world.remember(uid), /invalid_response/);
  world.forget(uid);
  assert.equal(personal.pending(), uid);
  personal.destroy();
  personal.forget(uid);
  assert.equal(memory.size, 1);
  circleClient(host, "heim").forget(uid);
  assert.equal(memory.size, 0);
});

test("a generation response is not accepted for another request", () => {
  const read = id => checkCircle("heim", "receipt", {request_id: uid}, {request_id: id, unread: 0, status: "pending", post: null});
  read(uid);
  assert.throws(() => read(uid.replace("12", "88")), /invalid_response/);
});

test("home markers keep only scoped IDs, separate own and other posts, and have no user text", () => {
  const memory = new Map(), current = state();
  const host = { state: current, localPreferences: {
    getItem: name => memory.get(name), setItem: (name, value) => memory.set(name, value)
  }};
  const other = { ...heimPost, character_id: "abcdef012345", author: "character" };
  assert.equal(hasNewPosts(host, "heim", [heimPost]), false);
  assert.equal(hasNewPosts(host, "heim", [other]), true);
  assert.equal(hasNewPosts(host, "world", [{ ...worldPost, mine: true }]), false);
  noteSeen(host, "heim", [other]);
  assert.equal(hasNewPosts(host, "heim", [other]), false);
  assert.equal(hasNewPosts(host, "world", [worldPost]), true);
  noteSeen(host, "world", [worldPost]);
  assert.deepEqual([...memory.values()], [uid, worldPost.post_id]);
  current.account = null;
  current.config.world_circle.enabled = false;
  assert.deepEqual(circleNames(current), [["heim", "海姆圈"]]);
  noteSeen(host, "heim", []);
  assert.deepEqual([...memory.values()], [uid, worldPost.post_id]);
});

test("reject public IDs in private comments, reactions and aggregated notices", () => {
  const actor = "012345abcdef";
  const check = post => checkCircle("heim", "feed", {}, page([post]));
  const liked = { ...heimPost, liked_by: [actor], like_count: 1 };
  check(liked);
  for (const ids of [[user.player_id], [actor, actor], [user], []]) {
    assert.throws(() => check({ ...liked, liked_by: ids }), /invalid_response/);
  }
  const recent = { ...heimPost, comment_id: uid, reply_to: null, author: "character", character_id: actor };
  check({ ...heimPost, recent_comments: [recent] });
  assert.throws(() => check({ ...heimPost, recent_comments: [{ ...recent, character_id: user.player_id }] }));
  assert.throws(() => check({ ...heimPost, recent_comments: [recent, recent] }));
  const notice = { notification_id: uid, post_id: uid, created_ms: 55, read: false, character_id: actor,
    kind: "like", liked_by: [actor] };
  const group = item => checkCircle("heim", "notifications", {}, page([item]));
  group(notice);
  assert.throws(() => group({ ...notice, liked_by: [user.player_id] }));
  assert.throws(() => checkCircle("world", "feed", {}, page([{ ...worldPost, liked_by: [actor] }], { me: user })));
});

test("automatic sessions require independent consent version, and reject stale or cross-forum usage", async () => {
  const current = state();
  assert.equal(autoAvailable(current), false);
  current.config.heim_circle.auto_enabled = true;
  current.config.heim_circle.auto_notice_version = "heim-v1";
  assert.equal(autoAvailable(current), false);
  current.config.heim_circle.auto_notice_version = "heim-auto-v1";
  assert.equal(autoAvailable(current), true);
  const today = { own_used: 1, own_limit: 16, player_used: 0, player_limit: 30 };
  const item = { automatic: true, request_id: uid, status: "uncertain", character_id: "012345abcdef",
    started_ms: 100, usage: { automatic: true, kind: "heim" } };
  const usage = page([item], { today });
  checkAuto("usage", usage);
  assert.throws(() => checkAuto("usage", { ...usage, me: user }));
  assert.throws(() => checkAuto("usage", page([{ ...item, post: worldPost }], { today })));
  assert.throws(() => checkAuto("usage", page([{ ...item, character_id: user.player_id }], { today })));
  const invalid = { enabled: true, background: false, worker_available: false, hosted: false, provider: "test",
    city: "", model: "test-model", offset: -721, quiet_start: 0, quiet_end: 0, today, unread: 0, server_ms: 42, next_ms: 58 };
  assert.throws(() => checkAuto("status", invalid));
  checkAuto("status", { ...invalid, offset: 480 });
  checkAuto("status", { ...invalid, offset: 480, activity_seq: 1 });
  assert.throws(() => checkAuto("status", { ...invalid, offset: 480, activity_seq: -1 }));
  let release, options;
  const client = autoClient({ state: current, v2: (path, value) => {
    assert.equal(path, "/heim/auto/usage");
    options = value;
    return new Promise(done => { release = done; });
  }});
  await assert.rejects(client.request("post"), /invalid_response/);
  const late = client.request("usage");
  current.account.session_id = "two";
  release(usage);
  await assert.rejects(late, /record_session_changed/);
  assert.deepEqual(options.headers, { "X-Snow-Record-Session": "one" });
  client.destroy();
  assert.equal(options.signal.aborted, true);
});

test("clock resolves explicit zones, DST, disabled quiet time and exact line changes", () => {
  const quietHours = { enabled: true, start: "23:15", end: "06:30", timeZone: "Asia/Shanghai" };
  const prefs = { viewPreferences: { quietHours } };
  assert.deepEqual(clockFor(prefs, "北京", Date.UTC(2026, 11, 31, 23, 59, 59)),
    { offset: 480, city: "北京", quiet_start: 1395, quiet_end: 390 });
  quietHours.timeZone = "America/New_York";
  quietHours.enabled = false;
  assert.deepEqual(clockFor(prefs, "", Date.UTC(2026, 0, 5)),
    { offset: -300, city: "", quiet_start: 0, quiet_end: 0 });
  assert.equal(clockFor(prefs, "", Date.UTC(2026, 6, 5)).offset, -240);
  const line = { provider: "test", credential: "fake", model: "test-model" };
  assert.equal(sameLine(line, { ...line }), true);
  for (const key of ["provider", "model", "credential", "reasoning_effort"]) {
    assert.equal(sameLine(line, { ...line, [key]: "different" }), false);
  }
});

test("only actor posts can be saved, and favorites leave the timeline without expiring", () => {
  const saved = { ...heimPost, character_id: "abcdef012345", author: "character",
    favorite: true, expires_ms: null, comments: [] };
  const request = { post_id: uid, favorite: true };
  const result = { post: saved, deleted: false, unread: 0, server_ms: 98760 };
  checkCircle("heim", "favorite", request, result);
  checkCircle("heim", "feed", { favorites_only: true }, page([saved]));
  assert.equal(expiresAt(saved), Infinity);
  assert.equal(expiresAt(saved, true), saved.created_ms + 30 * DAY_MS);
  assert.equal(expiresAt({ expires_ms: 1234 }, true), 1234);
  assert.throws(() => checkCircle("world", "favorite", request, result));
  assert.throws(() => checkCircle("world", "feed", {}, page([{ ...worldPost, favorite: true }], { me: user })));
  assert.throws(() => checkCircle("heim", "feed", { favorites_only: true }, page([heimPost])));
  assert.throws(() => checkCircle("heim", "favorite", request, { ...result,
    post: { ...saved, author: "player", character_id: "" } }));
  assert.throws(() => checkCircle("heim", "favorite", request, { ...result, post: null, deleted: true }));
  checkCircle("heim", "favorite", { ...request, favorite: false }, { ...result, post: null, deleted: true });
  const clock = circleClock();
  clock.sync(result);
  assert.ok(Math.abs(clock.now() - result.server_ms) < 1000);
  assert.equal(clock.next([saved], false, () => assert.fail("permanent favorite must not expire")), undefined);
});

test("only unsaved historical Heim characters get the grace period beyond a 30-day timeline", () => {
  const old = { ...heimPost, character_id: "abcdef012345", author: "character", favorite: false, legacy: true };
  const now = old.created_ms + 45 * DAY_MS, end = now + 7 * DAY_MS;
  const request = { legacy_only: true };
  const pending = page([old], { server_ms: now, legacy_until_ms: null });
  checkCircle("heim", "feed", request, pending);
  assert.equal(expiresAt(old), Infinity);
  assert.ok(expiresAt(old, true) < now);
  const active = { ...old, expires_ms: end };
  checkCircle("heim", "feed", request, page([active], { server_ms: now, legacy_until_ms: end }));
  assert.equal(expiresAt(active), end);
  assert.equal(expiresAt(active, true), old.created_ms + 30 * DAY_MS);
  assert.equal(expiresAt({ ...active, created_ms: now }, true), end);
  for (const post of [{ ...old, favorite: true }, { ...heimPost, legacy: true }, { ...old, legacy: false }])
    assert.throws(() => checkCircle("heim", "feed", request, page([post])));
  assert.throws(() => checkCircle("heim", "feed", { ...request, favorites_only: true }, page([])));
  assert.throws(() => checkCircle("heim", "feed", {}, { ...pending, legacy_until_ms: "never" }));
  assert.throws(() => checkCircle("heim", "feed", request, { ...pending, legacy_until_ms: end }));
  assert.throws(() => checkCircle("heim", "feed", request, page([active], { legacy_until_ms: end + 1 })));
  assert.throws(() => checkCircle("world", "feed", request, page([], { me: user })));
  assert.throws(() => checkCircle("world", "feed", {}, page([{ ...worldPost, legacy: true }], { me: user })));
});

test("quiet hours use the server clock for notices including across local midnight", () => {
  const data = { offset: 480, quiet_start: 23 * 60, quiet_end: 8 * 60 };
  const at = hour => quietNow({ ...data, server_ms: Date.UTC(2026, 11, 25, hour - 8, 0) });
  assert.equal(at(0), true);
  assert.equal(at(7), true);
  assert.equal(at(8), false);
  assert.equal(at(22), false);
  assert.equal(at(23), true);
  data.quiet_end = data.quiet_start;
  assert.equal(at(23), false);
});
