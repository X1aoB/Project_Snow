// The permission is owned by the current server session. No browser storage,
// no conversion of a tab grant, and no credentials in the plan or events.
import { speechHeaders } from "/modules/proactive-clock.mjs";

const PATH = "/letters/hosted", NOTICE = "phone-letter-cost-1", TWO_HOURS = 7200000;
const text = value => typeof value === "string" && value.length > 0;
const headers = session => ({ "X-Snow-Record-Session": session, "X-Snow-Phone-Letters": "1" });

export function offered(letters, cold = false) {
  const feature = letters?.hosted;
  return letters?.enabled === true && feature?.enabled === true && feature.notice_version === NOTICE && feature.duration === "2h" &&
    typeof window !== "undefined" && window.top === window && location.origin === "https://snow.xiaob.dev" &&
    !location.username && !location.password && !location.search &&
    (cold ? location.pathname === "/" && !location.hash : ["/", "/index.html"].includes(location.pathname)) &&
    (window.SnowPhone?.letterWorker === true) === cold &&
    typeof window.SnowNative?.postMessage === "function" && typeof window.SnowPhone?.letterAllowed === "function";
}

function matches(account, line) {
  const current = account?.line;
  return account?.signed_in === true && !account.account?.purge_after_ms && text(account.session_id) &&
    account.session_id === line.session && current?.credential?.startsWith("acct1.") && current.credential === line.credential &&
    current.provider === line.provider && text(current.model) && current.model === line.model &&
    current.expires_ms === line.expires && Number.isSafeInteger(line.expires) && line.expires > Date.now() &&
    line.retention === "tab" && !line.reasoning_effort;
}

function request(v2, session, preferences, body, path = PATH) {
  const quiet = speechHeaders(preferences);
  if (path === PATH && !quiet["X-Snow-Time-Zone"]) throw Error("time_zone");
  return v2(path, { headers: { ...headers(session), ...quiet }, cache: "no-store", timeoutMs: 8000, redirect: "error",
    ...(body ? { method: "POST", body: JSON.stringify(body) } : { method: "GET" }) });
}

function validate(grant, line) {
  if (grant?.enabled === false) return null;
  if (grant?.enabled !== true || grant.provider !== line.provider || grant.model !== line.model || grant.reasoning_effort !== null ||
      !Number.isSafeInteger(grant.expires_ms) || grant.expires_ms > line.expires || grant.expires_ms > Date.now() + TWO_HOURS ||
      !/^[a-f0-9]{64}$/.test(grant.binding) || !/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(grant.model_session_id) ||
      !text(grant.consent_token)) throw Error("invalid_response");
  if (grant.expires_ms <= Date.now()) throw Error("expired");
  return grant;
}

/** Resolve an existing grant, never issue one. The worker rechecks this before dispatch. */
export async function resolveGrant(phone, line, preferences) {
  const current = () => offered(line.letters, phone.cold) && phone.managed() && matches(phone.account(), line);
  if (!current()) return null;
  const grant = validate(await request(phone.v2, line.session, preferences), line);
  if (!grant || !current()) return null;
  return { ...line, managed: true, binding: grant.binding, permitExpires: grant.expires_ms,
    model_session_id: grant.model_session_id, permit: { consent_token: grant.consent_token }, headers: headers(line.session) };
}

function active(host) {
  const { state } = host;
  return host.phoneLetters && offered(state.config?.proactive_messages?.letters) && host.foreground() &&
    state.account?.signed_in && text(state.account.session_id) && !state.changingAccount;
}

// An explicit stop remains available if the line or chat preference is no
// longer usable. The server invalidates outstanding confirmation challenges.
export async function stopHosted(host) {
  if (!active(host)) throw Error("record_session_changed");
  const session = host.state.account.session_id;
  const result = await request(host.v2, session, host.state.featurePreferences, {}, PATH + "/revoke");
  if (result.enabled !== false || session !== host.state.account?.session_id) throw Error("invalid_response");
  host.emit("hosted-phone-changed", { enabled: false });
}

/** The first read is display-only. Only an explicit button click supplies
 * confirmCost. Fetch a fresh challenge and recheck the same foreground session
 * after the confirmation sheet. Never retry a failed or ambiguous grant. */
export async function hostedStatus(host, confirmCost) {
  const { state } = host;
  const line = { session: state.account?.session_id, provider: state.provider, model: state.model,
    credential: state.credential, expires: state.credentialExpiresAt, retention: state.credentialRetention };
  const quiet = JSON.stringify(speechHeaders(state.featurePreferences));
  const current = () => active(host) && state.credential === line.credential && state.model === line.model &&
    state.provider === line.provider && state.credentialExpiresAt === line.expires && matches(state.account, line) &&
    quiet === JSON.stringify(speechHeaders(state.featurePreferences));
  const allowed = () => current() && state.writerOwned && state.storageAvailable &&
    state.featurePreferences?.proactivePreferences?.enabled === true;
  if (!current()) throw Error("record_session_changed");
  const response = await request(host.v2, line.session, state.featurePreferences);
  if (!current()) throw Error("record_session_changed");
  const grant = validate(response, line);
  if (grant) return { expires: grant.expires_ms };
  if (!text(response.nonce)) return { reason: "ineligible" };
  if (!allowed()) return { reason: "disabled" };
  if (!confirmCost || !await confirmCost()) return { expires: 0 };
  if (!allowed()) throw Error("record_session_changed");
  const result = await request(host.v2, line.session, state.featurePreferences, {
    provider: line.provider, model: line.model, reasoning_effort: null, credential: line.credential,
    nonce: response.nonce, notice_version: NOTICE, accepted_cost_notice: true, duration: "2h"
  });
  const issued = validate(result, line);
  if (!issued || !current()) throw Error("invalid_response");
  host.emit("hosted-phone-changed", { enabled: true });
  return { expires: issued.expires_ms };
}
