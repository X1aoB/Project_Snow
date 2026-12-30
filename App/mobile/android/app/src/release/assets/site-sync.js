;(() => {
  // #141 and #142 predate the native sync request. Bind only those two
  // signed-pack entries. A later web release owns this protocol itself.
  if (window !== top || location.origin !== "https://snow.xiaob.dev" ||
      !["/", "/index.html"].includes(location.pathname) ||
      !["/app.178ff6c66ed461f7.js","/app.5de4ad2374527506.js"].some(path => import.meta.url === location.origin + path) ||
      !window.SnowNative?.postMessage || typeof host !== "object" || typeof host.phoneCursor !== "function" ||
      typeof phoneEnabled !== "function" || typeof phoneOwner !== "function") return;

  // Neither legacy document publishes a trusted personal invitation plan.
  // Withdraw any W04 schedule without changing the user's opt-in.
  window.dispatchEvent(new CustomEvent("snow:phone-invitation", {detail:{at:0}}));
  const sendCursor = host.phoneCursor;
  const session = () => state.account?.session_id;
  const enabled = () => !state.changingAccount && phoneEnabled() && state.storageAvailable && state.writerOwned;
  let checkpoint, task, timer, suspended = false;
  let currentOwner = phoneOwner(), currentSession = session(), staleAt = 0;
  const cursorOK = value => typeof value === "string" && /^[a-f0-9]{12}\.[0-9]{1,19}$/.test(value) &&
    BigInt(value.slice(13)) <= 9223372036854775807n;
  function publish(phase) {
    const cloud = state.cloud || {};
    const at = enabled() && currentOwner === phoneOwner() && currentSession === session() &&
      Number.isSafeInteger(cloud.at) && cloud.at > 0 && cloud.at !== staleAt ? cloud.at : 0;
    phase ||= cloud.paused ? "paused" : !enabled() ? "unavailable" : cloud.working ? "syncing" :
      cloud.problem ? "failed" : !at || cloud.pending ? "pending" : "synced";
    window.dispatchEvent(new CustomEvent("snow:phone-sync-status", {detail:{phase,at}}));
  }
  function reset() {
    clearTimeout(timer);
    checkpoint = task = null;
  }
  function valid(key) {
    return !!key && !!key.id && key.id === session() && key.owner === phoneOwner() && enabled();
  }
  host.phoneCursor = (cursor, id) => {
    if (enabled() && id === session()) {
      checkpoint = cursorOK(cursor) ? {id,owner:phoneOwner(),cursor} : null;
      staleAt = 0;
    }
    sendCursor(cursor,id);
  };
  window.addEventListener("snow:phone-sync", ({detail}) => {
    window.dispatchEvent(new CustomEvent("snow:phone-invitation", {detail:{at:0}}));
    // The original listener owns trackingRecords and posts the account scope.
    // Run after it, even on a cold document where listeners register in reverse.
    queueMicrotask(() => {
      if (detail?.tracking === true && valid(checkpoint)) sendCursor(checkpoint.cursor,checkpoint.id);
      publish();
    });
  });
  function schedule(wait) {
    clearTimeout(timer);
    if (task && !suspended && !document.hidden && navigator.onLine) timer = setTimeout(run, wait);
  }
  async function run() {
    const work = task;
    if (!valid(work) || work.running || document.hidden || suspended || !navigator.onLine) return;
    if (host.busy() || host.editingComposer?.() || document.querySelector("dialog[open], .menu")) {
      if (++work.waits <= 15) schedule(1000);
      else { task = null; publish("pending"); }
      return;
    }
    work.running = true;
    let success = false;
    try {
      const cloud = await loadOptionalModule("/ui/cloud.js");
      if (valid(work) && work === task && !document.hidden && !suspended && !host.editingComposer?.())
        success = await cloud.syncNow(host); // retains the site's CloudBook ownership/opt-in gate
    } catch {} finally {
      work.running = false;
      if (work === task) {
        if ((success && (!work.needsCursor || valid(checkpoint))) || !valid(work)) { task = null; publish(); }
        else {
          publish(navigator.onLine ? "failed" : "pending");
          if (++work.failures <= 3) schedule([5000,30000,120000][work.failures-1]);
          else task = null;
        }
      }
    }
  }
  function request(event) {
    const reason = event.detail?.reason;
    if (!event.cancelable || event.defaultPrevented || !["resume","manual","permission"].includes(reason)) return;
    event.preventDefault();
    if (!enabled()) { reset(); publish(); return; }
    if (reason === "permission" && valid(checkpoint)) { publish(); return; }
    const cloud = state.cloud || {};
    if (reason === "resume" && !task && !cloud.problem && !cloud.pending && cloud.at !== staleAt &&
        Date.now() >= cloud.at && Date.now()-cloud.at < 60000) { publish(); return; }
    if (!valid(task)) task = {id:session(),owner:phoneOwner(),waits:0,failures:0};
    if (reason === "permission") task.needsCursor = true;
    if (!task.running) {
      publish(cloud.working ? "syncing" : "pending");
      schedule(reason === "resume" ? 500 : 0);
    }
  }
  window.addEventListener("snow:phone-sync-request", request);
  window.addEventListener("snow:pause", () => { suspended = true; clearTimeout(timer); });
  window.addEventListener("snow:resume", () => { suspended = false; schedule(500); });
  window.addEventListener("online", () => schedule(500));
  document.addEventListener("visibilitychange", () => schedule(500));
  function changed() {
    // setAccount also emits for an ordinary profile refresh. Only an actual
    // scope change or lost consent invalidates a confirmed watermark.
    const owner = phoneOwner(), id = session();
    if (currentOwner !== owner || currentSession !== id || !phoneEnabled()) {
      reset();
      currentOwner = owner;
      currentSession = id;
      staleAt = state.cloud?.at || 0;
    }
    publish();
  }
  featureOn("account-changed", changed);
  featureOn("cloud-changed", changed);
})();
