// 用自己的 Codex 订阅：在自己电脑上跑一个小程序，和这里配对。
import { h, sheet, toast, clock, loadStyles } from "/ui/dom.js";

const LOST = new Set(["credential_invalid", "subscription_pairing_expired", "subscription_not_connected", "subscription_disconnected", "subscription_disabled"]);

export async function openCodex(host) {
  await Promise.all([loadStyles("/ui/forms.css"), loadStyles("/ui/panels.css")]);
  const { state, subscription } = host, labels = host.constants.SUBSCRIPTION_EFFORT_LABELS, controller = new AbortController(), { signal } = controller;
  let timer = 0, busy = false;
  const status = h("p.note", { role: "status" }), error = h("p.error", { role: "alert" }), code = h("div.codes.one", { hidden: true }), models = h("select", { "aria-label": "型号" }), efforts = h("select", { "aria-label": "推理强度" });
  const persistent = h("p.note", { hidden: true }, "持续推理可能需要更长时间，会占用订阅额度。超时后请核对结果，避免重复发送。");
  const choices = h("div.stack", { hidden: true }, h("label.named", {}, "型号", h("span.field", {}, models)), h("label.named", {}, "推理强度", h("span.field", {}, efforts)));
  const tutorial = h("details.tutorial", {}, h("summary", {}, "第一次用：怎么连接我的 Codex 订阅"), h("pre", { hidden: true }, h("code", { id: "subscription-connect-command" })));
  const pair = h("button.btn", { onclick: () => void attempt(async () => {
    const reply = await host.api("/subscription/pair", { method: "POST", signal, timeoutMs: 15000, body: JSON.stringify({ accepted_transit_notice: true, accepted_cost_notice: true, accepted_local_history_notice: true }) });
    const expiresAt = Date.parse(reply.expires_at), pairingExpiresAt = Date.parse(reply.pairing_expires_at || reply.expires_at), { draftModel, draftEffort } = state.subscription;
    if (!reply.credential || !reply.pairing_code || !(expiresAt > Date.now()) || !(pairingExpiresAt > Date.now())) throw Error("invalid_request");
    if (state.provider === host.constants.SUBSCRIPTION_PROVIDER) host.clearCredential();
    state.subscription = subscription.create({ status: "waiting", credential: String(reply.credential), expiresAt, pairingExpiresAt, pairingCode: String(reply.pairing_code), draftModel, draftEffort, selectionInitialized: Boolean(draftModel) });
    subscription.store();
  }) });
  const use = h("button.btn.primary", { onclick: () => void attempt(async () => {
    const { credential, expiresAt, draftModel: model, draftEffort: reasoningEffort } = state.subscription;
    host.setLine({ credential, provider: host.constants.SUBSCRIPTION_PROVIDER, model, reasoningEffort, expiresAt });
    await host.authorizeProactive();
    box.close();
    toast("接通了，用的是你自己的 Codex 订阅");
  }) }, "就用它");
  const stop = h("button.btn.danger", { onclick: () => void attempt(async () => { await host.api("/subscription/disconnect", { method: "POST", signal, timeoutMs: 10000, body: "{}" }); subscription.forget(); toast("已断开"); }) }, "断开");
  async function attempt(action) {
    if (busy) return;
    busy = true;
    error.textContent = "";
    paint();
    try { await action(); } catch (problem) { if (problem.name !== "AbortError") error.textContent = host.displayError(problem); }
    finally { busy = false; paint(); poll(); }
  }
  const option = (value, label, selected) => h("option", { value, selected }, label);
  function paint() {
    const now = state.subscription, model = now.models.find(item => item.id === now.draftModel), connected = now.status === "connected";
    status.textContent = now.error ? host.displayError(new Error(now.error)) : { waiting: `把下面的配对码填进你电脑上的连接器，${clock(now.pairingExpiresAt || Date.now())} 前有效。`, connected: now.selectionNotice || "连上了。选好型号就能用。", checking: "正在看连接器在不在线……" }[now.status] || "还没有连接。先按下面的步骤在电脑上准备好，再生成配对码。";
    code.hidden = now.status !== "waiting" || !now.pairingCode;
    code.replaceChildren(h("span", {}, now.pairingCode));
    choices.hidden = !connected;
    persistent.hidden = !connected || now.draftEffort !== "persistent";
    models.replaceChildren(option("", "选一个型号", !model), ...now.models.map(item => option(item.id, item.display_name, item.id === now.draftModel)));
    efforts.replaceChildren(...(model?.reasoning_efforts || []).map(id => option(id, labels[id] || id, id === now.draftEffort)));
    pair.hidden = connected;
    pair.textContent = now.credential ? "重新生成配对码" : "生成配对码";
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
  function poll() {
    clearTimeout(timer);
    if (signal.aborted || !state.subscription.credential) return;
    timer = setTimeout(async () => {
      try { await subscription.refresh(signal); }
      catch (problem) {
        if (signal.aborted) return;
        if (LOST.has(problem.message)) subscription.forget("disconnected", problem.message); else state.subscription.error = problem.message || "request_failed";
      }
      paint();
      poll();
    }, state.subscription.error ? 6000 : 2500);
  }
  const box = sheet({ title: "Codex 订阅", note: "用你自己的 ChatGPT 订阅额度，不需要 API Key。", className: "wide", onclose: () => { clearTimeout(timer); controller.abort(); }, body: [status, code, choices, persistent, error, tutorial], foot: [stop, pair, use] });
  void import("/modules/model-guide.js").then(module => module.renderSubscriptionTutorial(tutorial, location.origin)).catch(() => {});
  tutorial.open = !state.subscription.credential;
  paint();
  if (state.subscription.credential) await subscription.refresh(signal).catch(() => {});
  paint();
  poll();
}
