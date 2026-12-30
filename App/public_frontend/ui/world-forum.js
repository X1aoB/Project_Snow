import { h } from "/ui/dom.js";

export const reasons = { politics: "涉政", sexual: "色情低俗", illegal: "暴力或违法",
  spam: "广告或垃圾信息", abuse: "辱骂或骚扰", privacy: "侵犯隐私", other: "其他问题" };
const reason = item => (item.reason === "politics" ? "涉政内容" : reasons[item.reason]) || "违反发言规则";
const appealNote = item => item.can_appeal ? "如果觉得有误，可以申诉一次。" : "";
const end = until => new Date(until).toLocaleString("zh-CN",
  { year: "numeric", month: "long", day: "numeric", hour: "2-digit", minute: "2-digit", hour12: false });

function restriction(mute) {
  const duration = mute.until_ms === null ? "你已被永久禁言" : "你被禁言到 " + end(mute.until_ms);
  return duration + "，原因是「" + reason(mute) + "」。期间可以浏览，不能发帖、评论和改昵称。" + appealNote(mute);
}

export function sanctionText(item) {
  if (item.role !== "author") return "";
  if (item.status === "restored") return "申诉通过，已撤销本次处理。";
  if (!item.penalty) return "你的一条内容因「" + reason(item) + "」被删除。" + appealNote(item);
  const removed = "你的一条内容因「" + reason(item) + "」被删除，";
  if (item.penalty === "warn") return removed + "这是第 " + item.violation_count + " 次警告。再次违规会被禁言。" + appealNote(item);
  const count = "这是第 " + item.violation_count + " 次违规。";
  return removed + count + (item.lifted ? "本次禁言已解除。" + appealNote(item) :
    item.until_ms && item.until_ms <= Date.now() ? "本次禁言已到期。" + appealNote(item) : restriction(item));
}

/** The text is one piece from the server. Only its headings and lists are set here, never a word changed. */
function laid(lines) {
  const parts = [];
  for (const line of lines) {
    const item = /^(\d+\.|-) (.+)$/.exec(line);
    if (item) {
      const tag = item[1] === "-" ? "ul" : "ol";
      if (parts[parts.length - 1]?.localName !== tag) parts.push(h(tag));
      parts[parts.length - 1].append(h("li", {}, item[2]));
    } else if (line.trim()) parts.push(line.endsWith("：") ? h("h3", {}, line.slice(0, -1)) : h("p", {}, line));
  }
  return parts;
}

// The complete and versioned text always comes from the signed-in session's server.
export function worldForum({ open, run, send, warn, current, appeal, panel }) {
  let rules, mute, readOnly = false;
  const paused = "世界圈暂时只读。仍可浏览、删除自己的内容、屏蔽、举报和申诉。";
  const button = (text, onclick) => h("button.btn.sm", { onclick }, text);
  const link = () => h("button.world-rules-link", { type: "button", onclick: () => show() }, "发言规则");
  function show(after) {
    if (!rules) return warn("发言规则暂时不可用，请刷新。");
    const snapshot = rules, [title, ...lines] = snapshot.text.split("\n"), edition = /\d+$/.exec(snapshot.version);
    const check = h("input", { type: "checkbox", checked: false, autoComplete: "off" });
    let proceed = false;
    const accept = h("button.btn.primary", { disabled: true, onclick: () => {
      if (!check.checked) return;
      void run(async () => {
        await send("accept", { version: snapshot.version, accepted: true });
        proceed = true;
        box.close();
      });
    } }, "确认并继续");
    check.onchange = () => { accept.disabled = !check.checked; };
    const box = open({ title, note: edition && "第 " + edition[0] + " 版",
      body: h("div.world-rules", {}, laid(lines)),
      foot: [!snapshot.accepted && h("label.world-agreement", {}, check, "我已阅读，会遵守"), h("button.btn", { onclick: () => box.close() }, snapshot.accepted ? "关闭规则" : "取消"), !snapshot.accepted && accept],
      onclose: () => { if (proceed && current() && rules?.accepted) after?.(); } });
  }
  function guard(action) {
    if (mute) return warn(restriction(mute));
    if (!rules?.filter_ready) return warn("发言检查暂不可用，可以继续浏览。");
    if (!rules.accepted) return show(action);
    action();
  }
  function receive(result) {
    const previous = readOnly;
    if (typeof result.read_only === "boolean") readOnly = result.read_only;
    if (result.rules) { rules = result.rules; mute = result.mute; }
    if (!rules || !result.rules && previous === readOnly) return;
    panel.dataset.state = readOnly ? "paused" : mute ? "muted" : !rules.filter_ready ? "unavailable" : rules.accepted ? "accepted" : "review";
    panel.replaceChildren(readOnly ? h("p.world-muted", { role: "status" }, paused) :
      h("p.world-gist", {}, rules.version === "world-rules-2"
      ? "帖子和评论直接发布。请勿发布涉政、色情、广告和个人信息。站长会处理违规内容。"
      : "不发涉政、色情、广告和个人信息。违规内容会被删除，再次违规会禁言。"), link());
    if (!readOnly && !rules.filter_ready) panel.append(h("p", {}, "发言检查暂不可用，可以继续浏览。"));
    if (mute) {
      panel.append(h("p.world-muted", { role: "status" }, restriction(mute)));
      if (mute.can_appeal) panel.append(button("申诉", () => appeal(mute)));
    }
  }
  function guidance() {
    return h("p.world-guidance", {}, "所有登录玩家都能看到。请不要发涉政、色情、广告和个人信息。", link());
  }
  function rejection(error) {
    if (error.message === "world_read_only") return paused + "本次操作没有生效。";
    if (error.message === "world_support") return error.forumHint || "这条消息没有公开。请找信任的人陪伴，遇到紧急危险时请联系当地急救中心。";
    if (error.message === "world_content_rejected")
      return "这段内容可能涉及「" + (error.forumHint || "不适宜内容") + "」，不能发布。请修改后再发。";
    if (error.message === "world_filter_unavailable") return "发言检查暂不可用，可以继续浏览。";
    if (error.message === "world_rules_required") return "发言规则已更新，请重新阅读并确认。";
    if (error.message === "world_muted") return mute ? restriction(mute) : "你已被禁言，请刷新查看原因和结束时间。";
  }
  return { guard, receive, guidance, rejection, get readOnly() { return readOnly; } };
}
