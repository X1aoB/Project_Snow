// Publish only the next local *eligibility check*. Never schedule generation,
// infer a group deadline, pass account material or depend on cloud opt-in.
const bridged = () => window.top === window && window.SnowPhone &&
  typeof window.SnowNative?.postMessage === "function" && ["/", "/index.html"].includes(location.pathname);

export function installPhoneInvitation(host, proactive, key) {
  if (!bridged()) return;
  const { state } = host;
  let at = 0, last, revision = 0, session = state.account?.session_id;
  const owner = () => state.account?.signed_in && state.account.session_id &&
    /^[a-f0-9]{64}$/.test(state.account.history_scope) && !state.account.account?.purge_after_ms &&
    !state.changingAccount && state.writerOwned && state.storageAvailable && !state.staleProactiveWorld;
  function deadline() {
    const now = Date.now(), consent = proactive.preferences(), policy = state.config?.proactive_messages;
    return owner() && session === state.account.session_id && policy?.enabled && policy.letters?.enabled &&
      state.featurePreferences?.proactivePreferences?.enabled === true && consent.enabled &&
      consent.serverEnabled && Date.parse(consent.expiresAt) > at && state.credentialExpiresAt > at &&
      state.credential && state.credential !== host.constants.LOCAL_DEMO_SESSION && host.configured() &&
      Number.isSafeInteger(at) && at > now && at <= now + 130 * 60000 ? at : 0;
  }
  function publish(force = false) {
    if (!bridged()) return;
    const next = deadline();
    if (!force && last === next) return;
    last = next;
    window.dispatchEvent(new CustomEvent("snow:phone-invitation", { detail: { at: next } }));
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
  host.on("letter-planned", ({ nextAt }) => commit(nextAt));
  host.on("account-changed", ({ signedIn }) => {
    if (!signedIn || session !== state.account?.session_id) {
      session = signedIn ? state.account?.session_id : null;
      commit(0);
    }
    if (signedIn) void restore();
  });
  for (const type of ["line-changed", "history-changed"]) host.on(type, () => {
    commit(0);
    void restore();
  });
  for (const type of ["preferences-changed", "proactive-changed", "quiet-hours-changed", "busy-changed"])
    host.on(type, () => publish());

  // installDeviceNavigation registers first and posts phoneScope before this.
  window.addEventListener("snow:phone-sync", () => publish(true));
  window.addEventListener("pagehide", () => publish(true), { capture: true });
  window.addEventListener("pageshow", () => publish(true));
  document.addEventListener("visibilitychange", () => publish(true));
  void restore();
}
