// 用自己的 Codex 订阅：在自己电脑上跑一个小程序，和这里配对。
import { h, sheet, toast, clock, loadStyles } from "/ui/dom.js";

const LOST = new Set(["credential_invalid", "subscription_pairing_expired", "subscription_not_connected", "subscription_disconnected", "subscription_disabled"]);

export async function openCodex(host) {
  await Promise.all([loadStyles("/ui/forms.css"), loadStyles("/ui/panels.css")]);
  const { state, subscription } = host, labels = host.constants.SUBSCRIPTION_EFFORT_LABELS, controller = new AbortController(), { signal } = controller;
  let timer = 0, busy = false, copied = false, previousOptions = "", copyRound = 0, checking;
  const session = state.account?.session_id;
  const current = () => !signal.aborted && session === state.account?.session_id && !state.changingAccount;
  const preference = "project-snow-public:codex-model";
  let saved = {};
  try { saved = JSON.parse(host.localPreferences.getItem(preference) || "{}") || {}; } catch {}
  const quick = h("p.note", {}, "已安装桌面连接工具的电脑，双击桌面「小吉终端-订阅连接」，生成配对码后点「粘贴并连接」。其他电脑请先看下方连接说明。");
  const notice = h("p.fine", {}, "只连接自己的电脑。对话经本站转交本机 Codex，使用你的订阅额度。聊天记录保存在本机，开启云同步后还会同步到账号。请勿分享配对码。");
  const resume = h("input", { type: "checkbox", checked: false });
  const remember = h("label.tick", { hidden: true }, resume, h("span", {}, "配对后直接使用上次的型号和强度", h("small", {}, String(saved.model || "") + " · " + (labels[saved.effort] || ""))));
  const status = h("p.note", { role: "status" }), error = h("p.error", { role: "alert" }), code = h("div.codes.one", { hidden: true }), models = h("select", { "aria-label": "型号" }), efforts = h("select", { "aria-label": "推理强度" });
  const persistent = h("p.note", { hidden: true }, "持续推理可能需要更长时间，会占用订阅额度。超时后请核对结果，避免重复发送。");
  const choices = h("div.stack", { hidden: true }, h("label.named", {}, "型号", h("span.field", {}, models)), h("label.named", {}, "推理强度", h("span.field", {}, efforts)));
  const tutorial = h("details.tutorial", {}, h("summary", {}, "第一次用：怎么连接我的 Codex 订阅"), h("pre", { hidden: true }, h("code", { id: "subscription-connect-command" })));
  const shown = h("span", { tabIndex: 0, "aria-label": "一次性配对码" });
  const copy = h("button.btn.sm", { type: "button", onclick: () => void copyCode() }, "复制配对码");
  code.replaceChildren(shown, copy);
  async function copyCode() {
    const value = state.subscription.pairingCode;
    if (!value || state.subscription.status !== "waiting") return;
    const mine = ++copyRound;
    const active = () => current() && mine === copyRound && value === state.subscription.pairingCode;
    let prompt;
    try {
      // The browser can leave clipboard permission pending indefinitely. Never
      // tie the pairing heartbeat or the manual status button to this promise.
      const writing = navigator.clipboard.writeText(value);
      prompt = setTimeout(() => {
        if (active()) error.textContent = "剪贴板还没有回应。可以直接选中配对码复制，网页会继续检查连接。";
      }, 2200);
      await writing;
      if (!active()) return;
      copied = true;
      error.textContent = "";
      copy.textContent = "再复制一次";
      paint();
    } catch {
      if (!active()) return;
      paint();
      const range = document.createRange();
      range.selectNodeContents(shown);
      const selection = getSelection();
      selection?.removeAllRanges();
      selection?.addRange(range);
      error.textContent = "浏览器未允许自动复制。请点「复制配对码」，或选中上面的内容手动复制。";
    } finally { clearTimeout(prompt); }
  }
  const check = h("button.btn.sm", { type: "button", hidden: true,
    onclick: () => void checkStatus() }, "检查配对状态");
  const pair = h("button.btn.primary", { onclick: () => void attempt(async () => {
    const reply = await host.api("/subscription/pair", { method: "POST", signal, timeoutMs: 15000, body: JSON.stringify({ accepted_transit_notice: true, accepted_cost_notice: true, accepted_local_history_notice: true }) });
    const expiresAt = Date.parse(reply.expires_at), pairingExpiresAt = Date.parse(reply.pairing_expires_at || reply.expires_at);
    if (!current()) return;
    const draftModel = state.subscription.draftModel || saved.model || "", draftEffort = state.subscription.draftEffort || saved.effort || "";
    if (!reply.credential || !/^[A-Za-z0-9_-]{43}$/.test(reply.pairing_code) || !(expiresAt > Date.now()) || !(pairingExpiresAt > Date.now())) throw Error("invalid_request");
    if (state.provider === host.constants.SUBSCRIPTION_PROVIDER) host.clearCredential();
    state.subscription = subscription.create({ status: "waiting", credential: String(reply.credential), expiresAt, pairingExpiresAt, pairingCode: String(reply.pairing_code), draftModel, draftEffort, selectionInitialized: Boolean(draftModel) });
    subscription.store();
    copied = false;
    copy.textContent = "复制配对码";
    tutorial.open = false;
    paint();
    void copyCode();
  }) });
  async function applyLine() {
    const { credential, expiresAt, draftModel: model, draftEffort: reasoningEffort } = state.subscription;
    if (!current() || !credential || expiresAt <= Date.now() || state.subscription.status !== "connected" || !subscription.supported(model, reasoningEffort)) return;
    host.setLine({ credential, provider: host.constants.SUBSCRIPTION_PROVIDER, model, reasoningEffort, expiresAt });
    host.localPreferences.setItem(preference, JSON.stringify({ model, effort: reasoningEffort }));
    await host.authorizeProactive();
    box.close();
    toast("接通了，用的是你自己的 Codex 订阅");
  }
  const use = h("button.btn.primary", { onclick: () => void attempt(applyLine) }, "就用它");
  const stop = h("button.btn.danger", { onclick: () => void attempt(async () => { await host.api("/subscription/disconnect", { method: "POST", signal, timeoutMs: 10000, body: "{}" }); subscription.forget(); toast("已断开"); }) }, "断开");
  async function attempt(action) {
    if (busy || !current()) return;
    clearTimeout(timer);
    busy = true;
    error.textContent = "";
    paint();
    try { await action(); } catch (problem) { if (problem.name !== "AbortError") error.textContent = host.displayError(problem); }
    finally { busy = false; paint(); poll(); }
  }
  const option = (value, label, selected) => h("option", { value, selected }, label);
  function paint() {
    const now = state.subscription, model = now.models.find(item => item.id === now.draftModel), connected = now.status === "connected";
    const waiting = now.status === "waiting";
    quick.hidden = connected || waiting;
    notice.hidden = connected;
    remember.hidden = connected || !saved.model || !labels[saved.effort];
    status.textContent = now.error ? host.displayError(new Error(now.error)) : {
      waiting: now.pairingCode ? `${copied ? "配对码已复制。" : ""}在电脑连接器里粘贴，${clock(now.pairingExpiresAt || Date.now())} 前有效。连接器显示成功后，留在本页等型号出现，也可点「检查配对状态」。` : "等待电脑连接。已刷新页面，原码不会再显示，需要时请重新生成。",
      connected: now.selectionNotice || "已连上电脑。确认型号和强度，点「就用它」。",
      checking: "正在检查连接状态……",
    }[now.status] || "配对码只用一次，5 分钟内有效。";
    code.hidden = now.status !== "waiting" || !now.pairingCode;
    if (shown.textContent !== now.pairingCode) shown.textContent = now.pairingCode || "";
    choices.hidden = !connected;
    persistent.hidden = !connected || now.draftEffort !== "persistent";
    // Do not reset the native picker or the user's selection on every heartbeat.
    if (previousOptions !== JSON.stringify([now.draftModel, now.draftEffort, now.models])) {
      previousOptions = JSON.stringify([now.draftModel, now.draftEffort, now.models]);
      models.replaceChildren(option("", "选一个型号", !model), ...now.models.map(item => option(item.id, item.display_name, item.id === now.draftModel)));
      efforts.replaceChildren(...(model?.reasoning_efforts || []).map(id => option(id, labels[id] || id, id === now.draftEffort)));
    }
    check.hidden = !waiting;
    check.disabled = busy || checking === now;
    pair.hidden = connected;
    pair.textContent = busy && !now.credential ? "正在生成…" : now.credential ? "重新生成配对码" : "生成配对码并复制";
    use.hidden = !connected;
    use.disabled = busy || !subscription.supported(now.draftModel, now.draftEffort);
    stop.hidden = !now.credential;
    pair.disabled = stop.disabled = busy;
  }
  models.onchange = () => {
    const model = state.subscription.models.find(item => item.id === models.value);
    state.subscription.draftModel = model?.id || "";
    if (!model?.reasoning_efforts.includes(state.subscription.draftEffort)) state.subscription.draftEffort = model?.default_reasoning_effort || "";
    paint();
  };
  efforts.onchange = () => { state.subscription.draftEffort = efforts.value; paint(); };
  async function checkStatus() {
    const mine = state.subscription, waiting = mine.status === "waiting";
    if (!current() || !mine.credential || busy || checking === mine) return;
    clearTimeout(timer);
    checking = mine;
    check.disabled = true;
    try { await subscription.refresh(signal); }
    catch (problem) {
      if (current() && mine === state.subscription && !busy) {
        if (LOST.has(problem.message)) subscription.forget("disconnected", problem.message);
        else mine.error = problem.message || "request_failed";
      }
    } finally { if (checking === mine) checking = null; }
    if (!current() || busy) return;
    if (waiting && mine === state.subscription && mine.status === "connected") {
      error.textContent = "";
      if (resume.checked && mine.draftModel === saved.model && mine.draftEffort === saved.effort
          && subscription.supported(saved.model, saved.effort)) return attempt(applyLine);
    }
    paint();
    poll();
  }
  function poll() {
    clearTimeout(timer);
    if (!current() || !state.subscription.credential || checking === state.subscription) return;
    timer = setTimeout(checkStatus, state.subscription.error ? 6000 : state.subscription.status === "waiting" ? 1000 : 10000);
  }
  const box = sheet({ title: "Codex 订阅", note: "用你自己的 ChatGPT 订阅额度，不需要 API Key。", className: "wide", onclose: () => { clearTimeout(timer); controller.abort(); }, body: [quick, status, code, check, choices, persistent, remember, error, tutorial, notice], foot: [stop, pair, use] });
  void import("/modules/model-guide.js").then(module => module.renderSubscriptionTutorial(tutorial, location.origin)).catch(() => {});
  tutorial.open = false;
  paint();
  if (state.subscription.credential) await subscription.refresh(signal).catch(() => {});
  paint();
  poll();
}
