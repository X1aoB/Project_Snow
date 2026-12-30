import { circleEnabled } from "./circles.mjs";
import { quietHours } from "./proactive-clock.mjs";

export const AUTO_NOTICE = "heim-auto-v1";
export const autoAvailable = state => circleEnabled(state, "heim") &&
  state.config.heim_circle.auto_enabled === true && state.config.heim_circle.auto_notice_version === AUTO_NOTICE;
const whole = value => Number.isSafeInteger(value) && value >= 0;
const check = ok => { if (!ok) throw Error("invalid_response"); };
const minutes = time => Number(time.slice(0, 2)) * 60 + Number(time.slice(3));
export function clockFor(preferences, city = "", now = Date.now()) {
  const quiet = quietHours(preferences);
  const date = new Date(now);
  let offset = -date.getTimezoneOffset();
  if (quiet.timeZone !== "local") {
    try {
      const parts = new Intl.DateTimeFormat("en-GB", { timeZone: quiet.timeZone, hourCycle: "h23",
        year: "numeric", month: "numeric", day: "numeric", hour: "numeric", minute: "numeric" }).formatToParts(date);
      const read = key => Number(parts.find(part => part.type === key).value);
      const local = Date.UTC(read("year"), read("month") - 1, read("day"), read("hour"), read("minute"));
      offset = local / 60000 - Math.floor(now / 60000);
    } catch { /* Use the local day if Intl lacks the selected zone. */ }
  }
  return { city, offset, quiet_start: quiet.enabled ? minutes(quiet.start) : 0, quiet_end: quiet.enabled ? minutes(quiet.end) : 0 };
}

// Quiet hours suppress in-app prompts only. They never postpone posts, replies or billing.
export function quietNow({ server_ms, offset, quiet_start: start, quiet_end: end }) {
  const minute = ((Math.floor(server_ms / 60000) + offset) % 1440 + 1440) % 1440;
  return start > end ? minute >= start || minute < end : minute >= start && minute < end;
}

export function currentLine(host) {
  const { provider, model, credential, reasoningEffort } = host.state;
  if (!host.configured() || !credential || !provider || !model || credential === host.constants.LOCAL_DEMO_SESSION) return null;
  return { provider, model, credential, ...(provider === host.constants.SUBSCRIPTION_PROVIDER ? { reasoning_effort: reasoningEffort } : {}) };
}
export function sameLine(left, right) {
  return left === right || Boolean(left && right && left.provider === right.provider && left.credential === right.credential &&
    left.model === right.model && left.reasoning_effort === right.reasoning_effort);
}

function receipt(item) {
  check(item?.automatic === true && /^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(item.request_id) &&
    ["completed", "failed", "pending", "uncertain"].includes(item.status) && whole(item.started_ms) &&
    item.usage?.kind === "heim" && item.usage.automatic === true && /^[a-f0-9]{12}$/.test(item.character_id) &&
    !("me" in item) && !("player_id" in item));
}

export function checkAuto(path, data) {
  const day = data?.today;
  check(whole(day?.own_used) && whole(day?.own_limit) && whole(day?.player_used) && whole(day?.player_limit) &&
    !("me" in data) && !("rules" in data) && whole(data.unread));
  if (path === "usage") {
    check(Array.isArray(data.items) && (data.next_before === null || whole(data.next_before)));
    for (const item of data.items) { receipt(item); check(!("post" in item)); }
  } else {
    check(typeof data.enabled === "boolean" && typeof data.background === "boolean" && typeof data.worker_available === "boolean" &&
      typeof data.hosted === "boolean" && typeof data.provider === "string" && typeof data.model === "string" &&
      typeof data.city === "string" && Number.isInteger(data.offset) && data.offset >= -720 && data.offset <= 840 &&
      [data.quiet_start, data.quiet_end].every(n => whole(n) && n < 1440) && whole(data.server_ms) && (data.next_ms === null || whole(data.next_ms)) &&
      (data.enabled || typeof data.nonce === "string"));
    if (data.activity_seq !== undefined) check(whole(data.activity_seq));
    if (data.budgets !== undefined || data.tier !== undefined || path === "budget") {
      const levels = ["economy", "standard", "active"];
      check(levels.includes(data.tier) && typeof data.budget_nonce === "string" && !!data.budget_nonce);
      for (const tier of levels) {
        const cap = data.budgets?.[tier];
        check(cap && [cap.ordinary, cap.occasion, cap.player].every(n => whole(n) && n > 0) &&
          cap.ordinary <= cap.occasion);
      }
      const cap = data.budgets[data.tier];
      check([cap.ordinary, cap.occasion].includes(day.own_limit) && cap.player === day.player_limit);
    }
    if (data.receipt) receipt(data.receipt);
  }
  return data;
}

export function autoClient(host) {
  if (!autoAvailable(host.state)) throw Error("sign_in_required");
  const session = host.state.account.session_id;
  const abort = new AbortController();
  const current = () => !abort.signal.aborted && autoAvailable(host.state) && host.state.account.session_id === session;
  async function request(path, payload = {}) {
    if (!current()) throw Error("record_session_changed");
    check(["status", "enable", "disable", "settings", "budget", "usage", "tick"].includes(path));
    const data = await host.v2("/heim/auto/" + path, {
      method: "POST", signal: abort.signal, cache: "no-store", redirect: "error",
      headers: { "X-Snow-Record-Session": session }, body: JSON.stringify(payload),
      timeoutMs: path === "tick" ? 165000 : 20000
    });
    if (!current()) throw Error("record_session_changed");
    return checkAuto(path, data);
  }
  return { current, request, destroy: () => abort.abort() };
}
