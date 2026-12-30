// Injected by Android at document start or after the pinned fallback page
// finishes loading. The per-view challenge is supplied by Android, never
// stored in the document, a URL, a cookie, application data or an event.
(() => {
  "use strict";
  if (window !== top || location.origin !== "https://snow.xiaob.dev" ||
      location.username || location.password || !["/", "/index.html"].includes(location.pathname) ||
      !window.SnowNative?.postMessage || window.SnowLetter) return;
  const challenge = "__LETTER_CHALLENGE__";
  const worker = "__LETTER_MODE__" === "cold";
  const channel = window.SnowNative;
  const uuid = /^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/;
  const digest = /^[a-f0-9]{64}$/;
  if (!uuid.test(challenge)) return;
  if (window.SnowPhone?.pendingBridge === true && window.SnowPhone.letterWorker === worker)
    delete window.SnowPhone;
  if (window.SnowPhone) return;
  // Android intercepts the first URL only. An independent worker must not
  // follow a redirect from a permitted fetch to a different API or host.
  if (worker && typeof window.fetch === "function") {
    const fetch = window.fetch.bind(window);
    window.fetch = (input, init) => fetch(input, {...init, redirect:"error"});
  }
  let serial = 1700000000, active = null, handoff = null, decideLocal = null, consent = null;
  function post(op, args) {
    channel.postMessage(JSON.stringify({v:1, id:++serial, op, args}));
  }
  const valid = (id, at) => typeof id === "string" && uuid.test(id) && Number.isSafeInteger(at) && at > 0;
  const matches = (id, at) => !!active && id === active.planId && at === active.at;
  const clear = () => { active = null; };
  function end() { clear(); handoff = null; consent = null; }
  window.addEventListener("pagehide", end);
  if (!worker) window.addEventListener("snow:phone-letter-released", ({detail:d}) => {
    if (d?.v !== 1 || !handoff || handoff.released || d.planId !== handoff.planId || d.at !== handoff.at) return;
    handoff.released = true;
    post("phoneLetterReleased",{v:1,planId:d.planId,at:d.at});
  });
  window.addEventListener("snow:phone-letter-ready", ({detail:d}) => {
    if (d?.v === 1) post("phoneLetterReady", {v:1});
  });
  const reasons = ["ready","login","consent","line","session","quiet","disabled","expired","quota","busy","unavailable"];
  window.addEventListener("snow:phone-letter-plan", ({detail:d}) => {
    if (d?.v === 1 && (valid(d.planId, d.at) || d.planId === "" && d.at === 0))
      post("phoneLetterPlan", {v:1, planId:d.planId, at:d.at,
        ...(typeof d.localGrant === "string" && uuid.test(d.localGrant) ? {localGrant:d.localGrant} : {}),
        ...("recoverable" in d ? {recoverable:d.recoverable === true} : {}),
        ...(Number.isSafeInteger(d.expiresAt) && d.expiresAt >= 0 ? {expiresAt:d.expiresAt} : {}),
        ...("reason" in d ? {reason:reasons.includes(d.reason) ? d.reason : "unavailable"} : {})});
  });
  const statuses = ["delivered","skipped","busy","expired","unavailable","unknown"];
  window.addEventListener("snow:phone-letter-result", ({detail:d}) => {
    if (d?.v !== 1 || !matches(d.planId, d.at) || !statuses.includes(d.status)) return;
    clear();
    post("phoneLetterResult", {v:1, planId:d.planId, at:d.at, status:d.status});
  });
  window.addEventListener("snow:device-event", ({detail:d}) => {
    if (d?.type === "account") {
      end();
      if (worker) post("phoneReset", {});
    }
    if (!worker || !active || d?.type !== "message" || d.kind !== "thread") return;
    const {kind,room,sender,id,at,bubbles,muted} = d;
    post("phoneMessage", {kind,room,sender,id,at,reading:false,muted:muted === true,
      ...("letterPlanId" in d ? {letterPlanId:typeof d.letterPlanId === "string" ? d.letterPlanId : ""} : {}),
      bubbles:Number.isInteger(bubbles) && bubbles >= 1 && bubbles <= 8 ? bubbles : 1});
  });
  const api = Object.freeze({
    letterWorker:worker,
    accountLetters:true,
    localLetterConsent:true,
    ...(!worker ? {
      registerLocalLetter(handler) {
        if (!decideLocal && typeof handler === "function") decideLocal = handler;
      },
      confirmLocalLetter(key, nonce) {
        if (challenge !== key || !decideLocal || active || handoff || consent || !uuid.test(nonce) ||
            document.hidden || location.search) return false;
        consent = nonce;
        const finish = value => {
          if (consent !== nonce) return;
          consent = null;
          const ok = !document.hidden && valid(value?.planId, value?.at) && uuid.test(value.localGrant);
          post("phoneLetterConsent", ok
            ? {v:1,nonce,status:"approved",planId:value.planId,at:value.at,localGrant:value.localGrant}
            : {v:1,nonce,status:value?.cancelled ? "cancelled" : "unavailable"});
        };
        Promise.resolve(decideLocal(true)).then(finish, () => finish(false));
        return true;
      },
      forgetLocalLetter(key, scope, binding, op) {
        if (challenge !== key) return false;
        const extended = arguments.length === 4;
        if (extended && (!digest.test(scope) || !digest.test(binding) || !uuid.test(op))) return false;
        consent = null;
        if (!extended) {
          if (decideLocal) void decideLocal(false);
          return true;
        }
        const state = value => value?.state === "revoked" || value === true ? "revoked" :
          value?.state === "mismatch" ? "mismatch" : "pending";
        const report = value => {
          const current = state(value);
          const detail = Object.freeze({v:1,scope,binding,op,state:current});
          window.dispatchEvent(new CustomEvent("snow:phone-letter-close-state", {detail}));
          post("phoneLetterCloseAck", detail);
        };
        window.dispatchEvent(new CustomEvent("snow:phone-letter-close-state", {
          detail:Object.freeze({v:1,scope,binding,op,state:"pending"})
        }));
        if (!decideLocal) { report(false); return true; }
        const request = Object.freeze({scope,binding,op});
        Promise.resolve().then(() => decideLocal(false, request)).then(report, () => report(false));
        return true;
      },
      letterHandoff(planId,at) {
        return !!handoff && !handoff.released && handoff.planId === planId && handoff.at === at;
      },
      handoffLetter(key,planId,at) {
        if (challenge !== key || active || handoff || !valid(planId,at)) return false;
        handoff = {planId,at,released:false};
        const detail = Object.freeze({v:1,planId,at});
        const accepted = !window.dispatchEvent(new CustomEvent("snow:phone-letter-handoff",{cancelable:true,detail}));
        if (!accepted) handoff = null;
        return accepted;
      },
      returnLetter(key) {
        if (challenge !== key || !handoff) return;
        handoff = null;
        window.dispatchEvent(new CustomEvent("snow:phone-letter-return",{detail:Object.freeze({v:1})}));
      }
    } : {}),
    letterAllowed(id,at) { return matches(id,at) && !active.repair && Date.now() <= active.until; },
    rescheduleLetter(id,at) { return matches(id,at) && active.repair && Date.now() <= active.until; },
    checkLetter(key, planId, at, until, repair = false) {
      // A WebView can deliver an entire evaluation after Android timed out.
      // Its original deadline must never become a new 240-second grant.
      const now = Date.now();
      if (challenge !== key || active || handoff || !valid(planId,at) || at > now || typeof repair !== "boolean" ||
          !repair && now - at > 900000 ||
          !Number.isSafeInteger(until) || until <= now || until - now > 240000) return false;
      active = {planId,at,until,repair};
      const detail = Object.freeze({v:1,planId,at});
      const accepted = !window.dispatchEvent(new CustomEvent("snow:phone-letter-request", {cancelable:true,detail}));
      if (!accepted) clear();
      return accepted;
    },
    cancelLetter(key, planId, at) { if (challenge === key && matches(planId,at)) clear(); }
  });
  Object.defineProperty(window, worker ? "SnowPhone" : "SnowLetter", {value:api});
})();
