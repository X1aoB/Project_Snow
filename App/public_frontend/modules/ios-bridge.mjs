// Only the signed iOS app installs this interface. A web page can imitate an
// event, so an arrival is only a hint to consult the authenticated inbox.
import { letterTarget, recordTarget } from "./notification-target.mjs";
import { attachLocalLetters } from "./ios-local-letters.mjs";
import { recordAlerts } from "./ios-record-notices.mjs";
import { residentPictures } from "./ios-images.mjs";
const uuid = /^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/;
const owner = /^[0-9a-f]{64}$/;
const origin = "https://snow.xiaob.dev";
const retention = new Map([["2h", 2], ["24h", 24], ["3d", 72], ["7d", 168], ["30d", 720]]);
const matches = (pattern, value) => typeof value === "string" && pattern.test(value);
const only = (obj, fields) => obj && typeof obj === "object" && !Array.isArray(obj) &&
  Object.keys(obj).every(k => fields.includes(k));
const validPath = path => typeof path === "string" && path.length <= 378 && !path.includes("..") &&
  /^\/(?:assets|media|spine-stage|wardrobe|shared\/brand)\/(?:[\w-][\w.-]*\/)*[\w-][\w.-]*\.(?:webp|png|json|atlas)$/.test(path);

function port(win) {
  try {
    const url = new URL(win.location.href);
    const bridge = win.ProjectSnowIOS;
    if (win === win.top && url.origin === origin && !url.username && !url.password &&
        !url.search && ["/", "/index.html"].includes(url.pathname) &&
        typeof win.webkit?.messageHandlers?.projectSnowIOS?.postMessage === "function" &&
        bridge?.version === 1 && typeof bridge.call === "function") return bridge;
  } catch { /* Browser, embedded frame or a document in transition. */ }
  return null;
}

// A server-sealed, explicitly retained local envelope, never a raw key,
// subscription, tab grant or account line. The native vault rechecks all fields.
function retained(line) {
  if (!only(line, ["credential", "provider", "model", "retention", "expiresAt", "relayBase", "relayHost"]) ||
      !matches(/^[a-zA-Z0-9_-]{96,8192}$/, line.credential) || line.credential.length % 4 === 1 ||
      !matches(/^[a-zA-Z0-9_-]{1,24}$/, line.provider) || line.provider === "codex_subscription" ||
      !matches(/^[^\x00-\x1f\x7f]{0,200}$/u, line.model) || !retention.has(line.retention) ||
      !Number.isSafeInteger(line.expiresAt) || line.expiresAt <= Date.now() ||
      line.expiresAt > Date.now() + retention.get(line.retention) * 3600000 + 60000) return false;
  if (line.provider !== "relay") return !line.relayBase && !line.relayHost;
  try {
    if (typeof line.relayBase !== "string" || line.relayBase.length > 255 || /[\\\x00-\x1f\x7f]/.test(line.relayBase)) return false;
    const url = new URL(line.relayBase);
    return url.protocol === "https:" && !url.username && !url.password && !url.search && !url.hash &&
      !url.port && url.hostname.replace(/\.$/, "") === line.relayHost;
  } catch { return false; }
}

export function createIOSBridge(win = globalThis.window) {
  const native = port(win);
  const available = () => !!native && native === port(win);
  let generation = 0, identity = null, signedIn = false, connected = false, recordSession = "";
  let queue = Promise.resolve(), dispose = () => {}, listening = false, lineEpoch = 0, cleared = 0;
  const seen = new Set();

  async function invoke(action, args = {}) {
    if (!available()) return null;
    try {
      const result = await native.call(action, args);
      return available() ? result : null;
    } catch { return null; }
  }

  // Serialise vault writes before an identity change. Never deliver an old
  // account's result to a new page, even if WebKit returns it after logout.
  function ordered(task) {
    const epoch = generation;
    const job = queue.then(() => epoch === generation && available() ? task() : null);
    queue = job.catch(() => null);
    return queue.then(result => epoch === generation ? result : null);
  }

  const records = recordAlerts({
    session: () => signedIn ? recordSession : "",
    send: args => ordered(() => signedIn ? invoke("records", args) : null),
    prompt: args => signedIn ? invoke("records", args) : null,
  });

  async function session(account, guest = "") {
    if (!available()) return false;
    const valid = account?.signed_in === true && !account.account?.purge_after_ms &&
      matches(owner, account.history_scope) && matches(uuid, account.session_id);
    const anonymous = (!account || account.signed_in === false) && matches(/^(?::[0-9a-f]{32})?$/, guest);
    const next = valid ? account.history_scope + ":" + account.session_id : anonymous ? "guest" + guest : null;
    if (identity === next && connected) return true;
    // Invalidate the departing installation grant before queuing a new
    // account. A same-tick A → B → A can otherwise elide the B handshake.
    if (signedIn && identity !== next && native.localLetters === true)
      void invoke("localLetters", { enabled: false });
    generation++;
    seen.clear();
    connected = signedIn = false;
    identity = next;
    recordSession = valid ? account.session_id : "";
    const body = valid ? { history_scope: account.history_scope, session_id: account.session_id }
      : anonymous ? { guest } : {};
    const epoch = generation;
    const result = await ordered(() => invoke("session", body));
    if (epoch !== generation || !next || result !== true) return false;
    connected = true;
    signedIn = valid;
    if (listening) void invoke("ready");
    return true;
  }

  function leave() {
    if (signedIn && native.localLetters === true) void invoke("localLetters", { enabled: false });
    generation++;
    connected = signedIn = false;
    identity = null;
    recordSession = "";
    seen.clear();
    return invoke("session", {});
  }

  const vault = (args, epoch) => ordered(() => connected && epoch === lineEpoch ? invoke("vault", args) : null);
  async function loadLine() {
    const epoch = lineEpoch;
    const value = await vault({ operation: "load" }, epoch);
    return epoch === lineEpoch && retained(value) ? value : null;
  }

  async function local(path, image) {
    // Wardrobe thumbnails can be absolute. Strip only the canonical prefix so
    // encoded paths, query strings and dot segments still fail the path check.
    if (image && typeof path === "string" && path.startsWith(origin + "/")) path = path.slice(origin.length);
    if (!available() || !validPath(path) || (image && !/\.(webp|png)$/.test(path))) return null;
    let timer;
    try {
      const timeout = new Promise(resolve => { timer = setTimeout(() => resolve(null), 8000); });
      const result = await Promise.race([image ? native.image(path) : native.asset(path), timeout]);
      if (!available()) return null;
      if (image) return typeof result === "string" && result.startsWith("data:image/" + path.split(".").at(-1) + ";base64,") ? result : null;
      return result instanceof Response && result.ok ? result : null;
    } catch { return null; }
    finally { clearTimeout(timer); }
  }

  // The active wardrobe may require a newer hash than the packaged one.
  // Verify both sources with the same caller-owned byte and digest limits.
  async function expression(path, verify, signal) {
    if (signal.aborted) return null;
    if (typeof path === "string" && path.startsWith(origin + "/")) path = path.slice(origin.length);
    let cancel;
    const stop = new Promise(resolve => { cancel = () => resolve(null); });
    signal.addEventListener("abort", cancel, { once: true });
    try {
      const response = await Promise.race([local(path, false), stop]);
      return response && !signal.aborted ? await verify(response) : null;
    } catch { return null; }
    finally { signal.removeEventListener("abort", cancel); }
  }

  function listen({ v2, resolve, localNotice, openRoom, inbox, pause, resume, audio, notifications, navigationGuard } = {}) {
    dispose();
    if (!available()) return () => {};
    let active = true, latest = 0;
    async function arrival(id, local = false) {
      if (!signedIn || !matches(uuid, id) || seen.has(id)) return;
      seen.add(id);
      if (seen.size > 64) seen.delete(seen.values().next().value);
      const epoch = generation, ticket = ++latest, sameView = navigationGuard?.(local);
      const current = () => active && available() && signedIn && epoch === generation && ticket === latest &&
        (!sameView || sameView());
      if (local) {
        if (!localNotice || !current()) return;
        const notice = await invoke("takeNotice", { ticket: id });
        if (current() && notice && typeof notice === "object" && !Array.isArray(notice))
          await localNotice(notice, current);
        return;
      }
      let item;
      try {
        item = resolve ? await resolve(id, current) : await v2?.("/notifications/events/" + id, {
          method: "GET", headers: { "X-Snow-Record-Session": recordSession },
          cache: "no-store", redirect: "error", timeoutMs: 8000,
        });
      } catch { /* The inbox remains usable offline. */ }
      if (!current()) return;
      if (item?.event_id === id && ["thread", "group"].includes(item.kind) && matches(/^[\w.-]{1,96}$/, item.room)) {
        await openRoom?.({ kind: item.kind, room: item.room }, current);
      } else {
        seen.delete(id);
        await inbox?.();
      }
    }
    const handle = ({ detail }) => {
      if (!active || !available() || !detail) return;
      if (detail.type === "arrival" && only(detail, ["type", "eventId"])) {
        void arrival(detail.eventId).catch(() => {});
      } else if (detail.type === "arrival" && only(detail, ["type", "ticket"])) {
        void arrival(detail.ticket, true).catch(() => {});
      } else if (detail.type === "audio" && only(detail, ["type", "state"]) &&
                 ["interrupted", "resumeAvailable", "routeLost"].includes(detail.state)) {
        audio?.(detail.state);
      } else if (detail.type === "notifications" && only(detail, ["type"])) {
        if (signedIn) notifications?.();
      } else if (detail.type === "pause" && only(detail, ["type", "handoff"])) {
        latest++;
        pause?.(matches(uuid, detail.handoff) ? detail.handoff : null);
      } else if (detail.type === "resume" && only(detail, ["type"])) resume?.();
    };
    win.addEventListener("projectsnow:ios", handle);
    listening = true;
    dispose = () => {
      if (!active) return;
      active = listening = false;
      win.removeEventListener("projectsnow:ios", handle);
    };
    void invoke("ready");
    return dispose;
  }

  return Object.freeze({
    get available() { return available(); },
    session, leave, listen,
    // Keep WKWebView-only notification routing off the critical path of all other clients.
    connectUI(host, { blocked, suspend, historyVersion, syncRecords, openDB }) {
      if (!available()) return;
      const { state } = host;
      let navigation = 0;
      const disconnect = records.attach(host);
      const detach = native.localLetters === true ? attachLocalLetters(host, {
        session: () => signedIn && available() ? recordSession : "",
        readLine: loadLine,
        send: async args => {
          const epoch = generation;
          if (!signedIn) return null;
          const value = Object.keys(args).length
            ? await invoke("localLetters", args)
            : await ordered(() => signedIn ? invoke("localLetters") : null);
          return signedIn && epoch === generation ? value : null;
        },
      }) : null;
      const off = host.on("route-changed", () => navigation++);
      const allowed = () => available() && signedIn && host.foreground() && !blocked() &&
        !state.changingAccount && state.account?.signed_in && state.account.session_id === recordSession &&
        !host.busy() && !host.editingComposer();
      const inbox = () => { if (allowed()) host.go("list", "", { replace: true }); };
      const interrupt = () => {
        const player = win.projectSnowVoice;
        if (player?.interrupt) player.interrupt();
        else player?.hush?.();
      };
      const stop = listen({
        resolve: (id, current) => letterTarget(host, id, current), inbox, notifications: () => host.emit("native-notifications-changed", {}),
        navigationGuard(local) {
          const version = local && historyVersion ? historyVersion : () => state.historyEpoch;
          const page = navigation, epoch = version(), until = Date.now() + 45000;
          return () => page === navigation && epoch === version() && allowed() &&
            (!local || Date.now() <= until && identity === state.account.history_scope + ":" + recordSession &&
              !state.account.account?.purge_after_ms);
        },
        async localNotice(notice, current) {
          const target = await recordTarget(host, notice, current,
            (cursor, ready) => records.synchronize(cursor, syncRecords, ready), openDB);
          if (!current()) return;
          if (!target) return inbox();
          if (target.kind === "group") await host.openGroup(target.room);
          else await host.openCharacter(target.room);
        },
        async openRoom({ room }, ready) {
          if (!ready()) return;
          host.emit("inbox-visible");
          if (ready()) await host.openCharacter(room);
        },
        pause(id) {
          suspend(true);
          records.handoff(id);
          interrupt();
          host.emit("phone-visibility");
        },
        resume() {
          suspend(false);
          host.emit("phone-visibility");
          host.emit("inbox-visible");
        },
        audio(status) { if (status !== "resumeAvailable") interrupt(); },
      });
      return () => { off(); detach?.(); disconnect(); stop(); };
    },
    loadLine,
    async saveLine(line) {
      if (!retained(line)) return false;
      // Do not collapse A → B → A. Even a brief change of model must reach
      // the native vault so it can invalidate a previous device grant.
      const mark = cleared, body = { operation: "save", line: { ...line } };
      lineEpoch++;
      return await ordered(() => connected && mark === cleared ? invoke("vault", body) : null) === true;
    },
    async clearLine() {
      // Dispatch synchronously before logout can unload the page. Queued
      // saves and replies from the old line are invalidated immediately.
      lineEpoch++;
      cleared++;
      return connected && await invoke("vault", { operation: "clear" }) === true;
    },
    records,
    noticeControls: Object.freeze({
      records,
      async state() {
        if (!signedIn) return null;
        const value = await ordered(() => invoke("noticeState"));
        return only(value, ["permission", "registration", "reminder"]) &&
          ["allowed", "denied", "unknown"].includes(value.permission) &&
          ["off", "pending", "ready", "failed", "revoking"].includes(value.registration) &&
          typeof value.reminder === "boolean" ? value : null;
      },
      async toggle(enabled) {
        if (!signedIn || typeof enabled !== "boolean") return false;
        const epoch = generation;
        const result = await invoke("reminder", { enabled });
        return signedIn && epoch === generation && result === true;
      },
      async schedule(at) {
        const now = Date.now();
        if (!signedIn || !Number.isSafeInteger(at) || (at !== 0 && (at <= now || at > now + 130 * 60000)))
          return false;
        return await ordered(() => invoke("reminder", { at })) === true;
      },
    }),
    async notificationState() {
      if (!signedIn) return null;
      const value = await ordered(() => invoke("notifications"));
      return only(value, ["enabled"]) && typeof value.enabled === "boolean" ? value.enabled : null;
    },
    async notifications(enabled) {
      if (!signedIn || typeof enabled !== "boolean") return false;
      const owner = generation;
      // A native permission dialog must not hold up the vault or a logout.
      const result = await invoke("notifications", { enabled });
      return owner === generation && signedIn && result === true;
    },
    async audio(active) { return typeof active === "boolean" && await invoke("audio", { active }) === true; },
    async update() { return await invoke("update") === true; },
    async saveFile(blob, name) {
      const property = Object.getOwnPropertyDescriptor(win, "ProjectSnowIOS");
      if (!available() || property?.value !== native || property.writable || property.configurable ||
          !Object.isFrozen(native) || typeof native.saveFile !== "function") return "failed";
      const revision = generation;
      const result = await native.saveFile(blob, name);
      const complete = ["saved", "cancelled"].includes(result) ||
        result === "shared" && blob.type === "image/png" && name.endsWith(".png");
      return available() && revision === generation && complete ? result : "failed";
    },
    expression,
    asset: path => local(path, false),
    image: path => local(path, true),
  });
}

export const ios = createIOSBridge();
export const pictures = ios.available && window.document?.documentElement && typeof window.MutationObserver === "function"
  ? residentPictures(window, ios) : null;
