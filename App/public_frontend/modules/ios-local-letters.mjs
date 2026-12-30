// An iOS device grant belongs to a retained Keychain line and a signed-in
// installation. The page can ask for a native confirmation, never obtain the
// permit, invoke /send or supply a credential, notification payload or price.
import { quietHours } from "./proactive-clock.mjs";

const reasons = new Set(["off", "ready", "system", "line", "revoked", "expired", "pending", "clock"]);
const fields = ["available", "enabled", "expiresAt", "pending", "reason"];
function validStatus(info) {
  return info && typeof info === "object" && !Array.isArray(info) &&
    Object.keys(info).every(k => fields.includes(k)) && reasons.has(info.reason) &&
    typeof info.available === "boolean" && typeof info.enabled === "boolean" &&
    typeof info.pending === "boolean" && Number.isSafeInteger(info.expiresAt) && info.expiresAt >= 0;
}

export function attachLocalLetters(host, { session, send, readLine }) {
  let alive = true, generation = 0, changing = false, checking = null;
  let last = null, lastQuiet = "", lastSession = "", version = 0;
  const { state, constants } = host;
  const identity = () => {
    const account = state.account, who = session();
    return alive && who && who === account?.session_id && account.signed_in &&
      !account.account?.purge_after_ms && !state.changingAccount ? who : "";
  };
  const scope = () => {
    const who = identity();
    if (who !== lastSession) {
      generation++;
      version++;
      checking = last = null;
      changing = false;
      lastQuiet = "";
      lastSession = who;
    }
    return who;
  };
  const supports = () => {
    const config = state.config, messages = config?.proactive_messages, feature = messages?.letters?.device;
    return !!(config?.accounts?.enabled && messages?.enabled && messages.letters?.enabled &&
      feature?.enabled === true && feature.notice_version === "device-letter-cost-1" && feature.inbox_days === 30 &&
      !config.offline_preview && !config.local_connected && !config.simulated_review);
  };
  const writing = () => state.featurePreferences?.proactivePreferences?.enabled !== false;
  const local = () => !!(state.credential && !state.credential.startsWith(constants.ACCOUNT_LINE) &&
    state.credential !== constants.LOCAL_DEMO_SESSION && state.provider !== constants.SUBSCRIPTION_PROVIDER &&
    state.credentialRetention && state.credentialRetention !== "tab" && state.model &&
    state.credentialExpiresAt > Date.now() && host.configured?.());
  const clock = () => quietHours(state.featurePreferences);
  const same = (who, id) => !!who && who === scope() && id === generation;
  function view() {
    const signed = !!scope(), server = host.background?.view?.();
    const offered = signed && supports();
    const canStart = !!(offered && last?.available && !last.enabled && !last.pending && !changing &&
      server?.known && !server.enabled && !server.changing && !server.pendingStop &&
      writing() && local() && state.storageAvailable && state.writerOwned);
    return { ...last, known: !!last, checking: !!checking, changing, offered, canStart, local: signed && local(),
      accountActive: !!(server?.enabled || server?.changing || server?.pendingStop),
      accountKnown: !!server?.known };
  }
  function notify() {
    if (alive) host.emit("device-letters-changed", {});
  }

  // A status check has no credential or consent fields and never starts a job.
  function refresh() {
    const who = scope(), id = generation;
    if (!who || changing) return Promise.resolve(view());
    if (checking) return checking;
    const key = ++version;
    checking = (async () => {
      let value;
      try { value = await send({}); } catch { /* Show an unknown state. */ }
      if (key !== version || !same(who, id)) return view();
      last = validStatus(value) ? Object.fromEntries(fields.map(k => [k, value[k]])) : null;
      checking = null;
      notify();
      return view();
    })();
    return checking;
  }

  // A close must be able to cancel an open confirmation, including offline.
  // A lost answer never means the charge permission has disappeared.
  async function stop() {
    const who = scope();
    if (!who) return false;
    const id = ++generation;
    version++;
    changing = true;
    checking = null;
    notify();
    let ok = false;
    try { ok = await send({ enabled: false }) === true; } catch { /* Recheck below. */ }
    if (!same(who, id)) return false;
    changing = false;
    const final = await refresh();
    return same(who, id) && ok && final.known && !final.enabled;
  }

  async function enable(visible, updateClock = false) {
    const who = scope(), id = generation;
    const { provider, model, credential, credentialExpiresAt, credentialRetention } = state;
    const quiet = clock();
    const current = () => same(who, id) && visible() && host.foreground() && writing() && local() &&
      supports() && state.storageAvailable && state.writerOwned && provider === state.provider && model === state.model &&
      credential === state.credential && credentialExpiresAt === state.credentialExpiresAt &&
      credentialRetention === state.credentialRetention && JSON.stringify(quiet) === JSON.stringify(clock());
    if (!who || changing || !current()) return false;
    const previous = view();
    if (updateClock ? !(previous.enabled && previous.reason === "clock") : !previous.canStart) return false;
    changing = true;
    checking = null;
    version++;
    notify();
    let accepted = false;
    try {
      const server = await host.background?.refresh(true);
      if (!current() || !server?.known || server.enabled || server.pendingStop || server.changing) return false;
      // Reading the previously saved envelope prevents a slow or failed write
      // from presenting consent for a different, older Keychain selection.
      const line = await readLine();
      if (!current() || line?.credential !== credential || line.provider !== provider || line.model !== model ||
          line.expiresAt !== credentialExpiresAt || line.retention !== credentialRetention) return false;
      accepted = await send({ enabled: true, quiet }) === true;
      if (accepted && same(who, id) && !current()) {
        await stop();
        return false;
      }
    } catch {
      return false;
    } finally {
      if (same(who, id)) {
        changing = false;
        await refresh();
      }
    }
    return same(who, id) && accepted && !!last?.enabled && !last.pending;
  }

  // A clock update may pause a permit, never create or extend one. Confirming
  // a different clock is a separate native action available on the line page.
  function preferences() {
    const who = scope(), id = generation;
    if (!who || !state.writerOwned || !state.storageAvailable) return;
    const quiet = clock(), key = JSON.stringify([who, quiet, writing()]);
    if (key === lastQuiet) return;
    lastQuiet = key;
    if (!writing()) {
      if (last?.enabled || changing) void stop();
      return;
    }
    // No reordering across preference changes. Native receives each change
    // immediately and pauses before any asynchronous clock acknowledgement.
    void send({ quiet }).then(ok => {
      if (!same(who, id) || lastQuiet !== key) return;
      if (ok !== true) lastQuiet = "";
      void refresh();
    });
  }

  function wake() {
    if (!scope() || !host.foreground()) return;
    void refresh().then(info => {
      if (info.enabled && !info.changing) preferences();
    });
  }
  function lineChanged() {
    version++;
    checking = last = null;
    lastQuiet = "";
    notify();
    wake();
  }
  const off = [host.on("line-changed", lineChanged), host.on("account-changed", wake),
    host.on("phone-visibility", wake), host.on("native-notifications-changed", wake),
    host.on("quiet-hours-changed", preferences),
    host.on("preferences-changed", () => { if (last?.enabled || changing) preferences(); }),
    host.on("account-letters-changed", notify)];
  const api = Object.freeze({ view, refresh, enable, stop, supports });
  host.deviceLetters = api;
  wake();
  return () => {
    alive = false;
    generation++;
    version++;
    for (const unsubscribe of off) unsubscribe?.();
    if (host.deviceLetters === api) delete host.deviceLetters;
  };
}
