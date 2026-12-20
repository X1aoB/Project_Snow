// 设置、用量和收藏夹的外框，以及几页简单的设置。重一点的页面各有自己的文件，点到才加载。
import { h, icon, loadOptionalModule, ask, sheet, toast, segmented, loadStyles, dayLabel } from "/ui/dom.js";
import { door, face, group, row, toggle } from "/ui/parts.js";
import { closeLine, hostedPhone, KEEP, phoneLetters, providerName, useModel } from "/ui/line.js";
import { loadFeed, markUpdateRead, published } from "/ui/feed.js";
import { documentTitle, openDocument } from "/ui/legal.js";
import { groupWritingOn, notificationsOn, notificationsReady, setGroupWriting, setNotifications, setWriting, writingOn } from "/ui/news.js";
import { quietHours, invitationTime } from "/modules/proactive-clock.mjs";

const VERSION_NOTE = "非官方的同人应用，角色的话由 AI 生成，可能出错。";
const signedIn = host => host.state.account?.signed_in === true;
import { privateVoice, hasVoices as drawOffered } from "/ui/voice-access.js";
/** Saving a setting either works or puts the switch back and says so. */
const save = action => async next => { try { return await action(next) !== false; } catch { toast("没有存上，请再试一次。"); return false; } };
const left = time => { const hours = (time - Date.now()) / 3600000; return hours > 36 ? `还剩 ${Math.round(hours / 24)} 天` : hours > 1 ? `还剩 ${Math.round(hours)} 小时` : "快到期了"; };

// ---------- 通讯线路 ----------
const expiryText = time => new Date(time).toLocaleString("zh-CN", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" });
let hostedExpiry;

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

// Native permission is per plan. Never infer its state from the line grant.
function letterAccess(host, ready, hosted, codex, permit) {
  const { state } = host, term = KEEP.find(([id]) => id === state.credentialRetention && id !== "tab")?.[1];
  const local = ready && !hosted && !codex && term;
  const expiry = Math.min(state.credentialExpiresAt, Date.parse(permit?.expiresAt));
  const status = !signedIn(host) ? "请先登录" : !ready ? "还没有接通线路"
    : hosted ? "账号托管，后台任务无法恢复" : codex ? "Codex 订阅，后台任务无法恢复"
    : !local ? "只这一次，后台任务无法恢复" : "本机线路 · 保存 " + term;
  const help = !signedIn(host) ? "在「设置 → 账号与记录」登录，无需开启云记录。"
    : !local ? "要在锁屏后继续尝试来信，接通时请勾选「记住」，取消「加密存到我的账号」。保存时限可在「高级」调整。"
    : !state.storageAvailable ? "本机存储不可用，后台任务无法恢复。"
    : !writingOn(host) ? "「她们主动发消息」已关闭。"
    : permit?.enabled && permit.duration !== "tab" && expiry > Date.now()
      ? "本次来信许可最晚到 " + expiryText(expiry) + "。每次最长 7 天，后台不会续期。"
      : "暂无可恢复的来信许可。请在前台检查「她们主动发消息」，线路到期后需自行重新接通。";
  return group("后台主动来信", ready && hosted && signedIn(host) && hostedPhone(host) ? hostedControl(host) : row(status, help),
    signedIn(host) ? door("她们主动发消息", writingOn(host) ? "开 · 聊天设置" : "关 · 聊天设置", () => host.go("page", "chat"))
      : door("账号与记录", "去登录", () => host.go("page", "account")),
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
  const name = demo ? "本机演示" : state.provider === host.constants.RELAY_PROVIDER ? `中转站 ${state.relayHost}` : providerName(host, state.provider), relay = state.config.providers.some(item => item.provider_id === host.constants.RELAY_PROVIDER);
  const where = hosted ? ["加密存在你的账号里", `换设备登录就能用，${left(state.credentialExpiresAt)}，到期自动删除。`] : state.credentialRetention === "tab" ? ["只在这个标签页", "关掉标签页就断开，服务器不存。"] : ["加密凭证存在这个浏览器里", `${left(state.credentialExpiresAt)}，服务器不存。`];
  return [h("h1", { tabIndex: -1 }, "通讯线路"), h("p", {}, "角色的回复经由你自己的 AI 厂商账户生成，费用由厂商直接向你收取。"),
    h("section.grp.card", {}, icon("line"), h("div", {}, h("b", {}, ready ? name : "线路还没有接通"), h("small", {}, demo ? "聊天使用模拟回复。接入自己的 API 后切换为真实模型。" : ready ? `已接通，${left(state.credentialExpiresAt)} · ${state.model}` : "两步就好")),
      h(ready && !demo ? "button.btn.sm" : "button.btn.primary", { onclick: () => void host.openConnect() }, demo ? "接入 API" : ready ? "换一条线路" : "接通线路"),
      (ready && !demo) || unfinished ? h("button.btn.sm.danger", { onclick: async () => {
        const session = state.account?.session_id, line = state.credential;
        if (!await ask({ title: "断开线路？", note: hosted ? "同时删除账号里托管的 Key，其他设备也无法再用它。聊天记录不受影响。" : "断开后不能聊天，聊天记录不受影响。", action: "断开", danger: true })) return;
        if (state.changingAccount || session !== state.account?.session_id || line !== state.credential) return;
        try { toast(await closeLine(host)); } catch { toast("没有断开，请再试一次。"); }
        redraw();
      } }, "断开") : null),
    unfinished ? group("还没有选择型号", row(where[0], "已按接通时的选择保留线路。可点「断开」撤销。")) : null,
    phone && !demo ? letterAccess(host, ready, hosted, codex, logic.proactive?.preferences()) : null,
    ready && !demo && !codex ? group("型号", row(state.model, "仅显示可用的对话模型，随时可以切换。", h("button.btn.sm", { onclick: () => void openModels(host, redraw) }, "换一个"))) : null,
    ready && !demo && !codex ? group("API Key 存在哪里", row(where[0], where[1]), hosted || !host.state.config.accounts?.enabled ? null : row("想换设备不用重填？", signedIn(host) ? "重新接通一次，勾选「加密存到我的账号」。" : "登录后重新接通一次，就能加密存到你的账号。", h("button.btn.sm", { onclick: () => signedIn(host) ? void host.openConnect() : host.go("page", "account") }, signedIn(host) ? "重新接通" : "去登录"))) : null,
    relay || host.subscription.enabled() ? group("其他接入方式", relay ? door("中转站", "", () => void host.openConnect({ relay: true })) : null, host.subscription.enabled() ? door("Codex 订阅", codex && ready ? "正在使用" : "", () => void import("/ui/codex.js").then(module => module.openCodex(host))) : null) : null];
}

// ---------- 聊天 ----------
const ZONES = { local: "跟随本机", "Asia/Shanghai": "北京", "Asia/Hong_Kong": "香港", "Asia/Taipei": "台北", "Asia/Tokyo": "东京",
  "Asia/Singapore": "新加坡", "America/New_York": "纽约", "America/Los_Angeles": "洛杉矶", "Europe/London": "伦敦", UTC: "UTC" };
function quietSummary(host) {
  const { enabled, start, end, timeZone } = quietHours(host.state.featurePreferences);
  return enabled ? `${start} 至 ${end} · ${ZONES[timeZone] || timeZone}` : "已关闭";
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

async function chatPage(host, redraw) {
  const offline = host.state.config?.offline_preview;
  const { state } = host, logic = await host.logic(), reading = logic.reading.preferences(), groups = Boolean(host.groups()), proactive = state.config?.proactive_messages?.enabled, speaking = groups && state.config?.group_chat?.features?.proactive ? await groupWritingOn(host) : false;
  return [h("h1", { tabIndex: -1 }, "聊天"), h("p", {}, signedIn(host) && state.account.records?.enabled ? "随时可以改，会跟着你的账号走。" : "随时可以改，只影响这台设备。"),
    group("日期", row("新的一天怎么聊", "单聊、群聊和小聚都适用，按香港时间 0 点换天。记忆、关系和约定一直保留。", segmented("新的一天怎么聊", [["start_today", "从今天开始"], ["continue_previous", "接着昨天聊"]], state.dayContinuityPreference, save(async next => { state.dayContinuityPreference = next; await host.saveConversationPreferences(); host.renderTimeline({ preserveScroll: true }); })))),
    group("主动发消息",
      proactive ? row("她们主动发消息", `空闲时，任意两小时内最多 3 位不同的角色来找你，至少相隔 30 分钟。${state.config?.accounts?.enabled ? "登录后各设备共用次数。" : ""}${offline ? "这里使用本机模拟。" : "每条调用一次线路。"}`, toggle("她们主动发消息", writingOn(host), save(next => setWriting(host, next)))) : null,
      phoneLetters(host) ? row("后台主动来信", (hostedPhone(host) ? "登录后可为托管线路单独授权 2 小时，或使用本机有时限的线路。" : "需要登录并使用本机有时限的线路。") + "在「手机通知与应用更新」单独确认费用或关闭。只允许通知或开启「来信到时提醒」不会开启后台调用。", h("button.btn.sm", { onclick: () => host.go("page", "line") }, "查看线路")) : null,
      groups && state.config?.group_chat?.features?.proactive ? row("群里主动说话", "空闲时她们会自己找话题聊。在群资料里单独设间隔。所有群每天合计最多 2 轮，至少相隔 30 分钟。每轮最多 3 人发言，最多调用 4 次聊天线路，可能产生费用。", toggle("群里主动说话", speaking, save(next => setGroupWriting(host, next)))) : null,
      proactive || state.config?.group_chat?.features?.proactive ? row("主动消息免打扰", quietSummary(host),
        h("button.btn.sm", { onclick: () => editQuietHours(host, redraw) }, "调整时段")) : null,
      row("约定提醒", "到点在页面和系统通知里提醒，不产生费用。", toggle("约定提醒", logic.reminders.preferences().enabled, save(next => logic.reminders.setPreferences({ enabled: next }))))),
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
const TONES = [["system", "跟随系统", "linear-gradient(90deg, #eef6fd 50%, #16212e 50%)"], ["auto", "跟随时段", "linear-gradient(90deg, #eef6fd 33%, #f3c98a 33% 66%, #16212e 66%)"], ["light", "亮色", "#eef6fd"], ["dark", "深色", "#16212e"]];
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
      phoneLetters(host) ? row("手机通知与应用更新", "在手机应用的同名入口管理通知和后台主动来信。允许通知不会自动开启后台调用。", h("button.btn.sm", { onclick: () => host.go("page", "chat") }, "聊天设置")) : null,
      phoneLetters(host) && !notificationsReady() ? null : row("系统通知", notificationsReady() ? "页面在后台时，她来消息或约定到点会通知你，只显示是谁，不显示内容。" : "这个浏览器不支持系统通知。", toggle("系统通知", notificationsOn(host), save(next => setNotifications(host, next)), { disabled: !notificationsReady() })))];
}

// ---------- 隐私与关于 ----------
function updateGroups(host, updates) {
  if (!updates.length) return [group("更新了什么", h("p.prose", {}, "更新内容没有读出来，过一会儿再看。"))];
  const [latest, ...older] = updates.slice(0, 8);
  const visible = line => {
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
    group("说明和协议", tourEntry(host), h("a.sr.door", { href: "/privacy/" }, h("b", {}, "隐私与素材说明"), h("span", {}, icon("chev"))), host.state.config?.accounts?.enabled ? ["terms", "privacy", "key_hosting"].map(name => door(documentTitle(name), "", () => void openDocument(name))) : null),
    offline ? group("本机前瞻", door("写反馈", "仅存本机", () => void host.openFeedback())) :
      group("告诉我们", door("写反馈", "", () => void host.openFeedback())),
    statistics, group("关于", row("版本", version), !offline && h("a.sr.door", { href: "https://xiaob.dev/projects/project-snow/", target: "_blank", rel: "noreferrer" }, h("b", {}, "项目介绍和源代码"), h("span", {}, icon("go"))))];
  return { content, feed };
}

const tourEntry = host => door("小吉教程", "继续或回看", () => void loadOptionalModule("/ui/xiaoji.js")
  .then(module => module.showTour(host)).catch(() => toast("教程没有加载出来，请稍后再试。")));

// ---------- 手机上的「我的」 ----------
function mePage(host) {
  const { state } = host, me = state.account?.signed_in ? state.account : null, words = (options, value) => options.find(([id]) => id === value)?.[1] || "", view = state.featurePreferences?.viewPreferences || {}, page = name => () => host.go("page", name);
  const holder = document.createElement("template");
  holder.innerHTML = host.analystAvatarMarkup();
  return [h("h1", { tabIndex: -1 }, "我的"),
    h("button.grp.card", { onclick: page("account") }, holder.content, h("div", {}, h("b", {}, me?.account.username || (me || !host.state.config?.accounts?.enabled ? "分析员" : "还没登录")), h("small", {}, me ? host.recordStatus() : host.state.config?.accounts?.enabled ? "登录或注册" : "")), icon("chev")),
    group("", door("收藏夹", "", page("favorites")), door("用量", "", page("usage")),
      tourEntry(host)),
    group("设置", door("通讯线路", state.credential === host.constants.LOCAL_DEMO_SESSION ? "接入 API" : host.configured() ? "已接通" : "还没有接通", page("line")), door("聊天", state.dayContinuityPreference === "start_today" ? "从今天开始" : "接着昨天聊", page("chat")),
      drawOffered(host) ? door("角色声音", privateVoice(host) ? "已导入的百炼音色" : "声音复刻与抽奖", page("voices")) : null,
      door(nameOf(host, "view"), words(TONES, host.tonePreference()) + (view.textSize && view.textSize !== "normal" ? " · 字号已调" : ""), page("view")), door(nameOf(host, "account"), "", page("account")), door("隐私与关于", state.update ? "有更新" : "", page("about")))];
}

const PAGES = { account: ["user", "账号与记录"], line: ["line", "通讯线路"], voices: ["mic", "角色声音"], chat: ["msg", "聊天"], view: ["eye", "显示与通知"], about: ["shield", "隐私与关于"], usage: ["bars", "用量"], favorites: ["star", "收藏夹"] };
const nameOf = (host, id) => id === "account" && !host.state.config?.accounts?.enabled ? "聊天记录" : PAGES[id]?.[1] || "我的";
const offered = (host, name) => name === "voices" ? drawOffered(host) : name === "me" || Object.hasOwn(PAGES, name);
const REDRAWN_BY = { view: ["voices-changed"], voices: ["voices-changed", "line-changed", "account-changed"], account: ["account-changed", "cloud-changed"], line: ["account-changed", "line-changed"], me: ["account-changed", "line-changed", "cloud-changed"] };
let run = 0, listening = false, shown = { name: "", redraw: null };

export async function showPage(host, root, wanted, initiator = document.activeElement) {
  const mine = ++run;
  await Promise.all([loadStyles("/ui/panels.css"), loadStyles("/ui/forms.css")]);
  if (mine !== run || root.hidden) return;
  const phone = matchMedia("(max-width: 820px)").matches, name = wanted === "me" ? phone ? "me" : "account" : PAGES[wanted] && offered(host, wanted) ? wanted : "account", same = shown.name === name;
  const redraw = () => { if (!root.hidden && shown.name === name) void showPage(host, root, name); };
  shown = { name, redraw };
  if (!listening) {
    listening = true;
    for (const type of ["account-changed", "line-changed", "cloud-changed", "voices-changed"]) host.on(type, () => { if (REDRAWN_BY[shown.name]?.includes(type)) shown.redraw(); });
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
    content = [h("h1", { tabIndex: -1 }, nameOf(host, name)), h("div.none", {}, h("p", {}, error?.message === "sign_in_required" ? "登录已经过期。" : "没有加载出来，请检查网络。"), h("button.btn", { onclick: async () => { if (error?.message === "sign_in_required") await host.loadAccount(); redraw(); } }, "重试"))];
  }
  if (mine !== run || root.hidden) return;
  const scroll = same ? body.scrollTop : 0, typing = same && body.contains(document.activeElement) && document.activeElement.matches("input, textarea");
  // A late boot redraw must not replace a switch with an older snapshot
  // while its server preference and local storage write are still pending.
  if (typing || (same && name === 'chat' && body.querySelector('[role=switch][aria-busy]'))) return;
  body.replaceChildren(...[name === "me" || !phone ? null : h("button.ib.plain.page-back", { "aria-label": "回到我的", onclick: () => host.go("page", "me") }, icon("back")), ...content].filter(Boolean));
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
