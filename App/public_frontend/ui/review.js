// Direct publishing uses the login-bound owner session. A private installation
// keeps the one-time handoff and never loads the online management client.
import { h, sheet, toast, loadOptionalModule } from "/ui/dom.js";
import { openLogin } from "/ui/login.js";

export async function openReview(host, { emergency = false } = {}) {
  const session = host.state.account?.session_id;
  const current = () => {
    const me = host.state.account;
    return session && me?.session_id === session && me.signed_in && me.account?.role === "admin" &&
      me.world_review?.available === true && !me.account.purge_after_ms;
  };
  if (!current()) return toast("请刷新账号状态后再试。");
  if (host.state.account.world_review.online === true) {
    const owner = await loadOptionalModule("/ui/world-owner.js");
    if (current()) return owner.openOwner(host, session, current, { emergency });
    return;
  }
  let timer, deadline = 0, monotonicEnd = 0, busy = false;
  const code = h("input", { readOnly: true, autocomplete: "off", autocapitalize: "off", spellcheck: false,
    "aria-label": "审核一次性凭证", onfocus: () => code.select(), onclick: () => code.select() });
  const field = h("label.field", { hidden: true }, code);
  const note = h("p.note.review-note", { role: "status", "aria-live": "polite" });
  const start = h("button.btn.primary", { onclick: begin }, "验证身份并获取凭证");
  const stop = h("button.btn", { onclick: lock }, "锁定审核台");
  const box = sheet({ title: "审核中心", note: "世界圈 · 仅限当前授权的管理员",
    body: [h("div.stack", {},
      h("ol.step-list", {}, h("li", {}, "在受信任的电脑上打开私有审核台。"), h("li", {}, "回到这里验证身份，领取一次性凭证。"),
        h("li", {}, "2 分钟内把凭证填到审核台。每次审核最多 10 分钟。")),
      field, note,
      h("p.step-note", {}, "凭证只能使用一次，请勿转发或截图。领取新凭证后，上次的凭证和已打开的审核台会失效。"))],
    foot: [stop, start],
    onclose: () => {
      clear(); off();
      window.removeEventListener("pagehide", close);
      document.removeEventListener("visibilitychange", expire);
      window.removeEventListener("pageshow", expire);
    }
  });
  function clear() {
    clearTimeout(timer);
    deadline = monotonicEnd = 0;
    code.value = "";
    field.hidden = true;
  }
  function expire() {
    if (!deadline || (Date.now() < deadline && performance.now() < monotonicEnd)) return;
    clear();
    note.textContent = "凭证已到期。已验证的审核台可用至本次审核结束。";
  }
  document.addEventListener("visibilitychange", expire);
  window.addEventListener("pageshow", expire);
  function close() {
    // Revocation and pagehide cannot wait for a queued native close event.
    clear();
    field.remove();
    if (box.dialog.open) box.close();
  }
  const off = host.on("account-changed", () => { if (!current()) close(); });
  window.addEventListener("pagehide", close);
  function active() {
    return box.dialog.open && current();
  }
  function wait(flag) {
    busy = start.disabled = stop.disabled = flag;
  }
  async function begin() {
    if (busy || !active()) return;
    wait(true);
    clear();
    note.textContent = "";
    try {
      const reply = await openLogin(host, { confirm: true, reviewSession: session,
        why: "为私有世界圈审核台生成一次性凭证。只有你本人准备审核时才继续。" });
      if (!reply || !active()) return;
      const remaining = reply.deadline - Date.now();
      if (!/^wc_[a-zA-Z0-9_-]{32}$/.test(reply.ticket) || !(remaining > 0 && remaining <= 120000)) {
        note.textContent = "凭证未生效或已过期，请重新验证。";
        return;
      }
      code.value = reply.ticket;
      field.hidden = false;
      code.focus();
      note.textContent = "已选中凭证，请复制到自己的私有审核台。关闭本页会清空显示。";
      start.textContent = "重新验证并获取凭证";
      deadline = reply.deadline;
      monotonicEnd = performance.now() + remaining;
      timer = setTimeout(expire, remaining + 1);
    } catch (_) {
      note.textContent = "验证未完成，请核对授权后重试。";
    } finally { wait(false); }
  }
  async function lock() {
    if (busy || !active()) return;
    wait(true);
    clear();
    try {
      const reply = await host.v2("/account/review-lock", { method: "POST", cache: "no-store", redirect: "error",
        headers: { "X-Snow-Record-Session": session }, body: "{}" });
      if (reply.closed !== true) throw Error("not_closed");
      note.textContent = "审核台已锁定，未使用的凭证也已失效。";
    } catch (_) {
      note.textContent = "暂时无法确认锁定结果，请退出私有审核台并重试。";
    } finally { wait(false); }
  }
}
