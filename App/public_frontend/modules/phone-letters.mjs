// Only a foreground page may create a deadline or obtain consent. A phone alarm
// checks that exact local plan, using the existing public letter and receipt APIs.
import { createProactiveClient } from "/modules/snow-proactive-client.js";
import { MINUTE, delayMinutes, invitationTime, nextInvitation } from "/modules/proactive-clock.mjs";
import { freeToWrite, whoMightWrite, letterHistory } from "/modules/letter-choices.mjs";

const VISIT = "letters_visit_v1", PREFIX = "letter_request_v1:";
const DEVICE = "project-snow-public:phone-letter-device:v1", HORIZON = 26 * 60 * MINUTE;
const uuid = /^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/;
const valid = plan => typeof plan?.planId === "string" && uuid.test(plan.planId) &&
  Number.isSafeInteger(plan.at) && plan.at > 0;
const same = (a, b) => valid(a) && a.planId === b?.planId && a.at === b?.at;
const wire = ({ planId, at }) => ({ v: 1, planId, at });
const send = (type, detail) => window.dispatchEvent(new CustomEvent("snow:phone-letter-" + type, { detail }));
const due = plan => plan.at <= Date.now() && Date.now() - plan.at <= 15 * MINUTE;
// Scan actual instants so repeated and skipped wall-clock minutes follow
// the same clock as delivery. Never replay the missed quiet-hour request.
function nextAvailable(at, quiet) {
  if (!quiet(at)) return at;
  const limit = at + HORIZON;
  for (let next = at - at % MINUTE + MINUTE; next <= limit; next += MINUTE) {
    if (!quiet(next)) return next;
  }
  return null;
}
function trusted(cold) {
  return window.top === window && location.origin === "https://snow.xiaob.dev" &&
    !location.username && !location.password && !location.search &&
    (cold ? location.pathname === "/" && !location.hash : ["/", "/index.html"].includes(location.pathname)) &&
    (window.SnowPhone?.letterWorker === true) === cold &&
    typeof window.SnowNative?.postMessage === "function" && typeof window.SnowPhone?.letterAllowed === "function";
}
function owner(account) {
  return account?.signed_in && account.session_id && !account.account?.purge_after_ms &&
    /^[a-f0-9]{64}$/.test(account.history_scope) ? account.history_scope : "";
}
function hosted(config) {
  const feature = config?.proactive_messages?.letters?.hosted;
  return feature?.enabled === true && feature.duration === "2h" && feature.notice_version === "phone-letter-cost-1";
}
const reasons = new Set(["login", "consent", "line", "session", "quiet", "disabled", "expired", "quota", "busy", "unavailable"]);
const checkedRequest = (host, path, options) => host.v2(path, { ...options, redirect: "error" });
const get = (host, path) => checkedRequest(host, path, { method: "GET", timeoutMs: 10000, cache: "no-store" });

// Keep the model and verified relay name inside the trusted page. The
// Android scheduler only receives a one-use answer for an opaque plan.
async function askLocalCost(host, value, relay, valid) {
  const [{ h, sheet }, { providerName }] = await Promise.all([import("/ui/dom.js"), import("/ui/line.js")]);
  if (!valid()) return false;
  const name = relay ? "中转站 · " + relay : providerName(host, value.provider);
  return new Promise(resolve => {
    let agreed = false;
    const box = sheet({ title: "开启本机后台来信？", body: [
      h("p", {}, "当前线路　", h("bdi", {}, name)),
      h("p", {}, "当前型号　", h("bdi", {}, value.model)),
      h("p", {}, "即使你关掉小吉终端，少女们也可能用这条线路给你写信。服务商可能按次或用量收费。只授权主动来信，系统通知另设。"),
      h("p", {}, "本机会把与这位少女最近至多 6 条已完成的消息发给小吉终端，供写信参考。交给模型的每条正文最多 200 字。"),
      h("p", {}, "任意连续 2 小时最多尝试 3 次，角色不重复，至少相隔 30 分钟。发起后即使失败或结果不明，也占用次数。免打扰期间不发，错过不补发。省电、断网或系统后台限制可能延迟或暂停来信。"),
      h("p", {}, "许可持续到本机线路或登录失效。换线、换型号或退出后需重新确认。可随时在「手机通知与来信」关闭本机后台来信。")
    ], foot: [
      h("button.btn", { autofocus: true, onclick: () => box.close() }, "取消"),
      h("button.btn.primary", { onclick: event => {
        if (event.isTrusted && valid()) agreed = true;
        box.close();
      } }, "确认开启")
    ], onclose: () => resolve(agreed) });
  });
}

export async function installPhoneLetters(host, { cold = false, busy, run, idle, registering, prepare = async () => true, durable = () => true }) {
  if (!trusted(cold)) return;
  const { state, phoneLetters: tools } = host;
  const modern = window.SnowPhone.accountLetters === true;
  const localConsent = modern && window.SnowPhone.localLetterConsent === true;
  const read = key => host.storeGet("app_state", key);
  const quiet = at => invitationTime(state.featurePreferences, at).quiet;
  const scope = () => owner(state.account);
  const managed = () => Boolean(state.credential?.startsWith(host.constants.ACCOUNT_LINE));
  let stopped = false, wasHosted = false, lastReason = "";
  let accountEnabled = false, accountPending = tools.accountActive === true;
  const sameLine = account => account?.line?.credential === state.credential && account.line.model === state.model &&
    account.line.provider === state.provider && account.line.expires_ms === state.credentialExpiresAt;
  const identity = () => ({ scope: scope(), session: state.account?.session_id, epoch: state.historyEpoch });
  const owns = record => record.session === state.account?.session_id && record.epoch === state.historyEpoch &&
    record.scope === scope();
  const current = () => trusted(cold) && scope() && state.storageAvailable && !tools.accountActive && !accountEnabled &&
    (tools.current() || cold && modern && !state.writerOwned && !managed() && typeof tools.refreshDay === "function") &&
    !state.config?.local_connected && !state.config?.offline_preview && !state.config?.simulated_review &&
    state.credential && state.credential !== host.constants.LOCAL_DEMO_SESSION && state.credentialExpiresAt > Date.now() &&
    state.config?.providers?.some(p => p.provider_id === state.provider) &&
    state.featurePreferences?.proactivePreferences?.enabled === true && !(stopped && managed()) && durable();
  const line = () => ({ ...state.config?.proactive_messages, ready: Boolean(current() && host.configured()),
    session: state.account?.session_id, credential: state.credential, expires: state.credentialExpiresAt,
    retention: state.credentialRetention, provider: state.provider, model: state.model, reasoning_effort: tools.effort(),
    state_package: state.worldPackage });
  const matches = value => current() && value.session === state.account.session_id && value.provider === state.provider &&
    value.model === state.model && value.credential === state.credential && value.retention === state.credentialRetention &&
    value.expires === state.credentialExpiresAt && value.reasoning_effort === tools.effort();
  let armed = null, task = null, transfer = null, revision = 0, closed = false, needsReady = true;
  let confirmedChange = null, issuedHere = null, confirming = null, consentEpoch = 0;
  function recoverable(grant) {
    if (!grant?.persistent || !navigator.locks?.request || !current()) return false;
    if (managed()) return grant.managed === true && hosted(state.config) && sameLine(state.account);
    try {
      const saved = JSON.parse(host.localPreferences.getItem("project-snow-public:byok"));
      return Boolean(saved && saved.credential === state.credential && !saved.credential.startsWith(host.constants.ACCOUNT_LINE) &&
        saved.provider !== host.constants.SUBSCRIPTION_PROVIDER && saved.expiresAt === state.credentialExpiresAt &&
        saved.retention === state.credentialRetention && saved.provider === state.provider && saved.model === state.model);
    } catch { return false; }
  }
  // A random installation-local alias names this exact account, session,
  // consent and saved line. Do not pass the binding through the bridge.
  // Only the visible writer may create one. A cold worker can only match it.
  function deviceAlias(grant, create = false) {
    if (!modern || grant?.managed || !recoverable(grant)) return "";
    try {
      const saved = JSON.parse(host.localPreferences.getItem(DEVICE) || "null");
      if (saved?.binding === grant.binding && saved.until === grant.expires && uuid.test(saved.id)) return saved.id;
      if (create && !cold && state.writerOwned && host.foreground()) {
        const id = crypto.randomUUID();
        host.localPreferences.setItem(DEVICE, JSON.stringify({ id, binding: grant.binding, until: grant.expires }));
        return deviceAlias(grant);
      }
    } catch { /* A storage failure cannot turn into background permission. */ }
    return "";
  }
  const details = (plan, grant) => ({ ...plan, recoverable: recoverable(grant), expiresAt: grant.expires,
    managed: grant.managed === true });
  const announce = plan => send("plan", { ...wire(plan), recoverable: plan.recoverable, expiresAt: plan.expiresAt,
    ...(modern && plan.localGrant ? {localGrant:plan.localGrant} : {}),
    reason: plan.recoverable ? "ready" : "session" });
  function enabled(plan) {
    try { return trusted(cold) && window.SnowPhone.letterAllowed(plan.planId, plan.at) === true; }
    catch { return false; }
  }
  function allowed() {
    return task && !closed && due(task) && enabled(task) && state.writerOwned && !busy() &&
      owns(task) && task.expires > Date.now() &&
      current() && navigator.onLine && !quiet() && !quiet(task.at);
  }
  async function commit(response, record) {
    if (!task || !owns(task) ||
        !state.writerOwned || !state.storageAvailable || response.request_id !== task.planId) throw Error("history_busy");
    let observed = false;
    function received({ detail }) {
      if (detail?.type === "message" && detail.kind === "thread" && detail.id === response.message_id &&
          detail.letterPlanId === task.planId && detail.room === response.character_id && detail.sender === response.character_id) observed = true;
    }
    window.addEventListener("snow:device-event", received);
    try { await tools.commit(response, record); }
    finally { window.removeEventListener("snow:device-event", received); }
    if (!observed || !state.storageAvailable) throw Error("history_busy");
    task.delivered = true;
  }
  const client = createProactiveClient({
    phoneLetter: { cold, documentId: crypto.randomUUID(), line, allowed, account: () => state.account, managed,
      local: localConsent, localStorage: host.localPreferences,
      localAlias: () => {
        try {
          const saved = JSON.parse(host.localPreferences.getItem(DEVICE) || "null");
          return typeof saved?.id === "string" ? saved.id : "";
        } catch { return ""; }
      },
      v2: (path, options) => checkedRequest(host, path, options),
      requestId: () => task.planId, binding: () => task.binding },
    letterScope: scope, storageForRetention: kind => kind === "tab" ? host.tabPreferences : host.localPreferences,
    snapshot: () => ({ writerOwned: state.writerOwned, historyEpoch: state.historyEpoch }),
    contextCurrent: matches, preferences: () => state.featurePreferences, quiet, loadState: read,
    request(path, options) {
      task.submitted = true;
      return checkedRequest(host, path, options);
    },
    saveState: host.saveFeatureState, conversationHeaders: host.conversationHeaders, commit
  });

  function reason(at, grant) {
    if (!scope()) return "login";
    if (stopped && managed() || state.featurePreferences?.proactivePreferences?.enabled === false ||
        !state.config?.proactive_messages?.letters?.enabled) return "disabled";
    if (!state.credential) return "line";
    if (state.credentialExpiresAt <= Date.now() || armed?.expiresAt <= Date.now() ||
        grant && grant.expires <= at) return "expired";
    if (quiet() || at && quiet(at)) return "quiet";
    if (!navigator.onLine || !state.storageAvailable) return "unavailable";
    if (grant) return host.busy() ? "busy" : "unavailable";
    const hint = client.letterReason?.();
    return reasons.has(hint) ? hint : "consent";
  }
  function cancel(why, report = false) {
    revision++;
    const status = why || reason(armed?.at);
    const changed = armed || report && status !== lastReason;
    armed = null;
    if (!changed || cold || closed || needsReady || !trusted(false) || !scope() || !state.writerOwned ||
        state.changingAccount || !state.storageAvailable) return;
    lastReason = status;
    send("plan", { v: 1, planId: "", at: 0, recoverable: false, expiresAt: 0, reason: status });
  }
  async function publish(handshake = false, approval = null) {
    if (task || transfer || closed || !trusted(cold)) return;
    needsReady ||= handshake;
    // A native refresh may arrive while writing the newly approved plan.
    // Join that handshake instead of invalidating the only writer's revision.
    if (confirming && confirming !== approval) return;
    const seq = ++revision, context = identity();
    const live = () => seq === revision && !task && !closed && owns(context);
    const before = await read(VISIT);
    if (!live()) return;
    // The user's permission sheet can block the ordinary idle timer. Only
    // seed a missing, future check here. Never run a letter or touch a claim.
    const seed = !cold && confirmedChange && owns(confirmedChange) && host.foreground() &&
      navigator.onLine && state.writerOwned && !before?.phone && !before?.nextAt;
    let at = seed ? nextInvitation(before) : before?.nextAt;
    let grant = current() && (at || armed) ? await client.inspectLetter() : null;
    if (!live()) return;
    if (grant?.managed) wasHosted = true;
    if (seed && !recoverable(grant) || managed() && wasHosted && !grant?.managed) grant = null;
    const local = modern && !grant?.managed && recoverable(grant);
    const alias = local ? deviceAlias(grant, true) : "";
    if (local && !alias) grant = null;
    const scheduled = alias && Number.isSafeInteger(at) && at > Date.now() ? nextAvailable(at, quiet) : at;
    const move = scheduled !== at && !cold && host.foreground();
    if (move) at = scheduled;
    const repair = alias && cold && at <= Date.now();
    let next;
    if (grant && current() && (cold || state.writerOwned) && Number.isSafeInteger(at) &&
        (repair || at >= Date.now() - 15 * MINUTE) && at <= Date.now() + (alias ? HORIZON : 130 * MINUTE) &&
        grant.expires > at && (repair || !quiet(at) && (alias || !quiet()))) {
      const existing = before?.phone;
      const prior = grant.managed ? confirmedChange && owns(confirmedChange) :
        confirming?.approved && owns(confirming) || issuedHere && owns(issuedHere) && same(issuedHere, existing);
      if (valid(existing) && existing.at === at && existing.binding === grant.binding &&
          (!alias || existing.localGrant === alias)) next = existing;
      // Explicit consent can arrive after this page planned the same future
      // check under its initial grant. Never rebind an old document's tab
      // consent, a due alarm, or any request which might already have cost.
      else if (!cold && at > Date.now() && (!existing || host.foreground() && valid(existing) &&
          (prior && existing.at === at || alias && existing.binding === grant.binding &&
            (move || !existing.localGrant && existing.at === at)) && !await read(PREFIX + existing.planId))) {
        const latest = await read(VISIT);
        if (latest?.nextAt !== before?.nextAt || latest?.phone?.planId !== existing?.planId || !live() ||
            at <= Date.now() || !current() || !state.writerOwned) return;
        const save = async () => {
          if (seed && (!host.foreground() || !navigator.onLine || !recoverable(grant) || quiet(at) || !alias && quiet())) return;
          next = { planId: crypto.randomUUID(), at, binding: grant.binding, ...(alias ? {localGrant:alias} : {}) };
          issuedHere = { ...context, ...wire(next) };
          await host.saveFeatureState(VISIT, { ...before, nextAt: at, phone: next });
        };
        if (seed) await run(save); else await save();
        if (!next || !live()) return;
        const confirmed = await client.inspectLetter();
        if (!live()) return;
        if (confirmed?.binding !== grant.binding || !state.writerOwned || !current() || quiet(at) || !alias && quiet()) next = null;
      }
    }
    if (!live()) return;
    handshake = needsReady;
    if (handshake) tools.scope(true);
    if (next) {
      next = details(next, grant);
      confirmedChange = null;
    }
    const changed = !same(next, armed) || armed?.recoverable !== next?.recoverable || armed?.expiresAt !== next?.expiresAt;
    if (next) { armed = next; lastReason = ""; }
    if (handshake) { needsReady = false; send("ready", { v: 1 }); }
    if (!live()) return;
    if (!next) {
      // A worker, a guest, or an incomplete refresh must never erase a
      // persistent native alarm. Report a settled empty state once per scope.
      const certain = !cold && host.foreground() && tools.idle() && tools.current() &&
        (!before?.phone || grant && before.phone.binding === grant.binding);
      cancel(reason(at, grant), certain);
    }
    if (next && (changed || handshake) && !task) announce(next);
    if (next && (seed || move)) host.emit("letter-planned", { nextAt: at });
  }
  async function advance(at) {
    const live = () => !closed && task.revision === revision && owns(task) && state.writerOwned &&
      current() && (!quiet() || task.localGrant) && (enabled(task) || repairing(task));
    if (!live() || !same(task, (await read(VISIT))?.phone)) return;
    const grant = await client.inspectLetter();
    if (grant?.binding !== task.binding || !live()) return;
    if (task.localGrant) {
      if (deviceAlias(grant) !== task.localGrant) return;
      at = nextAvailable(at, quiet);
      if (!at) return;
    }
    const phone = grant.expires > at && at <= Date.now() + (task.localGrant ? HORIZON : 130 * MINUTE) && !quiet(at)
      ? { at, planId: crypto.randomUUID(), binding: grant.binding,
        ...(task.localGrant ? {localGrant:task.localGrant} : {}) } : null;
    await host.saveFeatureState(VISIT, { nextAt: at, ...(phone && { phone }) });
    if (!live() || (await client.inspectLetter())?.binding !== task.binding || !live()) return;
    if (phone && (quiet(at) || at <= Date.now())) return;
    armed = phone && details(phone, grant);
    host.emit("letter-planned", { nextAt: at });
  }
  function repairing(plan) {
    return !!plan.localGrant && window.SnowPhone?.rescheduleLetter?.(plan.planId, plan.at) === true;
  }
  async function check() {
    if (!state.writerOwned || busy()) return "busy";
    if (!due(task) && !repairing(task)) return "expired";
    if (!(enabled(task) || repairing(task)) || !navigator.onLine || !await prepare()) return "unavailable";
    if (!task.localGrant && (quiet() || quiet(task.at))) return "skipped";
    const visit = await read(VISIT);
    if (!same(task, visit?.phone) || visit.nextAt !== task.at || visit.phone.binding !== task.binding) return "expired";
    const account = await get(host, "/account");
    if (!owner(account) || owner(account) !== scope() || task.session !== account.session_id) return "unavailable";
    if (managed() && !sameLine(account)) return "unavailable";
    const grant = await client.inspectLetter();
    if (!grant || grant.binding !== task.binding || task.localGrant && deviceAlias(grant) !== task.localGrant) return "unavailable";
    task.expires = grant.expires;
    if (repairing(task) || task.localGrant && (quiet() || quiet(task.at))) {
      if (await read(PREFIX + task.planId)) return "unknown";
      await advance(Date.now() + delayMinutes(6, 12));
      return "skipped";
    }
    if (!allowed()) return "unavailable";
    const prior = await read(PREFIX + task.planId);
    let result;
    if (prior) {
      if (!["pending", "unknown"].includes(prior.status)) return "skipped";
      result = await client.recoverPhoneLetter();
    } else {
      const candidates = whoMightWrite(host);
      const schedule = candidates.length && await get(host, "/proactive/schedule");
      if (!allowed()) return "unavailable";
      const wait = schedule?.wait_seconds;
      const id = wait === 0 && Number.isSafeInteger(schedule.remaining) && schedule.remaining > 0 &&
        Array.isArray(schedule.recent) && candidates.find(actor => !schedule.recent.includes(actor) && freeToWrite(host, actor));
      if (!id) {
        await advance(Date.now() + (wait > 0 && Number.isFinite(wait) ? wait * 1000 + delayMinutes(1, 9) : delayMinutes(6, 12)));
        return "skipped";
      }
      const history = letterHistory(host, await host.dbGetThread(id));
      if (!allowed() || !same(task, (await read(VISIT))?.phone)) return "unavailable";
      result = await client.letter(id, { history, localHour: invitationTime(state.featurePreferences).hour,
        stillEligible: () => allowed() && freeToWrite(host, id) });
    }
    if (result.status === "unknown" || result.reason === "result_unknown") return "unknown";
    if (result.reason === "busy") return "busy";
    if (result.reason === "inactive") return "unavailable";
    const gap = Math.max(30, state.config.proactive_messages.letters.minimum_gap_minutes || 0);
    await advance(Date.now() + gap * MINUTE + delayMinutes(3, 23));
    return result.ok ? "delivered" : "skipped";
  }
  function request(event) {
    const plan = event.detail;
    if (!event.cancelable || !trusted(cold) || closed || transfer || plan?.v !== 1 || !same(plan, armed) ||
        Object.keys(plan).sort().join() !== "at,planId,v") return;
    event.preventDefault();
    if (task) return; // A duplicate trigger shares the one receipt.
    revision++;
    task = { ...armed, ...identity(), revision };
    void Promise.resolve().then(() => run(check)).catch(() =>
      task.delivered ? "delivered" : task.submitted ? "unknown" : "unavailable").then(status => {
      const finished = task;
      task = null;
      if (closed || !trusted(cold)) return;
      if (needsReady || !owns(finished)) { sync(); return; }
      // Android can destroy a cold WebView synchronously upon receiving the result.
      if (status !== "unknown" && armed) {
        if (!same(finished, armed)) {
          if (finished.revision === revision && current() && (enabled(finished) || repairing(finished)) &&
              (!quiet() || armed.localGrant) && !quiet(armed.at))
            announce(armed);
          else armed = null;
        }
        else if (finished.submitted) armed = null; // A failed handoff cannot reopen the paid request.
      }
      if (owns(finished) && !needsReady) send("result", { ...wire(finished), status });
    });
  }
  function forgetLocal(close = null) {
    if (!localConsent || cold) return;
    consentEpoch++;
    let result;
    try { result = client.revokeLocal(close); } catch { result = null; }
    host.localPreferences.removeItem(DEVICE);
    return result;
  }
  const closeState = value => value?.state === "revoked" || value === true ? { state: "revoked" } :
    value?.state === "mismatch" ? { state: "mismatch" } : { state: "pending" };
  async function decideLocal(on, close = null) {
    if (cold || !localConsent || !trusted(false)) return false;
    if (!on) {
      if (close) {
        const grant = await client.inspectLetter();
        const alias = deviceAlias(grant);
        if (!alias || typeof close.binding !== "string") return { state: "mismatch" };
        const bytes = new TextEncoder().encode(alias);
        const raw = await crypto.subtle.digest("SHA-256", bytes);
        const binding = [...new Uint8Array(raw)].map(byte => byte.toString(16).padStart(2, "0")).join("");
        if (binding !== close.binding) return { state: "mismatch" };
        close = { ...close, alias, model_session_id: grant.model_session_id };
      }
      let result;
      try { result = await forgetLocal(close); } catch { result = null; }
      cancel("consent", true);
      return closeState(result);
    }
    if (confirming || !host.foreground() || !state.writerOwned || managed() || !current() ||
        !state.model || !recoverable({persistent:true}) || task || transfer || !navigator.onLine ||
        state.config.proactive_messages?.letters?.local_notice_version !== "phone-local-cost-1") return false;
    const value = line(), relay = value.provider === host.constants.RELAY_PROVIDER ? state.relayHost : "";
    if (value.provider === host.constants.RELAY_PROVIDER && (!relay || new URL(state.relayBase).hostname !== relay)) return false;
    const ctx = confirming = { ...identity(), epochAtStart: consentEpoch };
    const validNow = () => !closed && !task && !transfer && ctx.epochAtStart === consentEpoch && owns(ctx) &&
      host.foreground() && navigator.onLine && state.writerOwned && matches(value) && recoverable({persistent:true}) &&
      (!relay || state.relayHost === relay);
    let success = false;
    registering?.(true);
    try {
      const challenge = await client.prepareLocal(value, validNow);
      if (!challenge || !validNow()) return false;
      if (!await askLocalCost(host, value, relay, validNow)) return { cancelled:true };
      // A foreground schedule read may overlap opening this non-billable
      // sheet. Keep new authorization and alarm writes exclusive.
      if (!validNow() || !idle() || !await client.confirmLocal(value, () => idle() && validNow(), challenge))
        return false;
      ctx.approved = true;
      confirmedChange = ctx;
      await publish(true, ctx);
      if (!validNow() || !armed?.localGrant || armed.at <= Date.now()) return false;
      const grant = await client.inspectLetter();
      if (!validNow() || !armed || armed.binding !== grant?.binding || deviceAlias(grant) !== armed.localGrant) return false;
      success = true;
      return { ...wire(armed), localGrant: armed.localGrant };
    } catch {
      // An interrupted acceptance is never a reason to try issuing it again.
      return false;
    } finally {
      confirming = null;
      registering?.(false);
      if (ctx.approved && !success && ctx.epochAtStart === consentEpoch && owns(ctx)) {
        forgetLocal();
        cancel("consent", true);
      }
      // A dropped dialog or late sync still needs a projection. Never
      // issue consent, a model request or a second alarm from that refresh.
      if (needsReady) void publish(true).catch(() => {});
    }
  }
  const retryClose = () => {
    if (localConsent && !cold && !closed && !confirming && navigator.onLine && state.writerOwned)
      void client.pendingClose();
  };
  const register = () => {
    retryClose();
    if (localConsent && !cold) window.SnowPhone.registerLocalLetter?.(decideLocal);
  };
  register();
  const sync = () => { register(); void publish(true).catch(() => {}); };
  window.addEventListener("snow:phone-letter-request", request);
  window.addEventListener("snow:phone-sync", sync);
  window.addEventListener("pagehide", event => { if (!event.persisted) closed = true; });
  if (!cold) {
    // The activity must complete the handoff before its renderer can be frozen.
    // Never ask a stopped document to make progress at the alarm deadline.
    const eligible = ctx => {
      const groups = host.groups();
      return !closed && !ctx.returned && !host.foreground() && trusted(false) && current() && owns(ctx) &&
        ctx.revision === revision && same(armed, ctx) && !task && idle() && tools.idle() && !host.busy() &&
        !state.cloud?.working && !state.summaryControllers.size && !state.selectionController &&
        !state.typingByCharacter.size && !groups?.busy && !groups?.gathering && !groups?.client.finishingMeeting &&
        !groups?.client.store.clearOperation && !document.querySelector("dialog[open]") &&
        window.SnowPhone.letterHandoff?.(ctx.planId, ctx.at) === true;
    };
    const verified = async ctx => {
      const visit = await read(VISIT), grant = await client.inspectLetter();
      return recoverable(grant) && grant.binding === ctx.binding && visit?.phone?.binding === ctx.binding &&
        same(ctx, visit.phone) && visit.nextAt === ctx.at && ctx.at >= Date.now() - 15 * MINUTE &&
        !quiet(ctx.at) && (!quiet() || ctx.localGrant) && eligible(ctx);
    };
    async function restore(ctx, signal) {
      const active = () => !closed && !signal.aborted && owns(ctx) && !state.changingAccount && state.storageAvailable;
      if (!ctx.given || !active() || state.writerOwned) return;
      // A frozen renderer can consume the entire warning interval. Keep the
      // voluntary Web Lock request queued until release or a real cancellation.
      const timer = setTimeout(() => {
        if (active() && !state.writerOwned) document.getElementById("tab-session-banner").hidden = false;
      }, 8000);
      try {
        // Refresh committed letters under the lock, before re-enabling writes.
        // Normal room selection also runs arrival recovery and must not run here.
        const refresh = async () => {
          clearTimeout(timer);
          if (!active()) throw Error("history_busy");
          const prefs = await read("ui_preferences");
          const rows = await Promise.all(state.characters.map(c => host.storeGet("threads", c.character_id)));
          if ((await read("groups_clear_pending"))?.pending || !active())
            throw Error("history_busy");
          for (const row of rows) {
            if (!row?.historyPins?.letter) continue;
            const prior = state.threads.get(row.characterId);
            if (prior?.historyPins?.letter === row.historyPins.letter) continue;
            state.threads.delete(row.characterId);
            await host.dbGetThread(row.characterId, Math.max(60, (prior?.messages.length || 0) + 8));
            if (!active()) throw Error("history_busy");
          }
          state.featurePreferences = { ...state.featurePreferences, unread: prefs?.unread || {} };
        };
        // A rejected snapshot must never grant write access. Retry one
        // transient read with a new lock, without running a chat or arrival.
        const acquire = () => tools.acquireWriter({ wait: true, signal, restore: refresh });
        if (!await acquire() && (!active() || !await acquire()) || !active()) return;
        if (state.selected && !host.groups()?.visible) host.renderTimeline();
        host.renderCharacters();
        host.renderHome();
        host.emit("inbox-visible");
      } finally { clearTimeout(timer); }
    }
    async function give(ctx) {
      if (!await verified(ctx)) return;
      const groups = host.groups();
      const draft = groups?.flushDraft();
      await host.saveDraftNow();
      if (await draft === false) return;
      const writes = () => [...tools.writes(), groups?.client.store.queue];
      const before = writes();
      await Promise.all(before);
      const db = await tools.openDB();
      if (!db || !eligible(ctx)) return;
      // A readonly transaction across every store waits for prior write transactions.
      await new Promise((resolve, reject) => {
        const tx = db.transaction([...db.objectStoreNames], "readonly");
        tx.oncomplete = resolve;
        tx.onabort = tx.onerror = reject;
      });
      if (!await verified(ctx) || !state.writerOwned || !state.writerRelease || groups !== host.groups() ||
          writes().some((write, i) => write !== before[i])) return;
      ctx.given = true;
      state.writerOwned = false;
      groups?.client.store.releaseWriter();
      state.writerRelease();
      state.writerRelease = null;
      host.updateComposerAvailability();
      await state.writerDone;
      if (!eligible(ctx)) return;
      ctx.acknowledged = true;
      send("released", wire(ctx));
    }
    function finish(ctx) {
      if (transfer !== ctx || ctx.retired) return false;
      ctx.returned = true;
      if (ctx.returning) return ctx.returning;
      const { signal } = ctx.controller = new AbortController();
      return ctx.returning = ctx.done.then(() => restore(ctx, signal)).then(() =>
        !signal.aborted && !ctx.retired && owns(ctx) && state.writerOwned, () => false).finally(() => {
        ctx.returning = ctx.controller = null;
        if (transfer === ctx && (state.writerOwned || !ctx.given || ctx.retired || !owns(ctx) || closed)) {
          transfer = null;
          if (state.writerOwned) sync();
        }
      });
    }
    window.addEventListener("snow:phone-letter-handoff", event => {
      const plan = event.detail;
      if (!event.cancelable || plan?.v !== 1 || !armed?.recoverable || !same(plan, armed) || transfer ||
          !state.writerOwned || !state.writerRelease || Object.keys(plan).sort().join() !== "at,planId,v") return;
      const ctx = { ...armed, ...identity(), revision };
      try { if (!eligible(ctx)) return; }
      catch { return; }
      event.preventDefault();
      ctx.revision = ++revision;
      transfer = ctx;
      ctx.done = give(ctx).catch(() => {});
      void ctx.done.then(() => { if (!ctx.acknowledged) finish(ctx); });
    });
    const back = tools.back = () => {
      const ctx = transfer;
      if (!ctx) return;
      if (ctx.retired) return false;
      if (ctx.controller?.signal.aborted) return ctx.returning.then(() =>
        transfer === ctx && !ctx.retired && finish(ctx));
      return finish(ctx);
    };
    const suspend = () => transfer?.controller?.abort();
    const retire = tools.retire = () => {
      const ctx = transfer;
      if (!ctx) return;
      ctx.retired = ctx.returned = true;
      suspend();
      if (!ctx.returning) transfer = null;
      return ctx.returning;
    };
    state.writerChannel?.addEventListener("message", ({ data }) => {
      if (data?.type === "take-over" && !state.writerOwned) retire();
    });
    window.addEventListener("snow:pause", suspend);
    window.addEventListener("pagehide", suspend);
    window.addEventListener("snow:phone-letter-return", event => {
      if (event.detail?.v === 1 && Object.keys(event.detail).length === 1 && trusted(false)) back();
    });
    window.addEventListener("online", retryClose);
    window.addEventListener("snow:resume", retryClose);
    window.addEventListener("snow:resume", back);
    document.addEventListener("visibilitychange", () => { if (document.hidden) suspend(); else { retryClose(); back(); } });
    const update = () => {
      if (!current()) cancel();
      if (!task) void publish().catch(() => {});
    };
    host.on("account-letters-changed", info => {
      // The host keeps a separate, conservative guard until its status GET
      // settles. An initial "disabled" projection cannot clear that guard.
      // A scope handshake also republishes the same account projection.
      // Invalidating it here would swallow the new deadline before announce().
      const enabled = info?.enabled === true, pending = tools.accountActive === true;
      if (accountEnabled === enabled && accountPending === pending) return;
      accountEnabled = enabled;
      accountPending = pending;
      if (accountEnabled) {
        forgetLocal();
        host.localPreferences.removeItem(DEVICE);
        cancel("disabled", true);
      } else update();
    });
    let session = state.account?.session_id;
    host.on("account-changed", info => {
      if (transfer && (!owns(transfer) || info?.signedIn === false)) retire();
      if (session !== state.account?.session_id) {
        forgetLocal();
        session = state.account?.session_id;
        accountEnabled = false;
        accountPending = tools.accountActive === true;
        needsReady = true; // The native scope has been reset, including the old handshake.
        lastReason = "";
        stopped = wasHosted = false;
        confirmedChange = issuedHere = null;
        cancel("session");
      }
      update();
    });
    host.on("hosted-phone-changed", info => {
      if (!hosted(state.config)) return;
      stopped = info?.enabled !== true;
      issuedHere = null;
      confirmedChange = info?.enabled === true ? identity() : null;
      if (!confirmedChange && managed()) cancel("disabled", true);
      update();
    });
    for (const name of ["line-changed", "history-changed"]) host.on(name, () => {
      if (transfer && !owns(transfer)) retire();
      confirmedChange = issuedHere = null;
      // Selecting a model finishes line setup. The ordinary consent callback
      // can now fill an empty deadline, but only after persistence is verified.
      if (modern && name === "line-changed") {
        forgetLocal();
        host.localPreferences.removeItem(DEVICE);
      }
      if (name === "line-changed" && host.foreground() && !managed() && state.credential && state.model &&
          state.credentialRetention !== "tab" && state.provider !== host.constants.SUBSCRIPTION_PROVIDER)
        confirmedChange = identity();
      cancel(name === "line-changed" ? "line" : "session", localConsent && name === "line-changed");
      update();
    });
    let policy = "";
    const preferences = () => {
      const next = JSON.stringify([state.featurePreferences?.proactivePreferences?.enabled,
        state.featurePreferences?.viewPreferences?.quietHours, tools.current()]);
      if (policy !== next) {
        policy = next;
        if (state.featurePreferences?.proactivePreferences?.enabled === false) forgetLocal();
        update();
      }
    };
    for (const name of ["preferences-changed", "world-changed"]) host.on(name, preferences);
    host.on("proactive-changed", () => { if (!armed?.managed || !current()) update(); });
    host.on("letter-planned", info => { if (!armed?.managed || armed.at !== info?.nextAt) update(); });
    host.on("quiet-hours-changed", update);
  }
  await publish(true);
}

// Never create an account alias or upgrade a database in a headless document.
async function existing(name) {
  return new Promise((resolve, reject) => {
    const open = indexedDB.open(name);
    open.onupgradeneeded = () => open.transaction.abort();
    open.onerror = () => reject(Error("storage_unavailable"));
    open.onsuccess = () => resolve(open.result);
  });
}
async function findSpace(account) {
  const registry = await existing("project-snow-public-spaces");
  try {
    const directory = await new Promise((resolve, reject) => {
      const tx = registry.transaction("spaces"), get = tx.objectStore("spaces").get("directory");
      tx.oncomplete = () => resolve(get.result);
      tx.onabort = () => reject(Error("storage_unavailable"));
    });
    const key = owner(account), name = directory.owners[key];
    const all = [directory.guest, ...Object.values(directory.owners)];
    if (!key || account.records?.owner_tag && account.records.owner_tag !== key ||
        typeof name !== "string" || name && !/^:[a-f0-9]{32}$/.test(name) || all.length !== new Set(all).size)
      throw Error("record_session_changed");
    return { owner: key, name };
  } finally { registry.close(); }
}
export async function startLetterWorker(host, { takeBootRequest, writer, database, setSpace, sessionKey }) {
  if (!trusted(true)) return;
  const { state } = host;
  state.writerReady = true;
  state.writerOwned = false;
  const config = await takeBootRequest("/config");
  if (!config.accounts?.enabled || !config.proactive_messages?.letters?.enabled) return;
  const account = await get(host, "/account");
  if (!owner(account)) return;
  const space = await findSpace(account), db = await existing(database + space.name);
  if (db.version !== 4) { db.close(); return; }
  setSpace(space, db);
  db.onversionchange = () => { db.close(); state.storageAvailable = false; };
  const read = key => host.storeGet("app_state", key);
  const saved = host.localPreferences.getItem(sessionKey);
  // A hosted line stays tab-only. Only a separate, current server grant can
  // satisfy inspectLetter() in this document. Never call setLine or save it.
  const managed = saved === null && hosted(config) && account.line?.credential?.startsWith(host.constants.ACCOUNT_LINE);
  const line = managed ? { ...account.line, expiresAt: account.line.expires_ms, retention: "tab" } : JSON.parse(saved || "null");
  if (!line?.credential || !line.model || (!managed && (!["2h", "24h", "3d", "7d", "30d"].includes(line.retention) ||
      line.credential.startsWith(host.constants.ACCOUNT_LINE))) || line.provider === host.constants.SUBSCRIPTION_PROVIDER ||
      !Number.isSafeInteger(line.expiresAt) || line.expiresAt <= Date.now()) return;
  const durable = () => saved === host.localPreferences.getItem(sessionKey);
  Object.assign(state, { config, account, credential: line.credential, credentialExpiresAt: line.expiresAt,
    credentialRetention: line.retention, model: line.model, provider: line.provider,
    characters: (await takeBootRequest("/characters")).characters });
  async function restore() {
    if (!durable() || (await read("groups_clear_pending"))?.pending) return false;
    state.featurePreferences = await read("ui_preferences") || {};
    state.worldPackage = (await read("world"))?.statePackage || "";
    state.dayContinuityPreference = (await read("preferences"))?.dayContinuityPreference === "continue_previous"
      ? "continue_previous" : "start_today";
    if (!state.storageAvailable) return false;
    if (host.phoneLetters.current()) return true;
    // A stale signed day may be inspected but never used to generate.
    // Refresh only after acquiring the writer and verifying this account.
    return !managed && window.SnowPhone.accountLetters === true && typeof host.phoneLetters.refreshDay === "function";
  }
  if (!await restore()) return;
  await installPhoneLetters(host, {
    cold: true, durable, busy: () => host.busy(),
    async prepare() {
      if (!await restore() || (await findSpace(account)).name !== space.name) return false;
      if (!host.phoneLetters.current() && (!state.writerOwned || !durable() ||
          !await host.phoneLetters.refreshDay() || !host.phoneLetters.current())) return false;
      state.threads.clear();
      await Promise.all(state.characters.map(c => host.dbGetThread(c.character_id, 1)));
      return state.storageAvailable;
    },
    run: check => !navigator.locks?.request ? "busy" : navigator.locks.request(writer, { ifAvailable: true }, async lock => {
      if (!lock) return "busy";
      state.writerOwned = true;
      try { return await check(); }
      finally { state.writerOwned = false; }
    })
  });
}
