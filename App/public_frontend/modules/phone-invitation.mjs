// Publish only the next local *eligibility check*. Never schedule generation,
// infer a group deadline, pass account material or depend on cloud opt-in.
import { invitationTime } from "./proactive-clock.mjs";

const bridged = () => window.top === window && window.SnowPhone &&
  typeof window.SnowNative?.postMessage === "function" && ["/", "/index.html"].includes(location.pathname);

export function installPhoneInvitation(host, proactive, key) {
  const { state, noticeControls } = host;
  if (!noticeControls && !bridged()) return;
  let reminder = false, permissionRead = 0;
  let at = 0, last, revision = 0, session = state.account?.session_id;
  const owner = () => state.account?.signed_in && state.account.session_id &&
    /^[a-f0-9]{64}$/.test(state.account.history_scope) && !state.account.account?.purge_after_ms &&
    !state.changingAccount && state.writerOwned && state.storageAvailable && !state.staleProactiveWorld;
  function deadline() {
    const now = Date.now(), consent = proactive.preferences(), policy = state.config?.proactive_messages;
    if (noticeControls) {
      const account = host.background?.view();
      if (!reminder || account?.enabled || account?.pendingStop || account?.changing ||
          (account && !account.known && state.account?.line && policy?.letters?.background?.enabled) ||
          !Number.isSafeInteger(at) || at <= now || at > now + 130 * 60000 ||
          invitationTime(state.featurePreferences, at).quiet) return 0;
    }
    return owner() && session === state.account.session_id && policy?.enabled && policy.letters?.enabled &&
      state.featurePreferences?.proactivePreferences?.enabled === true && consent.enabled &&
      consent.serverEnabled && Date.parse(consent.expiresAt) > at && state.credentialExpiresAt > at &&
      state.credential && state.credential !== host.constants.LOCAL_DEMO_SESSION && host.configured() &&
      Number.isSafeInteger(at) && at > now && at <= now + 130 * 60000 ? at : 0;
  }
  function publish(force = false) {
    if (!noticeControls && !bridged()) return;
    const next = deadline();
    if (!force && last === next) return;
    last = next;
    if (noticeControls) {
      if (owner() || !next && session === state.account?.session_id) void noticeControls.schedule(next);
    } else window.dispatchEvent(new CustomEvent("snow:phone-invitation", { detail: { at: next } }));
  }
  function commit(value) {
    revision++;
    at = value;
    publish();
  }
  // Restore a persisted consent locally, without prompting, renewing it,
  // drawing another deadline, or calling a provider. Ignore late reads.
  async function restore() {
    const run = ++revision;
    try {
      if (owner() && state.credential && state.selected) {
        await proactive.refresh();
        if (run !== revision || !owner()) return;
        const saved = await host.storeGet("app_state", key);
        if (run === revision) commit(saved?.nextAt);
      } else publish();
    } catch { if (run === revision) commit(0); }
  }
  async function permissions() {
    const ticket = ++permissionRead;
    const details = owner() ? await noticeControls.state() : null;
    if (ticket !== permissionRead) return;
    reminder = !!(details?.reminder && details.permission === "allowed");
    const before = last;
    if (reminder) await restore();
    if (ticket === permissionRead && before === last) publish(true);
  }
  function restart() {
    if (noticeControls) void permissions();
    else void restore();
  }
  host.on("letter-planned", ({ nextAt }) => commit(nextAt));
  host.on("account-changed", ({ signedIn }) => {
    if (!signedIn || session !== state.account?.session_id) {
      permissionRead++;
      reminder = false;
      session = signedIn ? state.account?.session_id : null;
      commit(0);
    }
    if (signedIn) restart();
  });
  for (const type of ["line-changed", "history-changed"]) host.on(type, () => {
    commit(0);
    restart();
  });
  for (const type of ["preferences-changed", "proactive-changed", "quiet-hours-changed", "busy-changed"])
    host.on(type, () => publish());

  if (noticeControls) {
    host.on("native-notifications-changed", restart);
    host.on("account-letters-changed", () => publish());
    host.on("background-clock-changed", () => publish());
    host.on("phone-visibility", () => host.foreground() ? restart() : publish());
    window.addEventListener("pageshow", restart);
    document.addEventListener("visibilitychange", () => document.hidden ? publish(true) : restart());
    restart();
    return;
  }

  // installDeviceNavigation registers first and posts phoneScope before this.
  window.addEventListener("snow:phone-sync", () => publish(true));
  window.addEventListener("pagehide", () => publish(true), { capture: true });
  window.addEventListener("pageshow", () => publish(true));
  document.addEventListener("visibilitychange", () => publish(true));
  void restore();
}
