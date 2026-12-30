import { quietHours } from "./proactive-clock.mjs";

// Only acknowledge a completed, durable cloud pull. Never start a sync, post a
// browser event with a cursor, or send conversation text and sender names.
const valid = value => typeof value === "string" && /^[a-f0-9]{12}\.(0|[1-9][0-9]{0,18})$/.test(value) &&
  (value.length < 32 || value.slice(13) <= "9223372036854775807");

export function recordAlerts({ session, send, prompt }) {
  let host, ack, pending, last = "", generation = 0;
  const current = () => {
    const state = host?.state, account = state?.account;
    return account?.signed_in && !state.changingAccount && !account.account?.purge_after_ms &&
      session() && session() === account.session_id ? session() : "";
  };
  const settings = () => {
    if (!current()) return null;
    const state = host.state;
    if (state.account.records?.enabled !== true || !state.storageAvailable || !state.writerOwned ||
        state.cloud?.paused || !host.groupHistoryAvailable?.()) return null;
    const muted = (host.groups?.()?.rows?.() || []).filter(room => room.muted).map(room => room.id).sort();
    if (muted.length > 512 || muted.some(room => typeof room !== "string" || !/^[A-Za-z0-9_-]{1,56}$/.test(room)) ||
        JSON.stringify(muted).length > 22000) return null;
    return { quiet: quietHours(state.featurePreferences), muted };
  };

  function push(args) {
    const key = session() + JSON.stringify(args);
    if (key === last) return;
    last = key;
    const ticket = ++generation;
    void send(args).then(saved => { if (ticket === generation && saved !== true) last = ""; });
  }

  function invalidate() {
    const had = ack;
    ack = null;
    if (had) host.emit("record-alerts-changed", {});
  }

  function retry() {
    const op = pending;
    if (!op || op.identity !== current()) return;
    if (!op.job) {
      op.job = send(op.args).then(saved => {
        if (pending !== op || op.identity !== current()) return false;
        op.job = null;
        if (saved) pending = null;
        if (saved && ack?.identity === op.identity) checkpoint(ack.cursor, op.identity);
        host.emit("record-alerts-changed", {});
        return saved;
      });
    }
    return op.job;
  }

  function stop(disable) {
    if (!current()) return;
    const args = disable ? { enabled: false } : { paused: true };
    if (pending?.identity !== current() || disable && pending.args.enabled !== false) {
      pending = { args, identity: current() };
    }
    last = "";
    return retry();
  }

  function update() {
    if (pending?.identity !== current()) pending = null;
    if (!current()) {
      last = "";
      ack = null;
      return;
    }
    if (!host.state.account.records) return;
    const filters = settings();
    if (!filters) {
      invalidate();
      void stop(host.state.account.records.enabled === false);
      return;
    }
    if (pending) void retry();
    else push({ filters });
  }

  function checkpoint(cursor, identity) {
    if (!identity || identity !== current() || !valid(cursor)) return;
    const filters = settings();
    if (!filters) return update();
    const fresh = ack?.identity !== identity;
    ack = { cursor, identity };
    if (pending) void retry();
    else push({ filters, cursor });
    if (fresh) host.emit("record-alerts-changed", {});
  }

  // A tap must observe a *new* successful foreground checkpoint, on the
  // notified timeline and at least as far as its background cursor.
  async function synchronize(cursor, sync, inView) {
    const identity = current(), before = ack;
    const ready = () => !!identity && inView() && identity === current() && !pending && !!settings();
    if (!valid(cursor) || !ready() || typeof sync !== "function" || await sync(ready) !== true) return false;
    return ready() && ack !== before && ack?.identity === identity &&
      ack.cursor.slice(0, 12) === cursor.slice(0, 12) && BigInt(ack.cursor.slice(13)) >= BigInt(cursor.slice(13));
  }

  // A paused or stale page cannot silently arm the previous Keychain cursor.
  // The transition ticket expires on foreground, account change, or new pause.
  function handoff(id) {
    if (pending) { void retry(); return; }
    const filters = settings();
    if (!filters || !id || ack?.identity !== current()) return;
    void send({ handoff: id, filters, cursor: ack.cursor });
  }

  async function read() {
    const identity = current();
    if (!identity) return null;
    const result = await send({});
    if (identity !== current() || !result || typeof result !== "object" ||
        Object.keys(result).length !== 3 ||
        !["enabled", "ready", "available"].every(name => typeof result[name] === "boolean")) return null;
    const synced = !!settings() && ack?.identity === identity;
    return { ...result, synced, ready: synced && result.ready && !pending, ...(pending && { pending: true }) };
  }

  async function toggle(enabled) {
    const identity = current(), filters = settings();
    if (!identity || typeof enabled !== "boolean" || (enabled && (pending || !filters || ack?.identity !== identity))) return false;
    const request = enabled ? { enabled, filters, cursor: ack.cursor } : { enabled };
    last = "";
    const result = await (enabled ? prompt(request) : stop(true));
    if (identity !== current() || result !== true) return false;
    // Recheck after the permission dialog. A quiet-hours change, paused
    // account, or newer cursor may have arrived while iOS was prompting.
    if (enabled) {
      last = "";
      if (ack?.identity === identity) checkpoint(ack.cursor, identity);
      else update();
    }
    return (await read())?.enabled === enabled;
  }

  function attach(value) {
    host = value;
    const off = ["account-changed", "preferences-changed", "group-changed", "group-speech-changed",
      "quiet-hours-changed", "cloud-changed"].map(name => host.on(name, update));
    off.push(host.on("history-cleared", () => {
      invalidate();
      if (current()) void stop(false);
    }));
    for (const name of ["phone-visibility", "native-notifications-changed"])
      off.push(host.on(name, () => { if (pending) void retry(); }));
    update();
    return () => {
      for (const stop of off) stop?.();
      host = ack = pending = null;
      last = "";
    };
  }

  return Object.freeze({ attach, checkpoint, handoff, read, toggle, synchronize });
}
