import { h, icon, toast, ask, dayKey } from "/ui/dom.js";
import { face, toggle } from "/ui/parts.js";
import { artFor } from "/ui/scene.js";
import { hasLine, previewAllowed } from "/modules/activity-turn.js";
import { active, saveRound } from "/modules/activity-journal.js";
import { encounters, GAMES } from "/modules/activity-deck.js";

export const nameOf = kind => GAMES[kind]?.[0] || (kind === "date" ? "双人约会" : "基地偶遇");
export const nearby = (host, book) => encounters(host, book.seen, dayKey());
export const quiet = text => h("p.play-small", {}, text);
export function person(ctx, cid) {
  return face(ctx.host, ctx.host.characterById(cid), { priority: true });
}
export function landscape(ctx, place, title, label, extra) {
  const host = ctx.host, art = artFor(host.state.config.scene_art, host.sceneVisualKey(place), host.currentPeriod());
  return h("div.play-view", {}, art && h("img", { src: art.src, alt: "", style: { "object-position": art.focus }}),
    h("div", {}, h("small", {}, label), h("b", {}, title)), extra);
}
export function slot(ctx, event) {
  return h("button.play-spot", { onclick: () => ctx.go({ event }), dataset: { slot: event.zone } },
    landscape(ctx, event.place, event.title, event.place, person(ctx, event.cid)),
    h("span", {}, h("b", {}, ctx.name(event.cid)), "在这里", icon("chev")));
}
export function lineNodes(ctx, lines) {
  return h("div.play-lines", {}, lines.flatMap(({ cid, text, beat }, i) => [
    beat && h("p.play-beat", {}, beat),
    h("div.play-line", { dataset: { me: !cid }, style: { "--index": Math.min(i, 5) } },
    cid && person(ctx, cid), h("div", {}, h("small", {}, cid ? ctx.name(cid) : "我"), h("p", {}, text),
      cid && lines[i].requestId && h("span.play-audio", {
        dataset:{messageId:lines[i].requestId + ":" + (lines[i].utteranceIndex || 0)}
      })))]));
}
export function needsLine(ctx, kind) {
  const { host } = ctx;
  if (previewAllowed(host) || hasLine(host, kind)) return false;
  ctx.show("接通线路再开始", [quiet(host.configured() ? "这条线路暂不支持活动，请配置可用的 API。" : host.missingLine())],
    [back(ctx), action(ctx, "配置 API", () => { ctx.box.close(); return host.openConnect(); }),
      host.state.config?.accounts?.enabled && !host.state.account?.signed_in &&
        action(ctx, "请登录", () => { ctx.box.close(); host.go("page", "account"); }, "soft")]);
  return true;
}
export function modePicker(ctx, round, price, { trip = false } = {}) {
  const available = hasLine(ctx.host, round.kind), label = trip ? "即兴剧情" : "即兴出题";
  const note = quiet(""), pay = () => { note.textContent = price(); };
  const improvisation = toggle(label, !!round.improvise, value => {
    round.improvise = value;
    pay();
  }, { disabled: !round.online });
  const switches = available && h("div.play-modes", {},
    previewAllowed(ctx.host) && h("label", {}, "角色用当前模型回答", toggle("角色用当前模型回答", !!round.online, value => {
      round.online = value;
      if (!value) { round.improvise = false; improvisation.show(false); }
      improvisation.disabled = !value;
      pay();
    })), h("label", {}, label, improvisation));
  pay();
  return { node: h("div.play-cost", {}, switches, note, available && quiet("仅发送本轮公开内容和角色资料，不读取私聊。")), pay };
}
export function newRound(ctx, kind, scope, people) {
  const { host } = ctx, online = hasLine(host, kind);
  return { id: host.newId(), kind, scope, people, online, model: online ? host.state.model : "",
    ...(online && host.state.provider === host.constants.SUBSCRIPTION_PROVIDER ? {effort:host.state.reasoningEffort} : {}),
    provider: online ? host.state.provider : "", day: dayKey(), period: host.currentPeriod(), phase: "setup", step: 0,
    lines: [], calls: 0, createdAt: Date.now() };
}
export function action(ctx, text, run, style = "primary", options = {}) {
  return h("button.btn." + style, { onclick: () => void ctx.act(run), ...options }, text);
}
export const back = (ctx, label = "返回日常", options = {}) => action(ctx, label, () => ctx.go(options), "soft");
export function abandon(ctx) {
  const { host, round, book } = ctx;
  return action(ctx, "结束本次", async () => {
    if (!await ask({ title: "结束" + nameOf(round.kind) + "？", note: "进度将移除。已发出的请求可能计费，聊天里的约定仍可单独处理。", action: "结束", danger: true })) return;
    await saveRound(host, book, round, { remove: true });
    ctx.go({});
  }, "soft");
}
export function checkPending(ctx, resume) {
  const { round } = ctx;
  if (!round.pending && !round.problem) return false;
  const pending = !!round.pending;
  ctx.show(nameOf(round.kind), [
    h("h3", {}, pending ? "上一条结果还没取到" : "这一步没有发出去"),
    quiet(pending ? "可能已经产生费用。查询只读取原请求，不会重复调用模型。" :
      round.problem === "activity_private" ? "输入里可能有隐私内容，未发送给模型。" : "原线路暂不可用，进度保留在本机。")],
    [abandon(ctx), pending && action(ctx, "查询原结果", () => resume(true))]);
  return true;
}
export const available = ctx => ctx.isOpen() && active(ctx.host, ctx.book) && ctx.host.state.writerOwned;
export function guard(ctx) {
  if (!available(ctx)) throw Error("history_busy");
}
export function compose(ctx, label, submit, { limit = 130, button = "发送" } = {}) {
  const input = h("textarea", { rows: 2, "aria-label": label, placeholder: label, maxLength: limit });
  const send = action(ctx, button, () => {
    const text = input.value.trim();
    if (!text) { input.focus(); toast("先写一点内容。"); return; }
    return submit(text);
  }, "soft");
  return h("div.play-input", {}, input, send);
}
