// A single foreground clock per document. The server owns deadlines, consent, limits and claims.
import { ask, h, icon, loadStyles, segmented, toast } from "/ui/dom.js";
import { face, row } from "/ui/parts.js";
import { needsHostingReview, providerName, reviewHosting } from "/ui/line.js";
import { AUTO_NOTICE, autoAvailable, autoClient, clockFor, currentLine, quietNow, sameLine } from "/modules/heim-auto.mjs";
import { recordHeimUsage } from "/ui/heim-invitations.js";

const instances = new WeakMap();
const failure = {
  line_expired: "这条线路已失效，请在「通讯线路」重新接通。",
  key_hosting_required: "请先确认当前线路的 API Key 托管说明。",
  key_hosting_revoked: "已撤销托管，请在「通讯线路」核对当前线路。",
  line_model_required: "请先在「通讯线路」选择对话型号。",
  record_session_changed: "登录状态已变化，请重新打开海姆圈。",
  credential_invalid: "线路凭据已失效，请重新接通。",
  heim_auto_line_changed: "线路或型号已更换，请重新确认费用。",
  heim_auto_consent_required: "请重新阅读并确认自动互动费用。",
  heim_auto_consent_changed: "授权状态已更新，请关闭此窗口并重新确认。",
  heim_city_invalid: "城市暂时不可用，请重新选择。",
  heim_auto_not_enabled: "自动互动已关闭，请刷新。",
  heim_auto_worker_unavailable: "后台服务暂不可用，可以只在页面打开时运行。",
  provider_quota_exhausted: "余额或服务商额度不足，已暂停自动互动。",
  heim_auto_failures: "已连续失败三次，自动互动已停止。请检查线路后再开启。",
  heim_auto_uncertain: "本次结果待核对，不会重试。请在用量页查看回执。"
};
const explain = error => failure[error.message] || "暂时无法确认自动互动的状态，请刷新核对。";
const stopKey = "project-snow-public:heim-stop:1";
const pendingKey = "project-snow-public:heim-stop-pending:1";
const stopPending = "尚未确认关闭。当前设备已暂停，托管后台或其他设备可能仍在执行。请联网后再次关闭。";
const isHosted = (host, line) => Boolean(line?.credential.startsWith(host.constants.ACCOUNT_LINE));

export function startAuto(host) {
  if (instances.has(host)) return instances.get(host);
  const { state } = host;
  let api, status, timer, sequence = 0, running = "", problem = "", lastLine = null;
  let refreshDue = false, paused = false, verify = false, stopping = false, changeClock = false;
  let due = Infinity, offset;
  const clock = () => clockFor(state.featurePreferences);
  const awaitingStop = () => stopping || host.localPreferences.getItem(pendingKey) === "1";
  const current = () => api?.current() === true;
  const active = () => !document.hidden && !paused && current();
  const observers = new Set();
  const notify = () => {
    for (const render of observers) render({ status, running, problem });
  };
  function connect() {
    if (current()) return true;
    reset();
    if (!autoAvailable(state)) return false;
    api = autoClient(host);
    lastLine = currentLine(host);
    offset = clock().offset;
    return true;
  }
  function reset() {
    ++sequence;
    clearTimeout(timer);
    api?.destroy();
    api = null;
    status = lastLine = null;
    refreshDue = verify = stopping = changeClock = false;
    due = Infinity;
    running = problem = "";
    notify();
  }
  function schedule(after) {
    clearTimeout(timer);
    if (!active()) return;
    timer = setTimeout(() => { void step(); }, after);
  }
  async function act(path, payload = {}, fresh = false) {
    if (!connect() || path === "tick" && !active()) return false;
    if (path === "tick" && (verify || !status?.enabled || awaitingStop())) return false;
    if (path === "disable") {
      stopping = true;
      host.localPreferences.setItem(pendingKey, "1");
    }
    // A cached status is displayed while a silent refresh is in flight.
    // Let an explicit preference write supersede that read. Advancing the
    // sequence below prevents its late response from restoring old values.
    // Paid work, consent changes and other writes remain serialized.
    const supersede = running === "status" && (fresh && path === "status" ||
      status && (path === "budget" || path === "settings"));
    if (running && path !== "disable" && !supersede) {
      refreshDue = true;
      return false;
    }
    const own = ++sequence, service = api;
    const valid = () => own === sequence && service.current();
    clearTimeout(timer);
    running = path;
    problem = "";
    if (path !== "status" || !status) notify();
    let delay = 60000;
    try {
      const data = await service.request(path, payload);
      if (!valid()) return false;
      const advanced = status?.enabled && data.enabled && data.activity_seq > status.activity_seq;
      status = data;
      verify = false;
      due = data.next_ms == null ? Infinity : performance.now() + Math.max(0, data.next_ms - data.server_ms);
      if (path === "enable" || path === "settings") offset = payload.offset;
      if (!data.enabled) {
        changeClock = stopping = false;
        host.localPreferences.removeItem(pendingKey);
      } else {
        host.localPreferences.removeItem(stopKey);
        if (awaitingStop()) problem = stopPending;
      }
      if (data.receipt && ["completed", "failed"].includes(data.receipt.status)) {
        try { await recordHeimUsage(host, valid, data.receipt); }
        catch { /* The private ledger is available even without IndexedDB. */ }
      }
      if (!valid()) return false;
      if (data.receipt?.status === "uncertain") problem = failure.heim_auto_uncertain;
      if (data.changed || advanced) host.emit("circle-updated", { name: "heim", quiet: quietNow(data) });
      // A tab cannot extend server authorization or cause a second attempt at the same task.
      if (data.enabled && !awaitingStop() && currentLine(host) && data.next_ms !== null)
        delay = Math.min(delay, Math.max(500, data.next_ms - data.server_ms));
      return true;
    } catch (error) {
      if (valid()) {
        verify = true;
        problem = awaitingStop() ? stopPending : explain(error);
        if (["enable", "disable", "settings", "budget"].includes(path)) delay = 2500;
        if (error.httpStatus === 401 || error.message === "record_session_changed") reset();
      }
      return false;
    } finally {
      if (valid()) {
        running = "";
        notify();
        if (refreshDue || changeClock && !verify) { delay = 500; refreshDue = false; }
        if (status?.enabled || problem || path === "enable") schedule(delay);
      }
    }
  }
  async function step() {
    if (!active()) return;
    if (running) { refreshDue = true; return; }
    if (verify || !status?.enabled || awaitingStop()) {
      await act("status");
      return;
    }
    const time = clock();
    if (changeClock || time.offset !== offset) {
      changeClock = false;
      // A background clock sync must not override a city chosen on another device.
      const { offset, quiet_start, quiet_end } = time;
      await act("settings", { offset, quiet_start, quiet_end });
      return;
    }
    const line = currentLine(host);
    if (line && (status.provider !== line.provider || status.model !== line.model)) {
      await act("disable");
      return;
    }
    if (line && performance.now() >= due) {
      if (host.busy()) schedule(5000);
      else await act("tick", line);
    } else await act("status");
  }
  const check = (fresh = false) => {
    if (paused || document.hidden || !connect()) return;
    if (running && !(fresh === true && running === "status")) { refreshDue = true; return; }
    void act("status", {}, fresh === true);
  };
  host.on("account-changed", ({ signedIn }) => {
    if (!signedIn || !current()) reset();
    // Account consent binds the next fee nonce. Ignore a pre-consent status
    // response even if it arrives after a successful account reload.
    if (signedIn && state.accountReady) void state.accountReady.then(() => check(true));
    else if (signedIn) check(true);
  });
  host.on("line-changed", () => {
    const next = currentLine(host);
    if (!current()) return;
    const changed = lastLine && !sameLine(lastLine, next);
    lastLine = next;
    if (changed && (status?.enabled || running === "enable")) void act("disable");
    else check();
  });
  host.on("quiet-hours-changed", () => {
    if (current() && (status?.enabled || running === "enable")) {
      changeClock = true;
      if (!running) void step();
    }
  });
  host.on("heim-player-spoke", check);
  document.addEventListener("visibilitychange", () => { if (document.hidden) clearTimeout(timer); else check(); });
  window.addEventListener("pagehide", () => { paused = true; reset(); });
  window.addEventListener("pageshow", event => { if (event.persisted) { paused = false; check(); } });
  const service = {
    check,
    act,
    observe(render) {
      observers.add(render);
      render({ status, running, problem });
      if (!running) check();
      return () => observers.delete(render);
    }
  };
  instances.set(host, service);
  check();
  return service;
}

const term = (name, text) => h("p", {}, h("b", {}, name), text);
const tiers = { economy: "节省", standard: "标准", active: "活跃" };
function allowance(record, tier = record.tier, brief = false) {
  const cap = record.budgets?.[tier];
  if (!cap) return "日常活动每天最多 16 次，节日或生日最多 24 次，回应你另有 30 次。";
  const { ordinary, occasion, player } = cap;
  const total = ordinary === occasion ? `每天最多 ${ordinary + player} 次`
    : `普通日最多 ${ordinary + player} 次，节日或生日最多 ${occasion + player} 次`;
  const summary = `${tiers[tier]}档 · ${total}。`;
  return brief ? summary : summary + `其中少女日常 ${ordinary === occasion ? ordinary : ordinary + " 或 " + occasion} 次，回应你 ${player} 次。`;
}
// Rounded means from the 4,000 synthetic days in the release receipt. No
// per-account inference, background requests or provider pricing lookups.
function estimate(tier) {
  const [view, joined] = { economy: [6, 10], standard: [10, 17], active: [16, 23] }[tier];
  return `按普通日全天运行模拟，只浏览约 ${view} 次，发 1 帖并评论 4 次约 ${joined} 次。实际用量随在线时长和互动变化。`;
}
const control = (label, onclick, disabled = false) => h("button.btn.sm", { onclick, disabled }, label);
const tally = (label, used, limit) => h("div.heim-tally", {}, h("span", {}, label), h("b", {}, used, " / ", limit, " 次"),
  h("progress", { max: limit, value: Math.min(used, limit), "aria-label": label }));
const tallies = today => [tally("少女日常", today.own_used, today.own_limit), tally("回应你", today.player_used, today.player_limit)];
let toUsage = false; // Coming from the circle, the page stops at its own section.
const cityKey = "project-snow-public:heim-city:1"; // A city chosen while it is off waits here until it is switched on.
const cityOf = (host, record) => record.enabled ? record.city : host.localPreferences.getItem(cityKey) ?? record.city;
function cities(config, value, usual = "按季节模拟海姆天气（默认）") {
  const choices = config.weather_enabled ? config.cities || [] : [];
  const selector = h("select", { "aria-label": "天气城市" }, h("option", { value: "" }, usual),
    choices.map(city => h("option", { value: city }, city)));
  if (choices.includes(value)) selector.value = value;
  return {
    body: choices.length ? [h("label", {}, "使用城市真实天气（自选）", selector),
      h("p", {}, "默认按季节模拟，不获取定位。选城市后只查询城市公共中心，不发送账号信息。可随时恢复模拟。")]
      : [h("p", {}, "海姆的天气按季节模拟，不获取定位或查询当地天气。")],
    selector,
    value: () => selector.value
  };
}

export function mountAuto({ host, panel, current, open, warn, updated }) {
  if (!autoAvailable(host.state)) return () => {};
  const service = startAuto(host), config = host.state.config.heim_circle;
  let stopNotice = "", lastError = "";
  panel.hidden = false;
  function configure(record, editing) {
    const line = currentLine(host);
    if (!editing && !line) return host.go("page", "line");
    if (!editing && needsHostingReview(host)) return void reviewHosting(host, current);
    const city = cities(config, cityOf(host, record));
    if (editing && record.city && !config.weather_enabled)
      city.body = [h("p", {}, "城市天气暂不可用。保存设置将清空所选城市，改用海姆模拟天气。")];
    const background = h("input", { type: "checkbox", autoComplete: "off", checked: false });
    const agree = h("input", { type: "checkbox", autoComplete: "off", checked: false });
    const hosted = !editing && isHosted(host, line) && record.worker_available;
    const submit = h("button.btn.primary", { disabled: !editing, onclick: async () => {
      if (!current() || submit.disabled) return;
      if (!editing && (!agree.checked || !sameLine(line, currentLine(host)))) {
        warn("通讯线路已变化，请重新确认。");
        return;
      }
      const clock = clockFor(host.state.featurePreferences, city.value());
      const payload = editing ? clock : { ...clock, ...line, notice_version: AUTO_NOTICE, accepted_cost_notice: true,
        background: hosted && background.checked, nonce: record.nonce };
      submit.disabled = true;
      const ok = await service.act(editing ? "settings" : "enable", payload);
      if (!current()) return;
      if (ok) { host.localPreferences.removeItem(cityKey); box.close(); }
      else if (!editing && [failure.key_hosting_required, failure.key_hosting_revoked,
        failure.heim_auto_line_changed, failure.line_model_required].includes(lastError)) {
        const message = lastError;
        box.close();
        await host.loadAccount();
        if (current()) toast(message);
      } else { submit.disabled = !editing && !agree.checked; warn(lastError || "状态正在更新，请稍后再确认。"); }
    } }, editing ? "保存设置" : "确认并开启");
    agree.onchange = () => { submit.disabled = !agree.checked; };
    const box = open({ title: editing ? "自动互动设置" : "开启海姆圈自动互动？",
      note: editing ? "使用聊天设置里的时区。免打扰只限制提醒，不限制发帖或调用。" :
        providerName(host, line.provider) + " · " + line.model + (line.provider === host.constants.RELAY_PROVIDER && host.state.relayHost
          ? " · " + host.state.relayHost : ""),
      body: [!editing && [
        term("自动互动上限", allowance(record) + "每天随机选 6 位少女，全天安排发帖和互动。点赞不调用模型。"),
        term("用量和费用", (record.tier ? estimate(record.tier) : "") + "共用聊天额度，每小时 120 次、每天 600 次。费用以所选线路的账单为准。"),
        term("会发送什么", "将向所选线路发送角色资料、日程、日期和节日、可用的天气、海姆圈近期动态与相关评论，包括你在这里写的内容。不发送聊天记录或世界圈内容。"),
        term("什么时候生成", "默认仅在页面可见时生成。再次打开时优先补回复，每次最多补 8 项。回应你的任务会保留。免打扰仅限制提醒，期间仍可能生成和计费。连续三天没打开会暂停排期。"),
        term("怎样停止", "这次确认持续有效，与来信及单次邀请分开。更换账号、线路或型号后须重新确认。在海姆圈点「关闭自动互动」即可停止，已发出的请求仍可能计费。")
      ], record.tier && term("自动互动消耗档位", (editing ? allowance(record) : "") + "可在「设置 → 聊天 → 海姆圈」调整，换档不重置当天用量。"), city.body,
      hosted && h("label.heim-background", {}, background, "允许托管线路在页面关闭后继续生成并计费")],
      foot: [!editing && h("label.heim-approval", {}, agree, "我已了解费用，同意使用这条线路自动互动"), h("button.btn", { onclick: () => box.close() }, "取消"), submit] });
  }
  const unsubscribe = service.observe(({ status: record, running, problem }) => {
    if (!current()) return;
    lastError = problem;
    if (!record) {
      panel.dataset.state = problem ? "failed" : "loading";
      panel.replaceChildren(h("span", { role: "status" }, problem || "正在读取自动互动设置…"));
      if (problem) panel.append(control("重新读取", service.check));
      return;
    }
    if (record.enabled || !record.stopped_reason) stopNotice = "";
    else if (host.localPreferences.getItem(stopKey) !== record.stopped_reason) {
      stopNotice = failure[record.stopped_reason] || "自动互动已停止，请核对线路。";
      host.localPreferences.setItem(stopKey, record.stopped_reason);
    }
    const { today } = record;
    const reached = today.own_used >= today.own_limit || today.player_used >= today.player_limit;
    const generating = running === "tick" && record.next_ms != null && record.next_ms - record.server_ms <= 60000;
    const line = currentLine(host);
    const off = h("button.link", { onclick: () => void service.act("disable"), disabled: running === "disable" }, "关闭自动互动");
    panel.dataset.state = problem ? "failed" : !record.enabled ? "off" : generating ? "generating" : reached ? "limit" : "on";
    const review = !record.enabled && line && needsHostingReview(host);
    const start = h("button.btn.soft", { onclick: () => configure(record, false), disabled: !!running }, icon("auto"),
      review ? "确认线路托管" : line ? "开启自动互动" : host.state.account?.line && !host.state.model ? "先选择对话型号" : "先接通通讯线路");
    const link = (label, onclick, disabled = false) => h("button.link", { onclick, disabled }, label);
    panel.replaceChildren(h("header", {}, h("h2", {}, "自动互动"),
      h("span.heim-state", {}, record.enabled ? record.background ? "后台运行" : "打开时运行" : "未开启")),
      h("p", {}, record.enabled ? (record.tier ? tiers[record.tier] + "档 · " : "") + "线路 " + providerName(host, record.provider) + " · " + record.model
        : review ? "账号里的线路还需确认托管说明。无需重新填写 Key，确认托管后再单独选择是否开启自动互动。"
        : "开启后，少女们会按自己的日程发动态，也会互相点赞、回复你。会使用你的线路，可能产生费用。"));
    if (record.enabled || today.own_used || today.player_used) panel.append(h("div.heim-today", { "aria-label": "今日用量" }, tallies(today)));
    panel.append(h("div.heim-auto-actions", {}, record.enabled ? [link("自动互动设置", () => configure(record, true), !!running), off] : start,
      link("查看用量", () => { toUsage = true; host.go("page", "usage"); }), problem && control("刷新状态", service.check)));
    if (record.enabled && record.background && !record.worker_available) panel.append(h("p", {}, "后台服务暂不可用，现在只在打开时运行。"));
    if (record.enabled && !line) panel.append(h("p", {}, "本机没有可用线路，前台执行暂停。"));
    if (generating) panel.append(h("span", { role: "status" }, "少女们正在互动…"));
    if (record.enabled && reached) panel.append(h("p", {}, "已达上限的类别今日只点赞。"));
    if (stopNotice || problem) panel.append(h("p.heim-stop", { role: "status" }, problem || stopNotice));
    if (record.enabled) panel.append(h("small", {}, !record.city ? "海姆天气 · 按季节模拟" :
      config.weather_enabled ? "真实天气 · " + record.city : "城市天气暂不可用，当前不使用天气资料。"));
  });
  const offUpdate = host.on("circle-updated", ({ name, quiet }) => { if (name === "heim" && current()) updated(quiet); });
  return () => { offUpdate(); unsubscribe(); };
}

/** Account settings, separate from both paid consent and this device's city preference. */
export function settingsRows(host) {
  if (!autoAvailable(host.state)) return [];
  const service = startAuto(host), session = host.state.account.session_id;
  const current = () => autoAvailable(host.state) && host.state.account?.session_id === session;
  const note = h("span", { role: "status", "aria-live": "polite" }, "正在读取档位…");
  let record, pending = false, running, problem;
  const levels = segmented("自动互动消耗档位", Object.entries(tiers), "", async tier => {
    const original = record;
    if (!current() || !original?.budgets || pending || running || original.tier === tier) return false;
    pending = true;
    draw();
    try {
      const more = original.enabled && ["ordinary", "occasion", "player"].some(key =>
        original.budgets[tier][key] > original.budgets[original.tier][key]);
      if (more && !await ask({ title: "提高自动互动上限？", note: allowance(original, tier),
        body: h("p", {}, estimate(tier) + "会继续使用已授权的线路，可能增加费用。换档不重置当天用量。"),
        action: "确认提高", danger: true })) return false;
      if (!current() || !levels.isConnected) return false;
      const ok = await service.act("budget", { tier, nonce: original.budget_nonce, accepted_cost_notice: more });
      if (!current()) return false;
      if (!ok) { toast(problem || "档位尚未确认，请稍后核对。"); service.check(); }
      else toast("已选" + tiers[tier] + "档" + (record.enabled ? "" : "，自动互动仍未开启"));
    } finally {
      pending = false;
      if (current()) draw();
    }
    return false;
  });
  function draw() {
    const ready = !!record?.budgets && current();
    levels.hidden = !ready;
    if (ready) levels.show(record.tier);
    for (const button of levels.children) button.disabled = !ready || pending || !!running;
    const { today } = record || {};
    const usage = ready && (record.enabled || today.own_used || today.player_used)
      ? `今日已用 ${today.own_used + today.player_used} 次，换档不重置。` : "选档不会开启自动互动。";
    const words = problem || (!ready ? record ? "当前服务暂不支持调整档位。" : "正在读取档位…"
      : allowance(record, record.tier, true) + usage + "点赞不调用模型。");
    if (note.textContent !== words) note.textContent = words;
  }
  const budget = row("自动互动消耗档位", note, levels);
  budget.classList.add("heim-budget");
  const city = cityRow(host, service);
  // The settings page can redraw without a route change. Only subscribe
  // when its rows actually win the render, and share one status request.
  budget.watchBudget = () => service.observe(info => {
    ({ status: record, running, problem } = info);
    draw();
    city?.receive(info);
  });
  return [budget, city?.row].filter(Boolean);
}

function cityRow(host, service) {
  const config = host.state.config?.heim_circle;
  if (!autoAvailable(host.state) || !config.weather_enabled || !config.cities?.length) return null;
  const text = "开启海姆圈自动互动后，她们发动态会参考这里的天气。不获取定位。";
  const { selector } = cities(config, "", "按季节模拟"), note = h("span", { role: "status" }, text);
  let record = null, saving = false;
  const show = () => {
    const city = record ? cityOf(host, record) : "";
    selector.disabled = !record;
    selector.value = config.cities.includes(city) ? city : "";
  };
  function receive({ status, problem }) {
    const words = !status && problem || text;
    record = status;
    if (note.textContent !== words) note.textContent = words;
    if (!saving) show();
  }
  selector.onchange = async () => {
    const city = selector.value;
    if (!record.enabled) return host.localPreferences.setItem(cityKey, city);
    saving = selector.disabled = true;
    const ok = await service.act("settings", clockFor(host.state.featurePreferences, city));
    saving = false;
    show();
    if (!ok) toast("没有存上，请再试一次。");
  };
  return { row: row("天气城市", note, selector), receive };
}

// Account history also includes calls made on another device or by the hosted worker.
export function autoUsage(host) {
  if (!autoAvailable(host.state)) return null;
  const api = autoClient(host), arrived = toUsage;
  toUsage = false;
  void loadStyles("/ui/circles.css").catch(() => {});
  const totals = h("div.heim-today", { "aria-label": "今日用量" }), line = h("p", { role: "status" }, "正在读取回执…");
  const rows = h("tbody"), table = h("div.scroll-x", { hidden: true }, h("table.table", {}, h("thead", {}, h("tr", {},
    h("th", {}, "少女"), h("th", {}, "时间"), h("th", {}, "结果"), h("th.r", {}, "调用"), h("th.r", {}, "Tokens"))), rows));
  const more = control("查看更多", () => void read());
  more.hidden = true;
  const root = h("section.grp.heim-usage", {}, h("h3", {}, "海姆圈自动互动"), totals, line, table, more);
  let cursor = null, reading = false;
  const valid = () => api.current() && root.isConnected && !root.closest("[hidden]");
  const dispose = () => {
    offAccount();
    offRoute();
    api.destroy();
    root.replaceChildren();
  };
  const offAccount = host.on("account-changed", ({ signedIn }) => { if (!signedIn || !api.current()) dispose(); });
  const offRoute = host.on("route-changed", () => { if (location.hash !== "#page/usage" || !root.isConnected) dispose(); });
  async function read() {
    if (reading || !api.current()) return;
    reading = more.disabled = true;
    try {
      const result = await api.request("usage", { limit: 15, ...(cursor ? { before: cursor } : {}) });
      if (!valid()) return;
      totals.replaceChildren(...tallies(result.today));
      const states = { completed: "已完成", failed: "未发布", pending: "等待结果", uncertain: "结果不明，可能计费，请核对账单" };
      for (const item of result.items) {
        const character = host.characterById(item.character_id), { usage } = item;
        rows.append(h("tr.heim-receipt", {}, h("td", {}, h("span.w", {}, character && face(host, character), character?.display_name || "少女")),
          h("td", {}, h("time", {}, new Date(item.started_ms).toLocaleString("zh-CN", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", hour12: false })),
            usage.model && h("small", {}, usage.model)),
          h("td", {}, states[item.status]), h("td.r", {}, usage.provider_calls ?? "未知"), h("td.r", {}, usage.total_tokens?.toLocaleString("zh-CN") ?? "未知")));
      }
      host.bindAvatarImages(rows);
      table.hidden = !rows.childElementCount;
      line.textContent = (table.hidden ? "还没有自动调用。" : "") + "今天的次数包括其他设备和托管后台，费用以服务商账单为准。";
      if (arrived && !cursor) root.scrollIntoView({ block: "nearest" });
      cursor = result.next_before;
      more.hidden = !cursor;
      more.textContent = "查看更多";
    } catch {
      if (valid()) {
        line.textContent = "自动互动的记录暂时读不出来。";
        more.textContent = "重试";
        more.hidden = false;
      }
    } finally { reading = more.disabled = false; }
  }
  requestAnimationFrame(() => { if (valid()) void read(); else dispose(); });
  return root;
}
