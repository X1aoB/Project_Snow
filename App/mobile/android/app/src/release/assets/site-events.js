;(() => {
  // #142 only. Modern entries implement their own lifecycle.
  if (window !== top || location.origin !== "https://snow.xiaob.dev" ||
      !["/", "/index.html"].includes(location.pathname) ||
      import.meta.url !== location.origin + "/app.178ff6c66ed461f7.js" ||
      !window.SnowNative?.postMessage || typeof featureOn !== "function") return;

  let suspended = false;
  window.addEventListener("snow:pause", () => {
    if (suspended) return;
    suspended = true;
    snowFeatureLogic?.reading?.environment({hidden:true, paused:true});
    void saveDraftNow().catch(() => {});
    void groupsRuntime?.flushDraft?.();
  });
  function wake() {
    if (!suspended || document.hidden) return;
    suspended = false;
    snowFeatureLogic?.reading?.environment({
      hidden:false, paused:$("chat-app").dataset.channel !== "in_person" || !state.writerOwned
    });
    const slot = singleSpine, visit = chatVisit;
    if (slot && ownsChatVoice(visit)) requestAnimationFrame(() => {
      if (!document.hidden && !suspended && ownsChatVoice(visit) && singleSpine === slot) slot.syncSpeaking?.();
    });
    syncInterfaceTone();
    const time = document.getElementById("stage-time");
    if (time && time.textContent) time.textContent = " · " + PERIOD_NAMES[currentPeriod()];
  }
  window.addEventListener("snow:resume", wake);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) wake(); });

  let ready = false;
  function firstView() {
    if (ready || !state.characters.length) return;
    ready = true;
    phonePost("ready", {});
  }
  featureOn("route-changed", () => requestAnimationFrame(firstView));
  deferUntilFirstScreenSettled(firstView);
})();
