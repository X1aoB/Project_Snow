// Installed only on an account's private page. No free operation calls generate.
import { h } from "/ui/dom.js";
import { circleAccountReady, heimKey, pendingHeimId } from "/modules/circles.mjs";
import { providerName } from "/ui/line.js";
import { face } from "/ui/parts.js";

const terms = "heim-v1";
const reason = {
  heim_output_rejected: "返回的内容不符合发布要求。",
  heim_entry_missing: "原内容已删除。",
  heim_posts_full: "动态已满。",
  heim_comments_full: "评论已满。",
  session_expired: "登录已过期。"
};
function usageLine(usage) {
  const count = n => Number.isSafeInteger(n) && n >= 0 ? n.toLocaleString("zh-CN") : "未知";
  return "调用 " + count(usage?.provider_calls) + " 次 · 输入 " + count(usage?.input_tokens)
    + " · 输出 " + count(usage?.output_tokens) + " · 总词元 " + count(usage?.total_tokens);
}

export async function recordHeimUsage(host, current, result) {
  if (!result.character_id || !result.usage || !Number.isSafeInteger(result.started_ms)) return false;
  const entry = await host.operationReceipt(result.character_id, result.request_id, result.started_ms, "heim", result.usage);
  if (!entry || !current()) return false;
  await host.saveFeatureState(entry.key, entry);
  if (current()) host.emit("usage-saved", entry);
  return true;
}

// A service switch may close the private timeline while an invitation is in
// flight. The usage page can finish accounting without mounting either circle.
export function closedHeimReceipt(host, redraw) {
  const { account, config } = host.state, session = account?.session_id;
  if (!circleAccountReady(host.state) || config?.heim_circle?.enabled !== false) return null;
  const request_id = pendingHeimId(host);
  if (!request_id) return null;
  const line = h("p", { role: "status" }, "海姆圈暂停中。上次邀请的费用还没有核对。");
  const read = h("button.btn.sm", { onclick: async () => {
    if (read.disabled || !current()) return;
    read.disabled = true;
    try {
      const result = await host.v2("/heim/receipt", { method: "POST", redirect: "error", cache: "no-store",
        headers: { "X-Snow-Record-Session": session }, body: JSON.stringify({ request_id }) });
      if (!current()) return;
      const known = { completed: "已完成", failed: "未发布", uncertain: "可能已经计费，请核对服务商账单", pending: "还在等待" };
      if (result.request_id !== request_id || !Object.hasOwn(known, result.status) || result.usage?.kind !== "heim" ||
          "post" in result || "unread" in result) throw Error("invalid_response");
      line.textContent = known[result.status] + " · " + usageLine(result.usage);
      if (!["completed", "failed"].includes(result.status)) return;
      if (await recordHeimUsage(host, current, result) && current()) {
        host.localPreferences.removeItem(heimKey);
        read.hidden = true;
        await redraw();
      }
    } catch {
      if (current()) line.textContent = "暂时没有查到结果，请稍后再查。未重复发出邀请。";
    } finally { read.disabled = false; }
  } }, "仅查询上次邀请");
  const box = h("div.grp", {}, h("h3", {}, "海姆圈邀请"), h("div.sr", {}, line, read));
  function current() {
    return box.isConnected && !box.closest("[hidden]") && circleAccountReady(host.state) &&
      host.state.config?.heim_circle?.enabled === false && host.state.account.session_id === session &&
      pendingHeimId(host) === request_id;
  }
  return box;
}

export function heimInvitations({ host, api, current, open, confirm, run, send, panel, onPost, warn }) {
  const { state } = host;
  function status(text, ...parts) {
    if (!current()) return;
    panel.hidden = false;
    panel.replaceChildren(h("div", {}, text), ...parts.filter(Boolean));
  }
  function paidCheck(id) {
    confirm("已核对这次邀请？", "如果服务商已经扣费，再次邀请将另行计费。关闭后不再从本机查询这次结果。", "已核对，结束查询", box => {
      api.forget(id);
      box.close();
      panel.hidden = true;
    });
  }
  function unresolved(id, note, canEnd, usage) {
    status(note, usage && h("small", {}, usageLine(usage)),
      h("button.btn.sm", { onclick: () => run(check) }, "仅查询结果"),
      canEnd && h("button.btn.sm", { onclick: () => paidCheck(id) }, "我已核对费用"));
  }
  async function accept(result) {
    const { request_id, status: outcome, post, usage } = result;
    if (outcome === "pending") {
      unresolved(request_id, "她还在准备。查询不会再次调用模型。", false, usage);
      return;
    }
    const saved = await recordHeimUsage(host, current, result).catch(() => false);
    if (!current()) return;
    if (outcome === "uncertain") {
      unresolved(request_id, "这次邀请可能已经计费，请到服务商核对。不会重新发送。", true, usage);
      return;
    }
    api.forget(request_id);
    if (post) onPost(post);
    const message = outcome === "completed" ? post ? "她已回应。" : "已完成，动态已删除。"
      : "这次没有发布。" + (reason[result.terminal_error] || "请核对服务商用量。");
    status(message, h("small", {}, usageLine(usage) + (saved ? "" : " · 未写入本机用量")),
      h("button.cact", { onclick: () => { panel.hidden = true; } }, "知道了"));
  }
  async function check() {
    const request_id = api.pending();
    if (!request_id) return;
    let result;
    try { result = await send("receipt", { request_id }); }
    catch (error) {
      if (error.httpStatus === 401 || error.message === "record_session_changed") throw error;
      unresolved(request_id, "暂时没有查到结果，可能已经计费。请稍后再查或到服务商核对。", true);
      return;
    }
    await accept(result);
  }
  function invite(person, target) {
    if (!current()) return;
    const { provider, model, credential, reasoningEffort } = state;
    const task = target.reply_to ? "回复这条评论" : target.post_id ? "评论这条动态" : "发一条动态";
    const scope = target.reply_to ? "只附上这条动态和选中的评论。" : target.post_id ? "只附上这条动态。" : "不附上以前的动态。";
    const note = providerName(host, provider) + " · " + model + "。本次会发送角色资料，" + scope +
      (target.post_id ? "她也可以决定是否点赞。" : "") + "仅调用一次模型，可能产生费用。";
    confirm("邀请" + person.display_name + task + "？", note, "确认费用并邀请", async box => {
      box.close();
      if (!host.configured() || provider !== state.provider || model !== state.model || credential !== state.credential ||
        reasoningEffort !== state.reasoningEffort) throw Error("line_changed");
      if (state.config.heim_circle.notice_version !== terms) throw Error("heim_consent_required");
      const request_id = host.newId();
      api.remember(request_id);
      status("已发出邀请，正在等" + person.display_name + "的回应……");
      let result;
      try {
        result = await send("generate", { request_id, character_id: person.character_id,
          provider, model, credential, ...target, accepted_cost_notice: true, notice_version: terms,
          ...(provider === host.constants.SUBSCRIPTION_PROVIDER ? { reasoning_effort: reasoningEffort } : {}) });
      } catch (error) {
        if (!current()) return;
        if (error.message === "record_session_changed" || error.httpStatus === 401) throw error;
        if ([400, 403, 404, 422, 429].includes(error.httpStatus) && error.message !== "request_failed") {
          api.forget(request_id);
          panel.hidden = true;
          throw error;
        }
        await check();
        return;
      }
      await accept(result);
    });
  }
  function pick(target) {
    if (!current()) return;
    if (api.pending()) { void run(check); return; }
    if (!host.configured() || state.credential === host.constants.LOCAL_DEMO_SESSION) {
      confirm("还没有接通线路", "邀请少女们需要使用你的模型。阅读和手动互动不需要线路。", "接通线路", box => {
        box.close();
        void host.openConnect();
      });
      return;
    }
    if (state.config.heim_circle.notice_version !== terms) { warn("邀请说明有更新，请刷新页面。"); return; }
    const people = h("div.circle-people", {}, state.characters.map(person => h("button", { onclick: () => {
      box.close();
      invite(person, target);
    } }, face(host, person, { className: "sm" }), person.display_name)));
    const box = open({ title: "邀请哪位少女？", note: "一次一位。选好后还需要确认费用。", body: [people] });
    if (box) host.bindAvatarImages(people);
  }
  return { pick, check };
}
