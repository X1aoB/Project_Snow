// 云端记录：把这台设备的聊天、手账、群和偏好变成一条条记录，交给 cloud-sync.js 合并。
import { h, sheet, toast, loadStyles } from "/ui/dom.js";
import { CloudSync } from "/ui/cloud-sync.js";
import { portableCopy } from "/modules/runtime.js";
import { mergeDialogueReceipts } from "/dialogue-context.js";

const DATABASE = "project-snow-public-cloud", QUIET = 6000, EVERY = 90000;
const list = value => Array.isArray(value) ? value : [];
const pick = (value, names) => Object.fromEntries(names.filter(name => value?.[name] !== undefined).map(name => [name, value[name]]));
const without = (value, names) => Object.fromEntries(Object.entries(value).filter(([name]) => !names.includes(name)));

// ---------- 这台设备知道服务器有什么 ----------
/** Kept in its own small database, so the history database stays at version 4. */
export class CloudBook {
  static async open(factory = indexedDB, name = DATABASE) {
    const book = new CloudBook();
    book.db = await new Promise((resolve, reject) => {
      const request = factory.open(name, 1);
      request.onupgradeneeded = () => { request.result.createObjectStore("meta", { keyPath: "key" }); request.result.createObjectStore("entries", { keyPath: ["stream", "id"] }); };
      request.onsuccess = () => resolve(request.result);
      request.onerror = request.onblocked = () => reject(request.error || new Error("storage_unavailable"));
    });
    await book.load();
    return book;
  }
  transaction(write) {
    return new Promise((resolve, reject) => {
      const tx = this.db.transaction(["meta", "entries"], "readwrite");
      tx.oncomplete = resolve;
      tx.onerror = tx.onabort = () => reject(tx.error || new Error("storage_unavailable"));
      try { write(tx.objectStore("meta"), tx.objectStore("entries")); }
      catch (error) { tx.abort(); reject(error); }
    });
  }
  async load() {
    const [meta, rows] = await new Promise((resolve, reject) => {
      const tx = this.db.transaction(["meta", "entries"]), one = tx.objectStore("meta").get("state"), all = tx.objectStore("entries").getAll();
      tx.oncomplete = () => resolve([one.result, all.result]);
      tx.onerror = () => reject(tx.error);
    });
    this.meta = { key: "state", owner: "", cursor: "", epochs: {}, clears: [], at: 0, ...meta };
    this.known = new Map();
    for (const { stream, id, ...entry } of rows) this.entries(stream).set(id, entry);
  }
  entries(stream) { if (!this.known.has(stream)) this.known.set(stream, new Map()); return this.known.get(stream); }
  streams() { return [...this.known.keys()]; }
  async note(stream, rows) {
    await this.transaction((meta, store) => { for (const [id, entry] of rows) store.put({ stream, id, ...entry }); });
    const entries = this.entries(stream);
    for (const [id, entry] of rows) entries.set(id, entry);
  }
  async drop(stream, ids = [...this.entries(stream).keys()]) {
    await this.transaction((meta, store) => { for (const id of ids) store.delete([stream, id]); });
    for (const id of ids) this.entries(stream).delete(id);
  }
  async queueClear(streams) {
    // One transaction for removing local marks and scheduling the remote clear, even on a full disk.
    const clears = [...new Set([...this.meta.clears, ...streams])];
    await this.transaction((meta, store) => {
      for (const stream of streams) for (const id of this.entries(stream).keys()) store.delete([stream, id]);
      meta.put({ ...this.meta, clears });
    });
    this.meta.clears = clears;
    for (const stream of streams) this.known.delete(stream);
  }
  save() { return this.transaction(meta => meta.put(this.meta)); }
  async reset(owner = "") {
    const next = { key: "state", owner, cursor: "", epochs: {}, clears: [], at: 0 };
    await this.transaction((meta, store) => { store.clear(); meta.put(next); });
    this.meta = next;
    this.known = new Map();
  }
}

// ---------- 本机的内容 <-> 记录 ----------
const THREAD = ["summary", "turnCount", "summarizedThroughMessageId", "summarizedThroughTurnCount", "summaryUpdatedAt", "conversationSegmentId", "localDayKey", "continuityDecision", "pendingTopics", "dayChoice"];
// What belongs to one device stays there: drafts, unread marks, who was open last, how long this browser keeps history.
const DEVICE_ONLY = ["voices", "voiceBinding", "voiceOwner", "voiceArchives", "key", "unread", "lastCharacterId", "historyRetentionDays", "rendezvousReminders", "proactiveUsage", "proactivePreferences"];
const MESSAGE_LOCAL = ["requestSnapshot"], GROUP_LOCAL = ["drafts", "lastReadSeq"];

/** A settled round without the request around it: who was asked, where it happened, what it cost. */
function roundOf(record) {
  const chat = record.snapshot?.envelope?.chat, fields = ["request_id", "group_id", "mentions", "mention", "gathering_id", "participants", "location", "trigger", "communication_channel", ...(record.phase === "failed" ? ["content_blocks", "quote"] : [])];
  return { ...pick(record, ["requestId", "groupId", "operation", "phase", "stopped", "imported", "importedPhase", "importedAt", "errorCode", "usage", "siteDay", "segmentId", "groupEpoch", "membershipRevision", "createdAt", "updatedAt"]),
    ...(chat ? { snapshot: { endpoint: record.snapshot.endpoint, envelope: { protocol: record.snapshot.envelope.protocol, chat: pick(chat, fields) } } } : {}) };
}
/** A stable order, or two devices would keep correcting each other. */
const inOrder = receipts => receipts.sort((a, b) => String(a.memory.occurred_at).localeCompare(String(b.memory.occurred_at)) || a.memory.memory_id.localeCompare(b.memory.memory_id));
/** `changed` names the conversations whose messages are worth reading; null means all of them. */
function localRecords(host, changed, check) {
  const groups = () => host.groups()?.client.store || null;
  const threadRecords = (thread, messages, dialogue) => [
    thread && { id: "thread", at: thread.summaryUpdatedAt || thread.lastActiveAt, data: pick(thread, THREAD) },
    dialogue && (dialogue.memories?.length || dialogue.sessionContextPackage) && { id: "dialogue", at: Math.max(1, ...list(dialogue.memories).map(item => Date.parse(item.memory?.occurred_at) || 1)), data: pick(dialogue, ["memories", "sessionContextPackage"]) },
    ...messages.filter(message => message.status !== "pending" && message.id.length <= 158).map(message => ({ id: `m:${message.id}`, at: message.createdAt, data: portableCopy(without(message, MESSAGE_LOCAL)) }))].filter(Boolean);
  const groupRecords = (group, messages, records) => {
    const settled = new Set(records.filter(record => !["pending", "recovering"].includes(record.phase)).map(record => record.requestId));
    return [{ id: "group", at: Date.parse(group.updatedAt), data: without(group, GROUP_LOCAL) },
      ...messages.filter(message => settled.has(message.requestId)).map(message => ({ id: `m:${message.id}`, at: Date.parse(message.createdAt), data: message })),
      ...records.filter(record => settled.has(record.requestId) && record.operation === "chat").map(record => ({ id: `r:${record.requestId}`, at: Date.parse(record.updatedAt), data: roundOf(record) }))];
  };
  async function shared() {
    const [ui, preferences, world] = await Promise.all(["ui_preferences", "preferences", "world"].map(key => host.storeGet("app_state", key)));
    return [ui && { id: "ui", at: 1, data: portableCopy(without(ui, DEVICE_ONLY)) }, preferences && { id: "preferences", at: 1, data: without(preferences, ["key"]) },
      world?.statePackage && { id: "world", at: 1, data: pick(world, ["statePackage", "revision", "scheduleDate"]) }].filter(Boolean);
  }
  async function scan() {
    const [threads, states] = await Promise.all(["threads", "app_state"].map(host.storeAll)), dialogues = new Map(states.filter(state => state.key.startsWith("dialogue_context_v1:")).map(state => [state.characterId, state]));
    const result = [{ stream: "shared", records: await shared() }];
    for (const thread of threads) {
      const id = thread.characterId, dialogue = dialogues.get(id);
      if (!/^[A-Za-z0-9_-]{1,56}$/.test(id) || !thread.messageCount && !dialogue?.memories?.length) continue;
      result.push({ stream: `thread:${id}`, records: threadRecords(thread, changed && !changed.has(id) ? [] : await host.messagesOf(id), dialogue) });
    }
    const state = await groups()?.state();
    for (const group of state?.groups || []) result.push({ stream: `group:${group.groupId}`, records: groupRecords(group, state.messages.filter(item => item.groupId === group.groupId), state.records.filter(item => item.groupId === group.groupId)) });
    return result;
  }
  async function applyThread(id, records) {
    const stored = new Map(), rows = { threads: [], messages: [], appState: [] }, key = `dialogue_context_v1:${id}`;
    for (const { id: name, data, older } of records) {
      if (name === "thread" && data) {
        const value = { lastActiveAt: 0, ...await host.storeGet("threads", id), characterId: id, ...pick(data, THREAD) };
        rows.threads.push(value);
        stored.set(name, { data: pick(value, THREAD) });
      } else if (name === "dialogue" && data) {
        // Both notebooks count: a page written on either device stays, and forgotten ones are named in the preferences.
        const old = await host.storeGet("app_state", key), value = { ...old, key, characterId: id, memories: inOrder(mergeDialogueReceipts(list(old?.memories), list(data.memories))), sessionContextPackage: String((older ? old?.sessionContextPackage : data.sessionContextPackage) || "") };
        rows.appState.push(value);
        stored.set(name, { data: pick(value, ["memories", "sessionContextPackage"]), merged: true });
      } else if (name.startsWith("m:") && data?.characterId === id && `m:${data.id}` === name) {
        const value = host.normalizeMessage(data);
        rows.messages.push(value);
        stored.set(name, { data: portableCopy(without(value, MESSAGE_LOCAL)) });
      }
    }
    // The next scan only reads conversations that claim to have messages.
    if (rows.messages.length) {
      const thread = rows.threads[0] || await host.storeGet("threads", id) || { characterId: id };
      rows.threads = [{ ...thread, messageCount: Math.max(Number(thread.messageCount || 0), rows.messages.length) }];
    }
    await host.writeHistoryRows({ ...rows, removeMessages: records.filter(record => record.data === null && record.id.startsWith("m:")).map(record => record.id.slice(2)) });
    return stored;
  }
  async function applyShared(records, first) {
    const stored = new Map(), { mergeFeaturePreferences } = await host.featureModule();
    for (const { id, data, older } of records) {
      if (!data) continue;
      if (id === "ui") {
        const old = await host.storeGet("app_state", "ui_preferences") || {}, incoming = without(data, DEVICE_ONLY);
        // The first time both sides may have favourites; afterwards the later change counts.
        const value = { ...(first ? mergeFeaturePreferences(old, incoming) : older ? old : incoming), ...pick(old, DEVICE_ONLY), key: "ui_preferences" };
        // What she was asked to forget stays forgotten, whichever device asked.
        value.deletedMemoryIds = [...new Set([...list(old.deletedMemoryIds), ...list(incoming.deletedMemoryIds)])].sort().slice(-500);
        await host.writeHistoryRows({ appState: [value] });
        stored.set(id, { data: portableCopy(without(value, DEVICE_ONLY)), merged: true });
      } else if (id === "preferences") {
        await host.writeHistoryRows({ appState: [{ ...data, key: "preferences" }] });
        stored.set(id, { data: without(data, ["key"]) });
      } else if (id === "world") {
        // The engine compares days and revisions itself; an older world never replaces a newer one, and a tie stays as it is.
        await host.saveWorldPackage(String(data.statePackage || ""));
        const world = await host.storeGet("app_state", "world") || data, ahead = String(world.scheduleDate).localeCompare(String(data.scheduleDate)) || Number(world.revision) - Number(data.revision);
        stored.set(id, { data: pick(world, ["statePackage", "revision", "scheduleDate"]), merged: ahead > 0 });
      }
    }
    return stored;
  }
  async function applyGroup(id, records) {
    const store = groups(), stored = new Map();
    if (!store) throw Error("group_storage_failed");
    const value = name => records.filter(record => record.id.startsWith(name) && record.data).map(record => record.data);
    const kept = await store.applyCloud(id, { group: records.find(record => record.id === "group")?.data || null, messages: value("m:").filter(item => item.groupId === id), records: value("r:").filter(item => item.groupId === id) });
    if (kept.group) stored.set("group", { data: without(kept.group, GROUP_LOCAL) });
    for (const message of kept.messages) stored.set(`m:${message.id}`, { data: message });
    for (const record of kept.records) stored.set(`r:${record.requestId}`, { data: roundOf(record) });
    return stored;
  }
  return { scan, joins: id => id === "ui" || id === "dialogue",
    async read(stream) {
      const [kind, id] = stream.split(":");
      if (kind === "thread") return threadRecords(await host.storeGet("threads", id), await host.messagesOf(id), await host.storeGet("app_state", `dialogue_context_v1:${id}`));
      return kind === "shared" ? shared() : (await scan()).find(item => item.stream === stream)?.records || [];
    },
    async apply(stream, records, { first }) {
      check();
      const [kind, id] = stream.split(":");
      const stored = await (kind === "shared" ? applyShared(records, first) : kind === "thread" ? applyThread(id, records) : kind === "group" ? applyGroup(id, records) : new Map());
      this.modified = true;
      return stored;
    },
    async clear(stream, keep) {
      check();
      this.modified = true;
      const [kind, id] = stream.split(":");
      if (kind === "shared") {
        // Clearing all histories also removes favourites and the signed world, but not this device's own settings.
        const ui = await host.storeGet("app_state", "ui_preferences");
        await host.writeHistoryRows({
          appState: ui && !keep.has("ui") ? [{ ...pick(ui, DEVICE_ONLY), key: "ui_preferences" }] : [],
          removeAppState: ["preferences", "world"].filter(name => !keep.has(name)),
        });
        return true;
      }
      if (kind === "group") {
        if (!groups()) throw Error("group_storage_failed");
        return Boolean(await groups().clearCloud(id, keep));
      }
      if (kind !== "thread") return false;
      const messages = await host.messagesOf(id), remaining = messages.filter(message => keep.has(`m:${message.id}`));
      const gone = messages.filter(message => !keep.has(`m:${message.id}`)).map(message => message.id);
      // A new message can survive a clear even if its conversation summary predates that clear.
      const header = keep.has("thread") ? await host.storeGet("threads", id) : null;
      const latest = remaining.reduce((time, message) => Math.max(time, message.createdAt), 0);
      await host.writeHistoryRows({ removeMessages: gone,
        threads: header || remaining.length ? [{ ...header, characterId: id, lastActiveAt: latest, messageCount: remaining.length }] : [],
        removeThreads: !header && !remaining.length ? [id] : [],
        removeAppState: keep.has("dialogue") ? [] : [`dialogue_context_v1:${id}`] });
      return true;
    } };
}

// ---------- 什么时候同步 ----------
let book = null, opening = null, running = null, timer = 0, started = false, changed = null, leaving = false, revision = 0;
let clearQueue = Promise.resolve(), clearVersion = 0;
const outstanding = new Map();
const account = host => host.state.account?.signed_in ? host.state.account : null;
const ready = host => !leaving && Boolean(account(host)?.records?.enabled && !account(host).account.purge_after_ms && host.state.writerOwned && host.state.storageAvailable);
/** Signing out: nothing goes up or comes down until the page knows nobody is signed in, or the server would answer 401. */
export async function holdForSignOut() { leaving = true; clearTimeout(timer); await running?.catch?.(() => {}); await clearQueue; }
export function releaseAfterSignOut() { leaving = false; }
const openBook = async host => {
  opening ||= CloudBook.open(indexedDB, host?.storageName?.(DATABASE)).catch(error => { opening = null; throw error; });
  book = await opening;
  return book;
};
const ownerOf = host => account(host)?.records?.owner_tag || "";
const report = (host, change) => { host.state.cloud = { ...host.state.cloud, ...change }; host.emit("cloud-changed", {}); };
const PAUSED = "这台设备还没加入同步。本机记录不会上传。";
const INCOMPLETE = "暂时读不到完整的本机记录，未加入同步。请刷新后再试。";
function waitForStorage(host) {
  report(host, { working: false, paused: true, pending: true, problem: INCOMPLETE, at: 0 });
  toast(INCOMPLETE);
  return false;
}
const readable = host => host.state.storageAvailable && host.groupHistoryAvailable();

async function persistClears(host, owner) {
  const batch = outstanding.get(owner);
  if (!batch || !owner || ownerOf(host) !== owner || !host.state.writerOwned) return;
  await openBook(host);
  if (book.meta.owner !== owner || ownerOf(host) !== owner) return;
  const streams = batch.all ? [...new Set(["shared", ...book.streams(), ...batch.streams])] : [...batch.streams];
  await book.queueClear(streams);
  if (outstanding.get(owner) === batch) outstanding.delete(owner);
}

/** A cookie is shared by all tabs, including ones that are open on an old account. */
function recordsClient(host) {
  const session = account(host)?.session_id;
  function check() {
    if (!session || account(host)?.session_id !== session) throw Error("record_session_changed");
  }
  return async (path, body) => {
    check();
    const reply = await host.v2(`/records${path}`, { timeoutMs: 60000, cache: "no-store",
      headers: { "X-Snow-Record-Session": session }, ...(body ? { method: "POST", body: JSON.stringify(body) } : {}) });
    check();
    return reply;
  };
}

export function syncNow(host) {
  const session = account(host)?.session_id, barrier = clearQueue, version = clearVersion;
  running ||= (async () => {
    if (!ready(host) || host.busy()) return false;
    await barrier;
    await openBook(host);
    if (!ready(host) || account(host)?.session_id !== session) return false;
    if (!ownerOf(host) || book.meta.owner !== ownerOf(host)) {
      if (!host.state.cloud?.paused) report(host, { working: false, paused: true, problem: PAUSED, at: 0 });
      return false;
    }
    // An unavailable group store cannot certify that everything has been uploaded,
    // particularly when the next action is signing out and removing the local copy.
    if (!readable(host)) throw Error("group_storage_failed");
    await persistClears(host, ownerOf(host));
    const seen = revision;
    const wanted = changed;
    changed = new Set();
    report(host, { working: true, paused: false, problem: "" });
    const call = recordsClient(host);
    const local = localRecords(host, wanted, () => {
      if (session !== account(host)?.session_id) throw Error("record_session_changed");
      if (!readable(host)) throw Error("group_storage_failed");
      if (!ready(host) || version !== clearVersion || host.busy()) throw Error("history_busy");
    });
    const sync = new CloudSync({ book, local, remote: {
      pull: cursor => call(`?cursor=${encodeURIComponent(cursor)}`), push: block => call("/push", block),
      clear: (stream, expected, cursor) => call("/clear", { stream_id: stream, expected_epoch: expected, cursor }) } });
    let result;
    try { result = await sync.run(); }
    finally {
      // A later page may have failed after an earlier page was already applied and acknowledged.
      if (local.modified && version === clearVersion && account(host)?.session_id === session) {
        while ((host.busy() || host.editingComposer?.()) && ready(host) && account(host)?.session_id === session && version === clearVersion) await new Promise(resolve => setTimeout(resolve, 400));
        if (ready(host) && version === clearVersion && account(host)?.session_id === session) {
          await host.reloadHistory({ fromCloud: true });
          host.broadcastHistoryChange();
        }
      }
    }
    const { changed: arrived, sent, oversized, skippedClears } = result;
    if (arrived || sent) {
      const status = await host.v2("/account", { cache: "no-store" });
      if (account(host)?.session_id !== session || status.session_id !== session) throw Error("record_session_changed");
      if (status.records) host.state.account.records = status.records;
    }
    if (account(host)?.session_id !== session) return false;
    if (!readable(host)) throw Error("group_storage_failed");
    if (skippedClears) toast("云端副本已更换，之前的清空请求已取消。请先检查同步后的记录。");
    if (oversized) {
      report(host, { working: false, problem: `有 ${oversized} 条记录过大，只保存在本机。请先导出备份，再清理本机记录。` });
      return false;
    }
    if (revision !== seen) {
      report(host, { working: false, pending: true });
      soon(host);
      return false;
    }
    book.meta.at = Date.now();
    await book.save();
    report(host, { working: false, pending: false, at: book.meta.at });
    return true;
  })().catch(error => {
    changed = null;
    if (session !== account(host)?.session_id) return false;
    const problem = { quota_exceeded: "云端空间满了。请先导出备份，再清理记录。", sync_full: "云端暂时存不下了，这台设备上的记录不受影响。",
      block_damaged: "有一部分云端记录无法读取。请保留本机记录，导出备份并联系管理员。",
      group_storage_failed: "群聊记录暂时读不出来，恢复后再同步。请保留本机数据。",
      record_session_changed: "登录状态已改变，请刷新页面确认账号。", device_clock_ahead: "这台设备的时间不准，校准后会继续。" }[error.message] || (error.message === "history_busy" ? "" : "没有连上，稍后会自动再试。");
    report(host, { working: false, pending: true, problem });
    if (["sign_in_required", "session_expired", "sync_off", "record_session_changed"].includes(error.message)) void host.loadAccount();
    return false;
  }).finally(() => { running = null; });
  return running;
}
export async function syncBeforeSignOut(host) {
  // A run already in progress may have scanned before the final message arrived.
  if (running) await running;
  if (account(host)?.records?.enabled && !host.groupHistoryAvailable()) {
    report(host, { working:false, pending:true, problem:"群聊记录暂时读不出来，恢复后再同步。请保留本机数据。" });
    return false;
  }
  changed = null;
  return syncNow(host);
}
const soon = (host, wait = QUIET) => { if (!ready(host)) return; clearTimeout(timer); timer = setTimeout(() => { if (host.busy() || host.editingComposer?.()) soon(host); else void syncNow(host); }, wait); };

export function startCloud(host) {
  if (started) return;
  started = true;
  const dirty = () => {
    revision++;
    if (ready(host) && !host.state.cloud?.pending) report(host, { pending: true });
    soon(host);
  };
  host.on("message-saved", message => { changed?.add(message.characterId); dirty(); });
  host.on("history-changed", event => { changed = null; if (!event?.fromCloud) dirty(); });
  for (const type of ["group-changed", "preferences-changed"]) host.on(type, dirty);
  host.on("account-changed", () => { changed = null; soon(host, 500); });
  host.on("history-cleared", ({ streams = [], all = false, local = false, scope }) => {
    const owner = ownerOf(host);
    if (scope && (scope.session !== account(host)?.session_id || scope.owner !== owner)) return;
    if (local || !ready(host) || !owner || host.state.cloud?.paused || book && book.meta.owner !== owner) return;
    clearVersion++;
    dirty();
    const previous = outstanding.get(owner);
    outstanding.set(owner, { all: all || previous?.all, streams: new Set([...(previous?.streams || []), ...streams]) });
    const active = running;
    clearQueue = clearQueue.then(async () => { await active; await persistClears(host, owner); })
      .catch(() => report(host, { pending: true, problem: "云端清理尚未完成，请检查本机存储空间后重试。" }));
    soon(host, 800);
  });
  document.addEventListener("visibilitychange", () => { if (!document.hidden) soon(host, 1200); });
  addEventListener("online", () => soon(host, 500));
  setInterval(() => soon(host, 0), EVERY);
  soon(host, 500);
}

// ---------- 问一次，开和关 ----------
async function contents(host) {
  const [messages, state, app] = await Promise.all([host.storeAll("messages"), host.groups()?.client.store.state(), host.storeAll("app_state")]);
  const preferences = app.find(item => item.key === "ui_preferences");
  const notebooks = app.filter(item => item.key.startsWith("dialogue_context_v1:") && item.memories?.length).length;
  const favourites = list(preferences?.favoriteLines).length + list(preferences?.favoriteStickerIds).length;
  return { people: new Set(messages.map(message => message.characterId)).size, groups: state?.groups.length || 0,
    messages: messages.length + (state?.messages.length || 0), notebooks, favourites };
}
/** After signing in: should what is on this device join the account? Asked once per account and device. */
export async function offerRecords(host, { registering = false } = {}) {
  const me = account(host);
  if (!me?.records || !host.state.storageAvailable) return;
  await openBook(host);
  if (account(host)?.session_id !== me.session_id) return;
  if (me.records.enabled && ownerOf(host) && book.meta.owner === ownerOf(host)) return soon(host, 300);
  // Missing records are not the same as an empty device. A failed boot can hide
  // every group, then restore them on the next visit without another login.
  if (!readable(host)) return waitForStorage(host);
  let have;
  try { have = await contents(host); }
  catch { if (account(host)?.session_id === me.session_id) waitForStorage(host); return; }
  if (account(host)?.session_id !== me.session_id) return;
  if (!readable(host)) return waitForStorage(host);
  if (!have.messages && !have.groups && !have.notebooks && !have.favourites && !book.meta.owner) {
    if (me.records.enabled) await begin(host); else await turnOn(host);
    return;
  }
  if (registering && !me.records.enabled) {
    // Enable the new account without linking unconfirmed guest content.
    const reply = await recordsClient(host)("/enable", {});
    if (account(host)?.session_id !== me.session_id) return;
    host.setAccount({ ...host.state.account, ...reply });
    report(host, { paused: true, problem: PAUSED, at: 0 });
  }
  await loadStyles("/ui/panels.css");
  if (account(host)?.session_id !== me.session_id) return;
  const extras = [have.notebooks && `${have.notebooks} 本手账`, have.favourites && `${have.favourites} 项收藏`].filter(Boolean).join("、");
  if (me.records.enabled) report(host, { paused: true, problem: PAUSED, at: 0 });
  const box = sheet({ title: "把这台设备的记录放进账号？", note: me.records.enabled ? "你的账号里已经有记录了，会合在一起，不会覆盖。" : "换设备登录就能接着聊。以后也能在设置里做。",
    body: [h("div.hero", {}, h("div", {}, h("small", {}, "聊过"), h("b", {}, `${have.people} 位`), h("small", {}, have.groups ? `${have.groups} 个群` : "角色")), h("div", {}, h("small", {}, "消息"), h("b", {}, have.messages.toLocaleString("zh-CN")), h("small", {}, "条"))),
      extras && h("p.note", {}, `还包括${extras}。`),
      h("p.note", {}, host.state.config?.offline_preview ? "这是本机同步演示，记录只保存在这台电脑上。" : "原来的记录还留在这台设备上。API Key 不会跟着上传。")],
    foot: [h("button.btn", { onclick: () => box.close() }, "先不用"), h("button.btn.primary", { onclick: async () => {
      box.close();
      if (me.session_id !== account(host)?.session_id) return;
      try { if (account(host)?.records?.enabled) await begin(host); else await turnOn(host); }
      catch (error) { toast(host.displayError(error)); }
    } }, "放进账号")] });
}
async function begin(host) {
  const session = account(host)?.session_id;
  if (running) await running;
  await openBook(host);
  if (!ownerOf(host) || session !== account(host)?.session_id) return false;
  if (!readable(host)) return waitForStorage(host);
  await book.reset(ownerOf(host));
  changed = null;
  report(host, { paused: false, pending: true, problem: "", at: 0 });
  startCloud(host);
  return syncNow(host);
}
export async function turnOn(host) {
  if (!readable(host)) return waitForStorage(host);
  const reply = await recordsClient(host)("/enable", {});
  host.setAccount({ ...host.state.account, ...reply });
  const done = await begin(host);
  toast(done ? "记录已同步" : host.state.cloud?.problem || "云端记录打开了，正在等待同步");
}
export async function turnOff(host) {
  const call = recordsClient(host);
  await holdForSignOut();
  try {
    const reply = await call("/disable", {});
    host.setAccount({ ...host.state.account, ...reply });
    await forgetCloud(host);
  } finally { releaseAfterSignOut(); }
  toast("云端的副本删掉了，这台设备上的还在");
}
export const forgetCloud = async host => { await clearQueue; await openBook(host); outstanding.delete(book.meta.owner); await book.reset(); };
