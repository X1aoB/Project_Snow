// 设置、用量和收藏夹的外框，以及几页简单的设置。重一点的页面各有自己的文件，点到才加载。
import { h, icon, loadOptionalModule, ask, sheet, toast, segmented, loadStyles, dayLabel } from "/ui/dom.js";
import { door, empty, face, group, row, toggle } from "/ui/parts.js";
import { closeLine, hostedPhone, KEEP, localPhone, localPhoneReady, needsHostingReview, phoneLetters, providerName, reviewHosting, useModel } from "/ui/line.js";
import { loadFeed, markUpdateRead, published } from "/ui/feed.js";
import { credit } from "/ui/circle-weather.js";
import { documentTitle, openDocument } from "/ui/legal.js";
import { groupWritingOn, notificationsOn, notificationsReady, setGroupWriting, setNotifications, setWriting, writingOn } from "/ui/news.js";
import { desktopName } from "/modules/client-device.mjs";
import { quietHours, invitationTime } from "/modules/proactive-clock.mjs";

const VERSION_NOTE = "非官方的同人应用，角色的话由 AI 生成，可能出错。";
const signedIn = host => host.state.account?.signed_in === true;
import { privateVoice, hasVoices as drawOffered } from "/ui/voice-access.js";
import { canInstall, openInstallGuide } from "/ui/web-app.js";
/** Saving a setting either works or puts the switch back and says so. */
const save = action => async next => { try { return await action(next) !== false; } catch { toast("没有存上，请再试一次。"); return false; } };
const left = time => { const hours = (time - Date.now()) / 3600000; return hours > 36 ? `还剩 ${Math.round(hours / 24)} 天` : hours > 1 ? `还剩 ${Math.round(hours)} 小时` : "快到期了"; };

// ---------- 通讯线路 ----------
const expiryText = time => new Date(time).toLocaleString("zh-CN", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" });
let hostedExpiry;

/** The state of a paid switch, next to its name. No word when there is nothing to settle. */
function pending(note) {
  const flag = h("span.flag", { hidden: true });
  return { flag, mark(text) { flag.textContent = text || ""; flag.hidden = !text; note.toggleAttribute("data-wait", Boolean(text)); } };
}

function accountLetterControl(host) {
  const note = h("small.account-letter-status", { role: "status" }, "正在核对后台来信许可……");
  const { flag, mark } = pending(note);
  note.refresh = () => paint(host.background.view());
  const retry = h("button.btn.sm", { hidden: true, onclick: () => void check() }, "重新检查");
  const confirm = ({ provider, model, replaceTicket }) => box.isConnected && ask({
    title: "允许后台主动来信？",
    body: [
      h("p", {}, "将使用　", h("bdi", {}, `${providerName(host, provider)} · ${model}`)),
      h("p", {}, "每封可能产生模型费用，关闭应用后仍会按计划调用。"),
      replaceTicket && h("p", {}, "开启时会先停止这台手机原有的短时托管来信。此版本可在重新打开应用后收信。"),
      h("p", {}, "每 2 小时至多 3 封，至少相隔 30 分钟，遵守免打扰时段。来信在账号收件箱加密保留 30 天。"),
      h("p", {}, "确认一次后持续到你在这里关闭，或登录、线路授权失效。系统通知需单独开启。")],
    action: "确认费用并开启", cancel: "先不开"
  }).then(ok => ok && box.isConnected);
  const button = toggle("后台主动来信", false, async enabled => {
    try {
      return await host.background.set(enabled, confirm);
    } catch (error) {
      toast(error.message === "record_session_changed" ? "登录、线路或免打扰设置已变化，请重新检查。"
        : error.message === "worker_unavailable" ? "后台服务暂不可用。"
        : enabled ? "未能确认开启状态，请重新检查。" : "尚未确认关闭，联网后请再检查。");
      return false;
    } finally { queueMicrotask(() => paint(host.background.view())); }
  }, { disabled: true });
  const box = h("div.sr", {}, h("div", {}, h("b", {}, "后台主动来信", flag), note, retry), button);
  let request = 0;
  function paint(info) {
    const canStop = info.enabled || info.pendingStop;
    const review = needsHostingReview(host);
    button.show(canStop);
    button.disabled = info.changing || !host.state.writerOwned || (!canStop && (review || !info.known || !info.canStart));
    retry.hidden = info.known && info.available && !info.pendingStop;
    mark(info.pendingStop ? "关闭待同步" : !info.known && "待核对");
    note.textContent = info.pendingStop ? "上次关闭尚未确认，线路仍可能产生费用。请联网后核对或再次关闭。"
      : !info.known ? "暂时无法确认服务器状态。已有授权仍可能产生费用，请联网后重新检查。"
      : info.enabled ? `${providerName(host, info.provider)} · ${info.model}。${info.available ?
        "关闭应用后仍会按计划来信，每封可能产生费用。" : "暂时无法确认后台运行状态，授权仍有效，仍可能产生费用。"}关闭此开关可撤销账号授权。`
      : !writingOn(host) ? "请先在「聊天」中打开「她们主动发消息」。"
      : host.state.account?.line && !host.state.model ? "请先为账号里的线路选择对话型号。"
      : review ? "请先确认上方的线路托管说明，再单独开启后台来信。"
      : !info.available ? "后台来信服务暂不可用。你仍可以正常聊天。"
      : !info.canStart ? "使用已登录的账号托管线路，选好型号后可开启。"
      : "关闭应用后仍会按计划来信。首次开启需确认费用，无需开启云记录。";
    if (info.pendingQuiet) note.textContent += PENDING_QUIET;
  }
  async function check() {
    const key = ++request;
    retry.disabled = true;
    const next = await host.background.refresh(true);
    if (key !== request || !box.isConnected) return;
    retry.disabled = false;
    paint(next);
  }
  void check();
  return box;
}

function deviceLetterControl(host) {
  const api = host.deviceLetters;
  const note = h("small.device-letter-status", { role: "status" });
  const { flag, mark } = pending(note);
  const visible = () => box.isConnected && host.deviceLetters === api && !box.closest("[hidden]");
  const check = h("button.btn.sm", { onclick: async () => {
    check.disabled = true;
    try {
      if (api.view().reason === "clock") await api.enable(visible, true);
      else await Promise.all([host.background?.refresh(true), api.refresh()]);
    } catch { toast("未能核对，稍后再检查。"); }
    finally { note.refresh(); }
  } });
  const button = toggle("本机后台来信", false, async enable => {
    try {
      if (enable) await api.enable(visible);
      else if (!await api.stop()) toast("关闭状态待确认，请联网后检查。");
    } finally { note.refresh(); }
    // Reflect the native result, including a cancelled confirmation or a
    // still-pending revoke. Do not revert it to the switch's previous value.
    return true;
  }, { disabled: true });
  const box = h("div.sr", {}, h("div", {}, h("b", {}, "本机后台来信", flag), note, check), button);
  note.refresh = () => {
    const info = api.view(), clock = info.reason === "clock" && info.enabled;
    const status = info.reason, expired = info.expiresAt && info.expiresAt <= Date.now();
    const end = info.expiresAt && !expired ? " · 有效至 " + expiryText(info.expiresAt) : "";
    button.show(!!info.enabled);
    button.disabled = info.changing || !info.known || (!info.enabled && !info.canStart);
    check.textContent = clock ? "确认时段" : "重新检查";
    check.disabled = info.changing || info.checking || (clock && (!info.offered || !writingOn(host)));
    check.hidden = !clock && info.known && !info.pending && info.accountKnown && info.available &&
      !expired && status !== "revoked";
    mark(info.changing ? "" : !info.known ? !info.checking && "待核对" : clock ? "已暂停" : info.pending && "待同步");
    note.textContent = info.changing ? "正在核对本机授权……"
      : !info.known ? (info.checking ? "正在读取本机设置……" : "暂时无法确认授权，已有许可仍可能计费。请重新检查。")
      : clock ? "免打扰设置或时区已变，来信已暂停。请确认新的时段，或关闭授权。"
      : info.pending ? "上次操作还在核对，暂不生成新来信。已经发出的请求仍可能计费。"
      : info.enabled && (!info.offered || !info.local || !writingOn(host) || expired) ?
        "原来的许可仍在本机，当前无法使用。可在此关闭并检查线路。"
      : info.enabled ? (info.available
        ? "系统允许后台刷新且钥匙串可用时尝试来信。每封可能产生费用，通知另行设置。"
        : "本机已授权，系统暂时无法在后台刷新。请检查系统设置。") + end
      : !info.offered ? "当前服务未开放本机来信。已关闭。"
      : !writingOn(host) ? "请先打开「聊天」中的「她们主动发消息」。"
      : info.accountActive ? "请先关闭账号托管线路的后台来信，再使用本机线路。"
      : !info.accountKnown ? "账号许可还没有核对完成，请联网后检查。"
      : status === "revoked" || status === "expired" || expired ? "上次许可已失效。请检查线路，重新开启需要再次确认。"
      : !info.local || status === "line" ? "请使用本机保存的有效线路并选好型号。仅本次使用和订阅配对无法在后台恢复。"
      : !info.available ? "请在系统设置中允许本应用在后台刷新，再重新检查。"
      : "使用本机保存的 " + providerName(host, host.state.provider) + " · " + host.state.model +
        "。由系统安排唤醒，无法保证按时送达。开启前需单独确认费用与收件箱保存范围。";
  };
  note.refresh();
  void api.refresh().then(() => note.refresh());
  return box;
}

function hostedControl(host) {
  const title = h("b", {}, "账号托管 · 正在核对"), note = h("small", { role: "status" }, "后台使用默认关闭。");
  const action = h("button.btn.sm", { disabled: true }, "查看状态");
  const control = h("div.sr", {}, h("div", {}, title, note), action);
  let busy = false;
  const confirm = async () => control.isConnected && await ask({ title: "允许后台使用托管线路？",
    note: "最长 2 小时，不自动续期。仅限这台手机本次登录的当前托管线路。每封来信调用一次模型，费用由你的厂商收取。仍需单独开启手机的后台主动来信。可在这里随时停止。",
    action: "确认费用并允许", cancel: "先不开" }) && control.isConnected;
  function paint(label, detail, button, operation) {
    title.textContent = label;
    note.textContent = detail;
    action.textContent = button;
    action.disabled = false;
    action.onclick = () => void update(operation);
  }
  async function update(operation) {
    if (busy) return;
    clearTimeout(hostedExpiry);
    busy = action.disabled = true;
    action.setAttribute("aria-busy", "true");
    try {
      const api = await loadOptionalModule("/modules/hosted-phone.mjs");
      if (operation && !control.isConnected) return;
      if (operation === "stop") {
        await api.stopHosted(host);
        paint("账号托管 · 已停止", "已停止后台恢复这条线路。前台主动消息可在「聊天」里关闭。", "允许 2 小时", "start");
        return;
      }
      const status = await api.hostedStatus(host, operation === "start" ? confirm : null);
      if (!control.isConnected) return;
      if (status.expires) {
        paint("账号托管 · 本次已允许", "最晚到 " + expiryText(status.expires) + "，不自动续期。每封调用一次模型，可能产生费用。", "停止授权", "stop");
        hostedExpiry = setTimeout(() => {
          if (control.isConnected && !busy)
            paint("账号托管 · 许可已到期", "需要继续时请手动确认。", "查看状态", null);
        }, Math.max(0, status.expires - Date.now()));
      } else if (status.reason) {
        paint("账号托管 · 后台使用未开启", "请检查本机存储、托管型号和「她们主动发消息」开关，再查看状态。", "查看状态", null);
      } else {
        paint("账号托管 · 后台使用未开启", "仅本机本次登录可用。每封调用一次模型，可能产生费用。到期需手动确认。", "允许 2 小时", "start");
      }
    } catch (error) {
      const reason = error.message === "record_session_changed" ? "登录、线路或免打扰设置已变化，请重新检查。"
        : error.message === "expired" ? "确认已过期，请重新检查。"
        : error.message === "time_zone" ? "未能确认本机时区，请检查手机设置。"
        : "未确认服务器状态，请检查网络后重查。";
      paint("账号托管 · 状态待确认", reason + "暂不想收到来信可先关闭手机的后台开关。", "重新检查", null);
    } finally {
      busy = false;
      action.removeAttribute("aria-busy");
    }
  }
  void update();
  return control;
}

// Only the native menu knows whether its own cost consent is active.
function letterAccess(host, ready, hosted, codex, permit) {
  const { state } = host, term = KEEP.find(([id]) => id === state.credentialRetention && id !== "tab")?.[1];
  const local = ready && !hosted && !codex && term;
  const device = localPhone(host);
  const expiry = Math.min(state.credentialExpiresAt, Date.parse(permit?.expiresAt));
  const status = !signedIn(host) ? "请先登录" : !ready ? "还没有接通线路"
    : hosted ? "账号托管，后台任务无法恢复" : codex ? "Codex 订阅，后台任务无法恢复"
    : !local ? "只这一次，后台任务无法恢复" : "本机线路 · 保存 " + term;
  const help = !signedIn(host) ? "在「设置 → 账号与记录」登录，无需开启云记录。"
    : !local ? "要在锁屏后继续尝试来信，接通时请勾选「记住」，取消「加密存到我的账号」。保存时限可在「高级」调整。"
    : !state.storageAvailable ? "本机存储不可用，后台任务无法恢复。"
    : !writingOn(host) ? "「她们主动发消息」已关闭。"
    : device ? !localPhoneReady(host) ? "当前服务未开放本机后台来信。"
      : (state.provider === host.constants.RELAY_PROVIDER ? "中转站 " + state.relayHost : providerName(host, state.provider)) +
        " · " + state.model + "。本机线路有效至 " + expiryText(state.credentialExpiresAt) + "。是否允许付费来信请查看手机菜单。"
    : permit?.enabled && permit.duration !== "tab" && expiry > Date.now()
      ? "本次来信许可最晚到 " + expiryText(expiry) + "。每次最长 7 天，后台不会续期。"
      : "暂无可恢复的来信许可。请在前台检查「她们主动发消息」，线路到期后需自行重新接通。";
  return group("后台主动来信", ready && hosted && signedIn(host) && hostedPhone(host) ? hostedControl(host) : row(status, help),
    signedIn(host) ? door("她们主动发消息", writingOn(host) ? "开 · 聊天设置" : "关 · 聊天设置", () => host.go("page", "chat"))
      : door("账号与记录", "去登录", () => host.go("page", "account")),
    device ? row("我的 → 手机通知与来信", !localPhoneReady(host) ? "本机付费来信暂不可用。仍可单独设置系统通知和常驻提醒。" : "点击「开启本机后台来信」并确认费用，也可以在这里关闭。换线、换型号、退出账号或线路到期后需重新确认。通知和常驻提醒可单独设置。系统省电或网络限制可能延迟送达。") :
    row("我的 → 手机通知与应用更新", "先检查「常驻后台提醒」，开启后再看「后台主动来信」。需单独确认费用，也可选「关闭后台主动来信」。计划、免打扰、网络和系统限制都会影响送达。"),
    door("去我的", "", () => host.go("page", "me")));
}

async function openModels(host, redraw) {
  const { pickModel } = await import("/ui/model-picker.js");
  await pickModel(host, async model => {
    await useModel(host, model);
    toast(`换成 ${model} 了`);
    redraw();
  });
}
async function linePage(host, redraw) {
  if (host.state.config?.offline_preview) return [
    h("h1", { tabIndex: -1 }, "通讯线路"),
    group("本机前瞻", row("已接通演示线路", "回复由本机模拟，无需填写 Key，不会产生模型费用。"),
      row("记录留在这台电脑", "登录、验证码和云端记录都在独立的本机环境里演示。请使用虚构的邮箱和测试密码。"))];
  const phone = phoneLetters(host), logic = phone && await host.logic();
  const { state } = host, ready = host.configured(), demo = state.credential === host.constants.LOCAL_DEMO_SESSION, hosted = state.credential.startsWith(host.constants.ACCOUNT_LINE), codex = state.provider === host.constants.SUBSCRIPTION_PROVIDER;
  const unfinished = !ready && state.credential && !demo && !codex && !state.model;
  const status = state.lineAnswered ? "已收到回复" :
    state.listedModels?.includes(state.model) ? "已获取模型，尚未收到回复" : "已选好模型，尚未验证对话";
  const name = demo ? "本机演示" : state.provider === host.constants.RELAY_PROVIDER ? `中转站 ${state.relayHost}` : providerName(host, state.provider), relay = state.config.providers.some(item => item.provider_id === host.constants.RELAY_PROVIDER);
  const where = hosted ? ["加密存在你的账号里", `换设备登录就能用，${left(state.credentialExpiresAt)}，到期自动删除。`] : state.credentialRetention === "tab" ? ["只在这个标签页", "关掉标签页就断开，服务器不存。"] : ["加密凭证存在这个浏览器里", `${left(state.credentialExpiresAt)}，服务器不存。`];
  const nativeLetters = host.deviceLetters && signedIn(host) && !demo &&
    (!hosted && !codex || host.deviceLetters.view().enabled || host.deviceLetters.view().pending);
  if (host.deviceLetters && !hosted && where && state.credentialRetention !== "tab")
    where[0] = "加密凭证保存在本机钥匙串";
  return [h("h1", { tabIndex: -1 }, "通讯线路"), h("p", {}, "角色的回复经由你自己的 AI 厂商账户生成，费用由厂商直接向你收取。"),
    h("section.grp.card", {}, icon("line"), h("div", {}, h("b", {}, ready ? name : "线路还没有接通"), h("small", {}, demo ? "聊天使用模拟回复。接入自己的 API 后切换为真实模型。" : ready ? `${status} · ${left(state.credentialExpiresAt)} · ${state.model}` : "两步就好")),
      h(ready && !demo ? "button.btn.sm" : "button.btn.primary", { onclick: () => void host.openConnect() }, demo ? "接入 API" : ready ? "换一条线路" : "接通线路"),
      (ready && !demo) || unfinished ? h("button.btn.sm.danger", { onclick: async () => {
        const session = state.account?.session_id, line = state.credential;
        if (!await ask({ title: "断开线路？", note: hosted ? "同时删除账号里托管的 Key，其他设备也无法再用它。聊天记录不受影响。" : "断开后不能聊天，聊天记录不受影响。", action: "断开", danger: true })) return;
        if (state.changingAccount || session !== state.account?.session_id || line !== state.credential) return;
        try { toast(await closeLine(host)); } catch { toast("没有断开，请再试一次。"); }
        redraw();
      } }, "断开") : null),
    !ready && !demo ? group("只有手机也能用", row("用自己的 API Key 无需配对电脑",
      "选择对应的服务商，填入 Key 并选好模型。在「消息」里找一位少女聊一句，收到回复后再开群聊或小聚。")) : null,
    unfinished ? group("还没有选择型号", row(where[0], "已按接通时的选择保留线路。可点「断开」撤销。",
      hosted ? h("button.btn.sm", { onclick: () => void openModels(host, redraw) }, "选择型号") : null)) : null,
    ready && needsHostingReview(host) ? group("账号线路托管", row("请确认托管说明",
      "无需重填 Key，不延长保存期限。后台来信和海姆圈自动互动各自确认费用。",
      h("button.btn.sm", { onclick: event => {
        const button = event.currentTarget;
        void reviewHosting(host, () => button.isConnected && !button.closest("[hidden]"));
      } }, "确认线路托管"))) : null,
    nativeLetters ? group("设备来信", deviceLetterControl(host),
      door("她们主动发消息", writingOn(host) ? "开 · 聊天设置" : "关 · 聊天设置", () => host.go("page", "chat"))) : null,
    host.background && !demo && signedIn(host) && (hosted || state.account?.line || !phone && !nativeLetters) ?
      group("账号来信", accountLetterControl(host),
        door("她们主动发消息", writingOn(host) ? "开 · 聊天设置" : "关 · 聊天设置", () => host.go("page", "chat"))) : null,
    phone && !demo && !(host.background && hosted) ? letterAccess(host, ready, hosted, codex, logic.proactive?.preferences()) : null,
    ready && !demo && !codex ? group("型号", row(state.model, "仅显示可用的对话模型，随时可以切换。", h("button.btn.sm", { onclick: () => void openModels(host, redraw) }, "换一个"))) : null,
    ready && !demo && !codex ? group("API Key 存在哪里", row(where[0], where[1]), hosted || !host.state.config.accounts?.enabled ? null : row("想换设备不用重填？", signedIn(host) ? "重新接通一次，勾选「加密存到我的账号」。" : "登录后重新接通一次，就能加密存到你的账号。", h("button.btn.sm", { onclick: () => signedIn(host) ? void host.openConnect() : host.go("page", "account") }, signedIn(host) ? "重新接通" : "去登录"))) : null,
    relay || host.subscription.enabled() ? group("其他接入方式", relay ? door("中转站", "", () => void host.openConnect({ relay: true })) : null, host.subscription.enabled() ? door("Codex 订阅", codex && ready ? "正在使用" : "", () => void import("/ui/codex.js").then(module => module.openCodex(host))) : null) : null];
}

// ---------- 聊天 ----------
const ZONES = { local: "跟随本机", "Asia/Shanghai": "北京", "Asia/Hong_Kong": "香港", "Asia/Taipei": "台北", "Asia/Tokyo": "东京",
  "Asia/Singapore": "新加坡", "America/New_York": "纽约", "America/Los_Angeles": "洛杉矶", "Europe/London": "伦敦", UTC: "UTC" };
const PENDING_QUIET = "免打扰时段待同步，后台仍可能按原时段来信并计费。联网后会再次核对。";
function quietSummary(host) {
  const { enabled, start, end, timeZone } = quietHours(host.state.featurePreferences);
  const choice = enabled ? `${start} 至 ${end} · ${ZONES[timeZone] || timeZone}` : "已关闭";
  return host.background?.view().pendingQuiet ? choice + "。" + PENDING_QUIET : choice;
}
function editQuietHours(host, redraw) {
  const prefs = quietHours(host.state.featurePreferences);
  const start = h("input", { type: "time", value: prefs.start, "aria-label": "开始时间" });
  const end = h("input", { type: "time", value: prefs.end, "aria-label": "结束时间" });
  const zones = new Set([...Object.keys(ZONES), prefs.timeZone, ...Intl.supportedValuesOf?.("timeZone") || []]);
  const zone = h("select", { "aria-label": "免打扰时区" }, [...zones].map(value =>
    h("option", { value, selected: value === prefs.timeZone }, ZONES[value] || value)));
  const preview = h("small", { "aria-live": "polite" });
  const update = () => {
    start.disabled = end.disabled = zone.disabled = !prefs.enabled;
    const invalid = !start.value || !end.value || start.value === end.value;
    confirm.disabled = prefs.enabled && invalid;
    if (!prefs.enabled) { preview.textContent = "全天都可以收到主动消息。"; return; }
    if (invalid) { preview.textContent = "请选择不同的开始和结束时间。"; return; }
    Object.assign(prefs, { start: start.value, end: end.value, timeZone: zone.value });
    const { time, quiet } = invitationTime({ viewPreferences: { quietHours: prefs } });
    preview.textContent = `所选时区现在是 ${time}，${quiet ? "正在免打扰" : "可以收到主动消息"}。${prefs.start > prefs.end ? "免打扰持续到第二天。" : ""}`;
  };
  const confirm = h("button.btn.primary", { onclick: async () => {
    confirm.disabled = true;
    try {
      await host.saveUiPreferences(current => ({ viewPreferences: { ...current.viewPreferences, quietHours: { ...prefs } } }), true);
      host.emit("quiet-hours-changed", {});
      box.close();
      redraw();
    } catch { toast("没有存上，请再试一次。"); confirm.disabled = false; }
  } }, "保存");
  for (const field of [start, end, zone]) field.oninput = field.onchange = update;
  const box = sheet({ title: "主动消息免打扰", note: "时段内她们不会主动来聊，也不会在群里开场。你发消息仍能得到回复，自己设的约定提醒照常显示。",
    body: [row("定时免打扰", "", toggle("定时免打扰", prefs.enabled, on => { prefs.enabled = on; update(); })),
      h("label.field", {}, "开始时间", start), h("label.field", {}, "结束时间", end),
      h("label.field", {}, "时区", zone), preview], foot: [confirm] });
  update();
}

const manageWorld = (host, emergency = false) => loadOptionalModule("/ui/review.js").then(module => module.openReview(host, { emergency }))
  .catch(() => toast("暂时无法打开管理页面，请稍后重试。"));

async function chatPage(host, redraw) {
  const offline = host.state.config?.offline_preview;
  const heim = host.state.config?.heim_circle?.auto_enabled && await loadOptionalModule("/ui/heim-auto.js")
    .then(module => module.settingsRows(host)).catch(() => null);
  const owner = host.state.account;
  const { state } = host, logic = await host.logic(), reading = logic.reading.preferences(), groups = Boolean(host.groups()), proactive = state.config?.proactive_messages?.enabled, speaking = groups && state.config?.group_chat?.features?.proactive ? await groupWritingOn(host) : false;
  return [h("h1", { tabIndex: -1 }, "聊天"), h("p", {}, signedIn(host) && state.account.records?.enabled ? "随时可以改，会跟着你的账号走。" : "随时可以改，只影响这台设备。"),
    group("日期", row("新的一天怎么聊", "单聊、群聊和小聚都适用，按香港时间 0 点换天。记忆、关系和约定一直保留。", segmented("新的一天怎么聊", [["start_today", "从今天开始"], ["continue_previous", "接着昨天聊"]], state.dayContinuityPreference, save(async next => { state.dayContinuityPreference = next; await host.saveConversationPreferences(); host.renderTimeline({ preserveScroll: true }); })))),
    group("主动发消息",
      proactive ? row("她们主动发消息", `空闲时，任意两小时内最多 3 位不同的角色来找你，至少相隔 30 分钟。${state.config?.accounts?.enabled ? "登录后各设备共用次数。" : ""}${offline ? "这里使用本机模拟。" : "每条调用一次线路。"}`, toggle("她们主动发消息", writingOn(host), save(next => setWriting(host, next)))) : null,
      localPhone(host) ? row("后台主动来信", (localPhoneReady(host) ? "在「手机通知与来信」单独确认本机来信费用或关闭。" : "本机付费来信暂不可用，通知可在「手机通知与来信」设置。") +
        (host.background && signedIn(host) ? "账号托管来信请到「通讯线路」设置。" : "") +
        "通知与常驻提醒可独立开关。", h("button.btn.sm", { onclick: () => host.go("page", "line") }, "查看线路")) :
      host.background && signedIn(host) ? row("后台主动来信", "在「通讯线路」中单独确认费用或关闭。关闭「她们主动发消息」也会停止后台调用。系统通知可单独设置。",
        h("button.btn.sm", { onclick: () => host.go("page", "line") }, "查看线路")) :
      phoneLetters(host) ? row("后台主动来信", (hostedPhone(host) ? "登录后可为托管线路单独授权 2 小时，或使用本机有时限的线路。" : "需要登录并使用本机有时限的线路。") + "在「手机通知与应用更新」单独确认费用或关闭。只允许通知或开启「来信到时提醒」不会开启后台调用。", h("button.btn.sm", { onclick: () => host.go("page", "line") }, "查看线路")) : null,
      groups && state.config?.group_chat?.features?.proactive ? row("群里主动说话", "空闲时她们会自己找话题聊。在群资料里单独设间隔。所有群每天合计最多 2 轮，至少相隔 30 分钟。每轮最多 3 人发言，最多调用 4 次聊天线路，可能产生费用。", toggle("群里主动说话", speaking, save(next => setGroupWriting(host, next)))) : null,
      proactive || state.config?.group_chat?.features?.proactive ? row("主动消息免打扰", h("span.quiet-status", { role: "status" }, quietSummary(host)),
        h("button.btn.sm", { onclick: () => editQuietHours(host, redraw) }, "调整时段")) : null,
      row("约定提醒", "到点在页面和系统通知里提醒，不产生费用。", toggle("约定提醒", logic.reminders.preferences().enabled, save(next => logic.reminders.setPreferences({ enabled: next }))))),
    ...(heim?.length ? [group("海姆圈", ...heim)] : []),
    ...(owner?.signed_in && owner.account?.role === "admin" && owner.world_review?.available && owner.world_review.online
      ? [group("世界圈", row("紧急只读", "仅站长可用。验证身份后，可暂停或恢复所有玩家的发言。",
        h("button.btn.sm", { onclick: () => manageWorld(host, true) }, "验证并设置")))] : []),
    group("对话",
      row("自动整理前情", offline ? "每 12 轮演示一次整理流程，使用本机示例摘要。" : "每 12 轮整理一次，让她记得前面聊过什么。每次多调用一次线路。", toggle("自动整理前情", state.autoSummaryEnabled, save(async next => { state.autoSummaryEnabled = next; if (!next) host.cancelBackgroundSummaries(); await host.saveConversationPreferences(); }))),
      row("显示每轮用量", "在消息下面显示这一轮调用了几次。", toggle("显示每轮用量", state.featurePreferences?.usagePreferences?.showUsage === true, save(async next => { await logic.usage.setPreferences({ showUsage: next }); host.renderTimeline({ preserveScroll: true }); })))),
    group("面对面的台词",
      row("文字速度", "", segmented("文字速度", [["slow", "慢"], ["normal", "标准"], ["fast", "快"], ["instant", "立即"]], reading.textSpeed, save(next => logic.reading.setPreferences({ textSpeed: next })))),
      row("自动翻页停留", "", segmented("自动翻页停留", [["short", "短"], ["normal", "标准"], ["long", "长"]], reading.autoDelay, save(next => logic.reading.setPreferences({ autoDelay: next })))),
      row("显示「跳过」按钮", drawOffered(host) ? "面对面和小聚时可点「跳过」立即显示台词并停止当前语音。关闭时，轻触对白框也不会打断语音。" : "在面对面与小聚的对白框里显示「跳过」，点一下就能看完当前页。", toggle("显示「跳过」按钮", reading.skipEnabled, save(async next => {
        await logic.reading.setPreferences({ skipEnabled: next });
        host.emit("skip-setting", {});
      }))),
      row("快进已读台词", "需先显示「跳过」按钮。点一下会显示完当前页，再点会略过已读的页，停在没读过的台词。关闭快进后每次只翻一页。", toggle("快进已读台词", reading.fastForwardRead, save(next => logic.reading.setPreferences({ fastForwardRead: next })))))];
}

// ---------- 显示与通知 ----------
const TONES = [["system", "跟随系统", "linear-gradient(104deg, #cfe6fb 50%, #16263a 50.6%)"], ["auto", "跟随时段", "linear-gradient(104deg, #fbdcb4, #cfe6fb 36%, #8fa6d6 64%, #16263a 92%)"], ["light", "亮色", "linear-gradient(180deg, #c6e1fa, #eef6fe)"], ["dark", "深色", "linear-gradient(180deg, #0f1b29, #243850)"]];
async function nativeNotices(host) {
  const known = signedIn(host) ? await host.notificationState() : null;
  const text = !signedIn(host) ? "登录后可设置本机来信提醒。"
    : known === null ? "暂时无法读取本机状态，请使用顶部铃铛查看。"
    : "与顶部铃铛共用设置。开启后，本机向小吉终端登记安装标识、推送环境、Apple 推送令牌及其摘要和授权编号。关闭时按原会话编号撤销。锁屏不显示正文。后台来信与费用在「通讯线路」单独管理。";
  const local = known !== null && host.noticeControls && await host.noticeControls.state();
  const permission = { allowed: "系统已允许通知", denied: "系统未允许通知", unknown: "系统权限待确认" };
  const registration = {
    off: "本机未登记", pending: "正在登记本机", ready: "已登记本机", failed: "本机登记失败", revoking: "正在确认撤销登记",
  };
  const status = local ? permission[local.permission] + "，" + registration[local.registration] + "。" : "";
  const remote = row("系统通知", status + text, known === null ? null : toggle("系统通知", known, save(async next => {
    const saved = await host.nativeNotifications(next);
    if (!saved) return false;
    return await host.notificationState() === next;
  })));
  if (!local) return remote;
  const plan = toggle("来信到时提醒", local.reminder, save(async next => {
    if (!await host.noticeControls.toggle(next)) return false;
    const saved = await host.noticeControls.state();
    host.emit("native-notifications-changed", {});
    return saved?.reminder === next;
  }));
  const rows = [remote, row("来信到时提醒",
    "仅提醒你打开终端看看，不代表收到新消息。按本机计划避开免打扰时段，不调用模型。使用账号后台来信时暂停。", plan)];
  const records = host.noticeControls.records, statusRecords = await records?.read();
  if (statusRecords) {
    const available = statusRecords.available && statusRecords.synced;
    const hint = statusRecords.pending ? "尚未确认本机已停用，将在页面恢复时再试。"
      : !statusRecords.available ? "请在系统设置里允许后台 App 刷新和通知。"
      : !statusRecords.synced ? "在本机开启记录同步并完成一次同步后可用。"
      : statusRecords.enabled && !statusRecords.ready ? "等待下一次同步。" : "";
    rows.push(row("跨设备消息提醒", hint +
      "系统安排刷新时，检查其他设备同步的新消息。遵循免打扰和群静音设置，通知不含正文，不调用模型。",
    statusRecords.enabled || available ? toggle("跨设备消息提醒", statusRecords.enabled,
      save(next => records.toggle(next))) : null));
  }
  return rows;
}

async function viewPage(host) {
  const { state } = host, view = () => state.featurePreferences?.viewPreferences || {}, sample = host.currentCharacter() || state.characters[0];
  const change = patch => save(async next => { await host.saveUiPreferences({ viewPreferences: { ...view(), [patch]: next } }); host.syncReadingSize(); });
  const tones = h("div.rcards", { role: "radiogroup", "aria-label": "外观" }), paint = () => { for (const card of tones.children) { const on = card.dataset.tone === host.tonePreference(); card.setAttribute("aria-checked", String(on)); card.tabIndex = on ? 0 : -1; } };
  tones.append(...TONES.map(([id, label, picture]) => h("button", { role: "radio", dataset: { tone: id }, onclick: () => { if (id === "auto") host.localPreferences.removeItem(host.TONE_KEY); else host.localPreferences.setItem(host.TONE_KEY, id); host.syncInterfaceTone(); paint(); } }, h("i", { style: { background: picture } }), h("span", {}, label))));
  paint();
  const motion = host.localPreferences.getItem("project-snow-public:motion") || "auto";
  return [h("h1", { tabIndex: -1 }, nameOf(host, "view")), h("p", {}, "只影响这台设备。台词出现的速度在「聊天」里改。"),
    group("外观", tones),
    group("文字", row("字号", "", segmented("字号", [["small", "小"], ["normal", "标准"], ["large", "大"], ["larger", "特大"]], view().textSize || "normal", change("textSize"))),
      h("div.sample", { dataset: { snowCharacter: sample?.character_id || "" }, "aria-hidden": "true" }, sample && face(host, sample), h("div.content-message", {}, "天气真好。要不要一起去观景区看看？")),
      row("消息间距", "", segmented("消息间距", [["tight", "紧凑"], ["normal", "标准"], ["loose", "宽松"]], view().spacing || "normal", change("spacing")))),
    group("立绘与动态",
      state.config?.group_chat?.features?.spine ? row("显示动态立绘", "关闭后使用静态立绘，更省电。", toggle("显示动态立绘", state.featurePreferences?.dynamicPortraits !== false, save(async next => { await host.saveUiPreferences({ dynamicPortraits: next }); host.renderStage(); }))) : null,
      row("动态效果", "系统开启「减少动态」时自动减弱。", segmented("动态效果", [["auto", "完整"], ["light", "轻量"], ["off", "关闭"]], motion, next => { host.localPreferences.setItem("project-snow-public:motion", next); host.applyMotionPreference(); }))),
    group("通知",
      drawOffered(host) ? door("角色声音", privateVoice(host) ? "已导入的百炼音色" : "百炼 Key、给她抽声音", () => host.go("page", "voices")) : null,
      localPhone(host) ? row("手机通知与来信",
        "本机来信、通知与常驻提醒在手机应用的同名入口分开设置。允许通知不会开启付费来信。",
        h("button.btn.sm", { onclick: () => host.go("page", "chat") }, "聊天设置")) :
      phoneLetters(host) ? row("手机通知与应用更新", host.background ?
        "在手机应用的同名入口管理本机通知和常驻后台提醒。账号后台来信的许可与费用在「通讯线路」里单独设置。" :
        "在手机应用的同名入口管理通知和后台主动来信。允许通知不会自动开启后台调用。", h("button.btn.sm", { onclick: () => host.go("page", "chat") }, "聊天设置")) : null,
      host.nativeNotifications ? await nativeNotices(host) :
      phoneLetters(host) && !notificationsReady() ? null : row("系统通知", desktopName() ? notificationsReady() ?
        "应用运行时可提醒来信和约定，不显示正文。每次启动需重新允许。系统专注模式可能隐藏通知。" : "当前系统不支持通知。" :
        notificationsReady() ? "页面在后台时，她来消息或约定到点会通知你，只显示是谁，不显示内容。" : "这个浏览器不支持系统通知。", toggle("系统通知", notificationsOn(host), save(next => setNotifications(host, next)), { disabled: !notificationsReady() })))];
}

// ---------- 隐私与关于 ----------
function updateGroups(host, updates) {
  if (!updates.length) return [group("更新了什么", h("p.prose", {}, "更新内容没有读出来，过一会儿再看。"))];
  const [latest, ...older] = updates.slice(0, 8);
  const visible = line => {
    const config = host.state.config;
    if (line.startsWith("海姆圈 · ")) return config?.heim_circle?.enabled;
    if (line.startsWith("互动与天气 · ")) return config?.heim_circle?.auto_enabled;
    if (line.startsWith("世界圈 · ")) return config?.world_circle?.direct_publish;
    if (line.startsWith("发张图 · ")) return config?.image_input?.enabled;
    if (line.startsWith("角色声音 · ")) return Boolean(host.state.config?.voice_draw?.characters?.length);
    if (line.startsWith("手机与电脑 · ")) return Boolean(host.state.config?.accounts?.enabled);
    return true;
  };
  const notice = (item, open = false) => h("details.release-note", { open },
    h("summary", {}, item.title, h("small", {}, dayLabel(Date.parse(item.published_at)))),
    item.summary && h("p", {}, item.summary),
    h("ul", {}, item.items.filter(visible).map(line => h("li", {}, line))));
  return [group("更新了什么", notice(latest, true)),
    older.length ? group("过往更新", older.map(item => notice(item))) : null];
}

async function aboutPage(host) {
  const offline = host.state.config?.offline_preview;
  const [feed, build] = await Promise.all([loadFeed(host.state.config).catch(() => null), host.api("/build-info", { timeoutMs: 8000 }).catch(() => ({}))]);
  const version = /^\d+\.\d+\.\d+$/.test(build?.app_version) ? build.app_version : "读取失败";
  const statistics = document.getElementById("snow-statistics-settings-host");
  if (statistics) statistics.hidden = !statistics.childElementCount;
  const content = [h("h1", { tabIndex: -1 }, "隐私与关于"), h("p", {}, offline ? "本机前瞻使用预写的示例回复。正式版协议和公告仅供查阅。" : VERSION_NOTE),
    ...updateGroups(host, feed ? published(feed) : []),
    group("说明和协议", tourEntry(host), installEntry(host), h("a.sr.door", { href: "/privacy/" }, h("b", {}, "隐私与素材说明"), h("span", {}, icon("chev"))), host.state.config?.accounts?.enabled ? ["terms", "privacy", "key_hosting"].map(name => door(documentTitle(name), "", () => void openDocument(name))) : null),
    offline ? group("本机前瞻", door("写反馈", "仅存本机", () => void host.openFeedback())) :
      group("告诉我们", door("写反馈", "", () => void host.openFeedback())),
    statistics, group("关于", row("版本", version), !offline && h("a.sr.door", { href: "https://xiaob.dev/projects/project-snow/", target: "_blank", rel: "noreferrer" }, h("b", {}, "项目介绍和源代码"), h("span", {}, icon("go"))), host.state.config?.heim_circle?.enabled && h("p.prose", {}, credit()))];
  return { content, feed };
}

const tourEntry = (host, mark) => door("小吉教程", "继续或回看", () => void loadOptionalModule("/ui/xiaoji.js")
  .then(module => module.showTour(host)).catch(() => toast("教程没有加载出来，请稍后再试。")), mark);

// Already opened from the home screen, or inside an official app: nothing to add.
const installEntry = (host, mark) => canInstall() ? door("添加到主屏幕", "", () => openInstallGuide(host), mark) : null;

// Keep only the counts in the visible owner settings. No inbox in device
// storage, service-worker push, email, or traffic from regular accounts.
function watchCases(host, label) {
  if (!label) return null;
  const session = host.state.account?.session_id;
  const original = label.textContent;
  let timer, inflight, again = false, closed = false;
  const current = () => {
    const me = host.state.account;
    return !closed && label.isConnected && me?.signed_in && me.session_id === session &&
      me.account?.role === "admin" && me.world_review?.online && !me.account.purge_after_ms;
  };
  const render = (message, waiting = false) => {
    label.classList.toggle("waiting", waiting);
    if (label.textContent !== message) label.textContent = message;
  };
  function reset() {
    clearTimeout(timer);
    inflight?.abort();
    render(original);
  }
  async function update() {
    if (!current() || document.hidden || !navigator.onLine) return reset();
    if (inflight) { again = true; return; }
    clearTimeout(timer);
    const controller = inflight = new AbortController();
    let revoked = false;
    try {
      const { reports, appeals } = await host.v2("/world/review-notice", {
        method: "POST", headers: { "X-Snow-Record-Session": session }, body: "{}",
        signal: controller.signal, cache: "no-store", redirect: "error"
      });
      if (!current() || controller.signal.aborted || document.hidden) return;
      if (![reports, appeals].every(n => Number.isInteger(n) && n >= 0 && n <= 100)) throw Error();
      const count = n => n === 100 ? "99+" : n;
      const labels = [reports && "举报 " + count(reports), appeals && "申诉 " + count(appeals)].filter(Boolean);
      render(labels.join(" · ") || "暂无待处理", labels.length > 0);
    } catch (error) {
      revoked = [401, 403, 409].includes(error.httpStatus);
      if (current()) render(original);
    } finally {
      inflight = null;
      if (revoked) stop();
      else if (current() && !document.hidden && navigator.onLine)
        timer = setTimeout(update, again ? 0 : 60000);
      again = false;
    }
  }
  const refresh = host.on("world-cases-changed", update);
  const changed = host.on("account-changed", () => { if (!current()) stop(); });
  const events = [[document, "visibilitychange", update], [window, "pageshow", update],
    [window, "pagehide", reset], [window, "online", update], [window, "offline", reset]];
  function stop() {
    if (closed) return;
    closed = true;
    reset(); refresh(); changed();
    for (const [target, name, handler] of events) target.removeEventListener(name, handler);
  }
  for (const [target, name, handler] of events) target.addEventListener(name, handler);
  void update();
  return stop;
}

// ---------- 手机上的「我的」 ----------
function mePage(host) {
  const { state } = host, me = state.account?.signed_in ? state.account : null, words = (options, value) => options.find(([id]) => id === value)?.[1] || "", view = state.featurePreferences?.viewPreferences || {}, page = name => () => host.go("page", name);
  const holder = document.createElement("template");
  holder.innerHTML = host.analystAvatarMarkup();
  return [h("h1", { tabIndex: -1 }, "我的"),
    h("button.grp.card", { onclick: page("account") }, holder.content, h("div", {}, h("b", {}, me?.account.username || (me || !host.state.config?.accounts?.enabled ? "分析员" : "还没登录")), h("small", {}, me ? host.recordStatus() : host.state.config?.accounts?.enabled ? "登录或注册" : "")), icon("chev")),
    me?.world_review?.available && me.account.role === "admin" ? group("", door(me.world_review.online ? "世界圈管理" : "审核中心", me.world_review.online ? h("span.world-notice", { role: "status" }, "仅站长") : "世界圈",
      () => manageWorld(host), "shield")) : null,
    group("", door("收藏夹", "", page("favorites"), "star"), door("用量", "", page("usage"), "bars"),
      tourEntry(host, "smile"), installEntry(host, "dev")),
    group("设置", door("通讯线路", state.credential === host.constants.LOCAL_DEMO_SESSION ? "接入 API" : host.configured() ? "已接通" : "还没有接通", page("line"), "line"), door("聊天", state.dayContinuityPreference === "start_today" ? "从今天开始" : "接着昨天聊", page("chat"), "msg"),
      drawOffered(host) ? door("角色声音", privateVoice(host) ? "已导入的百炼音色" : "声音复刻与抽奖", page("voices"), "mic") : null,
      door(nameOf(host, "view"), words(TONES, host.tonePreference()) + (view.textSize && view.textSize !== "normal" ? " · 字号已调" : ""), page("view"), "eye"), door(nameOf(host, "account"), "", page("account"), "user"), door("隐私与关于", state.update ? "有更新" : "", page("about"), "shield"))];
}

const PAGES = { account: ["user", "账号与记录"], line: ["line", "通讯线路"], voices: ["mic", "角色声音"], chat: ["msg", "聊天"], view: ["eye", "显示与通知"], about: ["shield", "隐私与关于"], usage: ["bars", "用量"], favorites: ["star", "收藏夹"] };
const nameOf = (host, id) => id === "account" && !host.state.config?.accounts?.enabled ? "聊天记录" : PAGES[id]?.[1] || "我的";
const offered = (host, name) => name === "voices" ? drawOffered(host) : name === "me" || Object.hasOwn(PAGES, name);
const REDRAWN_BY = { usage: ["account-changed"], view: ["voices-changed"], voices: ["voices-changed", "line-changed", "account-changed"], account: ["account-changed", "cloud-changed"], line: ["account-changed", "line-changed"], me: ["account-changed", "line-changed", "cloud-changed"] };
let run = 0, listening = false, shown = { name: "", redraw: null }, stopBudget, stopCases;

export async function showPage(host, root, wanted, initiator = document.activeElement) {
  const mine = ++run;
  if (wanted === "heim" || wanted === "world") {
    if (location.hash !== "#circles/" + wanted) return host.go("circles", wanted, { replace: true });
    const [circles] = await Promise.all([loadOptionalModule("/ui/circle-page.js"),
      loadStyles("/ui/panels.css"), loadStyles("/ui/forms.css"), loadStyles("/ui/circles.css")]);
    if (mine === run && !root.hidden && location.hash === "#circles/" + wanted)
      circles.showCircles(host, root, wanted, initiator);
    return;
  }
  await Promise.all([loadStyles("/ui/panels.css"), loadStyles("/ui/forms.css")]);
  // Initial registration can publish the account before the guest data handoff
  // finishes, even before this page's account listener exists.
  if (wanted === "chat" && host.state.accountReady) await host.state.accountReady;
  if (mine !== run || root.hidden) return;
  const phone = matchMedia("(max-width: 820px)").matches, name = wanted === "me" ? phone ? "me" : "account" : PAGES[wanted] && offered(host, wanted) ? wanted : "account", same = shown.name === name;
  const redraw = () => { if (!root.hidden && shown.name === name) void showPage(host, root, name); };
  shown = { name, redraw, route: location.hash };
  if (!listening) {
    listening = true;
    host.on("route-changed", ({ view }) => {
      if (view !== "page" || location.hash !== shown.route) {
        stopBudget?.();
        stopBudget = null;
        stopCases?.();
        stopCases = null;
        ++run;
        // Invalidate the previous page before its login or sync callbacks can redraw over the next one.
        shown = { name: "", redraw: () => {} };
      }
    });
    host.on("account-changed", ({ signedIn }) => {
      if (shown.name === "view" && host.nativeNotifications || shown.name === "chat" && !signedIn) shown.redraw();
      // An adopted guest account may still be restoring its settings.
      const ready = host.state.accountReady;
      if (signedIn && ready) void ready.then(() => {
        if (!root.hidden && host.state.account?.signed_in) shown.redraw();
      });
    });
    for (const type of ["account-changed", "line-changed", "cloud-changed", "voices-changed"]) host.on(type, () => { if (REDRAWN_BY[shown.name]?.includes(type)) shown.redraw(); });
    for (const event of ["native-notifications-changed", "record-alerts-changed"]) host.on(event, () => {
      if (shown.name === "view" && host.nativeNotifications) shown.redraw();
    });
    host.on("device-letters-changed", () => root.querySelector(".device-letter-status")?.refresh());
    host.on("background-clock-changed", () => {
      const quiet = root.querySelector(".quiet-status");
      if (quiet) quiet.textContent = quietSummary(host);
      root.querySelector(".account-letter-status")?.refresh();
    });
    host.on("proactive-changed", () => {
      if (shown.name === "line" && phoneLetters(host) && !host.state.credential.startsWith(host.constants.ACCOUNT_LINE)) shown.redraw();
    });
  }
  const statistics = document.getElementById("snow-statistics-settings-host"), item = id => h("button", { "aria-current": id === name ? "page" : null, onclick: () => host.go("page", id, { replace: true }) }, icon(PAGES[id][0]), nameOf(host, id));
  // Signing in, or the first answer of the server, can add a page.
  const lists = [["account", "line", "voices", "chat", "view", "about"], ["usage", "favorites"]].map(list => list.filter(id => offered(host, id))), drawn = `${name}:${lists.join(":")}`;
  const navigation = () => h("nav.pnav", { "aria-label": "设置", dataset: { drawn } }, h("h2", {}, "设置"), lists[0].map(item), h("hr"), lists[1].map(item));
  let body = root.querySelector(".pbody");
  if (!body || !same) {
    if (root.contains(statistics)) { statistics.hidden = true; document.body.append(statistics); }
    body = h("div.pbody", {}, h("span.loader", { role: "status", "aria-label": "正在打开" }));
    root.setAttribute("aria-label", nameOf(host, name));
    root.replaceChildren(navigation(), body);
  } else if (root.querySelector(".pnav").dataset.drawn !== drawn) root.querySelector(".pnav").replaceWith(navigation());
  const draw = { me: mePage, line: linePage, chat: chatPage, view: viewPage, voices: async () => (await loadOptionalModule("/ui/voices.js")).voicesPage(host), account: async () => (await loadOptionalModule("/ui/account.js")).accountPage(host, redraw),
    usage: async () => (await loadOptionalModule("/ui/usage.js")).usagePage(host), favorites: async () => (await loadOptionalModule("/ui/favorites.js")).favoritesPage(host, redraw) }[name];
  let content, feed;
  try {
    if (name === "about") ({ content, feed } = await aboutPage(host));
    else content = await draw(host, redraw);
  }
  catch (error) {
    if (mine !== run) return;
    content = [h("h1", { tabIndex: -1 }, nameOf(host, name)), empty(...(error?.message === "sign_in_required" ? ["user", "登录已经过期", "重新登录后，这里会接着显示。"] : ["globe", "没有加载出来", "请检查网络，再试一次。"]),
      h("button.btn", { onclick: async () => { if (error?.message === "sign_in_required") await host.loadAccount(); redraw(); } }, "重试"))];
  }
  if (mine !== run || root.hidden) return;
  const scroll = same ? body.scrollTop : 0, typing = same && body.contains(document.activeElement) && document.activeElement.matches("input, textarea");
  // A late boot redraw must not replace a switch with an older snapshot
  // while its server preference and local storage write are still pending.
  if (typing || (same && name === 'chat' && body.querySelector('[role=switch][aria-busy]'))) return;
  if (phone && name !== "me") {
    // The way back and the name share one row that stays in reach while the page scrolls.
    const back = h("button.ib.plain.page-back", { "aria-label": "回到我的", onclick: () => host.go("page", "me") }, icon("back"));
    const title = content.map(node => node?.matches?.("h1") ? node : node?.querySelector?.("h1")).find(Boolean);
    content = [h("header.page-top", {}, back, title), ...content.filter(node => node !== title)];
  }
  stopBudget?.();
  stopCases?.();
  body.replaceChildren(...content.filter(Boolean));
  stopCases = watchCases(host, body.querySelector(".world-notice"));
  stopBudget = body.querySelector(".heim-budget")?.watchBudget();
  // A late response after navigation must not consume the unread notice.
  if (feed && body.querySelector(".release-note[open]")) {
    markUpdateRead(feed, host.localPreferences);
    host.state.update = null;
  }
  host.bindAvatarImages(body);
  body.scrollTop = scroll;
  // A slow settings import must not take focus away from a subsequent
  // keyboard action on the navigation rail.
  if (!same && (document.activeElement === initiator || document.activeElement === document.body))
    body.querySelector("h1")?.focus({ preventScroll: true });
}
