
;(() => {
  // Appended by ResidentAssets to this exact signed module only. #141 itself
  // owns device notifications, account scope, navigation and modal handling.
  if (window !== top || location.origin !== "https://snow.xiaob.dev" ||
      !["/", "/index.html"].includes(location.pathname) ||
      import.meta.url !== location.origin + "/app.5de4ad2374527506.js" ||
      !window.SnowNative?.postMessage || typeof featureOn !== "function") return;

  // Track a committed room change, not a back press or a visibility change.
  // Repainting a room, closing the keyboard and restoring a locked screen
  // must keep the original AudioContext, track and speaking callback.
  function room() {
    if (route().view !== "chat") return null;
    if (groupsRuntime?.visible) return {
      group: groupsRuntime.selectedId, meeting: gatheringOpen()?.id || ""
    };
    return { actor: state.selected, channel: currentThread()?.channel };
  }
  let owner = room(), suspended = false, resumeVoice = false;
  let lastTurn = "", player = null;
  const retired = new Set();
  const submitting = new Map();
  const arrivals = new Map();
  // Arrival starts in the text channel, before it has a server request id.
  // The expected transition to the same person's stage is part of that trip.
  const arrive = arriveSceneAction;
  arriveSceneAction = async (...args) => {
    const actor = state.selected, trip = {left: false};
    arrivals.set(actor, trip);
    try { return await arrive(...args); }
    finally { if (arrivals.get(actor) === trip) arrivals.delete(actor); }
  };
  // submitUserBlocks awaits the local thread and continuity choice before
  // the request appears in the typing map. Reserve its normal preparedId
  // at the user gesture, with the site's own generator. Keep explicit ids
  // and all snapshot, persistence, retry and billing code on the web side.
  const submit = submitUserBlocks;
  submitUserBlocks = host.submitUserBlocks = async (blocks, options = {}) => {
    if (owner?.channel !== "in_person") return submit(blocks, options);
    const preparedId = options.preparedId || id();
    submitting.set(preparedId, owner);
    try { return await submit(blocks, {...options, preparedId}); }
    finally { submitting.delete(preparedId); }
  };
  function retire(id) {
    if (!id) return;
    retired.add(id);
    if (retired.size > 512) retired.delete(retired.values().next().value);
  }
  function updateRoom() {
    const next = room(), prior = owner;
    if (prior?.actor === next?.actor && prior?.group === next?.group &&
        prior?.meeting === next?.meeting && prior?.channel === next?.channel) return;
    owner = next;
    if (!prior) return;
    // A request can finish after leaving and even after re-entering the
    // same room. Preserve its chat result and recording, never replay it
    // automatically. All queued utterances in one round share a request id.
    retire(lastTurn);
    const trip = arrivals.get(prior.actor);
    if (trip && !(next?.actor === prior.actor && next.channel === "in_person")) trip.left = true;
    for (const [id, visit] of submitting) if (visit === prior) retire(id);
    lastTurn = "";
    if (prior.actor && prior.channel === "in_person") {
      retire(typingStateFor(prior.actor)?.requestId);
      retire(state.arrivalRequestByCharacter.get(prior.actor));
      retire(state.chatRequestByCharacter.get(prior.actor)?.requestId);
    }
    const pending = groupsRuntime?.client?.active?.record;
    if (prior.group && prior.group === pending?.groupId) retire(pending.requestId);
    resumeVoice = false;
    // leave() clears the player *synchronously*. This stops its source,
    // settles its timeline, closes its mouth and invalidates decode, wake
    // and beforeStart continuations without cancelling chat or other audio.
    window.projectSnowVoice?.leave();
  }
  for (const type of ["route-changed", "room-changed", "selected-changed", "channel-changed", "surface-changed"])
    featureOn(type, updateRoom);

  // A stale, pre-dispatch operation may only now be registering as "typing".
  // Do not let its synchronous hush() cut off a new visit's manual replay.
  const startTyping = setTypingState;
  let staleStart = false;
  setTypingState = turn => {
    if (turn.phase === "arrival" && arrivals.get(turn.characterId)?.left) retire(turn.requestId);
    staleStart = retired.has(turn.requestId);
    try { return startTyping(turn); }
    finally { staleStart = false; }
  };
  // #141 also animates lips from text when sound is unavailable. Render old
  // arrivals as history so re-entering does not give them a second mouth cue.
  const present = syncSingleSpine;
  syncSingleSpine = (actor, message, expression, live) =>
    present(actor, message, expression, retired.has(message?.requestId) ? null : live);

  // The player loads lazily. Guard only the automatic presentation paths.
  // An intentional tap on a recording after returning remains a new play.
  function connect() {
    const voice = window.projectSnowVoice;
    if (!voice || voice === player) return;
    player = voice;
    const {ready, stage, line, hush} = voice;
    voice.hush = (...args) => { if (!staleStart) return hush(...args); };
    const accepts = message => owner && !retired.has(message?.requestId);
    const solo = message => accepts(message) && owner.actor === message?.characterId &&
      owner.channel === "in_person";
    voice.ready = (message, ...args) => solo(message) ? ready(message, ...args) : Promise.resolve(false);
    voice.stage = (message, live) => {
      if (live) {
        if (!solo(message)) return null;
        lastTurn = message.requestId;
      }
      return stage(message, live);
    };
    voice.line = options => {
      if (options.live && !options.again) {
        if (!accepts(options.message) || !(owner.meeting || state.playingActivity)) return null;
        lastTurn = options.message.requestId;
      }
      return line(options);
    };
  }
  featureOn("voice-changed", connect);
  connect();

  window.addEventListener("snow:pause", () => {
    if (suspended) return;
    suspended = true;
    resumeVoice = Boolean(owner && document.querySelector(".speaking-now:not([hidden])"));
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
    if (resumeVoice && owner) window.projectSnowVoice?.prime?.();
    resumeVoice = false;
    const slot = singleSpine, before = owner;
    if (slot && before) requestAnimationFrame(() => {
      if (!document.hidden && !suspended && owner === before && singleSpine === slot) slot.syncSpeaking?.();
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
