// Only imported for the separately granted owner. The short-lived key stays in
// this dialog's closure. No URL, storage, clipboard, user content HTML or logs.
import { h, sheet, toast, fullTime } from "/ui/dom.js";
import { openLogin } from "/ui/login.js";
import { row as setting } from "/ui/parts.js";
import { reasons } from "/ui/world-forum.js";

const sections = { post: "全部帖子", comment: "全部评论", pending: "玩家举报", appealing: "玩家申诉", history: "处理记录" };
const states = { pending: "待处理", dismissed: "已忽略", removed: "已移除", appealing: "申诉中", upheld: "维持原处理", restored: "已恢复" };
const labels = { remove: "移除", dismiss: "忽略举报", restore: "恢复内容", uphold: "维持原处理", unmute: "解除禁言",
  warn: "移除并警告", mute_7d: "移除并禁言 7 天", mute_30d: "移除并禁言 30 天", mute_forever: "移除并永久禁言" };
const text = value => h("p", { dir: "auto", style: { "white-space": "pre-wrap", "overflow-wrap": "anywhere" } }, value);
const options = choices => Object.entries(choices).map(([value, label]) => h("option", { value }, label));
const button = (label, onclick, style = "") => h("button.btn.sm" + style, { onclick }, label);
const row = (...nodes) => h("div", { style: { display: "flex", gap: "8px", "flex-wrap": "wrap" } }, ...nodes);

export async function openOwner(host, session, current, { emergency = false } = {}) {
  const valid = () => current() && host.state.account.world_review.online === true;
  if (!valid() || document.querySelector("dialog.world-owner[open]")) return;
  const proof = await openLogin(host, { confirm: true, reviewSession: session,
    why: "验证后可以设置世界圈只读，管理帖子、评论和举报。仅本次使用，最多 10 分钟。切到后台会锁定。" });
  if (!proof || !valid()) return;
  const ms = proof.deadline - Date.now();
  if (!/^wm_[a-zA-Z0-9_-]{43}$/.test(proof.ticket) || !(ms > 0 && ms <= 600000))
    return toast("验证已失效，请重新进入世界圈管理。");
  const deadline = performance.now() + ms;
  let key = proof.ticket, busy = false, closed = false, confirmBox = null, before = null, previous = [];
  proof.ticket = "";
  const controller = new AbortController();
  const status = h("p", { role: "status", "aria-live": "polite" });
  function inform(message) {
    status.hidden = !message;
    status.className = message ? "note" : "";
    status.textContent = message;
  }
  const list = h("div.stack"), pages = row();
  const section = h("select", { "aria-label": "管理范围", onchange: () => void load(null, []) }, options(sections));
  const refresh = button("刷新", () => void load(null, []));
  let policy = null;
  const state = h("span", { role: "status" }, "正在确认当前状态…");
  const toggle = button("开启只读", confirmMode);
  toggle.disabled = true;
  const switcher = h("section.grp", { style: { margin: "0" } }, setting("紧急只读", state, toggle));
  const panel = sheet({ title: "世界圈管理", className: "world-owner", note: "仅站长可操作。举报不会自动隐藏内容。",
    body: [h("div.stack", {}, switcher, emergency ? h("p", {},
      "只读期间，玩家仍可浏览、删除自己的内容、屏蔽、举报和申诉。你可以在「世界圈管理」继续处理内容。")
      : h("label.field", {}, "管理范围", section), status, !emergency && [list, pages])],
    foot: [refresh, button("锁定并退出", () => close())], onclose: () => close() });
  const off = host.on("account-changed", () => { if (!valid()) close(); });
  const timer = setTimeout(() => close("验证已到期，请重新进入。"), ms);
  document.addEventListener("visibilitychange", visibility);
  window.addEventListener("pagehide", hide);
  function hide() { close(); }
  function visibility() { if (document.hidden) hide(); }
  function close(note = "") {
    if (closed) return;
    closed = true;
    clearTimeout(timer);
    controller.abort();
    off();
    document.removeEventListener("visibilitychange", visibility);
    window.removeEventListener("pagehide", hide);
    list.replaceChildren();
    if (confirmBox) { confirmBox.body.replaceChildren(); confirmBox.close(); }
    if (panel.dialog.open) panel.close();
    // Revoke only this key. A stale tab must never close a newer login.
    if (valid()) void request("leave", {}, true).catch(() => {});
    key = "";
    if (note) toast(note);
  }
  function active() {
    if (!closed && panel.dialog.open && valid() && !document.hidden &&
        Date.now() < proof.deadline && performance.now() < deadline) return true;
    close();
    return false;
  }
  function request(name, data, leaving = false) {
    return host.v2("/world/owner/" + name, { method: "POST", cache: "no-store", redirect: "error",
      headers: { "X-Snow-Record-Session": session, "X-Snow-World-Session": key },
      ...(leaving ? { keepalive: true } : { signal: controller.signal }), body: JSON.stringify(data) });
  }
  function showMode(value) {
    policy = typeof value?.read_only === "boolean" && Number.isSafeInteger(value.revision) &&
      value.revision >= 0 && (value.changed_ms === null || Number.isSafeInteger(value.changed_ms)) ? value : null;
    toggle.disabled = busy || !policy;
    toggle.textContent = policy?.read_only ? "恢复发言" : "开启只读";
    toggle.classList.toggle("danger", !!policy && !policy.read_only);
    state.textContent = !policy ? "状态未确认，请刷新后核对。" :
      policy.read_only ? "已开启，暂停发言" : "未开启，可直接发布";
    if (policy?.changed_ms) state.append(h("time", { style: { display: "block" },
      dateTime: new Date(policy.changed_ms).toISOString() }, fullTime(policy.changed_ms)));
  }
  function confirmMode() {
    if (busy || !policy || confirmBox || !active()) return;
    const { revision, read_only: wasClosed } = policy;
    const label = wasClosed ? "恢复发言" : "开启只读";
    const dialog = sheet({ title: wasClosed ? "恢复世界圈发言？" : "开启世界圈紧急只读？",
      note: "对所有玩家和设备生效。海姆圈和聊天不受影响。",
      body: text(wasClosed ? "玩家可以重新发帖、评论、点赞和修改昵称。被禁言的玩家仍按原期限处理。" :
        "暂停发帖、评论、点赞和改名。仍可浏览、删除自己的内容、屏蔽、举报和申诉。退出管理后仍保持只读，直到你手动恢复。"),
      foot: [button("取消", () => dialog.close()), button("确认" + label, () => {
        if (busy || !active()) return;
        dialog.close();
        void run(async () => {
          showMode(null);
          try {
            const result = await request("mode", { revision, read_only: !wasClosed });
            if (!active()) return;
            showMode(result.mode);
            if (!policy || policy.read_only === wasClosed || policy.revision !== revision + 1)
              throw Error("world_mode_changed");
            inform(wasClosed ? "已恢复世界圈发言。" : "世界圈已切换为只读。");
            panel.body.scrollTop = 0;
          } catch (error) {
            if (!active()) return;
            if ([401, 403].includes(error.httpStatus) || error.message === "record_session_changed") throw error;
            // A lost acknowledgement is reconciled with a read, never a second write.
            const result = await request("status", {});
            if (!active()) return;
            showMode(result.mode);
            inform(error.message === "world_mode_changed" ? "其他页面已更改设置，请核对当前状态。" :
              "没有收到切换回执，已重新读取状态，请核对。");
          }
        });
      }, wasClosed ? ".primary" : ".danger")], onclose: () => { confirmBox = null; } });
    confirmBox = dialog;
  }
  async function run(work, write = false) {
    if (busy || !active()) return;
    busy = section.disabled = refresh.disabled = toggle.disabled = true;
    panel.body.setAttribute("aria-busy", "true");
    try { await work(); }
    catch (error) {
      if (!active()) return;
      if ([401, 403].includes(error.httpStatus) || error.message === "record_session_changed")
        return close("管理权限已失效，请重新验证。");
      inform(write ? "处理结果未确认，请刷新核对后再操作。" : "暂时无法读取，请刷新。");
      if (write) list.replaceChildren();
    } finally {
      busy = section.disabled = refresh.disabled = false;
      toggle.disabled = !policy;
      panel.body.setAttribute("aria-busy", "false");
    }
  }
  function load(cursor, trail) { return run(() => display(cursor, trail)); }
  async function display(cursor, trail, notice = "") {
    const mode = section.value, entries = mode === "post" || mode === "comment";
    list.replaceChildren();
    pages.replaceChildren();
    inform(notice || "正在读取…");
    // An unreadable post must not prevent the owner from closing the square.
    if (emergency || !policy) {
      const info = await request("status", {});
      if (!active()) return;
      showMode(info.mode);
      if (emergency) { inform(""); return; }
    }
    const data = await request(entries ? "entries" : "cases", { before: cursor, limit: 10,
      ...(entries ? { kind: mode } : mode === "history" ? {} : { status: mode }) });
    if (!active()) return;
    if (data.mode) showMode(data.mode);
    before = cursor;
    previous = trail;
    for (const item of data.items) list.append(card(item));
    if (trail.length) pages.append(button("上一页", () => void load(trail[trail.length - 1], trail.slice(0, -1))));
    if (data.next_before) pages.append(button("下一页", () => void load(data.next_before, [...trail, cursor])));
    inform(notice || (data.items.length ? "" : "这里暂时没有内容。"));
    panel.body.scrollTop = 0;
  }
  function card(item) {
    const target = item.comment_id ? "评论" : "帖子";
    const entry = h("article.grp.stack", { style: { margin: "0", padding: "14px", gap: "9px", "overflow-wrap": "anywhere" } },
      h("small", {}, target + " · " + fullTime(item.created_ms)),
      h("div", {}, h("b", { dir: "auto" }, item.author.nickname), "　", h("small", { title: item.author.player_id }, "#" + item.author.player_id.slice(-6))),
      item.title && (item.comment_id ? h("small", { dir: "auto" }, "原帖　" + item.title)
        : item.title !== item.text && h("b", { dir: "auto" }, item.title)),
      text(item.text ?? "原内容已删除或到期"));
    if (!item.case_id) {
      entry.append(button("移除" + target, () => confirm(item, "remove"), ".danger"));
      return entry;
    }
    entry.append(h("strong", {}, states[item.status] + " · " + reasons[item.reason] + " · " + item.report_count + " 人举报"));
    const evidence = h("div.stack");
    function reports(data, offset) {
      for (const report of data) evidence.append(text("举报 · " + reasons[report.reason] + (report.text ? "　" + report.text : "")));
      if (offset == null) return;
      const more = button("更多举报", () => void run(async () => {
        const page = await request("reports", { case_id: item.case_id, offset });
        if (!active()) return;
        more.remove();
        reports(page.items, page.next_offset);
      }));
      evidence.append(more);
    }
    reports(item.reports, item.next_offset);
    if (item.reports.length) entry.append(evidence);
    if (item.context.length) entry.append(h("details", {}, h("summary", {}, "查看上下文"),
      item.context.map(line => text(line.author.nickname + "　" + line.text))));
    for (const name of ["decision", "appeal", "resolution", "unmute"]) {
      const event = item.history[name];
      if (event) entry.append(text((name === "appeal" ? "申诉" : labels[event.action]) + "　" + event.text));
    }
    const actions = item.status === "pending" ? ["dismiss", "remove", "warn", "mute_7d", "mute_30d", "mute_forever"]
      : item.status === "appealing" ? ["restore", "uphold"] : [];
    if (item.penalty?.startsWith("mute_") && !item.lifted && (!item.until_ms || item.until_ms > Date.now()))
      actions.push("unmute");
    if (actions.length) entry.append(row(actions.map(action => button(labels[action], () => confirm(item, action)))));
    return entry;
  }
  function confirm(item, action) {
    if (busy || confirmBox || !active()) return;
    const remove = action === "remove" || action === "warn" || action.startsWith("mute_");
    const reason = h("select", { "aria-label": "处理原因" }, options(reasons));
    reason.value = item.reason || "other";
    const note = h("textarea", { rows: 2, maxLength: 400, "aria-label": "处理备注", autocomplete: "off",
      placeholder: "处理备注（选填，仅站长可见）" });
    const label = labels[action];
    const dialog = sheet({ title: "确认" + label + "？", note: remove ? "内容和下方回复将一起隐藏。作者可以申诉。" : "请核对本次处理。",
      body: [h("p.quoted", { dir: "auto" }, item.text ?? "原内容已删除或到期"),
        remove && h("label.field", {}, "处理原因", reason), h("label.field.area", {}, note)],
      foot: [button("取消", () => dialog.close()), button("确认" + label, () => {
        if (busy || !active()) return;
        const data = { text: note.value.trim() || label, ...(remove && { reason: reason.value }) };
        dialog.close();
        void run(async () => {
          if (item.case_id) await request("decide", { ...data, case_id: item.case_id, action });
          else await request("cleanup", { ...data, post_id: item.post_id, comment_id: item.comment_id });
          host.emit("world-cases-changed");
          if (active()) await display(before, previous, "已处理。");
        }, true);
      }, remove ? ".danger" : ".primary")], onclose: () => { confirmBox = null; } });
    confirmBox = dialog;
  }
  await load(null, []);
}
