// Browser-side consumer of the account inbox. Only the server worker generates
// a letter. Notification taps, clocks, status reads and catch-up never do.
import { speechHeaders } from "./proactive-clock.mjs";

const NOTICE = "background-letter-cost-1", PATH = "/letters/background";
const CURSOR = "account_letter_cursor_v1";
const idPattern = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i;
const check = (condition, reason = "invalid_response") => { if (!condition) throw Error(reason); };
const seq = n => Number.isSafeInteger(n) && n >= 0;
const disabled = () => ({ known: false, enabled: false, available: false, canStart: false, expires: 0 });

// APK 12 can use the account inbox over HTTPS but cannot signal a native
// account notification. Its own short phone ticket must not run alongside it.
function legacyPhone(host) {
  return !!(host.phoneLetters && window.SnowPhone?.letterWorker === false &&
    window.SnowPhone.accountLetters !== true && typeof window.SnowPhone.letterAllowed === "function");
}

export function backgroundProtocol(host) {
  const config = host.state.config, feature = config?.proactive_messages?.letters?.background;
  return !!(config?.accounts?.enabled && feature?.notice_version === NOTICE && !config.offline_preview &&
    !config.local_connected && !config.simulated_review && (!host.phoneLetters || window.SnowPhone?.accountLetters === true ||
      feature.enabled === true && legacyPhone(host)));
}

// Already paid, independently delivered account mail. A receipt can arrive
// before the inbox item via record sync, or after it via another device.
export function inboxWriter(host, { withFeatureWrite, compareMessageCursor, freshReply, renderAll }) {
  const { state, dbGetThread, dbPutThread, storeGet, operationReceipt,
    normalizeBlocks, normalizeMessage, renderCharacters } = host;
  return async function receiveAccountLetter(item, cursor, valid) {
    const id = item.character_id, request = item.request_id;
    const result = await withFeatureWrite(id, async () => {
      const thread = await dbGetThread(id);
      const existing = await storeGet("messages", item.message_id);
      const receipt = await operationReceipt(id, request, item.created_ms, "proactive_reminder", item.usage || {});
      if (!valid() || thread.historyEpoch !== state.historyEpoch) throw Error("history_busy");
      if (existing && (existing.characterId !== id || existing.requestId !== request)) throw Error("invalid_response");
      const rows = [cursor, { ...receipt, key: "proactive_usage_v1:" + request, status: "completed",
        modelCalled: item.model_called !== false }];
      if (!existing && !thread.messages.some(m => m.role === "assistant" && m.requestId === request)) {
        const blocks = normalizeBlocks(item.content_blocks, "text");
        if (!blocks.length || blocks.length !== item.content_blocks.length) throw Error("invalid_response");
        const message = normalizeMessage({ id: item.message_id, characterId: id, role: "assistant",
          requestId: request, source: "letter", status: "sent", contentBlocks: blocks,
          communicationChannel: "text", conversationSegmentId: thread.conversationSegmentId,
          createdAt: item.created_ms, usage: { ...receipt.usage, model: receipt.model } });
        const latest = thread.messages.findLast(m => m.source === "letter");
        if (!latest || compareMessageCursor(latest, message) < 0) thread.historyPins.letter = message.id;
        freshReply(message, false);
        thread.messages.push(message);
        thread.messages.sort(compareMessageCursor);
        thread.messageCount = Math.max(Number(thread.messageCount || 0) + 1, thread.messages.length);
        thread.lastActiveAt = Math.max(thread.lastActiveAt || 0, item.created_ms);
      }
      await dbPutThread(thread, { appState: rows });
      if (!valid() || !state.storageAvailable) throw Error("history_storage_required");
      if (state.selected === id) renderAll();
      renderCharacters();
      return { ok: true };
    });
    if (!result?.ok) throw Error("history_busy");
  };
}

export function accountLetters(host, { owner, bridge, commit, idle }) {
  const { state } = host;
  const offered = () => backgroundProtocol(host) && !!owner() && state.account?.signed_in &&
    !state.changingAccount && !state.account.account?.purge_after_ms;
  const identity = () => offered() && idPattern.test(state.account.session_id) ? state.account.session_id : "";
  const hosted = () => state.credential?.startsWith(host.constants.ACCOUNT_LINE);
  const writing = () => state.featurePreferences?.proactivePreferences?.enabled !== false;
  const headers = () => speechHeaders(state.featurePreferences);
  const config = () => state.config?.proactive_messages?.letters?.background;
  let session = "", version = 0, reading, changing = false, delivery, status = disabled(), checkedAt = 0;
  let lastBridge = "", pendingStop = false, pendingQuiet = false, remoteClock;
  let clockQueue = Promise.resolve();
  const same = (who, stamp) => who && who === identity() && session === who && stamp === version;
  function request(who, path, extra = {}, payload) {
    check(who && who === identity(), "record_session_changed");
    return host.v2(path, { cache: "no-store", redirect: "error", timeoutMs: 10000,
      headers: { "X-Snow-Record-Session": who, ...extra },
      ...(payload ? { method: "POST", body: JSON.stringify(payload) } : {}) });
  }
  function settings(who, clock, suffix = "", body) {
    if (suffix !== "/revoke") check(clock["X-Snow-Time-Zone"], "time_zone");
    return request(who, PATH + suffix, { "X-Snow-Phone-Letters": "1",
      ...(suffix === "/revoke" ? {} : { "X-Snow-Letter-Clock": "1" }), ...clock }, body);
  }
  function reflect(force = false) {
    const enabled = !!(session && session === identity() && status.enabled && status.expires > Date.now());
    if (host.phoneLetters) host.phoneLetters.accountActive = !!(session && hosted() &&
      (enabled || (config()?.enabled && (!status.known || changing))));
    const stamp = [session, status.known, enabled, enabled ? status.expires : 0, host.phoneLetters?.accountActive].join(":");
    // A native scope handshake must not re-enter the device grant planner.
    // Only state changes invalidate a plan, even on repeated resume events.
    // An offline restart is not a revocation. The phone checks the server
    // independently before every read, and never receives a generation token.
    if ((force || stamp !== lastBridge) && backgroundProtocol(host) && (!session || status.known))
      bridge({ v: 1, owner: owner(), enabled, expiresAt: enabled ? status.expires : 0 });
    if (stamp !== lastBridge) {
      lastBridge = stamp;
      host.emit("account-letters-changed", { enabled });
    }
  }
  function sync() {
    const who = identity();
    if (who !== session) {
      version++;
      session = who; reading = delivery = undefined; status = disabled();
      remoteClock = undefined; clockQueue = Promise.resolve(); showPending(false);
      checkedAt = lastDelivery = 0; pendingStop = changing = false; reflect(true);
    }
    return who;
  }
  const view = () => ({ ...status, changing, pendingStop, pendingQuiet });
  function accept(value, revoked = false) {
    check(typeof value?.enabled === "boolean");
    const enabled = value.enabled;
    if (enabled) check(Number.isSafeInteger(value.expires_ms) && value.expires_ms > Date.now() &&
      typeof value.provider === "string" && typeof value.model === "string");
    const available = config()?.enabled === true && value.worker_available === true;
    status = { known: true, enabled, available, expires: enabled ? value.expires_ms : 0,
      provider: enabled ? value.provider : "", model: enabled ? value.model : "",
      canStart: !!(!enabled && available && (revoked || value.nonce) && hosted() && writing() && host.configured() &&
        state.storageAvailable && state.writerOwned) };
    checkedAt = Date.now();
    remoteClock = enabled && clockSnapshot(value);
    if (!enabled) { pendingStop = false; showPending(false); }
    reflect();
    return view();
  }
  function refresh(force = false) {
    const who = sync(), stamp = version;
    if (!who || changing || (!force && checkedAt && Date.now() - checkedAt < 30000 && status.known &&
        (!status.enabled || status.expires > Date.now()))) return Promise.resolve(view());
    if (reading) return reading;
    reading = (async () => {
      try {
        const result = await settings(who, headers());
        if (same(who, stamp)) accept(result);
      } catch {
        if (same(who, stamp)) { status = { ...status, known: false, canStart: false }; reflect(); }
      } finally {
        if (same(who, stamp)) reading = undefined;
      }
      if (same(who, stamp)) await clockChanged().catch(() => {});
      return view();
    })();
    return reading;
  }
  // Nonces are short lived. They are used only for the exact line and clock
  // shown in the confirmation, and never live in settings or IndexedDB.
  async function set(enabled, confirm) {
    const who = sync();
    check(who && !changing && state.writerOwned, "record_session_changed");
    const stamp = ++version, clock = headers();
    const { provider, model, credential } = state;
    const current = () => same(who, stamp) && state.writerOwned;
    const canConfirm = () => current() && host.foreground() && state.storageAvailable && hosted() &&
      writing() && host.configured() && state.provider === provider && state.model === model &&
      state.credential === credential && JSON.stringify(headers()) === JSON.stringify(clock);
    let sent = false;
    changing = true; reading = undefined; reflect();
    try {
      if (!enabled) {
        pendingStop = true;
        const result = await settings(who, {}, "/revoke", {});
        check(current(), "record_session_changed");
        check(result?.enabled === false);
        // The revoke endpoint does not mint a nonce. A subsequent enable
        // obtains a fresh challenge before showing its confirmation.
        accept(result, true);
        return true;
      }
      check(canConfirm(), "record_session_changed");
      const access = await settings(who, clock);
      check(canConfirm(), "record_session_changed");
      const info = accept(access);
      if (info.enabled) return true;
      check(info.available, "worker_unavailable");
      check(info.canStart && typeof access.nonce === "string", "line_expired");
      const replaceTicket = legacyPhone(host);
      if (!await confirm({ provider, model, replaceTicket })) return false;
      check(canConfirm(), "record_session_changed");
      check(replaceTicket === legacyPhone(host), "record_session_changed");
      sent = true;
      const result = await settings(who, clock, "", { provider, model, credential, nonce: access.nonce,
        ...(replaceTicket ? { replace_phone_ticket: true } : {}),
        reasoning_effort: null, notice_version: NOTICE, accepted_cost_notice: true });
      check(current(), "record_session_changed");
      check(result?.enabled === true && result.provider === provider && result.model === model);
      accept(result);
      if (remoteClock) await saveClock({ ...remoteClock, follow: true }, current).catch(() => {});
      return true;
    } catch (error) {
      if (same(who, stamp)) {
        status = { ...status, known: false, canStart: false };
        if (sent || pendingStop) {
          // The POST may have committed. Never replay it blindly.
          try {
            const result = await settings(who, headers());
            if (same(who, stamp) && accept(result).enabled === enabled) return true;
          } catch { /* Keep the unknown state visible. */ }
        }
      }
      throw error;
    } finally {
      if (same(who, stamp)) { changing = false; reflect(true); }
    }
  }
  // Persist only an opaque, account-local clock comparison and the requested
  // hours. A new grant can have the exact same model and expiry as the old one.
  const CLOCK = "account_letter_clock_v1";
  function clockSnapshot(value) {
    if (!/^[0-9a-f]{64}$/.test(value.clock_scope) || !/^[0-9a-f]{64}$/.test(value.clock_revision)) return null;
    return { scope: value.clock_scope, revision: value.clock_revision, expires: value.expires_ms,
      zone: value.zone, quiet: value.quiet };
  }
  function showPending(next) {
    if (pendingQuiet === next) return;
    pendingQuiet = next;
    host.emit("background-clock-changed", {});
  }
  async function saveClock(record, current) {
    if (!current()) return;
    await host.saveFeatureState(CLOCK, record);
    if (current()) showPending(!!record.target);
  }
  function clockChanged(explicit = false) {
    const who = sync(), stamp = version, epoch = state.historyEpoch, clock = headers(), observed = remoteClock;
    const current = () => same(who, stamp) && !changing && state.writerOwned &&
      state.storageAvailable && state.historyEpoch === epoch;
    const work = async () => {
      if (!current()) return false;
      let prior = await host.storeGet("app_state", CLOCK);
      if (!current()) return false;
      const live = remoteClock, zone = clock["X-Snow-Time-Zone"], quiet = clock["X-Snow-Quiet"] || "";
      const discard = async () => {
        await saveClock(remoteClock || {}, current);
        if (current()) host.banner("后台来信授权或免打扰设置已更改。未覆盖账号时段，请重新核对。");
        return false;
      };
      if (prior?.target && (prior.expires <= Date.now() || status.known && prior.scope !== live?.scope))
        return discard();
      if (status.known && !status.enabled) return false;
      if (explicit && observed && live?.scope !== observed.scope) return discard();
      // Other devices can edit explicitly, but only the most recent writer
      // follows a change of system time zone automatically.
      const follow = live && prior?.follow && prior.revision === live.revision;
      if (explicit || (follow && !prior.target && live.zone !== zone)) {
        const base = prior?.target ? prior : live || prior;
        check(zone && base?.scope && base.expires > Date.now(), "status_unknown");
        prior = { ...base, target: { zone, quiet } };
        await saveClock(prior, current);
      }
      if (!current()) return false;
      showPending(!!prior?.target);
      if (!status.known || !live || navigator.onLine === false) return false;
      if (!prior?.target) {
        if (prior?.revision !== live.revision) await saveClock(live, current);
        return false;
      }
      const target = prior.target;
      if (live.zone === target.zone && live.quiet === target.quiet) {
        // A prior POST may have committed before connectivity was lost.
        await saveClock({ ...live, follow: true }, current);
        return true;
      }
      if (prior.revision !== live.revision) return discard();
      const next = { "X-Snow-Time-Zone": target.zone, ...(target.quiet ? { "X-Snow-Quiet": target.quiet } : {}) };
      try {
        const value = await settings(who, next, "/clock", {
          clock_scope: prior.scope, expected_revision: prior.revision });
        if (!current()) return false;
        check(value.enabled && value.clock_scope === prior.scope && value.zone === target.zone &&
          value.quiet === target.quiet && clockSnapshot(value));
        accept(value);
        await saveClock({ ...remoteClock, follow: true }, current);
        return true;
      } catch (error) {
        if (!current()) return false;
        checkedAt = 0;
        if (error.httpStatus === 409) { remoteClock = null; return discard(); }
        // No blind retry. An online, foreground status read reconciles this.
        return false;
      }
    };
    // Serialize network completions and durable writes for rapid successive edits.
    const result = clockQueue.then(work);
    clockQueue = result.catch(() => {});
    return result;
  }
  const canRead = () => state.writerOwned && state.storageAvailable && !state.changingAccount && idle();
  async function read(who, epoch, background) {
    const scope = owner();
    const valid = () => who && who === identity() && scope === owner() && state.historyEpoch === epoch && canRead();
    if (!valid()) return false;
    const saved = await host.storeGet("app_state", CURSOR);
    let after = seq(saved?.after) ? saved.after : 0;
    // A finite slice keeps a malicious or damaged "more" response bounded.
    for (let page = 0; page < 12 && valid(); page++) {
      const value = await request(who, "/letters/inbox?after=" + after);
      if (!valid()) return false;
      check(Array.isArray(value?.items) && value.items.length <= 50 && typeof value.more === "boolean" &&
        (!value.more || value.items.length > 0) && seq(value.high_watermark));
      for (const item of value.items) {
        check(seq(item?.seq) && item.seq > after && seq(item.created_ms) && item.created_ms > 0 &&
          item.source === "letter" && item.status === "completed" && idPattern.test(item.request_id) &&
          item.message_id === "proactive:" + item.request_id && host.characterById(item.character_id) &&
          Array.isArray(item.content_blocks) && item.content_blocks.length > 0);
        if (!valid()) return false;
        // The row, usage, unread count and cursor are one durable transaction.
        // An interrupted page starts at the last committed message.
        await commit(item, { key: CURSOR, after: item.seq }, valid);
        after = item.seq;
      }
      if (!value.more) {
        if (valid() && value.high_watermark > after)
          await host.saveFeatureState(CURSOR, { after: value.high_watermark });
        return valid();
      }
      if (background && document.hidden) return false; // one page per hidden tick
    }
    return false;
  }
  let lastDelivery = 0;
  function pull(force = false, background = false) {
    const who = sync(), epoch = state.historyEpoch;
    if (!who || !canRead()) return Promise.resolve(false);
    if (delivery && delivery.epoch === epoch) return delivery.work;
    if (!force && Date.now() - lastDelivery < 15000) return Promise.resolve(true);
    const job = { epoch };
    delivery = job;
    job.work = read(who, epoch, background).then(done => {
      if (delivery === job && done) lastDelivery = Date.now();
      return done;
    }).catch(() => false).finally(() => { if (delivery === job) delivery = undefined; });
    return job.work;
  }
  // Cloud history clear already prunes the matching encrypted rows on sync.
  // Limit an immediate purge to this account's acknowledged prefix. Never
  // remove a new arrival that races the confirmation, or another device's
  // copy after a purely local clear.
  async function clear(scope, characterId = "", assertCurrent = () => {}) {
    const who = sync();
    if (!who || !scope?.owner || who !== scope.session || !state.writerOwned) return;
    const epoch = state.historyEpoch, cursor = await host.storeGet("app_state", CURSOR);
    if (!seq(cursor?.after) || !cursor.after) return;
    check(who === identity() && epoch === state.historyEpoch && state.writerOwned, "record_session_changed");
    assertCurrent();
    await request(who, "/letters/inbox/clear", {}, { through: cursor.after,
      ...(characterId ? { scope: "thread", character_id: characterId } : { scope: "all" }) });
    return cursor.after;
  }
  async function reserve() {
    if (!sync() || !(hosted() || state.account?.line)) return false;
    if (changing || pendingStop) return true;
    const result = await refresh();
    return changing || result.enabled || !result.known;
  }
  // Snapshot only the letters present when reading began. A message that
  // arrives during an IndexedDB write must remain eligible for its own alert.
  function readSnapshot(room, incoming) {
    const who = identity(), page = window.SnowPhone;
    if (!who || !page?.accountLetters || typeof page.acknowledgeAccountLetter !== "function" ||
        !host.readingRoom(room) || !state.storageAvailable || !state.writerOwned) return;
    const scope = owner(), epoch = state.historyEpoch, now = Date.now();
    const visible = incoming || state.threads.get(room)?.messages || [];
    const ids = visible.filter(row => row.characterId === room && row.role === "assistant" &&
      row.source === "letter" && row.communicationChannel === "text" && row.status === "sent" &&
      !row.partial && !row.imported && !row.createdAtEstimated && row.createdAt >= now - 6 * 3600000 &&
      row.createdAt <= now + 120000 && idPattern.test(row.requestId) && row.id === "proactive:" + row.requestId &&
      (incoming || state.persistedMessages.has(row.id))).map(row => row.id);
    if (!ids.length) return;
    return () => {
      if (identity() !== who || scope !== owner() || state.historyEpoch !== epoch || !state.writerOwned ||
          !state.storageAvailable || !host.readingRoom(room) || host.unread(room) || page !== window.SnowPhone) return;
      try {
        for (const id of new Set(ids)) page.acknowledgeAccountLetter(scope, who, room, id);
      } catch { /* A lost device receipt must not roll back the local read. */ }
    };
  }

  function wake(force = false) {
    if (!sync() || !host.foreground()) return;
    if (navigator.onLine === false) { void clockChanged().catch(() => {}); return; }
    void refresh(force);
    void pull(force);
  }
  function install() {
    host.on("account-changed", () => wake(true));
    host.on("line-changed", () => { reflect(); wake(true); });
    host.on("inbox-visible", () => wake());
    host.on("history-changed", () => wake());
    host.on("quiet-hours-changed", () => void clockChanged(true)
      .catch(() => host.banner("后台免打扰时段未更新，请联网后再设置。")));
    window.addEventListener("online", () => wake(true));
    window.addEventListener("pageshow", () => wake());
    document.addEventListener("visibilitychange", () => wake());
    // A hidden browser or minimized desktop window can collect an existing
    // inbox page. Never synchronize settings, renew consent, or schedule a
    // model from this timer. Native apps already have their own receivers.
    window.setInterval(() => {
      if (!identity() || !(state.account?.line || status.enabled || !status.known)) return;
      if (host.foreground()) return wake();
      if (!document.hidden || navigator.onLine === false || host.phoneLetters || host.nativeNotifications ||
          window.SnowPhone || window.SnowNative || !canRead()) return;
      if (status.enabled || (state.account?.line && config()?.enabled)) void pull(true, true);
    }, 90000);
    wake();
  }
  return { install, refresh, set, pull, clear, reserve, view, sync, clockChanged, wake, readSnapshot,
    publish() { sync(); reflect(true); } };
}
