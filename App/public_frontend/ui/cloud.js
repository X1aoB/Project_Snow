// 云端记录：把这台设备的聊天、手账、群和偏好变成一条条记录，交给 cloud-sync.js 合并。
import { h, sheet, toast, loadStyles, loadOptionalModule } from "/ui/dom.js";
import { portableCopy } from "/modules/runtime.js";
import { mergeDialogueReceipts } from "/dialogue-context.js";

const { CloudSync, clearBody } = await loadOptionalModule("/ui/cloud-sync.js");
const DATABASE = "project-snow-public-cloud", EXIT_LIMIT = 56 * 1024;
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
  async queueClear(streams, { letters, allLetters } = {}) {
    // One transaction for removing local marks and scheduling the remote clear, even on a full disk.
    const clears = [...new Set([...this.meta.clears, ...streams])];
    const letterClears = { ...this.meta.letterClears };
    for (const stream of streams) {
      if (!stream.startsWith("thread:")) continue;
      const boundary = letters?.[stream] || allLetters;
      if (boundary) letterClears[stream] = boundary;
    }
    await this.transaction((meta, store) => {
      for (const stream of streams) for (const id of this.entries(stream).keys()) store.delete([stream, id]);
      meta.put({ ...this.meta, clears, letterClears });
    });
    this.meta.clears = clears;
    this.meta.letterClears = letterClears;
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
const THREAD = ["summary", "turnCount", "summarizedThroughMessageId", "summarizedThroughTurnCount", "summaryUpdatedAt", "conversationSegmentId", "localDayKey", "continuityDecision", "pendingTopics", "dayChoice", "memorySince"];
// A later "continue" must not reopen receipts from before an earlier fresh start.
function portableThread(thread) {
  const copy = pick(thread, THREAD);
  const value = copy.memorySince;
  if (value !== "" && !(typeof value === "string" && /^[0-9]{4}-[0-9]{2}-[0-9]{2}$/.test(value) &&
      Number.isFinite(Date.parse(value)) && new Date(value).toISOString().slice(0, 10) === value)) delete copy.memorySince;
  return copy;
}
// What belongs to one device stays there: drafts, unread marks, who was open last, how long this browser keeps history.
const DEVICE_ONLY = ["voices", "voiceBinding", "voiceOwner", "voiceArchives", "key", "unread", "lastCharacterId", "historyRetentionDays", "rendezvousReminders", "proactiveUsage", "proactivePreferences"];
const MESSAGE_LOCAL = ["requestSnapshot"], GROUP_LOCAL = ["drafts", "lastReadSeq"];

function portableMessage(message) {
  const copy = portableCopy(without(message, MESSAGE_LOCAL));
  if (copy.role !== "assistant" || copy.source !== "presence_arrival" || copy.encounter !== true) delete copy.encounter;
  if (copy.role !== "assistant" || !["chat", "presence_arrival"].includes(copy.source) ||
      typeof copy.dialogueLink !== "string" || copy.dialogueLink.length > 768 ||
      !/^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]{43}$/.test(copy.dialogueLink)) delete copy.dialogueLink;
  return copy;
}

const roster = people => Array.isArray(people) && people.length >= 2 && people.length <= 22
  && new Set(people).size === people.length && people.every(id => typeof id === "string" && /^[0-9a-f]{12}$/.test(id));

/** A settled round without the request around it: who was asked, where it happened, what it cost. */
function roundOf(record) {
  const chat = record.snapshot?.envelope?.chat, fields = ["request_id", "group_id", "mentions", "mention", "gathering_id", "location", "trigger", "communication_channel", ...(record.phase === "failed" ? ["content_blocks", "quote"] : [])];
  if (roster(chat?.members)) fields.push("members");
  if (roster(chat?.participants) && (!chat.members || roster(chat.members) && chat.participants.every(id => chat.members.includes(id))))
    fields.push("participants");
  return { ...pick(record, ["requestId", "groupId", "operation", "phase", "stopped", "imported", "importedPhase", "importedAt", "errorCode", "usage", "siteDay", "segmentId", "groupEpoch", "membershipRevision", "createdAt", "updatedAt"]),
    ...(chat ? { snapshot: { endpoint: record.snapshot.endpoint, envelope: { protocol: record.snapshot.envelope.protocol, chat: pick(chat, fields) } } } : {}) };
}
/** A stable order, or two devices would keep correcting each other. */
const inOrder = receipts => receipts.sort((a, b) => String(a.memory.occurred_at).localeCompare(String(b.memory.occurred_at)) || a.memory.memory_id.localeCompare(b.memory.memory_id));
/** `changed` names the conversations whose messages are worth reading; null means all of them. */
function localRecords(host, changed, check) {
  const groups = () => host.groups()?.client.store || null;
  const session = account(host)?.session_id;
  const recent = (message, since, at) => since && Number.isSafeInteger(at) && at >= since && at <= Date.now() + 120000
    && !message.createdAtEstimated && !message.imported && message.source !== "imported"
    && host.characterById(message.characterId) && host.inboxBubbles(message);
  const threadRecords = (thread, messages, dialogue) => [
    thread && { id: "thread", at: thread.summaryUpdatedAt || thread.lastActiveAt, data: portableThread(thread) },
    dialogue && (dialogue.memories?.length || dialogue.sessionContextPackage) && { id: "dialogue", at: Math.max(1, ...list(dialogue.memories).map(item => Date.parse(item.memory?.occurred_at) || 1)), data: { memories: inOrder([...list(dialogue.memories)]), sessionContextPackage: dialogue.sessionContextPackage || "" } },
    ...messages.filter(message => message.status !== "pending" && message.id.length <= 158).map(message => ({ id: `m:${message.id}`, at: message.createdAt, data: portableMessage(message) }))].filter(Boolean);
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
    const incoming = new Map();
    for (const { id: name, data, older, since } of records) {
      if (name === "thread" && data) {
        const value = { lastActiveAt: 0, ...await host.storeGet("threads", id), characterId: id, ...portableThread(data) };
        rows.threads.push(value);
        stored.set(name, { data: portableThread(value) });
      } else if (name === "dialogue" && data) {
        // Both notebooks count: a page written on either device stays, and forgotten ones are named in the preferences.
        const old = await host.storeGet("app_state", key), value = { ...old, key, characterId: id, memories: inOrder(older ? mergeDialogueReceipts(list(data.memories), list(old?.memories)) : mergeDialogueReceipts(list(old?.memories), list(data.memories))), sessionContextPackage: String((older ? old?.sessionContextPackage : data.sessionContextPackage) || "") };
        rows.appState.push(value);
        stored.set(name, { data: pick(value, ["memories", "sessionContextPackage"]), merged: true });
      } else if (name.startsWith("m:") && data?.characterId === id && `m:${data.id}` === name) {
        const value = host.normalizeMessage(portableMessage(data));
        if (data.status === "sent" && recent(value, since, data.createdAt))
          incoming.set(name, value);
        rows.messages.push(value);
        stored.set(name, { data: portableMessage(value) });
      }
    }
    // The next scan only reads conversations that claim to have messages.
    if (rows.messages.length) {
      const thread = rows.threads[0] || await host.storeGet("threads", id) || { characterId: id };
      rows.threads = [{ ...thread, messageCount: Math.max(Number(thread.messageCount || 0), rows.messages.length) }];
    }
    const save = () => host.writeHistoryRows({ ...rows, removeMessages: records.filter(record => record.data === null && record.id.startsWith("m:")).map(record => record.id.slice(2)) });
    if (!incoming.size) await save();
    else {
      await host.persistUnread(id, () => [...incoming.values()], rows.appState, async fresh => {
        check();
        await save();
        if (session === account(host)?.session_id)
          for (const message of fresh) host.notifyMessage(message, false, message.createdAt);
      });
    }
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
    const incoming = new Set();
    for (const { id: name, data, since } of records) {
      if (!since || !data || data.groupId !== id || name !== `m:${data.id}` || data.status !== "final"
          || data.id !== `${data.requestId}:${data.utteranceIndex}`) continue;
      if (recent(data, since, Date.parse(data.createdAt))) incoming.add(data.id);
    }
    const kept = await store.applyCloud(id, { group: records.find(record => record.id === "group")?.data || null, messages: value("m:").filter(item => item.groupId === id), records: value("r:").filter(item => item.groupId === id).map(roundOf), incoming });
    if (session === account(host)?.session_id && !kept.group?.muted)
      for (const message of kept.arrivals) host.notifyMessage({ groupId: id, characterId: message.characterId,
        messageId: message.id, bubbles: host.inboxBubbles(message) }, true, Date.parse(message.createdAt));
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
      const prefs = await host.storeGet("app_state", "ui_preferences"), appState = [];
      if (prefs?.unread?.[id] && gone.length) {
        const n = Math.min(prefs.unread[id], remaining.reduce((sum, m) => sum + host.inboxBubbles(m), 0));
        if (n) prefs.unread[id] = n; else delete prefs.unread[id];
        appState.push(prefs);
      }
      await host.writeHistoryRows({ removeMessages: gone, appState,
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
export async function holdForSignOut() { leaving = true; cancelPlan(); resetBuffer(); await preparing; await running?.catch?.(() => {}); await clearQueue; }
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
  await book.queueClear(streams, batch);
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

// A manual conversation can proceed independently of an outstanding
// receipt. A full cloud replacement still needs all local rounds settled.
function syncBlocked(host) { return host.busy() || Boolean(host.groups?.()?.unresolved); }

export function syncNow(host, { scheduled = false } = {}) {
  const session = account(host)?.session_id, barrier = clearQueue, version = clearVersion;
  running ||= (async () => {
    if (!ready(host) || syncBlocked(host) || host.state.cloud?.paused) return false;
    // A manual sync can be the first successful load after an interrupted boot.
    // Install close-time persistence only once the sync can actually start.
    if (!started) {
      openedSession = session;
      startCloud(host);
    }
    cancelPlan();
    resetBuffer();
    await preparing;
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
    report(host, { working: true, paused: false, problem: "", waiting: "", at: book.meta.at || 0 });
    const call = recordsClient(host);
    const check = () => {
      if (session !== account(host)?.session_id) throw Error("record_session_changed");
      if (!readable(host)) throw Error("group_storage_failed");
      if (!ready(host) || version !== clearVersion || syncBlocked(host) || revision !== seen ||
          scheduled && blocked(host)) throw Error("history_busy");
    };
    const local = localRecords(host, wanted, check);
    const send = (...args) => { check(); return call(...args); };
    const sync = new CloudSync({ book, local, remote: {
      pull: cursor => send(`?cursor=${encodeURIComponent(cursor)}`), push: block => send("/push", block),
      clear: (stream, expected, cursor) => send("/clear",
        clearBody(stream, expected, cursor, book.meta, account(host)?.records)) } });
    let result;
    try { result = await sync.run(); }
    finally {
      // A later page may have failed after an earlier page was already applied and acknowledged.
      if (local.modified && version === clearVersion && account(host)?.session_id === session) {
        while ((syncBlocked(host) || host.editingComposer?.()) && ready(host) && account(host)?.session_id === session && version === clearVersion) await new Promise(resolve => setTimeout(resolve, 400));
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
      schedule(host, "changes", IDLE);
      return false;
    }
    const previous = book.meta.at;
    book.meta.at = Date.now();
    try { await book.save(); }
    catch (error) { book.meta.at = previous; throw error; }
    if (account(host)?.session_id !== session) return false;
    if (!ready(host)) { report(host, { working: false, pending: true }); return false; }
    failures = 0;
    report(host, { working: false, pending: revision !== seen, at: book.meta.at });
    if (revision !== seen) return false;
    host.phoneCursor?.(book.meta.cursor, session);
    return true;
  })().catch(error => {
    changed = null;
    if (session !== account(host)?.session_id) return false;
    const problem = { quota_exceeded: "云端空间满了。请先导出备份，再清理记录。", sync_full: "云端暂时存不下了，这台设备上的记录不受影响。",
      block_damaged: "有一部分云端记录无法读取。请保留本机记录，导出备份并联系管理员。",
      group_storage_failed: "群聊记录暂时读不出来，恢复后再同步。请保留本机数据。",
      block_conflict: "记录版本冲突。已保留本机记录，请先导出备份再检查。",
      record_space_changed: "云端副本已更换。已保留本机记录，请先检查账号，再点「现在同步」。",
      stream_cleared: "另一台设备刚清空了这段记录，请先检查本机记录，再点「现在同步」。",
      storage_unavailable: "读不到本机存储，请检查存储权限后刷新。",
      record_session_changed: "登录状态已改变，请刷新页面确认账号。", device_clock_ahead: "这台设备的时间不准，校准后会继续。" }[error.message]
      || (error.message === "history_busy" ? "" : error.httpStatus === 413 ? "上传内容过大，请先导出备份。" : "同步未完成。请检查网络后点「现在同步」。");
    // A dirty notification received during the request must not automatically
    // repeat a conflict, quota refusal or an upload to a replaced space.
    cancelPlan();
    report(host, { working: false, pending: true, problem });
    if (error.message === "history_busy") schedule(host, "changes", IDLE);
    else if (error instanceof TypeError || ["network_error", "request_timeout", "sync_retry"].includes(error.message)
      || error.message === "request_failed" && [502, 503, 504].includes(error.httpStatus)) {
      if (failures < RETRY.length) schedule(host, "retry", RETRY[failures++]);
    }
    if (["sign_in_required", "session_expired", "sync_off", "record_session_changed"].includes(error.message)) void host.loadAccount();
    return false;
  }).finally(() => { running = null; if (host.state.cloud?.pending) prepareExit(host); wake(host); });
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
// One pending run per signed-in tab. Focus/online only wake a previously
// scheduled task. Short trips to the app switcher never refresh a conversation.
const IDLE = 30000, RESUME = 60000, RETRY = [5000, 20000, 60000];
let openedSession = "", bufferTimer = 0, preparing = null, exitBuffer = null;
let plan = null, failures = 0, hiddenAt = 0;
const resetBuffer = () => { clearTimeout(bufferTimer); exitBuffer = null; };
const cancelPlan = () => { clearTimeout(timer); plan = null; };
const eligible = host => !leaving && account(host)?.records?.enabled && ownerOf(host)
  && !account(host).account.purge_after_ms && !host.state.cloud?.paused;
function blocked(host) {
  if (document.hidden || !document.hasFocus()) return "回到此窗口后继续同步。";
  if (!navigator.onLine) return "当前离线，联网后继续同步。";
  if (!host.state.writerOwned) return "请在可写入记录的标签页继续。";
  if (document.body.inert || host.state.changingAccount || syncBlocked(host) || host.editingComposer?.()
      || document.querySelector("dialog[open], .menu")) return "对话或操作结束后继续同步。";
  return "";
}

function wake(host) {
  clearTimeout(timer);
  if (!plan || running) return;
  if (!eligible(host) || plan.session !== account(host)?.session_id || plan.owner !== ownerOf(host)) return cancelPlan();
  const wait = blocked(host);
  if ((host.state.cloud?.waiting || "") !== wait) report(host, { waiting: wait, pending: true });
  if (document.hidden || !document.hasFocus() || !navigator.onLine) return;
  const remaining = Math.min(plan.delay, Math.max(0, plan.due - Date.now()));
  if (wait || remaining) {
    timer = setTimeout(() => wake(host), Math.max(wait ? 1000 : 0, remaining));
    return;
  }
  if (!readable(host)) { cancelPlan(); waitForStorage(host); return; }
  void syncNow(host, { scheduled: true });
}

function schedule(host, reason, delay) {
  if (!eligible(host)) return;
  const session = account(host).session_id, owner = ownerOf(host), due = Date.now() + delay;
  if (!plan || plan.session !== session || plan.owner !== owner || plan.due > due ||
      reason === "changes" && plan.reason === "changes") plan = { session, owner, reason, due, delay };
  if (!host.state.cloud?.pending) report(host, { pending: true });
  wake(host);
}

function onOpen(host) {
  const session = account(host)?.session_id;
  if (!session || session === openedSession || !eligible(host)) return;
  openedSession = session;
  failures = 0;
  schedule(host, "open", 350);
  // Show the acknowledged success even if a subsequent open is interrupted.
  void openBook(host).then(() => {
    if (eligible(host) && account(host)?.session_id === session && book.meta.owner === ownerOf(host)
        && book.meta.at && !host.state.cloud.at) report(host, { at: book.meta.at });
  }).catch(() => {}); // The scheduled run reports the storage failure.
}

/** The native shell and the account button share consent, cooldown and writer checks. */
export function requestSync(host, reason) {
  if (!eligible(host)) return;
  if (!started) startCloud(host);
  if (running) return;
  if (reason === "manual") {
    failures = 0;
    schedule(host, reason, 0);
  } else if (!host.state.cloud?.problem && Date.now() - (host.state.cloud?.at || 0) >= RESUME) {
    schedule(host, reason, 350);
  } else wake(host);
}

function prepareExit(host) {
  resetBuffer();
  if (!ready(host) || host.state.cloud?.paused || host.state.cloud?.problem) return;
  const session = account(host).session_id, owner = ownerOf(host), version = clearVersion, seen = revision;
  const valid = () => ready(host) && !host.state.cloud?.paused && !host.state.cloud?.problem && readable(host) && owner && ownerOf(host) === owner &&
    book?.meta.owner === owner && account(host)?.session_id === session && version === clearVersion && revision === seen;
  bufferTimer = setTimeout(() => {
    if (preparing || running) {
      // Do not start a second writer or reschedule the network operation.
      void (preparing || running).finally(() => { if (seen === revision && host.state.cloud?.pending) prepareExit(host); });
      return;
    }
    preparing = (async () => {
      await clearQueue;
      await openBook(host);
      if (!valid() || outstanding.has(owner)) return;
      const work = [], encoder = new TextEncoder();
      let bytes = 0;
      const stage = (path, data) => {
        const body = JSON.stringify(data), size = encoder.encode(body).length;
        if (work.length >= 10 || bytes + size > EXIT_LIMIT) return;
        bytes += size;
        work.push({ path, body });
      };
      // Clear with the captured epoch only. Never upload the cleared stream
      // until the next regular pull has confirmed which epoch is current.
      const clears = new Set(book.meta.clears);
      for (const stream of clears) stage("clear",
        clearBody(stream, book.meta.epochs[stream] || 0, book.meta.cursor, book.meta, account(host)?.records));
      const local = localRecords(host, changed, () => { throw Error("exit_buffer_read_only"); });
      const sync = new CloudSync({ book, local });
      await sync.observe(!book.meta.cursor);
      if (!valid()) return;
      await sync.push({ limit: EXIT_LIMIT - 512, stage: block => { if (!clears.has(block.stream_id)) stage("push", block); } });
      if (valid()) exitBuffer = { session, valid, work };
    })().catch(() => { /* Durable local records will be scanned on the next open. */ }).finally(() => { preparing = null; });
  }, 160);
}
function flushExit(host, event) {
  const pending = exitBuffer;
  if (event.persisted || running || !pending?.valid() || host.state.changingAccount) return;
  resetBuffer();
  for (const { path, body } of pending.work) {
    try {
      void fetch(`/public/v2/records/${path}`, { method: "POST", credentials: "same-origin", keepalive: true,
        headers: { "Content-Type": "application/json", "X-Snow-Record-Session": pending.session }, body }).catch(() => {});
    } catch { /* Delivery is best effort. Never advance the cursor here. */ }
  }
}

export function startCloud(host) {
  if (started) { onOpen(host); return; }
  started = true;
  const dirty = () => {
    revision++;
    if (ready(host) && !host.state.cloud?.pending) report(host, { pending: true });
    prepareExit(host);
    if (!host.state.cloud?.problem) schedule(host, "changes", IDLE);
  };
  host.on("message-saved", message => { changed?.add(message.characterId); dirty(); });
  host.on("history-changed", event => { changed = null; if (!event?.fromCloud) dirty(); });
  // An applied cloud snapshot redraws the conversation. Only skip that refresh:
  // a local edit made while a pull is running still belongs to the next push.
  host.on("group-changed", event => { if (!event?.fromCloud) dirty(); });
  host.on("preferences-changed", dirty);
  host.on("account-changed", () => {
    if (openedSession !== account(host)?.session_id || !account(host)?.records?.enabled) {
      changed = null; openedSession = ""; cancelPlan(); resetBuffer(); onOpen(host);
    }
  });
  host.on("history-cleared", ({ streams = [], all = false, local = false, scope, through }) => {
    resetBuffer();
    const owner = ownerOf(host);
    if (scope && (scope.session !== account(host)?.session_id || scope.owner !== owner)) return;
    if (local || !ready(host) || !owner || host.state.cloud?.paused || book && book.meta.owner !== owner) return;
    clearVersion++;
    dirty();
    const previous = outstanding.get(owner);
    const records = account(host)?.records;
    const boundary = records?.letter_clear_through === true ?
      { through, timeline: scope?.timeline || records.timeline } : null;
    const letters = all ? {} : { ...previous?.letters };
    if (boundary) for (const stream of streams) if (stream.startsWith("thread:")) letters[stream] = boundary;
    outstanding.set(owner, { all: all || previous?.all, streams: new Set([...(previous?.streams || []), ...streams]),
      letters, allLetters: all ? boundary : previous?.allLetters });
    const active = running || preparing;
    clearQueue = clearQueue.then(async () => { await active; await persistClears(host, owner); })
      .catch(() => report(host, { pending: true, problem: "云端清理尚未完成，请检查本机存储空间后重试。" }));
  });
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) { hiddenAt ||= Date.now(); clearTimeout(timer); return; }
    const away = hiddenAt && Date.now() - hiddenAt >= RESUME;
    hiddenAt = 0;
    if (away) requestSync(host, "resume"); else wake(host);
  });
  for (const event of ["focus", "online", "offline", "pageshow"]) addEventListener(event, () => wake(host));
  // Capture before pagehide releases the local writer lock.
  addEventListener("pagehide", event => flushExit(host, event), { capture: true });
  onOpen(host);
}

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
  if (me.records.enabled && ownerOf(host) && book.meta.owner === ownerOf(host)) return startCloud(host);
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
  resetBuffer();
  await preparing;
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
export async function turnOff(host, { session, chatOnly, timeline }) {
  if (!session || account(host)?.session_id !== session) throw Error("record_session_changed");
  const call = recordsClient(host);
  try {
    await holdForSignOut();
    if (account(host)?.session_id !== session) throw Error("record_session_changed");
    const current = account(host)?.records;
    if ((current?.chat_only_disable === true) !== chatOnly ||
        (chatOnly && (!/^[0-9a-f]{12}$/.test(timeline || "") || current.timeline !== timeline))) {
      throw Error("record_space_changed");
    }
    // The legacy empty body can erase the account inbox. Never use it as a fallback.
    const reply = await call("/disable", chatOnly ? { scope: "chat", timeline } : {});
    host.setAccount({ ...host.state.account, ...reply });
    await forgetCloud(host);
  } finally { releaseAfterSignOut(); }
  toast(chatOnly ? "云端聊天副本已删除，账号收件箱与本机记录已保留。" : "云端副本已删除，这台设备上的记录还在。");
}
export const forgetCloud = async host => { resetBuffer(); await preparing; await clearQueue; await openBook(host); outstanding.delete(book.meta.owner); await book.reset(); };
