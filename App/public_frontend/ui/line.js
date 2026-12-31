// 接通线路背后的请求：换凭证、拿型号、断开。界面在 connect.js 和 pages.js。
import { ask, h, sheet, toast } from "/ui/dom.js";
import { humanToken } from "/ui/turnstile.js";
import { revokeBeforeIssue, revokeCredential } from "/modules/credential-retention.js";

export const NAMES = { deepseek: "DeepSeek", dashscope: "阿里云百炼", zhipu: "智谱", moonshot: "Kimi", openai: "OpenAI", anthropic: "Claude", gemini: "Gemini", xai: "Grok", relay: "中转站", codex_subscription: "Codex 订阅" };
export const FIRST = ["deepseek", "dashscope", "zhipu", "moonshot"];
export const KEEP = [["tab", "只这一次"], ["2h", "2 小时"], ["24h", "1 天"], ["3d", "3 天"], ["7d", "7 天"], ["30d", "30 天"]];
export const initialTerm = (policy, signedIn) => signedIn && policy?.options.includes("30d") ? "30d" : policy?.options.includes("7d") ? "7d" : "tab";
export const providerName = (host, id) => NAMES[id] || host.state.config?.providers?.find(item => item.provider_id === id)?.display_name || id;

// Reuse a valid account handle. Never request the original key, renew its
// lifetime, or turn a document acknowledgement into a paid grant.
const hostingVersion = "2026-12-30";
const reviewing = new WeakSet();
export function needsHostingReview(host) {
  const { account, credential, model } = host.state;
  return !!(account?.signed_in && credential?.startsWith(host.constants.ACCOUNT_LINE) &&
    (account.accepted?.key_hosting === false || account.line?.model === "" && model));
}

export async function reviewHosting(host, visible) {
  if (reviewing.has(host) || !needsHostingReview(host) || !visible()) return;
  const { state } = host, { credential, provider, model, account } = state;
  const { session_id: session, line } = account;
  const matches = item => item?.credential === credential && item.provider === provider &&
    item.expires_ms === line?.expires_ms && item.expires_ms > Date.now();
  const current = () => state.account?.session_id === session && state.credential === credential &&
    state.provider === provider && state.model === model && matches(state.account.line) &&
    state.account.line.model === line.model && state.account.documents?.key_hosting === hostingVersion;
  reviewing.add(host);
  try {
    if (!session || !current() || !model || line.model && line.model !== model) {
      await host.loadAccount();
      toast("线路、型号或托管说明已更新，请核对后再确认。");
      return;
    }
    const ok = await ask({ title: "确认当前线路托管？",
      body: [h("p", {}, "当前线路　", h("bdi", {}, providerName(host, provider) + " · " + model)),
        h("p", {}, "继续使用账号里加密保存的 API Key，保留原到期时间。", !line.model && "将把当前型号保存到这条线路。"),
        h("p", {}, "请阅读", h("button.link", { onclick: () => void import("/ui/legal.js").then(m => m.openDocument("key_hosting")) },
          "《API Key 托管说明》"), "。确认托管不会调用模型。后台来信和海姆圈自动互动仍需分别确认费用。")],
      action: "同意并确认托管", cancel: "暂不确认" });
    if (!ok || !visible()) return;
    if (!current()) return toast("账号或线路已变化，请重新核对。");
    const result = await host.v2("/account/line/hosting", {
      method: "POST", cache: "no-store", redirect: "error", timeoutMs: 10000,
      headers: { "X-Snow-Record-Session": session },
      body: JSON.stringify({ credential, provider, expected_model: line.model, model,
        accepted_key_hosting: hostingVersion, confirmed: true })
    });
    if (!current()) return;
    if (result?.accepted_key_hosting !== hostingVersion || !matches(result.line) || result.line.model !== model)
      throw Error("invalid_response");
    const updated = await host.loadAccount();
    if (updated?.session_id !== session || state.credential !== credential) return;
    if (!updated.accepted?.key_hosting || !matches(updated.line) || updated.line.model !== model)
      return toast("尚未核对到确认结果，请刷新线路状态。");
    toast("托管已确认。需要使用的功能请单独开启。");
  } catch (error) {
    if (state.account?.session_id !== session || state.credential !== credential) return;
    if (["record_session_changed", "line_expired", "heim_auto_line_changed", "key_hosting_revoked"].includes(error.message))
      await host.loadAccount();
    toast(error.message === "line_expired" ? "线路已过期，请重新接通。" :
      error.message === "agreement_required" ? "托管说明已更新，请重新打开应用后阅读。" :
      "未能确认当前线路托管，请核对登录、线路和型号后重试。");
  } finally { reviewing.delete(host); }
}

// Help with an existing key inside the app. No navigation, credentials or
// dismissal of a form underneath the guide, including an unsaved relay draft.
export function lineHelp(host, id, mode = "chat") {
  const provider = providerName(host, id) || "服务商";
  const quota = mode === "quota", voice = mode === "voice";
  const guide = sheet({
    title: quota ? "检查线路额度" : "找到已有的 API Key",
    note: quota ? "已停止这次发送。小吉终端不会自动重发。" : provider,
    body: (quota ? [
      "在服务商账号里查看可用额度和所选模型的用量限制。有多个项目时，请核对这条线路使用的 Key 属于哪个项目。",
      "恢复额度后再手动重试。也可以返回对话，选择「换一条线路」。"
    ] : [
      "在" + provider + "的控制台里找到「API Key」或「密钥管理」。部分服务商只在创建时显示完整密钥，这时请使用自己保存的副本。",
      voice ? "请用已开通合成服务的北京地域 Key。返回后粘贴到「百炼 API Key」栏，选择保存时间。"
        : "把这个服务商的密钥粘贴到「API Key」栏，接通后选择聊天模型。中转站提供的 Key 需改用中转站入口。",
      "请勿把密钥发到聊天、动态或反馈里。"
    ]).map(text => h("p", {}, text)),
    foot: [h("button.btn.primary", { onclick: () => guide.close() }, quota ? "返回对话" : "返回填写")]
  });
}

export function phoneLetters(host) {
  const config = host.state.config;
  return host.phoneLetters && window.top === window && window.SnowPhone?.letterWorker !== true &&
    config?.accounts?.enabled && config.proactive_messages?.enabled && config.proactive_messages.letters?.enabled &&
    !config.offline_preview && !config.local_connected && !config.simulated_review;
}
export function localPhone(host) {
  return phoneLetters(host) && window.SnowPhone?.accountLetters === true &&
    window.SnowPhone.localLetterConsent === true;
}
export function localPhoneReady(host) {
  return localPhone(host) && host.state.config.proactive_messages.letters.local_notice_version === "phone-local-cost-1";
}
export function hostedPhone(host) {
  const feature = host.state.config?.proactive_messages?.letters?.hosted;
  return !host.background && phoneLetters(host) && window.SnowPhone?.accountLetters !== true && feature?.enabled === true && feature.notice_version === "phone-letter-cost-1" && feature.duration === "2h";
}

// Match the server recommendation rule, including older servers that may
// return an online variant as the default or sort it first.
export const mayUseSearch = name => /(?:^|[-_./:+])(?:online|web[-_]?search|search|deep[-_]?research|sonar)(?=$|[-_./:+\d])|联网|搜索/i.test(name);

/** The model list of the line in use. Nothing here is billed. */
export async function listModels(host, signal) {
  const { provider, credential } = host.state;
  const found = await host.api("/byok/models", { method: "POST", signal, timeoutMs: 30000, body: JSON.stringify({ provider, credential, request_id: host.newId() }) });
  if (credential !== host.state.credential || provider !== host.state.provider) throw Error("credential_invalid");
  const offered = found.chat_models || found.model_details?.filter(d => d.kind === "chat").map(d => d.id) || found.models || [];
  const models = offered.filter(validChatModel);
  const suggested = found.recommended_chat ?? found.default_model;
  const verified = Array.isArray(found.image_input_models) ? new Set(found.image_input_models) : new Set();
  host.state.listedModels = models;
  host.state.imageInputModels = models.filter(name => verified.has(name));
  return { ...found, models, image_input_models: host.state.imageInputModels,
    default_model: models.includes(suggested) && !mayUseSearch(suggested) ? suggested : models.find(name => !mayUseSearch(name)) || "" };
}

// Protect manual relay input and servers that predate chat_models.
export function validChatModel(name) {
  return typeof name === "string" && name.trim().length > 0 && name.length <= 400 && Array.from(name).length <= 200 && !/[\u0000-\u001f\u007f]/.test(name) &&
    !/(?:embedding|rerank|whisper|transcri|speech|realtime|audio|image|dall-e|moderation|cosyvoice|paraformer|vocoder|cogview|cogvideo|(?:^|[-_./:])(?:tts|asr|stt|voice|speaker|funasr|ocr|video|imagen|veo|sora|wanx?|flux|mt|translate|translation|math|guard(?:rail)?|computer-use|music|search|code|coder|codex|safety|deep-?research|avatar|lip-sync|i2v|t2v|t2i|i2i|robotics|vidu|ranker|moderator|livetranslate|canvas|midjourney|imagine)(?=$|[-_./:\d]|flash|turbo|plus|instruct|lite|pro))/i.test(name);
}

/** Exchange a key for a line. The key leaves this browser once, over TLS, and is not kept here. */
export async function openLine(host, { provider, key, base = "", retention = "tab", account = false, hosting = "" }, { signal, container }) {
  const { state } = host, replacing = state.credentialRetention !== "tab" && !account, policy = host.retentionPolicy();
  const keep = policy?.options.includes(retention) ? retention : "tab";
  if (!account && state.credential.startsWith(host.constants.ACCOUNT_LINE) && host.background) {
    const previous = state.credential, session = state.account?.session_id;
    signal.throwIfAborted();
    try { await host.background.set(false); } catch { throw Error("hosted_stop_failed"); }
    signal.throwIfAborted();
    if (session !== state.account?.session_id || previous !== state.credential) throw Error("record_session_changed");
  }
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
    if (Array.from(model).length > 160) throw Error("hosted_model_too_long");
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
