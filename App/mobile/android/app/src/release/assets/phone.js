// Installed at document start, only on the top-level first-party app page.
(() => {
  "use strict";
  if (window !== top || location.origin !== "https://snow.xiaob.dev" ||
      !["/", "/index.html"].includes(location.pathname) || !window.SnowNative?.postMessage || window.SnowPhone) return;
  const channel = window.SnowNative;
  let photoAt = null, fullWidth = 0, fullHeight = 0;
  // FileChooserParams has no source frame. Only accept a click on the
  // attached, single-image control of this top-level page during activation.
  document.addEventListener("click", event => {
    const input = event.target;
    photoAt = null;
    if (!input?.matches?.("input[type=file]") || !input.isConnected || input.multiple ||
        input.hasAttribute("capture") || !window.navigator?.userActivation?.isActive ||
        document.hidden || suspended || !document.hasFocus()) return;
    const accepted = input.accept.toLowerCase().split(",").map(x => x.trim()).sort();
    if (accepted.join() === "image/jpeg,image/png,image/webp") photoAt = performance.now();
  }, true);
  let serial = 1600000000, started = false, suspended = false, keyboard = 0, frame = 0;
  let systemInsets = [0, 0, 0], currentTheme = "", sheet = null, lastBounds = "";
  let pending = null, connected = false, tracking = false, status = "去设置";
  const phases = Object.freeze({pending:"等待同步", syncing:"正在同步", synced:"已同步",
    paused:"本机暂停", failed:"同步未完成", unavailable:"请在账号页确认"});
  let syncPhase = "unavailable", syncAt = 0, supported = false;
  const roomOwners = new WeakMap();
  const tapKey = "__ACCOUNT_TAP__";
  const receipt = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
  const app = () => document.getElementById("chat-app");
  const send = (op, args = {}) => {
    try { channel.postMessage(JSON.stringify({ v: 1, id: ++serial, op, args })); return true; }
    catch { return false; }
  };
  const clock = () => {
    const now = new Date();
    return { at: now.getTime(), timeZone: Intl.DateTimeFormat().resolvedOptions().timeZone,
      offsetMinutes: -now.getTimezoneOffset() };
  };

  const home = () => ["", "#home"].includes(location.hash) && app()?.dataset.view === "home";
  let exitWatch, stopWatching;
  function homeState() {
    exitWatch?.disconnect();
    exitWatch = null;
    clearTimeout(stopWatching);
    send("homeState", {home:home()});
  }
  function cancelExit() { if (exitWatch) homeState(); }
  function watchHome() {
    // A dismissed layer also breaks the pair, even if it never needed back.
    exitWatch = new MutationObserver(records => {
      if (records.some(r => r.type === "attributes" || [...r.addedNodes].some(n =>
          n.matches?.(".menu,dialog[open]") || n.querySelector?.(".menu,dialog[open]")))) cancelExit();
    });
    exitWatch.observe(document.body, {subtree:true, childList:true, attributes:true, attributeFilter:["open"]});
    stopWatching = setTimeout(cancelExit, 2200);
  }

  function back() {
    if (keyboard && document.activeElement?.matches("textarea,input,[contenteditable=true]")) {
      document.activeElement.blur();
      return true;
    }
    // Only a return which both starts and ends on an unoccluded home can
    // count towards exit. The native callback owns the monotonic time window.
    const atHome = home();
    const inChat = location.hash === "#chat" && app()?.dataset.view === "chat";
    if (!window.dispatchEvent(new CustomEvent("snow:back", {cancelable:true}))) {
      if (inChat && location.hash === "#list" && app()?.dataset.view === "list")
        window.dispatchEvent(new Event("snow:phone-returned-to-list"));
      return true;
    }
    const menus = document.querySelectorAll(".menu");
    if (menus.length) {
      menus[menus.length - 1].dispatchEvent(new KeyboardEvent("keydown",
        {key:"Escape", bubbles:true, cancelable:true}));
      return true;
    }
    const dialogs = document.querySelectorAll("dialog[open]");
    const dialog = dialogs[dialogs.length - 1];
    if (dialog) {
      if (typeof dialog.requestClose === "function") dialog.requestClose();
      else if (dialog.dispatchEvent(new Event("cancel", { cancelable:true }))) dialog.close();
      return true;
    }
    if (!app()) return true;
    if (!(document.activeElement || document).dispatchEvent(new KeyboardEvent("keydown",
        {key:"Escape", code:"Escape", bubbles:true, cancelable:true}))) return true;
    if (app().classList.contains("communicator-open")) {
      document.getElementById("communicator-scrim")?.click();
      return true;
    }
    const [view, detail] = location.hash.slice(1).split("/");
    if (atHome && home()) {
      exitWatch?.disconnect();
      clearTimeout(stopWatching);
      watchHome();
      return false;
    }
    // On #142 the web handler returns from a chat to the list, then leaves
    // the root of each tab to Android. Use a business route, never browser history.
    const target = view === "chat" ? "#list" : view === "page" && detail && detail !== "me" ? "#page/me" : "#home";
    // Use the site's own popstate guard for an active call or gathering. Never walk
    // the user's history of tab selections, including historic entries from build 5.
    history.replaceState(history.state, "", target);
    window.dispatchEvent(new PopStateEvent("popstate", {state:history.state}));
    return true;
  }

  function viewport() {
    frame = 0;
    const root = document.documentElement;
    if (!started || !root) return;
    const ratio = Math.max(.5, window.devicePixelRatio || 1);
    const [top, bottom, ime] = systemInsets.map(px => Math.round(px / ratio));
    const visual = window.visualViewport;
    const gap = visual && Math.abs(visual.scale - 1) <= .05 ? Math.round(innerHeight - visual.height) : 0;
    if (fullWidth !== innerWidth || !ime && gap < 80) {
      fullWidth = innerWidth;
      fullHeight = innerHeight;
    }
    // Some OEMs resize the layout despite adjustNothing. The web layout
    // already excludes that area. Only supply what still covers the page.
    const resized = Math.max(0, fullHeight - innerHeight);
    keyboard = Math.max(0, ime - resized, gap >= 80 ? gap : 0);
    root.style.setProperty("--phone-top", top + "px");
    root.style.setProperty("--phone-bottom", bottom + "px");
    root.style.setProperty("--phone-ime", keyboard + "px");
    const covered = Math.max(0, keyboard - Math.max(0, gap));
    root.style.setProperty("--phone-tour-inset", covered + "px");
    root.style.setProperty("--phone-available", Math.max(0, innerHeight - keyboard - top) + "px");
    root.toggleAttribute("data-phone-typing", keyboard > 0 || ime > 0);
    const bounds = [top, bottom, keyboard, covered].join();
    if (bounds !== lastBounds) {
      lastBounds = bounds;
      // Overlay keyboards can move the dock without changing visualViewport.
      // Notify the site's existing layout listener once per new set of insets.
      window.dispatchEvent(new Event("resize"));
    }
    const focus = document.activeElement;
    if (keyboard && focus?.closest("dialog,.pbody") && focus.matches("input,textarea")) {
      const bounds = focus.getBoundingClientRect();
      if (bounds.bottom > innerHeight - keyboard || bounds.top < top) focus.scrollIntoView({ block:"nearest" });
    }
  }
  function layout() { if (!frame) frame = requestAnimationFrame(viewport); }

  function requestSync(reason) {
    if (!["resume","manual","permission"].includes(reason)) return false;
    const accepted = !window.dispatchEvent(new CustomEvent("snow:phone-sync-request", {
      cancelable:true, detail:Object.freeze({reason})
    }));
    if (!accepted) {
      supported = false;
      syncAt = 0;
      syncPhase = "unavailable";
      settings();
    }
    return accepted;
  }
  window.addEventListener("snow:phone-sync-status", ({detail}) => {
    if (!detail || !Object.prototype.hasOwnProperty.call(phases, detail.phase) ||
        !Number.isSafeInteger(detail.at) || detail.at < 0 || detail.at > 8640000000000000) return;
    syncPhase = detail.phase;
    syncAt = detail.at;
    supported = true;
    settings();
  });
  function syncButton(item) {
    let button = item.parentElement.querySelector("#phone-sync");
    if (!button) {
      button = document.createElement("button");
      button.type = "button";
      button.className = "grp sr door";
      button.id = "phone-sync";
      button.innerHTML = "<b></b><span aria-live='polite'></span>";
      button.addEventListener("click", event => { if (event.isTrusted) requestSync("manual"); });
      item.after(button);
    }
    const canSync = supported && !["paused","unavailable"].includes(syncPhase);
    button.disabled = !canSync || syncPhase === "syncing";
    const action = canSync ? "立即同步" : "云记录";
    const when = syncAt ? " · " + new Date(syncAt).toLocaleString("zh-CN", {
      month:"numeric",day:"numeric",hour:"2-digit",minute:"2-digit",hour12:false
    }) : "";
    const text = phases[syncPhase] + when;
    const name = button.querySelector("b"), label = button.querySelector("span");
    if (name.textContent !== action) name.textContent = action;
    if (label.textContent !== text) label.textContent = text;
  }

  function settings() {
    const root = document.getElementById("page-surface");
    const body = root?.querySelector(".pbody");
    if (!body || root.hidden || !body.querySelector("h1")) return;
    if (!["#page/me","#page","#page/view","#page/about"].includes(location.hash)) return;
    const control = body.querySelector('button[role="switch"][aria-label="系统通知"]')?.closest(".sr");
    const existing = body.querySelector("#phone-settings");
    if (existing && !control) {
      const label = existing.querySelector(".phone-status");
      if (label && label.textContent !== status) label.textContent = status;
      syncButton(existing);
      return;
    }
    existing?.remove();
    const item = document.createElement("button");
    item.type = "button";
    item.id = "phone-settings";
    item.className = "grp sr door";
    item.innerHTML = "<b>手机通知与来信</b><span><span class='phone-status'></span> <i aria-hidden='true'>›</i></span>";
    item.querySelector(".phone-status").textContent = status;
    item.addEventListener("click", event => { if (event.isTrusted) send("phoneOptions"); });
    const anchor = body.querySelector(".card") || body.querySelector("h1");
    if (control) control.replaceWith(item);
    else anchor.after(item);
    syncButton(item);
  }

  function theme() {
    const next = document.documentElement.dataset.tone;
    if (next && next !== currentTheme) { currentTheme = next; send("theme", {dark: next === "dark"}); }
  }

  function watchTour(layer) {
    const body = layer.querySelector(".tour-step");
    if (!body) return;
    const hint = () => layer.toggleAttribute("data-phone-more",
      body.scrollHeight - body.clientHeight - body.scrollTop > 1);
    let step = layer.dataset.step;
    const change = new MutationObserver(() => {
      if (step !== layer.dataset.step) {
        body.scrollTop = 0;
        step = layer.dataset.step;
      }
      hint();
    });
    change.observe(layer, {attributes:true, attributeFilter:["data-step"]});
    const size = new ResizeObserver(hint);
    size.observe(body);
    if (body.querySelector("p")) size.observe(body.querySelector("p"));
    body.addEventListener("scroll", hint, {passive:true});
    layer.addEventListener("close", () => {
      change.disconnect();
      size.disconnect();
      body.removeEventListener("scroll", hint);
    }, {once:true});
    hint();
  }

  function mount() {
    if (!app() || started) return;
    started = true;
    const root = document.documentElement;
    root.dataset.snowPhone = "android";
    sheet = document.createElement("link");
    sheet.rel = "stylesheet";
    sheet.href = "/__snow_android/13/phone.css";
    sheet.onload = () => { send("phoneLayout"); layout(); };
    document.head.append(sheet);
    new MutationObserver(records => {
      for (const record of records) for (const node of record.addedNodes) {
        if (node.matches?.("dialog.xiaoji-tour")) watchTour(node);
      }
    }).observe(document.body, {childList:true});
    const page = document.getElementById("page-surface");
    if (page) new MutationObserver(settings).observe(page, {childList:true, subtree:true});
    new MutationObserver(theme).observe(root, {attributes:true, attributeFilter:["data-tone"]});
    new MutationObserver(records => {
      if (!home() || records.some(r => r.oldValue !== "home")) homeState();
    }).observe(app(), {attributes:true, attributeOldValue:true, attributeFilter:["data-view"]});
    for (const event of ["pointerdown","focusin","click"]) document.addEventListener(event,cancelExit,true);
    window.addEventListener("popstate", homeState);
    homeState();
    window.addEventListener("resize", layout);
    window.visualViewport?.addEventListener("resize", layout);
    window.visualViewport?.addEventListener("scroll", layout, {passive:true});
    settings(); theme(); layout();
  }

  function pause() {
    photoAt = null;
    if (suspended) return;
    suspended = true;
    window.SnowMobileBridge?.pause?.();
    window.dispatchEvent(new Event("snow:pause"));
  }
  function resume() {
    mount();
    if (sheet?.sheet) send("phoneLayout");
    layout();
    if (!suspended) return;
    suspended = false;
    window.SnowMobileBridge?.resume?.();
    window.dispatchEvent(new CustomEvent("snow:resume", {detail:clock()}));
    requestSync("resume");
    deliverRoom();
  }
  // The channel never forwards a message body, a login token or a model key.
  function notifySync() {
    window.dispatchEvent(new CustomEvent("snow:phone-sync", {detail:{tracking}}));
  }
  function deliverRoom() {
    if (!pending || !connected || suspended || document.hidden || document.querySelector("dialog[open]")) return;
    const {kind, room, remote, owner, time, eventId} = pending;
    pending = null;
    const age = Date.now() - time;
    if (age < 0 || age > 45000) return;
    const detail = Object.freeze(eventId ? {kind, room, remote, eventId} : {kind, room, remote});
    roomOwners.set(detail, owner);
    window.dispatchEvent(new CustomEvent("snow:open-room", {detail}));
  }
  document.addEventListener("visibilitychange", deliverRoom);
  document.addEventListener("close", deliverRoom, true);
  window.addEventListener("snow:phone-invitation", ({detail}) => {
    if (!detail || Object.keys(detail).length !== 1 ||
        !Number.isSafeInteger(detail.at) || detail.at < 0) return;
    send("phoneInvitation", {at:detail.at});
  });
  window.addEventListener("snow:device-ready", () => {
    connected = true;
    notifySync();
    deliverRoom();
  });
  window.addEventListener("snow:device-event", ({detail:d}) => {
    if (!d || window !== top) return;
    if (d.type === "message") {
      const { kind, room, sender, name, id, at, muted, reading } = d;
      const count = Number.isInteger(d.bubbles) && d.bubbles > 0 && d.bubbles <= 8 ? {bubbles:d.bubbles} : {};
      const letter = "letterPlanId" in d ? {letterPlanId:typeof d.letterPlanId === "string" ? d.letterPlanId : ""} : {};
      send("phoneMessage", {kind, room, sender, name, id, at, ...count, ...letter, reading:reading !== false && !suspended && !document.hidden, muted:muted === true});
    } else if (d.type === "read" && !suspended && !document.hidden) {
      if (d.kind === "all" && d.room == null) send("phoneRead", {kind:"all"});
      else if ((d.kind === "thread" || d.kind === "group") &&
          typeof d.room === "string" && /^[a-zA-Z0-9_-]{1,96}$/.test(d.room))
        send("phoneRead", {kind:d.kind, room:d.room});
    } else if (d.type === "account") {
      pending = null;
      tracking = supported = false;
      syncPhase = "unavailable";
      syncAt = 0;
      send("phoneReset");
      settings();
    }
  });
  const phone = Object.freeze({
    ...window.SnowLetter,
    mount, back, pause, resume, clock, requestSync,
    consumePhoto() {
      const at = photoAt;
      photoAt = null;
      return at !== null && !suspended && !document.hidden && performance.now() - at <= 1500;
    },
    status(on,allowed,background) {
      status = !on ? "去设置" : !allowed ? "系统已拦截" : background ? "常驻已开" : "通知已开";
      settings();
    },
    insets(top,bottom,ime) { systemInsets = [top,bottom,ime]; layout(); },
    open(kind,room,owner,remote) {
      pending = {kind, room, owner, remote, eventId:null, time:Date.now()};
      deliverRoom();
    },
    // Only the native channel sees an exact read receipt. This is neither a
    // room-wide acknowledgement nor a tap and never supplies a notification.
    acknowledgeAccountLetter(owner,sessionId,room,messageId) {
      if (suspended || document.hidden || !document.hasFocus?.() || location.search ||
          typeof owner !== "string" || !/^[0-9a-f]{64}$/.test(owner) ||
          typeof sessionId !== "string" || !receipt.test(sessionId) ||
          typeof room !== "string" || !/^[a-zA-Z0-9_-]{1,96}$/.test(room) ||
          typeof messageId !== "string" || !messageId.startsWith("proactive:") || !receipt.test(messageId.slice(10)))
        return false;
      return send("phoneLetterRead", {v:1,owner,sessionId,room,messageId});
    },
    // Only native consumption of a one-use account ticket supplies this key.
    openAccount(key,room,owner,eventId) {
      if (key !== tapKey || !receipt.test(tapKey) || typeof eventId !== "string" || !receipt.test(eventId) ||
          typeof owner !== "string" || !/^[0-9a-f]{64}$/.test(owner) ||
          typeof room !== "string" || !/^[a-zA-Z0-9_-]{1,96}$/.test(room)) return;
      pending = {kind:"thread", room, owner, remote:true, eventId, time:Date.now()};
      deliverRoom();
    },
    // Older WebViews may install this script after the device-ready event.
    // The native acknowledgement of the page's own scope is a second handshake.
    scopeReady() { connected = true; deliverRoom(); },
    acceptsRoom(detail, owner) {
      if (typeof owner !== "string" || roomOwners.get(detail) !== owner) return false;
      if (detail.eventId) roomOwners.delete(detail);
      return true;
    },
    sync(enabled) { tracking = enabled === true; notifySync(); }
  });
  Object.defineProperty(window, "SnowPhone", {value:phone});
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", mount, {once:true});
  else mount();
})();
