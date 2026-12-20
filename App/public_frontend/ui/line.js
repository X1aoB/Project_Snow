// 接通线路背后的请求：换凭证、拿型号、断开。界面在 connect.js 和 pages.js。
import { humanToken } from "/ui/turnstile.js";
import { revokeBeforeIssue, revokeCredential } from "/modules/credential-retention.js";

export const NAMES = { deepseek: "DeepSeek", dashscope: "阿里云百炼", zhipu: "智谱", moonshot: "Kimi", openai: "OpenAI", anthropic: "Claude", gemini: "Gemini", xai: "Grok", relay: "中转站", codex_subscription: "Codex 订阅" };
export const FIRST = ["deepseek", "dashscope", "zhipu", "moonshot"];
export const KEEP = [["tab", "只这一次"], ["2h", "2 小时"], ["24h", "1 天"], ["3d", "3 天"], ["7d", "7 天"], ["30d", "30 天"]];
export const initialTerm = (policy, signedIn) => signedIn && policy?.options.includes("30d") ? "30d" : policy?.options.includes("7d") ? "7d" : "tab";
export const providerName = (host, id) => NAMES[id] || host.state.config?.providers?.find(item => item.provider_id === id)?.display_name || id;

export function phoneLetters(host) {
  const config = host.state.config;
  return host.phoneLetters && window.top === window && window.SnowPhone?.letterWorker !== true &&
    config?.accounts?.enabled && config.proactive_messages?.enabled && config.proactive_messages.letters?.enabled &&
    !config.offline_preview && !config.local_connected && !config.simulated_review;
}
export function hostedPhone(host) {
  const feature = host.state.config?.proactive_messages?.letters?.hosted;
  return phoneLetters(host) && feature?.enabled === true && feature.notice_version === "phone-letter-cost-1" && feature.duration === "2h";
}

/** The model list of the line in use. Nothing here is billed. */
export async function listModels(host, signal) {
  const { provider, credential } = host.state;
  const found = await host.api("/byok/models", { method: "POST", signal, timeoutMs: 30000, body: JSON.stringify({ provider, credential, request_id: host.newId() }) });
  if (credential !== host.state.credential) throw Error("credential_invalid");
  const offered = found.chat_models || found.model_details?.filter(d => d.kind === "chat").map(d => d.id) || found.models || [];
  const models = offered.filter(validChatModel);
  const suggested = found.recommended_chat ?? found.default_model;
  return { ...found, models, default_model: models.includes(suggested) ? suggested : models[0] || "" };
}

// Protect manual relay input and servers that predate chat_models.
export function validChatModel(name) {
  return typeof name === "string" && name.trim().length > 0 && name.length <= 200 && !/[\u0000-\u001f\u007f]/.test(name) &&
    !/(?:embedding|rerank|whisper|transcri|speech|realtime|audio|image|dall-e|moderation|cosyvoice|paraformer|vocoder|cogview|cogvideo|(?:^|[-_./:])(?:tts|asr|stt|voice|speaker|funasr|ocr|video|imagen|veo|sora|wanx?|flux|mt|translate|translation|math|guard(?:rail)?|computer-use|music|search|code|coder|codex|safety|deep-?research|avatar|lip-sync|i2v|t2v|t2i|i2i|robotics|vidu|ranker|moderator|livetranslate|canvas|midjourney|imagine)(?=$|[-_./:\d]|flash|turbo|plus|instruct|lite|pro))/i.test(name);
}

/** Exchange a key for a line. The key leaves this browser once, over TLS, and is not kept here. */
export async function openLine(host, { provider, key, base = "", retention = "tab", account = false, hosting = "" }, { signal, container }) {
  const { state } = host, replacing = state.credentialRetention !== "tab" && !account, policy = host.retentionPolicy();
  const keep = policy?.options.includes(retention) ? retention : "tab";
  if (!account && state.credential.startsWith(host.constants.ACCOUNT_LINE) && hostedPhone(host)) {
    const session = state.account?.session_id, previous = state.credential;
    const { stopHosted } = await import("/modules/hosted-phone.mjs");
    signal.throwIfAborted();
    if (session !== state.account?.session_id || previous !== state.credential) throw Error("record_session_changed");
    try { await stopHosted(host); }
    catch { throw Error("hosted_stop_failed"); }
    signal.throwIfAborted();
    if (session !== state.account?.session_id || previous !== state.credential) throw Error("record_session_changed");
  }
  // Revoking ends every kept credential of this visitor, so it has to happen before a new one exists.
  if (replacing) host.clearCredential();
  if (replacing || host.localPreferences.getItem("project-snow-public:byok-revoke")) await revokeBeforeIssue(host.api, host.localPreferences, keep !== "tab", replacing);
  let token = "";
  if (!state.config.turnstile_site_key || (await host.api("/byok/verification", { signal, timeoutMs: 10000, cache: "no-store" })).verification_required !== false) {
    token = await humanToken(host, container, "byok-session", signal);
  }
  signal.throwIfAborted();
  const reply = await host.api("/byok/session", { method: "POST", signal, timeoutMs: 30000, body: JSON.stringify({
    provider, api_key: key, ...(base ? { base_url: base } : {}), turnstile_token: token,
    accepted_transit_notice: true, accepted_cost_notice: true, accepted_local_history_notice: true, retention: keep,
    ...(keep === "tab" ? {} : { retention_notice_version: policy.notice_version, accepted_retention_notice: true }),
    ...(account ? { store: "account", accepted_key_hosting: hosting } : {}) }) });
  signal.throwIfAborted();
  return { credential: reply.credential, provider, expiresAt: Date.parse(reply.expires_at), retention: account ? "tab" : reply.retention === keep ? keep : "tab",
    relayBase: base, relayHost: String(reply.relay_host || "") };
}

export async function useModel(host, model) {
  if (!validChatModel(model)) throw Error("model_not_chat");
  const { state } = host;
  if (state.credential.startsWith(host.constants.ACCOUNT_LINE)) {
    const { line } = await host.v2("/account/line", { method: "POST", body: JSON.stringify({ action: "model", model }) });
    state.account = { ...state.account, line };
  }
  host.setLine({ credential: state.credential, provider: state.provider, model, expiresAt: state.credentialExpiresAt, retention: state.credentialRetention,
    relayBase: state.relayBase, relayHost: state.relayHost });
  await host.authorizeProactive();
}

/** Forget the line here and on the server. Resolves to a sentence for the visitor. */
export async function closeLine(host) {
  const { state } = host, hosted = state.credential.startsWith(host.constants.ACCOUNT_LINE), kept = state.credentialRetention !== "tab";
  if (hosted) {
    await host.v2("/account/line", { method: "POST", body: JSON.stringify({ action: "remove" }) });
    state.account = { ...state.account, line: null };
  }
  host.clearCredential();
  if (hosted) return "已断开，账号里存的 Key 也删掉了";
  return kept ? revokeCredential(host.api, host.localPreferences) : "已断开";
}
