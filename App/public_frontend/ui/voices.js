// 她的声音：用你自己的阿里云百炼账号，从她的录音里抽一个声音，挑一个留下。
// 抽和删不花钱；试听和她读台词由阿里云从你的百炼账户扣费，本站不收钱。角色列表由服务端提供。
import { h, icon, sheet, toast, loadStyles, ask, loadOptionalModule } from "/ui/dom.js";
import { box, group, row, toggle, face } from "/ui/parts.js";
import { ios } from "/modules/native-ios.mjs";
import { KEEP, initialTerm, lineHelp } from "/ui/line.js";
import { humanToken } from "/ui/turnstile.js";

const { voiceReceipt } = await loadOptionalModule("/ui/voice-usage.js");
const { latestRound, readyChoices, adoptVoices } = await loadOptionalModule("/modules/voice-rounds.mjs");

const LINE = "project-snow-public:voice-line", HAND = 12;
const voiceHelp = host => h("button.link.small.get-key", { onclick: () => lineHelp(host, "dashscope", "voice") }, "在哪找百炼 Key");
const CONSOLE = "https://bailian.console.aliyun.com/cn-beijing/?tab=model#/api-key";
export const PROBLEMS = {
  voice_conflict: "另一台设备修改了音色，已刷新，请核对后再操作。", line_expired: "托管的语音线路已失效，请重新确认。",
  voice_not_cached: "这句在本机没有可回放的声音，未重新合成。",
  voice_automatic_off: "账号已关闭自动合成。需要时可在「角色声音」开启。",
  voice_receipt_unknown: "上次合成没有回执。请先在百炼核对用量，再决定是否重新合成。",
  voice_key_refused: "百炼不认这个 Key。请确认它是北京地域的 Key，并且开通了语音合成。", credential_invalid: "百炼 Key 失效了，请重新填写。", credential_expired: "百炼 Key 到期了，请重新填写。",
  voice_vendor_balance: "你的百炼账户余额不足，充值后再试。", voice_vendor_busy: "百炼那边忙，稍等再试。", voice_vendor_full: "你的百炼账号里的自定义声音满 1000 个了，先删掉一些。",
  voice_vendor_refused: "百炼没有接受这次请求。", voice_vendor_unreachable: "没有连上百炼，请稍后再试。", voice_vendor_failed: "百炼那边出了问题，请稍后再试。",
  voice_vendor_timeout: "百炼太久没有回应。如果已经合成，可能已经扣费；再试会重新合成。", voice_vendor_incomplete: "声音没有收全，请再试一次。",
  voice_output_unavailable: "当前浏览器无法播放语音。可以查看文字，或换个浏览器再听。",
  voice_unavailable: "她的声音现在用不了。", voice_not_yours: "这个声音不是在这里抽的，不能用。", line_not_hers: "这句的语音凭据无法核对，已保留文字。",
  rate_limit_exceeded: "点得太快了，歇一会儿再来。", network: "网络断了，请再试一次。", voice_key_missing: "先填一个百炼 Key。", voice_not_kept: "先在资料卡里给她抽一个声音。",
};
export const say = code => PROBLEMS[code] || "没有成功，请再试一次。";

// Check the actual player before asking a provider for chargeable bytes.
// A suspended player can still be resumed by a gesture. A missing, refused
// or incomplete one must not initiate synthesis, including on receipt.
export function audioOutput(existing) {
  if (existing && existing.state !== "closed") return existing;
  const Output = window.AudioContext || window.webkitAudioContext;
  let device;
  try { if (typeof Output === "function") device = new Output(); } catch { /* Unsupported device. */ }
  if (device && device.state !== "closed" && typeof device.resume === "function" &&
      typeof device.decodeAudioData === "function" && typeof device.createBufferSource === "function") return device;
  try { void device?.close?.().catch(() => {}); } catch { /* Incomplete Web Audio. */ }
  throw Error("voice_output_unavailable");
}

/** The server supplies the eligible roster. The private preview can also list its local test recordings. */
import { hasVoice, privateVoice } from "/ui/voice-access.js";
export const offered = hasVoice;
const AUTO = "project-snow-public:voice-auto";
const disabling = new WeakMap();
export function autoAllowed(host) {
  const me = host.state.account, choice = me?.signed_in && me.voice_auto;
  if (disabling.has(host) && disabling.get(host) === me?.session_id) return false;
  if (typeof choice?.enabled === "boolean") return choice.enabled;
  return !["off", "false", "0"].includes(host.localPreferences.getItem(AUTO));
}
const autoNotice = "单聊和群聊收到语音时直接合成，点开才播放。面对面和小聚会合成并播放新台词。只处理已选音色的角色，每次合成都消耗百炼额度。登录后，开关对本账号所有设备生效。";
const hosted = new WeakMap(), mutations = new WeakMap(), localOwner = new WeakMap();
const activeCollection = host => {
  const value = hosted.get(host);
  return value && value.session === owner(host) && value.expires_ms > Date.now() ? value : null;
};
// A saved selection can outlive the key. Keep the display projection separate
// from the exact credential/session check used for every paid operation.
const shelfOwner = host => host.state.account?.signed_in ? host.state.account.records?.owner_tag || "" : "guest";
const shelfKey = host => shelfOwner(host) && "voice_status_v1:" + shelfOwner(host);
const summaries = new WeakMap();
const hasEntry = entry => Boolean(entry?.kept || entry?.hand?.length || entry?.pending || entry?.paused);
async function readSummary(host) {
  const key = shelfKey(host);
  if (!key || !host.storeGet) return;
  const prior = summaries.get(host);
  const saved = await host.storeGet("app_state", key).catch(() => null);
  if (key === shelfKey(host) && saved && summaries.get(host) === prior) {
    summaries.set(host, saved);
    host.emit("voices-changed", {});
  }
}
function rememberSummary(host, voices) {
  const key = shelfKey(host);
  if (!key || !host.state.writerOwned || !host.saveFeatureState) return;
  const last = summaries.get(host), entries = last?.key === key ? { ...last.entries } : {};
  for (const [id, entry] of Object.entries(voices)) {
    if (hasEntry(entry)) entries[id] = entry.pending ? "待核对" : entry.kept ? "已选好" : "已有候选";
    else delete entries[id];
  }
  // No hosted handles, voice IDs, keys or recordings in this local summary.
  const next = {key, entries};
  summaries.set(host, next);
  void host.saveFeatureState(key, next).catch(() => {});
}
function archivedStatus(host, id) {
  if (hasEntry(everyone(host)[id])) return "";
  const prefs = host.state.featurePreferences || {}, ownerTag = shelfOwner(host);
  const summary = summaries.get(host);
  if (summary?.key === shelfKey(host) && summary.entries?.[id]) return summary.entries[id];
  for (const record of [prefs, ...Object.values(prefs.voiceArchives || {})]) {
    const entry = record?.voices?.[id];
    if (!hasEntry(entry) || record.voiceOwner && record.voiceOwner !== ownerTag) continue;
    // Pre-upgrade records have no reliable owner. Never make them playable
    // or reveal private identifiers when the user signs in or changes keys.
    if (!record.voiceOwner && owner(host)) return "本机有旧记录";
    return entry.pending ? "待核对" : entry.kept ? "已选好" : "已有候选";
  }
  return "";
}
function everyone(host) {
  if (privateVoice(host)) return privateVoice(host).voices;
  const remote = activeCollection(host);
  if (remote) return remote.voices;
  const prefs = host.state.featurePreferences || {};
  if (prefs.voiceOwner && prefs.voiceOwner !== shelfOwner(host)) return {};
  if (!voiceLine(host)) return {};
  if (prefs.voiceBinding && prefs.voiceBinding !== localOwner.get(host)) {
    const prior = prefs.voiceArchives?.[localOwner.get(host)];
    return prior && (!prior.voiceOwner || prior.voiceOwner === shelfOwner(host)) ? prior.voices || {} : {};
  }
  if (!prefs.voiceBinding && (owner(host) || localOwner.get(host))) return {};
  return prefs.voices || {};
}
const entryOf = (host, id) => ({ kept: "", hand: [], paused: false, pending: false, ...everyone(host)[id] });
function acceptCollection(host, value) {
  if (value) {
    hosted.set(host, {...value, session:owner(host), chat: value.linked ? current(host) : ""});
    rememberSummary(host, value.voices || {});
  }
  else hosted.delete(host);
}
const voiceHeaders = host => owner(host) ? { "X-Snow-Record-Session": owner(host) } : {};
async function hydrate(host) {
  const session = owner(host), before = hosted.get(host);
  if (!session || !host.state.account?.signed_in || standalone.has(host) || linked.has(host)) return;
  try {
    const result = await host.v2("/voices/collection", { cache:"no-store", headers:voiceHeaders(host) });
    if (session !== owner(host) || hosted.get(host) !== before || standalone.has(host) || linked.has(host)) return;
    acceptCollection(host, result.collection);
    if (before || result.collection) host.emit("voices-changed", {});
    for (const [id, entry] of Object.entries(result.collection?.voices || {})) {
      if (entry.hand.some(awaitingReview)) void watch(host, id);
    }
  } catch { /* A failed lookup cannot grant access or re-enable a prior account. */ }
}
async function collectionPost(host, body) {
  return host.v2("/voices/collection", {method:"POST", headers:voiceHeaders(host), body:JSON.stringify(body)});
}
// Serialize the short preference writes, never the vendor calls. Rebase on the latest hand.
function serialize(host, action) {
  const session = owner(host), identity = voiceLine(host)?.credential;
  const job = (mutations.get(host) || Promise.resolve()).catch(() => {}).then(async () => {
    if (session !== owner(host) || identity !== voiceLine(host)?.credential) throw Error("voice_conflict");
    return action(session);
  });
  mutations.set(host, job);
  return job;
}
async function persistLocal(host, voices, next) {
  const prefs = host.state.featurePreferences || {};
  const voiceArchives = { ...prefs.voiceArchives };
  if (prefs.voices && voices !== prefs.voices && Object.values(prefs.voices).some(hasEntry)) {
    const key = prefs.voiceBinding || "legacy";
    voiceArchives[key] = { voices:prefs.voices, voiceOwner:prefs.voiceOwner || "" };
  }
  if (localOwner.has(host)) delete voiceArchives[localOwner.get(host)];
  await host.saveUiPreferences({ voices:next, voiceBinding:localOwner.get(host) || "",
    voiceOwner:shelfOwner(host), voiceArchives }, true);
}
function save(host, id, change) {
  return serialize(host, async session => {
    const entry = typeof change === "function" ? change(entryOf(host,id)) : change;
    const remote = activeCollection(host);
    if (remote) {
      let result;
      try {
        result = await collectionPost(host, {action:"save", credential:remote.credential, revision:remote.revision, character_id:id, entry});
      } catch (err) {
        if (["voice_conflict","line_expired"].includes(err.message)) await hydrate(host);
        throw err;
      }
      if (remote !== hosted.get(host) || session !== owner(host)) throw Error("voice_conflict");
      acceptCollection(host, result.collection);
    } else {
      const voices = everyone(host);
      await persistLocal(host, voices, { ...voices, [id]:entry });
    }
    host.emit("voices-changed", {characterId:id});
    return entry;
  });
}
export const keptVoice = (host, id) => {
  const entry = entryOf(host, id);
  return offered(host, id) && !entry.paused && !entry.pending ? entry.kept : "";
};

// ---------- 百炼 Key ----------
function ownLine(host) {
  for (const storage of [host.localPreferences, host.tabPreferences]) {
    try {
      const saved = JSON.parse(storage.getItem(LINE) || "null");
      if (saved?.credential && saved.expiresAt > Date.now()) return saved;
      if (saved) storage.removeItem(LINE);
    } catch { /* Unreadable: as if there were none. */ }
  }
  return null;
}
// Only the fingerprint of an existing credential is persisted. A hosted handle never goes into storage.
const LINK = "project-snow-public:voice-use-line";
const linked = new WeakMap(), standalone = new WeakMap();
function current(host) {
  const s = host.state;
  return s.provider === "dashscope" && s.credential !== host.constants.LOCAL_DEMO_SESSION && host.configured() ? s.credential : "";
}
const owner = host => host.state.account?.session_id || "";
async function fingerprint(credential, session) {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(JSON.stringify([credential, session])));
  return Array.from(new Uint8Array(digest), n => n.toString(16).padStart(2, "0")).join("");
}
function unlink(host) {
  tried.clear();
  stopTrying();
  window.projectSnowVoice?.hush();
  cancelBatch(); batch = null; selected.clear(); selectionTouched = false;
  hosted.delete(host);
  localOwner.delete(host);
  linked.delete(host);
  standalone.delete(host);
  host.tabPreferences.removeItem(LINK);
  host.localPreferences.removeItem(LINK);
}
export async function restoreVoiceLink(host) {
  const me = host.state.account;
  if (me?.signed_in && me.voice_auto?.revision === 0 && !autoAllowed(host)) {
    await permitAutomatic(host, false);
    if (me.session_id !== owner(host)) return;
  }
  if (privateVoice(host)) return;
  const credential = current(host), session = owner(host);
  await readSummary(host);
  if (session !== owner(host)) return;
  const saved = ownLine(host);
  if (saved?.binding && crypto.subtle && saved.binding === await fingerprint(saved.credential, session)
      && session === owner(host) && saved.binding === ownLine(host)?.binding) {
    localOwner.set(host, saved.binding);
    standalone.set(host, { credential: saved.credential, session });
    host.emit("voices-changed", {});
  }
  const marker = host.tabPreferences.getItem(LINK) || host.localPreferences.getItem(LINK);
  if (!marker || !credential || !crypto.subtle) return hydrate(host);
  if (marker === await fingerprint(credential, session) && credential === current(host) && session === owner(host)
      && [host.tabPreferences, host.localPreferences].some(store => store.getItem(LINK) === marker)) {
    localOwner.set(host, marker);
    linked.set(host, { credential, session });
    host.emit("voices-changed", {});
  } else await hydrate(host);
}
export function guardVoiceAccess(host) {
  let session = owner(host), imported = privateVoice(host)?.credential;
  host.on("account-changed", () => {
    const next = privateVoice(host)?.credential;
    if (session === owner(host) && imported === next) return;
    imported = next;
    const changed = session !== owner(host);
    session = owner(host);
    tried.clear();
    stopTrying();
    window.projectSnowVoice?.hush();
    if (changed) disabling.delete(host);
    if (!changed) { host.emit("voices-changed", {}); return; }
    if (!host.state.config?.voice_draw) { host.emit("voices-changed", {}); return; }
    forgetVoiceKey(host);
    cancelBatch();
    summaries.delete(host);
    void readSummary(host).then(() => hydrate(host));
  });
  host.on("history-cleared", ({all}) => { if (all) summaries.delete(host); });
  host.on("line-changed", () => {
    const link = linked.get(host);
    const remote = hosted.get(host);
    if (link && link.credential !== current(host) || remote?.linked && current(host) !== remote.chat) {
      unlink(host);
      host.emit("voices-changed", {});
    }
  });
}
async function useCurrent(host) {
  const credential = current(host), session = owner(host);
  if (!credential) return false;
  if (session && credential.startsWith(host.constants.ACCOUNT_LINE)) {
    try {
      const result = await collectionPost(host, {action:"link",credential});
      if (credential !== current(host) || session !== owner(host)) return false;
      unlink(host);
      for (const storage of [host.localPreferences, host.tabPreferences]) storage.removeItem(LINE);
      acceptCollection(host,result.collection);
      host.emit("voices-changed", {});
      toast("已关联账号里的百炼线路，音色随账号保存。");
      return true;
    } catch (err) { toast(say(err.message)); return false; }
  }
  const marker = crypto.subtle && await fingerprint(credential, session);
  if (credential !== current(host) || session !== owner(host)) return false;
  unlink(host);
  for (const storage of [host.localPreferences, host.tabPreferences]) storage.removeItem(LINE);
  const store = host.state.credentialRetention === "tab" ? host.tabPreferences : host.localPreferences;
  if (marker) { store.setItem(LINK, marker); localOwner.set(host, marker); }
  linked.set(host, { credential, session });
  host.emit("voices-changed", {});
  toast("已关联当前百炼 API，使用同一份加密凭证。");
  return true;
}
function useButton(host, after = null) {
  if (!current(host) || voiceLine(host)?.source === "line") return null;
  return h("button.btn.sm.primary", { onclick: async () => {
    if (!after && window.projectSnowVoice?.automatic() && !await ask({ title: "关联当前百炼 API？",
      note: "已开启自动合成语音。有关联音色时，见面和小聚的新台词、通讯器里的语音回复将发给百炼合成，消耗你的额度。可在「她的声音」关闭。", action: "确认关联" })) return;
    if (await useCurrent(host)) await after?.();
    else toast("线路已经改变，请重新选择。");
  } }, icon("line"), "使用当前百炼 API");
}
export function voiceLine(host) {
  const shelf = privateVoice(host);
  if (shelf) return { credential: shelf.credential, source: "private", hosted: true, expiresAt: shelf.expires_ms };
  const remote = activeCollection(host);
  if (remote) return {credential:remote.credential, source:remote.linked ? "line" : "own", hosted:true, expiresAt:remote.expires_ms};
  const link = linked.get(host);
  if (link && link.credential === current(host) && link.session === owner(host)) return { credential: link.credential, source: "line" };
  const own = ownLine(host), approved = standalone.get(host);
  if (!own) return null;
  // Older anonymous previews stored an encrypted credential without a session marker.
  if (own.binding || owner(host)) {
    if (approved?.credential !== own.credential || approved.session !== owner(host)) return null;
  }
  return { credential: own.credential, source: "own", expiresAt: own.expiresAt };
}
export function forgetVoiceKey(host) {
  unlink(host);
  host.localPreferences.removeItem(LINE);
  host.tabPreferences.removeItem(LINE);
  host.emit("voices-changed", {});
}
export function openVoiceKey(host) {
  return new Promise(resolve => {
    const signed = !!host.state.account?.signed_in;
    let done = false, keep = initialTerm(host.retentionPolicy(), signed);
    const policy = host.retentionPolicy(), choices = KEEP.filter(([value]) => value === "tab" || policy?.options.includes(value));
    if (!choices.some(([value]) => value === keep)) keep = "tab";
    const input = h("input", { type: "password", placeholder: "粘贴百炼 API Key", autocomplete: "off", spellcheck: false, maxLength: 4096, "aria-label": "百炼 API Key" });
    const error = h("p.error", { role: "alert" }), human = h("div"), submit = h("button.btn.primary", { type: "submit" }, "保存");
    const player = window.projectSnowVoice;
  const automatic = h("input", { type: "checkbox", checked: autoAllowed(host) });
  const rememberAutomatic = () => player?.setAutomatic(automatic.checked) ?? permitAutomatic(host, automatic.checked);
  const reuse = useButton(host, async () => { await rememberAutomatic(); done = true; box.close(); });
    const account = h("input", {type:"checkbox", checked:signed, disabled:keep === "tab"});
    const select = h("select", { "aria-label": "Key 保存多久", onchange: event => { keep = event.target.value; account.disabled = keep === "tab"; if (account.disabled) account.checked = false; } }, choices.map(([value, label]) => h("option", { value, selected: value === keep }, label)));
    const form = h("form.stack", { id: "voice-key-form", noValidate: true, onsubmit: async event => {
      event.preventDefault();
      const key = input.value.trim(), session = owner(host);
      if (key.length < 8) { error.textContent = "先把 Key 粘贴进来。"; return input.focus(); }
      submit.disabled = true;
      if (reuse) reuse.disabled = true;
      error.textContent = "";
      try {
        let token = "";
        if (host.state.config.turnstile_site_key && (await host.api("/byok/verification", { timeoutMs: 10000, cache: "no-store" })).verification_required !== false) token = await humanToken(host, human, "byok-session");
        const kept = keep !== "tab" && policy;
        const store = kept && signed && account.checked;
        if (session !== owner(host)) throw Error("voice_conflict");
        const reply = await host.api("/byok/session", { method: "POST", timeoutMs: 30000, body: JSON.stringify({ provider: "dashscope", api_key: key, turnstile_token: token,
          accepted_transit_notice: true, accepted_cost_notice: true, accepted_local_history_notice: true, retention: kept ? keep : "tab", purpose:"voice",
          ...(store ? {store:"account", accepted_key_hosting:host.state.account.documents.key_hosting} : {}),
          ...(kept ? { retention_notice_version: policy.notice_version, accepted_retention_notice: true } : {}) }) });
        const binding = await fingerprint(reply.credential, session);
        if (!box.dialog.open) return;
        if (session !== owner(host)) { error.textContent = "登录状态已变更，请重新填写。"; input.value = ""; return; }
        unlink(host);
        for (const storage of [host.localPreferences,host.tabPreferences]) storage.removeItem(LINE);
        if (reply.collection && store) {
          acceptCollection(host, reply.collection);
        } else {
          (kept ? host.localPreferences : host.tabPreferences).setItem(LINE, JSON.stringify({credential:reply.credential,expiresAt:Date.parse(reply.expires_at),binding}));
          localOwner.set(host,binding);
          standalone.set(host, {credential:reply.credential, session});
        }
        input.value = "";
        await rememberAutomatic();
        done = true;
        box.close();
        host.emit("voices-changed", {});
        toast("百炼 Key 保存好了");
      } catch (problem) { error.textContent = host.displayError(problem); } finally { submit.disabled = false; if (reuse) reuse.disabled = false; }
    } }, h("label.field", {}, icon("key"), input), h("label.named", {}, "保存多久", h("span.field", {}, select)), signed && h("label.tick", {}, account, h("span", {}, h("b", {}, "加密存到我的账号"), h("small", {}, "确认保存即同意《API Key 托管说明》，已选与候选音色随账号恢复。"))), human, error);
    submit.setAttribute("form", form.id);
    const box = sheet({ title: "填写百炼 Key", note: "用自己的阿里云百炼北京地域 API Key。试听和语音合成由阿里云按官方价从你的账户扣费。", body: [
      reuse && h("div.link-voice", {}, h("b", {}, "使用当前百炼 API？"), h("p", {}, "直接关联已有的加密凭证，无需再次填写。"), reuse), form,
      h("label.tick", {}, automatic, h("span", {}, h("b", {}, "保存后自动合成语音"),
      h("small", {}, "见面和小聚会把已选好音色的角色台词发给百炼，合成后自动播放。请她回语音时会提前合成。每次合成都消耗你的百炼额度，可随时关闭。"))),
    h("p.fine", {}, "没有托管时，只在当前浏览器保存加密凭证。", ios.available ? voiceHelp(host) : h("a", { href: CONSOLE, target: "_blank", rel: "noreferrer" }, "去百炼获取 Key"))],
    foot: [h("button.btn", { onclick: () => box.close() }, "取消"), submit], onclose: () => resolve(done) });
    (reuse || input).focus();
  });
}

// ---------- 请求 ----------
async function call(host, path, body) {
  const line = voiceLine(host);
  if (!line) throw Error("voice_key_missing");
  return host.v2(`/voices${path}`, { method: "POST", headers: voiceHeaders(host), timeoutMs: 90000, body: JSON.stringify({ credential: line.credential, ...body }) });
}
const pendingAudio = new Map(), uncertain = new Set();
async function audioOf(host, path, body, { automatic = false, wanted } = {}) {
  const session = owner(host);
  const key = await fingerprint([path, body.voice_id, body.request_id, body.utterance_index], "speech");
  if (session !== owner(host)) throw Error("cancelled");
  const pending = pendingAudio.get(key);
  if (pending) {
    // Never hand a previous session's pending audio to a different voice line.
    if (pending.session !== session || pending.credential !== body.credential) throw Error("voice_receipt_unknown");
    return pending.work;
  }
  const work = billedAudio(host, key, path, body, automatic, wanted);
  pendingAudio.set(key, { session, credential: body.credential, work });
  try { return await work; } finally { pendingAudio.delete(key); }
}
async function billedAudio(host, key, path, body, automatic, wanted) {
  const flag = `project-snow-public:unconfirmed-voice:${key}`;
  const previous = host.localPreferences.getItem(flag);
  if (uncertain.has(key) || previous) {
    if (automatic) throw Error("voice_receipt_unknown");
    if (!await ask({ title: "上次合成结果未知", note: "请先在百炼核对用量。即使没有收到音频，上次也可能已计费。继续将发起一次新的合成。",
      action: "已核对，重新合成", danger: true })) throw Error("cancelled");
  }
  if (wanted && !wanted() || automatic && !autoAllowed(host)) throw Error("cancelled");
  if (body.credential !== voiceLine(host)?.credential) throw Error("voice_key_missing");
  if (path.startsWith("/private/")) {
    const shelf = privateVoice(host);
    if (!shelf || shelf.revision !== body.revision || automatic && !autoAllowed(host)) throw Error("cancelled");
    if (path.endsWith("/preview") && !automatic && !await ask({ title: "合成试听声音？", note: "试听台词将交给百炼合成，费用由你的百炼账号承担。", action: "确认合成" })) throw Error("cancelled");
    if (shelf !== privateVoice(host) || wanted && !wanted()) throw Error("cancelled");
  }
  const receipt = voiceReceipt(host, body.character_id, path.endsWith("/preview") ? "preview" : "speech");
  uncertain.add(key);
  const speech = path.endsWith("/speak");
  const attempt = speech ? crypto.randomUUID() : "1";
  if (speech) body = { ...body, automatic, delivery_id: attempt, manual_copy: !automatic,
    ...(!automatic && previous?.length === 36 ? { reviewed_attempt: previous } : {}) };
  host.localPreferences.setItem(flag, attempt);
  const settled = () => { uncertain.delete(key); host.localPreferences.removeItem(flag); };
  let response;
  try {
    response = await fetch(`/public/v2/voices${path}`, { method: "POST", credentials: "same-origin", signal: AbortSignal.timeout(90000),
      headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    if (response.ok) {
      const data = await response.arrayBuffer();
      // The service always returns a complete PCM WAV, sometimes with a trailing attribution chunk.
      const header = new DataView(data);
      if (data.byteLength <= 44 || !response.headers.get("Content-Type")?.includes("audio/wav")
          || header.getUint32(0) !== 0x52494646 || header.getUint32(8) !== 0x57415645
          || header.getUint32(4, true) + 8 !== data.byteLength) throw Error("incomplete");
      receipt(response, body.text);
      settled();
      return data;
    }
  } catch { receipt(null); throw Error("voice_receipt_unknown"); }
  const detail = (await response.json().catch(() => null))?.detail;
  const reason = detail?.code;
  if (speech && reason === "voice_receipt_unknown" && /^[a-f0-9-]{36}$/.test(detail.attempt)) {
    host.localPreferences.setItem(flag, detail.attempt);
    throw Error(reason);
  }
  if (reason === "voice_automatic_off") void host.loadAccount({ verifyOnly: true }).catch(() => {});
  if (response.status < 500 && response.status !== 408 && reason &&
        !["voice_receipt_unknown", "voice_result_unknown", "voice_in_progress"].includes(reason)) {
    settled();
    throw Error(reason);
  }
  receipt(null);
  throw Error("voice_receipt_unknown");
}
/** One line of hers in the kept voice: a voice message, or her words face to face. Billed to the visitor's account by Alibaba. */
export async function speak(host, item, options = {}) {
  const line = voiceLine(host), voice = keptVoice(host, item.characterId);
  if (!line) throw Error("voice_key_missing");
  if (!voice) throw Error("voice_not_kept");
  const shelf = privateVoice(host);
  return audioOf(host, shelf ? "/private/speak" : "/speak", { ...(shelf ? { revision: shelf.revision, accepted_cost: true } : {}), credential: line.credential, character_id: item.characterId, voice_id: voice, request_id: item.requestId,
    utterance_index: item.index, text: item.text, proof: item.proof, style: item.style || "neutral" }, options);
}

// ---------- 试听 ----------
// Blob addresses are not allowed by the page's security policy, so sound goes through Web Audio.
let context = null, audition = null;
const tried = new Map(), sampleIndex = new Map(); // what was already paid for while this page is open
function stopTrying() {
  const last = audition;
  audition = null;
  if (!last) return;
  last.observer?.disconnect();
  if (last.source) {
    last.source.onended = null;
    try { last.source.stop(); } catch { /* Already ended. */ }
    last.source.disconnect();
  }
  last.button.replaceChildren(...last.content);
  last.button.title = last.title;
  last.button.setAttribute("aria-label", last.label);
  last.button.removeAttribute("aria-busy");
}
window.addEventListener("pagehide", stopTrying);
window.addEventListener("hashchange", stopTrying);
async function tryVoice(host, id, voice, button, another = false) {
  if (audition?.voice === voice) return stopTrying();
  stopTrying();
  const mine = audition = { button, voice, content: [...button.childNodes], title: button.title, label: button.getAttribute("aria-label") || button.textContent || "试听" };
  const wanted = () => audition === mine && button.isConnected;
  mine.observer = new MutationObserver(() => { if (audition === mine && !button.isConnected) stopTrying(); });
  mine.observer.observe(document.body, { childList: true, subtree: true });
  button.setAttribute("aria-busy", "true");
  button.setAttribute("aria-label", "取消播放");
  button.title = "准备试听中，再点一次取消播放";
  try {
    context = audioOutput(context);
    void context.resume().catch(() => {});
    const line = voiceLine(host);
    if (!line) throw Error("voice_key_missing");
    const shelf = privateVoice(host), session = owner(host);
    const sameLine = () => session === owner(host) && line.credential === voiceLine(host)?.credential;
    const key = await fingerprint([line.source, line.credential, id, voice], session);
    if (!wanted() || !sameLine()) return;
    const previous = sampleIndex.get(key) || 0;
    const sample = another ? (previous + 1) % (shelf ? 3 : 20) : previous;
    if (another && !shelf && !await ask({ title: "换一句重新合成？", note: "使用这个音色合成另一段试听台词，每次合成都会消耗百炼额度。", action: "确认合成" })) return;
    if (!wanted() || !sameLine()) return;
    const audio = (!another && tried.get(key)) || await audioOf(host, shelf ? "/private/preview" : "/preview",
      { credential: line.credential, character_id: id, voice_id: voice,
        line: sample, ...(shelf ? { revision: shelf.revision, accepted_cost: true } : {}) }, { wanted });
    // Cancelling playback cannot undo a completed charge. Retain the confirmed
    // bytes for this voice line, even if a different preview now has focus.
    if (!sameLine()) return;
    tried.set(key, audio);
    sampleIndex.set(key, sample);
    if (!wanted()) return;
    const decoded = await context.decodeAudioData(audio.slice(0));
    if (!wanted() || !sameLine()) return;
    const source = mine.source = context.createBufferSource();
    source.buffer = decoded;
    source.connect(context.destination);
    source.onended = () => { if (audition === mine) stopTrying(); };
    button.removeAttribute("aria-busy");
    button.setAttribute("aria-label", "停止试听");
    button.title = "停止试听";
    button.replaceChildren(icon("pause", true));
    source.start();
  } catch (problem) {
    if (wanted() && problem.message !== "cancelled") toast(say(problem.message));
    if (audition === mine) stopTrying();
  } finally { if (audition === mine && !mine.source) stopTrying(); }
}

// ---------- 抽、留、扔 ----------
const drawing = new Set(), watching = new Map();
const awaitingReview = item => ["reviewing", "unknown"].includes(item.state);
let batch = null;
const selected = new Set();
let selectionTouched = false, adopting = false;
function cancelBatch() {
  if (batch) batch.cancelled = true;
}
const safeFailure = code => ["rate_limit_exceeded","voice_key_refused","line_expired","voice_not_yours",
  "credential_expired","credential_invalid","voice_unavailable","voice_vendor_refused","voice_vendor_busy","voice_vendor_full","voice_vendor_balance"].includes(code);
async function draw(host, id, job = null) {
  if (adopting || drawing.has(id) || batch?.active && batch !== job) return false;
  if (!voiceLine(host) && !await openVoiceKey(host)) return false;
  const credential = voiceLine(host)?.credential;
  if (drawing.has(id) || !credential || job && job.credential !== credential) return false;
  const before = entryOf(host, id);
  if (archivedStatus(host,id) === "待核对") { if (!job) toast("请先核对旧线路上的抽取结果。"); return false; }
  if (job && before.hand.some(awaitingReview)) {
    job.errors.set(id, "还有候选在审核，未重复抽取。");
    void watch(host, id);
    return false;
  }
  if (before.hand.length >= HAND) {
    const note = "已存满 12 个备选，请先删除不需要的音色。";
    if (job) job.errors.set(id, note); else toast(note);
    return false;
  }
  if (before.pending) { if (!job) toast("请先核对上轮抽取结果。"); return false; }
  drawing.add(id);
  host.emit("voices-changed", { characterId: id });
  let reserved = false, receipt;
  try {
    await save(host,id, entry => {
      if (entry.pending || entry.hand.length >= HAND || entry.kept !== before.kept) throw Error("voice_conflict");
      return { ...entry, paused:true, pending:true, round_id:job?.round };
    });
    reserved = true;
    if (credential !== voiceLine(host)?.credential) throw Error("voice_conflict");
    window.projectSnowVoice?.hush();
    receipt = voiceReceipt(host, id, "draw");
    const drawn = await call(host, "/draw", { character_id: id, round_id:job?.round, skip: [before.kept_clip, ...before.hand.map(item => item.clip)].filter(Boolean) });
    receipt(true);
    if (credential !== voiceLine(host)?.credential) throw Error("voice_conflict");
    await save(host, id, entry => {
      const hand = [...entry.hand, {voice:drawn.voice_id,clip:drawn.clip,state:drawn.state,at:Date.now(),
        ...(job && {round_id:job.round})}];
      if (hand.length > HAND) throw Error("voice_conflict");
      return {...entry, hand, pending:false, paused:before.paused || !before.kept};
    });
    if (awaitingReview(drawn)) void watch(host, id);
    return true;
  } catch (problem) {
    if (!safeFailure(problem.message)) receipt?.(null);
    if (reserved && safeFailure(problem.message) && credential === voiceLine(host)?.credential) {
      await save(host,id, entry => ({ ...entry, paused:before.paused, pending:false })).catch(() => {});
    }
    const reason = reserved && !safeFailure(problem.message)
      ? "抽取结果待核对。请先在角色详情中核对上次抽取，不会自动重抽。" : say(problem.message);
    if (job) {
      job.errors.set(id, reason);
      if (["rate_limit_exceeded","voice_key_refused","line_expired","voice_vendor_balance","voice_vendor_full","voice_conflict"].includes(problem.message)) job.cancelled = true;
    } else toast(reason);
    return false;
  } finally {
    drawing.delete(id);
    host.emit("voices-changed", {characterId:id});
  }
}
async function drawBatch(host, characters) {
  if (adopting || batch?.active || drawing.size || !characters.length) return;
  if (!voiceLine(host) && !await openVoiceKey(host)) return;
  const credential = voiceLine(host)?.credential;
  if (!credential || batch?.active) return;
  if (!await ask({ title:"一起抽取 " + characters.length + " 个音色？",
    note:characters.map(c=>c.display_name).join("、") +
      "。每人抽 1 个，参考录音会交给你的百炼账号。请核对百炼额度和价格，试听与合成另计。原选音色不变，备选已满或待核对的角色会跳过。",
    action:"开始抽取" }) || voiceLine(host)?.credential !== credential || batch?.active || drawing.size || adopting) return;
  const ids = characters.map(c => c.character_id);
  const job = batch = { credential, round:crypto.randomUUID(), ids, active:true, cancelled:false, started:0, done:0, ok:0, errors:new Map() };
  const paint = () => host.emit("voices-changed", {});
  const worker = async () => {
    while (!job.cancelled && job.started < ids.length && voiceLine(host)?.credential === credential) {
      const id = ids[job.started++];
      if (await draw(host, id, job)) job.ok++;
      else if (!job.errors.has(id)) job.errors.set(id, "请核对上次抽取");
      job.done++;
      paint();
    }
  };
  await Promise.all([worker(), worker()]);
  job.active = false;
  if (batch !== job || voiceLine(host)?.credential !== credential) return;
  selected.clear(); selectionTouched = true;
  paint();
  if (job.ok) toast(`已抽取 ${job.ok} 个音色，点「查看抽取结果」逐人试听、选定。`);
}
async function reconcile(host,id) {
  const credential = voiceLine(host)?.credential;
  if (!credential || drawing.has(id)) return;
  const oldPending = archivedStatus(host,id) === "待核对";
  try {
    const {voices} = await call(host,"/mine",{});
    if (credential !== voiceLine(host)?.credential) return;
    const entry = entryOf(host,id);
    const extra = voices.filter(row => row.character_id === id && row.voice_id !== entry.kept && !entry.hand.some(c => c.voice === row.voice_id));
    if (extra.length > HAND - entry.hand.length) return toast("备选超过 12 个，请先腾出位置，原记录仍保留。");
    if (oldPending && !extra.length) return toast("旧线路的待核对记录仍保留。请检查原百炼账号后再抽取。");
    if (!entry.pending && !extra.length) return toast("当前百炼账号没有找到可恢复的候选，原记录仍保留。");
    const accept = await ask({title:"核对上次抽取",note:extra.length ? "找到 " + extra.length + " 个尚未保留的音色。要放回候选中吗？" :
      "百炼暂无新音色。请核对百炼记录，确认后才可再次抽取。",action:extra.length ? "放回候选" : "已核对"});
    if (!accept || credential !== voiceLine(host)?.credential) return;
    await save(host,id, {...entry, pending:false, paused:entry.paused || !entry.kept, hand:[...entry.hand,...extra.map(item => ({
      voice:item.voice_id,clip:"recovered",state:item.state,at:Date.now()}))]});
    void watch(host,id);
  } catch (err) { toast(say(err.message)); }
}
/** A new voice is reviewed by Alibaba before it can speak. Usually seconds; the page asks for up to three minutes. */
async function watch(host, id) {
  const credential = voiceLine(host)?.credential;
  if (!credential || watching.get(id) === credential) return;
  watching.set(id,credential);
  try {
    for (let round = 0; round < 18; round += 1) {
      await new Promise(resolve => setTimeout(resolve, Math.min(14000, 3000 + round * 900)));
      if (credential !== voiceLine(host)?.credential) return;
      const waiting = entryOf(host, id).hand.filter(awaitingReview);
      if (!waiting.length) return;
      for (const item of waiting) {
        try {
          const { state } = await call(host, "/state", { character_id: id, voice_id: item.voice, round_id:item.round_id });
          if (credential !== voiceLine(host)?.credential) return;
          if (state !== item.state && ["ready","reviewing","unknown","refused"].includes(state)) {
            await save(host, id, entry => ({ ...entry, hand: entry.hand.map(card => card.voice === item.voice ? { ...card, state } : card) }));
          }
        } catch { /* Ask again next round. */ }
      }
    }
  } finally { if (watching.get(id) === credential) watching.delete(id); }
}
async function keep(host, id, voice) {
  if (drawing.has(id)) return;
  try {
    await save(host, id, entry => {
      const choice = entry.hand.find(item => item.voice === voice && item.state === "ready");
      if (entry.pending || !choice && !(entry.kept === voice && entry.paused)) throw Error("voice_conflict");
      const hand = entry.hand.filter(item => item.voice !== voice);
      if (entry.kept && entry.kept !== voice) {
        hand.unshift({ voice: entry.kept, state: "ready", at: Date.now(), clip: entry.kept_clip || "previous", saved: true });
      }
      return { kept: voice, kept_clip: choice?.clip || entry.kept_clip || "", hand, paused: false, pending: false };
    });
    stopTrying();
    window.projectSnowVoice?.hush();
    toast("已选用这个声音，其他备选都还在。");
  } catch (err) { toast(say(err.message)); }
}

async function manage(host, id, voice, action) {
  const credential = voiceLine(host)?.credential, session = owner(host);
  if (drawing.has(id)) return;
  if (action === "remove" && !await ask({ title: "删除这个备选？", note:
    "从当前音色列表移除。托管的备选也会从同一账号的其他设备上移除，百炼原音色仍保留。", action: "删除备选", danger: true })) return;
  if (credential !== voiceLine(host)?.credential || session !== owner(host)) return;
  try {
    await save(host, id, entry => {
      if (entry.pending || drawing.has(id)) throw Error("voice_conflict");
      if (action === "pause" && voice === entry.kept) return { ...entry, paused: true };
      const item = entry.hand.find(row => row.voice === voice);
      if (!item || voice === entry.kept || (action === "remove" && item.saved)) throw Error("voice_conflict");
      const hand = action === "remove" ? entry.hand.filter(row => row !== item)
        : entry.hand.map(row => row === item ? { ...row, saved: action === "save" } : row);
      return { ...entry, hand, paused: entry.kept ? entry.paused : Boolean(hand.length) };
    });
    if (action === "pause") window.projectSnowVoice?.hush();
    if (action === "remove") stopTrying();
    toast({ remove: "已从备选删除，百炼原音色仍在。", save: "已保留，不会被删除。", unpin: "已取消保留。", pause: "已暂停使用，原音色仍保留。" }[action]);
  } catch (err) { toast(say(err.message)); }
}

export async function cleanup(host) {
  if (drawing.size || batch?.active || Object.values(everyone(host)).some(entry => entry.pending)) throw Error("voice_conflict");
  if (activeCollection(host)) await hydrate(host);
  const credential = voiceLine(host)?.credential;
  const { voices } = await call(host, "/mine", {}), used = new Set(Object.values(everyone(host)).flatMap(entry => [entry.kept, ...(entry.hand || []).map(item => item.voice)]));
  const prefs = host.state.featurePreferences || {};
  for (const record of [prefs, ...Object.values(prefs.voiceArchives || {})]) {
    for (const entry of Object.values(record.voices || {})) {
      used.add(entry.kept);
      for (const candidate of entry.hand || []) used.add(candidate.voice);
    }
  }
  const extra = voices.filter(item => !archivedStatus(host,item.character_id) && !used.has(item.voice_id)).map(item => item.voice_id);
  for (let at = 0; at < extra.length; at += 20) {
    if (credential !== voiceLine(host)?.credential) throw Error("voice_key_missing");
    await call(host, "/discard", { voice_ids: extra.slice(at, at + 20) });
  }
  return extra.length;
}

// ---------- 资料卡 ----------
const STATES = { ready: "可以听了", reviewing: "阿里云审核中，一般几秒到几分钟", refused: "没通过审核，扔掉再抽一个吧", unknown: "审核状态待核对" };
function card(host, id, item, number, kept = false) {
  const previous = kept && entryOf(host,id).paused, locked = drawing.has(id) || entryOf(host,id).pending;
  const ready = item.state === "ready";
  const play = h("button.ib", { "aria-label": "试听", title: "试听", disabled: !ready, onclick: () => void tryVoice(host, id, item.voice, play) }, icon("play", true));
  const action = (label, run, primary = false) => h(primary ? "button.btn.sm.primary" : "button.btn.sm", { disabled: locked, onclick: run }, label);
  const edit = op => () => void manage(host, id, item.voice, op);
  return h(kept ? "div.vcard.kept" : "div.vcard", {}, play,
    h("div", {}, h("b", {}, kept ? previous ? "原来的声音" : "现在的声音" : `第 ${number} 个`),
      h("small", {}, kept ? previous ? "已暂停，重新选定后生效" : "她读台词都用这个声音。" : item.saved ? "已保留" : STATES[item.state] || STATES.unknown)),
    h("span.vcard-actions", {},
      ready && action("换句合成", e => void tryVoice(host, id, item.voice, e.currentTarget, true)),
      kept ? previous ? action("选回原声", () => void keep(host,id,item.voice)) : action("暂停使用", edit("pause"))
        : [ready && action("就是她了", () => void keep(host,id,item.voice), true),
           ready && action(item.saved ? "取消保留" : "保留", edit(item.saved ? "unpin" : "save")),
           !item.saved && action("删除", edit("remove"))]));
}
/** 「她的声音」 in her profile (or under her name in 「角色声音」), or nothing when her voice is not offered. */
export function voiceBox(host, character, { title = "她的声音", keyButton = true } = {}) {
  const id = character.character_id;
  if (!offered(host, id)) return null;
  if (privateVoice(host)) return box(title, "已从百炼导入",
    row("已选好", "AI 语音 · 试听与合成按百炼用量计费",
      h("button.btn.soft", { onclick: () => openChoice(host, id) }, "查看音色")));
  const entry = entryOf(host, id), busy = drawing.has(id), line = voiceLine(host), price = host.state.config.voice_draw.price_url;
  if (entry.hand.some(awaitingReview)) void watch(host, id);
  const sampleCount = host.state.config.voice_draw.characters.find(item => item.character_id === id)?.clips;
  const count = Number.isInteger(sampleCount) && sampleCount > 0 ? `${sampleCount} 段录音` : "";
  const archived = archivedStatus(host,id);
  const intro = h("p.prose", {}, "抽取她的一段录音，在你的百炼账号里复刻音色。每人最多 12 个备选，换新音色时原来的会保留。");
  const verify = async event => {
    const session = owner(host), button = event.currentTarget;
    button.disabled = true;
    try {
      if (!voiceLine(host) && !await openVoiceKey(host)) return;
      if (session !== owner(host) || !voiceLine(host)) return;
      if (keptVoice(host, id)) return toast("已恢复原来的音色。");
      await reconcile(host, id);
    } finally { button.disabled = false; }
  };
  const drawButton = h(archived || entry.kept || entry.hand.length ? "button.btn" : "button.btn.primary", { disabled: busy || batch?.active || !entry.pending && entry.hand.length >= HAND, onclick: () => entry.pending ? void reconcile(host,id) : void draw(host, id) },
    busy ? "正在抽……大约十几秒" : archived ? "另抽一个" : entry.pending ? "核对上次抽取" : entry.hand.length >= HAND ? "已存满 12 个备选" : entry.kept || entry.hand.length ? "再抽一个" : "抽一个");
  return box(title, archived || (entry.pending ? "待核对" : entry.paused ? "待选择 · 语音已暂停" : entry.kept ? "已选好" : count),
    archived ? h("div.voice-archive", {}, h("b", {}, archived + (line ? " · 待核对线路" : " · 待授权")),
      h("p", {}, line ? "已保留旧记录。核对当前百炼账号后可找回候选，选定前不会朗读。" : "音色记录仍在。试听和朗读需要原百炼账号的授权，无需重新抽取。"),
      h("button.btn.primary", {disabled:busy || batch?.active, onclick:verify}, line ? "核对已有音色" : "授权并核对已有音色")) :
      hasEntry(entry) && !line ? h("p.prose", {}, "已保存音色，试听和朗读需要百炼授权。") : hasEntry(entry) ? null : intro,
    entry.kept || entry.hand.length ? h("div.vcards", {}, entry.kept ? card(host, id, { voice: entry.kept, state: "ready" }, 0, true) : null, entry.hand.map((item, at) => card(host, id, item, at + 1))) : null,
    archived && (!line || archived === "待核对") ? null :
      h("div.vdo", {}, drawButton, line || !keyButton ? null : useButton(host) || h("button.btn", { onclick: () => void openVoiceKey(host) }, "填写百炼 Key")),
    h("p.fine", {}, window.projectSnowVoice?.automatic() ?
      "选定后，见面和小聚会自动朗读新台词。试听与朗读使用百炼额度，可在「自动合成语音」关闭。" :
      "自动合成已关闭。试听或手动合成语音时会使用百炼额度。", price ? h("a", { href: price, target: "_blank", rel: "noreferrer" }, "查看官方价格") : null));
}

// ---------- 设置里的「角色声音」 ----------
// 12-09 「角色TTS百炼线路单独成立一个设置模块，辅助用户进行声音克隆并解释原理」: one page that explains how it
// works, then walks through the key, drawing her voice, and when she speaks with it.
let picked = "";
async function removeLine(host) {
  const remote = activeCollection(host);
  const session = owner(host);
  forgetVoiceKey(host);
  try {
    if (remote) {
      await collectionPost(host,{action:"remove",credential:remote.credential,revision:remote.revision});
      if (session !== owner(host) || voiceLine(host)) return;
    }
    toast("语音线路已移除，聊天线路不受影响。");
  } catch (err) {
    if (session !== owner(host) || voiceLine(host)) return;
    toast("未能确认移除，请重新核对。");
    await hydrate(host);
  }
}
export function openChoice(host,id) {
  picked = id;
  host.go("page","voices");
}
function adopt(host, round, choices) {
  return serialize(host, async session => {
    const remote = activeCollection(host), voices = everyone(host);
    const updated = adoptVoices(voices, round, choices);
    if (remote) {
      try {
        const result = await collectionPost(host, {action:"adopt", credential:remote.credential,
          revision:remote.revision, round_id:round, choices});
        if (remote !== hosted.get(host) || session !== owner(host)) throw Error("voice_conflict");
        acceptCollection(host, result.collection);
      } catch (err) {
        // A committed selection can lose its response. Read, never replay.
        if (session !== owner(host) || remote.credential !== activeCollection(host)?.credential) throw err;
        await hydrate(host);
        if (session !== owner(host) || remote.credential !== activeCollection(host)?.credential) throw err;
        const fresh = everyone(host);
        if (!choices.every(c => fresh[c.character_id]?.kept === c.voice_id &&
          !fresh[c.character_id]?.paused && !fresh[c.character_id]?.pending)) throw err;
      }
    } else await persistLocal(host, voices, updated);
    stopTrying();
    window.projectSnowVoice?.hush();
  });
}
function confirmAdoption(host, round, choices) {
  const session = owner(host), credential = voiceLine(host)?.credential;
  if (!credential || adopting || drawing.size || batch?.active) return;
  const used = new Set(choices.filter(c => !c.previous).map(c => c.character_id));
  const confirm = h("button.btn.primary", {}, "确认采用");
  const sync = () => {
    confirm.textContent = used.size ? "确认采用 · " + used.size : "确认采用";
    confirm.disabled = !used.size || adopting;
  };
  const rows = choices.map(({character_id:id, previous}) => {
    const check = h("input", {type:"checkbox", checked:used.has(id), onchange:e=>{
      e.target.checked ? used.add(id) : used.delete(id); sync();
    }});
    return h("label.round-choice", {}, check, face(host,host.characterById(id)),
      h("span", {}, h("b", {}, host.characterById(id).display_name),
        h("small", {}, previous ? "替换当前音色，旧音色保留在备选" : "使用本轮的新音色")));
  });
  const valid = () => session === owner(host) && credential === voiceLine(host)?.credential;
  const off = ["account-changed","line-changed","voices-changed"].map(type =>
    host.on(type, () => { if (!valid()) view.close(); }));
  const view = sheet({ title:"确认采用名单", className:"voice-round",
    note:"只更改勾选的角色，保留其他声音。采用本身不收费，也不会改变自动合成开关。" +
      (autoAllowed(host) ? "自动合成已开启。之后收到语音或在见面、小聚中听到新台词时，会自动合成并消耗百炼额度。" : "自动合成已关闭。"),
    body:[h("div.round-options", {}, rows)],
    foot:[h("button.btn",{onclick:()=>view.close()},"取消"), confirm],
    onclose:()=>off.forEach(dispose=>dispose()) });
  host.bindAvatarImages(view.body);
  sync();
  confirm.onclick = async () => {
    if (adopting || !used.size) return;
    if (!valid() || drawing.size || batch?.active) { view.close(); return toast(say("voice_conflict")); }
    const list = choices.filter(c => used.has(c.character_id));
    adopting = true;
    sync();
    view.close();
    try {
      await adopt(host, round, list);
      if (valid()) toast("已采用 " + list.length + " 位角色的声音，可随时逐人更换。");
    } catch {
      if (valid()) toast("未能确认全部选择，请核对当前音色。不会自动重抽。");
    } finally { adopting = false; host.emit("voices-changed", {}); }
  };
}
function selectionBoard(host, characters, inspect) {
  const job = batch?.credential === voiceLine(host)?.credential ? batch : null;
  const active = !!(job?.active || drawing.size || adopting);
  const voices = everyone(host);
  const round = job?.round || latestRound(voices);
  const offered = new Set(characters.map(c => c.character_id));
  const ready = readyChoices(voices, round).filter(c => offered.has(c.character_id));
  const defaults = () => {
    selected.clear();
    for (const c of characters) {
      const id = c.character_id;
      if (!hasEntry(voices[id]) && !archivedStatus(host,id)) selected.add(id);
    }
  };
  if (!selectionTouched && !active) defaults();
  const info = h("p.fine", {}, "默认勾选还没有声音和备选的角色。点头像可改名单，每人抽 1 个，原来的声音继续使用。");
  const selectedButton = h("button.btn.sm.primary", {disabled:active || !selected.size, onclick:() =>
    void drawBatch(host,characters.filter(c => selected.has(c.character_id)))});
  const reset = h("button.link.small", {onclick:() => { selectionTouched = true; selected.clear(); sync(); }}, "清空选择");
  const emptyOnly = h("button.link.small", {disabled:active, onclick:() => { selectionTouched = false; defaults(); sync(); }}, "只选未配音");
  const waiting = [], reviewing = [];
  const list = h("div.cast-grid", {role:"group","aria-label":"批量抽取名单"}, characters.map(c => {
    const id = c.character_id, e = entryOf(host,id);
    const pending = e.pending || e.paused || e.hand.some(item => !item.saved);
    if (e.hand.some(awaitingReview)) {
      reviewing.push(id);
      if (voiceLine(host)) void watch(host, id);
    }
    if (pending) waiting.push(c);
    const status = drawing.has(id) ? "抽取中" : e.pending || e.hand.some(c=>c.state==="unknown") ? "待核对" : reviewing.includes(id) ? "审核中" :
      e.hand.some(i => i.state === "ready" && !i.saved) ? e.kept && !e.paused ? "已选好 · 有备选" : "待选择" : e.hand.length && !e.kept && !e.hand.some(i => i.state === "ready") ? "未通过" : e.kept && !e.paused ? voiceLine(host) ? "已启用" : "已选好 · 待授权" : e.paused ? "已暂停" : archivedStatus(host,id) || "未抽取";
    return h("button", { "aria-pressed":String(selected.has(id)), dataset:{cast:id}, disabled:active,
      onclick:() => { selectionTouched = true; selected.has(id) ? selected.delete(id) : selected.add(id); sync(); } },
      face(host,c), h("span",{},h("b",{},c.display_name),h("small",{dataset:{status}}, status)), icon("check"));
  }));
  function sync() {
    for (const node of list.children) node.setAttribute("aria-pressed",String(selected.has(node.dataset.cast)));
    selectedButton.textContent = selected.size ? "抽取所选 · " + selected.size : "抽取所选";
    selectedButton.disabled = active || !selected.size; reset.hidden = active || !selected.size;
  }
  sync();
  const progress = job && h("div.voice-progress", {role:"status"},
    h("div",{},h("b",{},job.active ? job.cancelled ? "正在收尾" : "正在抽取" : job.done < job.ids.length ? "已停止" : "本轮完成"),
      h("span",{},job.done + " / " + job.ids.length),
      job.active && !job.cancelled && h("button.link.small", {onclick:() => { cancelBatch(); host.emit("voices-changed",{}); }}, "取消剩余任务")),
    h("progress",{max:job.ids.length,value:job.done}),
    h("small.round-counts", {},
      ["已抽取 " + job.ok, "可采用 " + ready.length,
        "审核中 " + job.ids.filter(id => voices[id]?.hand.some(c => c.state === "reviewing")).length,
        "待核对 " + job.ids.filter(id => voices[id]?.pending && !drawing.has(id) || voices[id]?.hand.some(c => c.state === "unknown")).length,
        "失败或跳过 " + job.errors.size, ...(!job.active ? ["未开始 " + (job.ids.length-job.done)] : [])]
        .map(text => h("span", {}, text))),
    [...job.errors].map(([id,why])=>h("p",{}, host.characterById(id)?.display_name + " · " + why)));
  const pending = waiting.length ? h("div.cast-pending", {}, h("b",{}, "抽取结果 · 待处理 " + waiting.length),
    waiting.map(c=>h("button",{ onclick:()=>inspect(c.character_id) }, c.display_name, " · ",
      list.querySelector(`[data-cast="${CSS.escape(c.character_id)}"] small`).textContent))) : null;
  const adoption = ready.length ? h("div.round-adoption", {},
    h("span", {}, job ? "本轮" : "上次留在备选中的一轮", "有 " + ready.length + " 个声音可用"),
    h("button.btn.primary", {disabled:active, onclick:()=>confirmAdoption(host,round,ready)}, "采用本轮可用声音")) : null;
  return [pending, group("批量抽取", h("div.cast-board",{},info,progress,adoption,
    job?.ok && pending ? h("button.btn.soft", {onclick:()=>inspect(waiting.find(c=>job.ids.includes(c.character_id))?.character_id || waiting[0].character_id)}, "查看抽取结果") : null,
    h("div.cast-pick",{},emptyOnly,reset), list,
    h("div.cast-actions",{}, h("button.btn.sm",{disabled:active,onclick:()=>void drawBatch(host,characters)},"全部抽取"),selectedButton)))];
}
// A shared browser never inherits an administrator's permission to spend.
export async function permitAutomatic(host, enabled) {
  const session = owner(host), me = host.state.account;
  if (!enabled) { disabling.set(host, session); window.projectSnowVoice?.hush(); }
  try {
    if (me?.signed_in && session && me.voice_auto && me.voice_auto.enabled !== enabled) {
      const answer = await host.v2("/account/voice-auto", { method: "POST", timeoutMs: 10000,
        headers: { "X-Snow-Record-Session": session },
        body: JSON.stringify({ enabled, revision: me.voice_auto.revision }) });
      if (session !== owner(host) || host.state.changingAccount) return false;
      if (answer.voice_auto.revision >= host.state.account.voice_auto.revision) host.state.account.voice_auto = answer.voice_auto;
    }
    if (session !== owner(host)) return false;
    host.localPreferences.setItem(AUTO, enabled ? "on" : "off");
    disabling.delete(host);
    return true;
  } catch (error) {
    if (session !== owner(host)) return false;
    if (error.message === "voice_conflict") {
      disabling.delete(host);
      await host.loadAccount({ verifyOnly: true }).catch(() => {});
      toast("另一台设备改过语音设置，已重新读取。");
    } else if (!enabled) {
      host.localPreferences.setItem(AUTO, "off");
      toast("已在本页暂停自动合成。账号设置未保存，请联网后重试。");
    } else toast("没能保存语音设置，请联网后重试。");
    return !enabled && !autoAllowed(host);
  }
}

function privatePage(host, shelf) {
  const player = window.projectSnowVoice;
  const cast = Object.keys(shelf.voices).map(id => host.characterById(id)).filter(Boolean);
  const count = cast.reduce((sum, c) => sum + shelf.voices[c.character_id].choices.length, 0);
  const date = new Date(shelf.expires_ms).toLocaleDateString("zh-CN");
  const work = h("div.voice-work", { "aria-live": "polite", tabIndex: -1 });
  const enabled = autoAllowed(host);
  if (!cast.some(c => c.character_id === picked)) picked = cast[0]?.character_id;
  const list = h("div.cast-grid", { role: "group", "aria-label": "管理员已导入音色" }, cast.map(c => {
    const id = c.character_id, total = shelf.voices[id].choices.length;
    return h("button", { "aria-pressed": String(id === picked), dataset: { cast: id }, onclick: () => {
      picked = id;
      stopTrying();
      show();
      work.focus({ preventScroll: true });
      work.scrollIntoView({ block: "nearest" });
    } }, face(host, c), h("span", {}, h("b", {}, c.display_name),
      h("small", {}, total > 1 ? "已选好 · " + (total - 1) + " 个备选" : "已选好")), icon("check"));
  }));
  function show() {
    const id = picked, entry = shelf.voices[id], person = host.characterById(id);
    if (!entry || !person) return;
    for (const node of list.children) node.setAttribute("aria-pressed", String(node.dataset.cast === id));
    const labels = { selected: "原选音色", variant: "另一声线", site: "备选音色" };
    const sequence = { selected: 0, variant: 0, site: 0 };
    const options = entry.choices.slice().sort((a,b) => a.source.localeCompare(b.source) || a.voice.localeCompare(b.voice));
    let saving = false;
    async function edit(item, action) {
      if (saving || privateVoice(host) !== shelf || item.voice === entry.kept) return;
      saving = true;
      try {
        if (action === "remove" && !await ask({ title: "删除这个备选？",
          note: "从当前账号的备选中移除，可从下方已删除列表恢复。不会删除百炼原音色。", action: "删除备选", danger: true })) return;
        if (privateVoice(host) !== shelf) return;
        stopTrying();
        const use = action === "select";
        const result = await call(host, use ? "/private/select" : "/private/manage", {
          character_id: id, voice_id: item.voice, revision: shelf.revision, ...(use ? {} : { action }) });
        if (privateVoice(host) !== shelf) return;
        if (use) player?.hush();
        host.state.account.private_voice = result.collection;
        host.emit("voices-changed", {});
        toast({ select: "已选好，其他音色也为你保留", save: "已保留，取消保留后才可删除。", unpin: "已取消保留",
          remove: "已从备选删除，百炼原音色仍在。", restore: "已恢复到备选" }[action]);
      } catch (error) {
        if (error.message === "voice_conflict" || error.message === "line_expired") await host.loadAccount();
        toast(say(error.message));
      } finally { saving = false; }
    }
    const option = (item, removed = false) => {
      const index = ++sequence[item.source], use = item.voice === entry.kept;
      const title = labels[item.source] + (item.source === "site" ? " " + index : "");
      if (removed) return row(title, "已从备选删除", h("button.btn.sm", { onclick: () => void edit(item, "restore") }, "恢复"));
      const play = h("button.ib", { "aria-label": "试听" + title, title: "试听（百炼计费）",
        onclick: () => void tryVoice(host, id, item.voice, play) }, icon("play", true));
      const choose = h("button.btn.sm.soft", { disabled: use, onclick: () => void edit(item, "select") }, use ? "使用中" : "选用");
      return row(title, use ? "当前播放音色" : item.saved ? "已保留" : "可随时选用",
        h("div.voice-actions", {}, play, h("button.btn.sm", { onclick: e => void tryVoice(host,id,item.voice,e.currentTarget,true) }, "换句合成"), choose,
          !use && h("button.btn.sm", { onclick: () => void edit(item, item.saved ? "unpin" : "save") }, item.saved ? "取消保留" : "保留"),
          !use && !item.saved && h("button.btn.sm", { onclick: () => void edit(item, "remove") }, "删除")));
    };
    work.replaceChildren(group(person.display_name + " · AI 语音", options.map(item => option(item))));
    if (entry.removed?.length) work.append(h("details.voice-removed", {},
      h("summary", {}, "已删除的备选（" + entry.removed.length + "）"), entry.removed.map(item => option(item, true))));
  }
  show();
  return [h("h1", { tabIndex: -1 }, "角色声音"),
    h("p", {}, `百炼已导入 ${cast.length} 位角色的 ${count} 个音色。切换免费，试听与合成按百炼用量计费。`),
    group("管理员专用", row("百炼语音凭证已加密托管", "有效至 " + date + "，到期后停止合成。"),
      row("自动合成语音", autoNotice,
        toggle("自动合成语音", Boolean(enabled), next => player?.setAutomatic(next), { disabled: !player }))),
    work, group("已导入的角色", list)];
}

export async function voicesPage(host) {
  await Promise.all([loadStyles("/ui/panels.css"),loadStyles("/ui/cast.css")]);
  if (privateVoice(host)) return privatePage(host, privateVoice(host));
  if (!host.state.config?.voice_draw) return [h("p", {}, "音色托管已到期或账号已切换。")];
  const characters = (host.state.config?.voice_draw?.characters || []).map(item => host.characterById(item.character_id)).filter(Boolean);
  const line = voiceLine(host), voice = window.projectSnowVoice, price = host.state.config.voice_draw.price_url;
  const chosen = characters.filter(({character_id:id}) => keptVoice(host,id) || archivedStatus(host,id) === "已选好").length;
  const clear = async () => {
    if (!await ask({ title: "清理未使用的声音？", note: "会从当前百炼账号删除小吉终端创建、这台设备没有保留的声音。其他设备上的选择可能受影响。", action: "确认清理", danger: true })) return;
    try { const count = await cleanup(host); toast(count ? `删掉了 ${count} 个没在用的声音` : "没有要清理的声音"); } catch (problem) { toast(say(problem.message)); }
  };
  const reuse = useButton(host), chooser = h("select", { "aria-label": "选择复刻角色" },
    characters.map(item => h("option", { value: item.character_id }, item.display_name, keptVoice(host, item.character_id) ? " · 已选好" : archivedStatus(host,item.character_id) ? " · 有记录" : "")));
  if (characters.some(item => item.character_id === picked)) chooser.value = picked;
  const work = h("div.voice-work"), photo = h("div");
  const show = () => {
    picked = chooser.value;
    const character = characters.find(item => item.character_id === picked);
    if (!character) return;
    photo.replaceChildren(face(host, character));
    work.replaceChildren(voiceBox(host, character, { title: character.display_name, keyButton: false }));
    host.bindAvatarImages(photo);
  };
  chooser.onchange = () => { stopTrying(); show(); };
  show();
  const [pending, board] = selectionBoard(host,characters,id => {
    chooser.value = id; stopTrying(); show();
    work.scrollIntoView({block:"nearest"}); chooser.focus({preventScroll:true});
  });
  function jump(node) {
    node.tabIndex = -1;
    node.focus({ preventScroll:true });
    node.scrollIntoView({block:"start"});
  }
  const step = (number, title, text) => h("li", {}, h("i", {}, number), h("div", {}, h("b", {}, title), h("span", {}, text)));
  return [h("h1", { tabIndex: -1 }, "角色声音"),
    h("p", {}, "仅限年满 18 周岁。抽取会将角色参考录音提交到你自己的百炼账号。试听和朗读按百炼用量计费。"),
    characters.length ? h("div.cast-nav", {},
      h("button.btn.soft", {onclick:()=>jump(board)}, icon("users"), "批量抽取"),
      pending && h("button.btn.primary", {onclick:()=>jump(pending)}, "查看抽取结果"),
      h("button.btn", {onclick:()=>jump(work)}, "单人试听与选择")) : null,
    group("百炼 API",
      reuse && h("div.link-voice", {}, h("b", {}, "使用当前百炼 API？"), h("p", {}, line ?
        "将替换单独填写的语音凭证。请确认两个 Key 属于同一百炼账号。" : "复用通讯线路的加密凭证，无需重新填写。更换线路后需重新确认。"), reuse),
      row(line ? line.source === "line" ? "已关联当前百炼 API" : "已经填好" : "还没有填写",
        line ? (line.hosted ? "账号加密托管 · " + new Date(line.expiresAt).toLocaleDateString("zh-CN") + " 到期。候选和已选音色随账号恢复。" : line.source === "line" ? "使用通讯线路的加密凭证。" : "仅保存在当前浏览器，" + new Date(line.expiresAt).toLocaleString("zh-CN") + " 到期。") : "使用已开通语音合成的北京地域 API Key。",
        line && h("button.btn.sm", {disabled:!!batch?.active, onclick: () => void removeLine(host) }, line.source === "line" ? "取消关联" : "删掉"),
        h(line || reuse ? "button.btn.sm" : "button.btn.sm.primary", { onclick: () => void openVoiceKey(host) }, line ? "换一个" : reuse ? "单独填写" : "填写")),
      line ? null : ios.available ? voiceHelp(host) : h("a.link.small.get-key", { href: CONSOLE, target: "_blank", rel: "noreferrer" }, "去阿里云百炼获取 Key", icon("go"))),
    group(`音色选择 · 已选好 ${chosen} / ${characters.length}`, pending,
      characters.length ? [h("div.voice-picker", {}, photo, h("label.field", {}, chooser)), work] : h("p.quiet", {}, "现在还没有角色开放声音。")),
    characters.length ? board : null,
    group("", h("details", {}, h("summary", {}, "声音复刻如何工作"), h("ol.howto", {},
      step("1", "声线库", host.state.config.voice_draw?.local_test
        ? "使用为本机测试准备的录音。每位角色的录音数量不同，抽完一轮可能会抽到同一段。"
        : "每位角色有多段参考录音。不同轮次可能抽到同一段，请确认你有权使用相关素材。"),
      step("2", "复刻", "点「抽一个」后，随机选取一段录音发给阿里云百炼复刻。审核完成后可以试听。"),
      step("3", "挑一个", "点「就是她了」切换音色，其他备选都还在。点「保留」可防止误删，取消保留后才能删除。"),
      step("4", "合成", "之后她说话时，使用 qwen-audio-3.1-tts-plus 合成，费用从你的百炼账户扣除。")),
      h("p.fine", {}, "语音凭证可以单独托管。关联已有线路时沿用线路的保存方式。声音存在你自己的百炼账号里。所有语音都标注「AI 语音」。"))),
    group("什么时候有声音",
      voice ? row("自动合成语音", autoNotice,
        toggle("自动合成语音", voice.automatic(), next => voice.setAutomatic(next))) : null,
      row("通讯器里请她发语音", "点输入框旁的「语音回复」，或者直接跟她说「发条语音」，她就回你一条语音。普通文字消息不会读出来。")),
    group("其他",
      line ? row("清理抽剩的声音", "删掉本站在你百炼账号里建过、现在没在用的声音。不花钱，不影响你自己建的声音。", h("button.btn.sm", { onclick: () => void clear() }, "清理")) : null,
      price ? h("a.sr.door", { href: price, target: "_blank", rel: "noreferrer" }, h("b", {}, "阿里云官方价格"), h("span", {}, icon("go"))) : null)];
}
