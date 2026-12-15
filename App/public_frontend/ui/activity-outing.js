import { dayKey, h, icon, toast } from "/ui/dom.js";
import { sceneCards, roll } from "/modules/activity-deck.js";
import { saveRound } from "/modules/activity-journal.js";
import { finish, invoke } from "/modules/activity-turn.js";
import { abandon, action, back, checkPending, compose, guard, landscape, lineNodes, modePicker, nameOf, nearby, needsLine, newRound, person, quiet } from "/ui/activity-parts.js";

const label = item => item?.display_name || item?.location_name || item?.name;
const present = (ctx, place) => place && ctx.host.here() === place && ctx.host.worldPresence()[ctx.round.people[0]]?.location === place;
const waiting = ctx => ctx.host.signedPendingRendezvous(ctx.round.people[0]).value;
const demo = host => host.state.credential === host.constants.LOCAL_DEMO_SESSION;
const sceneCharge = (host, date) => !host.configured() || demo(host) ? 0 : date ? 3 : 1;
const stopped = "地点或日程发生了变化，本次没有增加新的足迹。";

export function openOuting(ctx, { date, preset, event }) {
  const host = ctx.host;
  if (!ctx.round) {
    if (needsLine(ctx)) return;
    if (date) {
      ctx.round = { ...newRound(ctx, "date", "date:" + date, [date]), stops: [], preset };
    } else {
      const fresh = nearby(host, ctx.book.value).find(item => item.slot === event.slot);
      if (!fresh) { ctx.go({}); return toast("她的日程更新了，看看别的地点吧。"); }
      ctx.round = { ...newRound(ctx, "encounter", "encounter", [event.cid]), slot: event.slot,
        place: event.place, card: event.id, title: event.title, question: event.text, options: event.options, stops: [] };
    }
  }
  const r = ctx.round;
  if (event && r.slot !== event.slot) {
    return ctx.show("还有一段偶遇", [top(ctx, r.place, r.title),
      quiet("和" + ctx.name(r.people[0]) + "的偶遇还没结束。结束或保存这段经历后，可以再从地图出发。")],
      [back(ctx), action(ctx, "继续上次", () => ctx.go({resume:r.id}))]);
  }
  if (checkPending(ctx, () => react(ctx, true))) return;
  if (r.day !== dayKey() && !["after","ended"].includes(r.phase)) return ended(ctx, "新的一天开始了，旧约定已结束。");
  if (r.phase === "setup") return r.kind === "date" ? choosePlace(ctx) : encounter(ctx);
  if (r.phase === "inviting") return invitation(ctx);
  if (r.phase === "meeting") return meetup(ctx);
  if (r.phase === "after") return after(ctx);
  if (r.phase === "ended") return ended(ctx, r.reason);
  if (r.phase === "topic") return ctx.show("即兴剧情", [quiet("已经到达" + r.place + "。")],
    [abandon(ctx), action(ctx, "生成情境", () => react(ctx))]);
  return scene(ctx);
}

function cost(ctx, date) {
  const { host, round:r } = ctx;
  return modePicker(ctx, r, () => {
    const play = Number(r.online) + Number(!!r.improvise), movement = sceneCharge(host, date);
    if (!play && !movement) return "本地模拟 · 不调用模型";
    return (date ? "每站" : "本次") + "最多调用 " + (play + movement) + " 次" +
      (movement ? "，含" + (date ? "邀约与见面最多 3 次" : "见面最多 1 次") : "") +
      (play ? "，" + (r.improvise ? "剧情和回应各 1 次" : "回应 1 次") : "，互动使用模拟短句") + "。";
  }, { trip:true });
}
function top(ctx, place, title) {
  const id = ctx.round.people[0];
  return landscape(ctx, place, title, ctx.name(id) + " · " + place, person(ctx, id));
}
function choosePlace(ctx) {
  const { host, round:r } = ctx, cid = r.people[0], later = r.stops.length;
  if (waiting(ctx)) return ended(ctx, "已有一份约定。请先在聊天里赴约或取消，再重新邀请。");
  const locations = host.movementCatalog().filter(p => !r.stops.some(s => s.locationId === p.location_id));
  if (!locations.length) return ended(ctx, "暂时没有下一站。");
  const place = h("div.play-places", { role:"group", "aria-label":"选择约会地点" });
  const preview = quiet(""), hero = h("div");
  const name = item => item.location_id === "character_room" ? ctx.name(cid) + "的房间" : label(item);
  let selected;
  const select = item => {
    selected = item;
    preview.textContent = "将发送「" + host.movementInvitationFor(item, label(item)) + "」";
    hero.replaceChildren(top(ctx, name(item), "第 " + (later + 1) + " 站"));
    host.bindAvatarImages(hero);
    for (const button of place.children) button.setAttribute("aria-pressed", String(button.dataset.id === item.location_id));
  };
  place.append(...locations.map(item => h("button", { dataset: { id: item.location_id }, onclick: () => select(item) }, name(item))));
  select(locations.find(item => item.location_id === r.preset) || locations[0]);
  const mode = cost(ctx, true);
  const invite = async () => {
    if (!host.configured()) return host.openConnect();
    if (host.busy()) return toast("等她说完再出发。");
    if (waiting(ctx) || dayKey() !== r.day) return ended(ctx, stopped);
    if (!await host.openCharacter(cid)) throw Error("activity_changed");
    guard(ctx);
    if (host.busy() || waiting(ctx)) return toast("请先处理聊天里的约定或回复。");
    if (!host.configured() || (r.online && (host.state.provider !== r.provider || host.state.model !== r.model))) throw Error("activity_line");
    const invitation = host.movementInvitationFor(selected, label(selected));
    Object.assign(r, { phase:"inviting", locationId:selected.location_id, inviteId:host.newId(), destination:name(selected),
      lines:[], step:0, problem:"", warning:"", tripDemo:demo(host) });
    await saveRound(host, ctx.book, r);
    guard(ctx);
    if (host.state.selected !== cid) return ended(ctx, stopped);
    ctx.wait("等" + ctx.name(cid) + "答复邀请");
    const type = host.currentThread()?.channel === "in_person" ? "speech" : "message";
    await host.submitUserBlocks([{ type, text:invitation }], { movementLocationId:r.locationId, preparedId:r.inviteId });
    return resolveInvitation(ctx);
  };
  ctx.show("和" + ctx.name(cid) + "约会", [hero, quiet("最多三站，每站都要等她答应。你们都可以随时结束。"),
    place, preview, later ? quiet(mode.node.querySelector("p").textContent) : mode.node],
    [later ? action(ctx, "结束约会", () => keep(ctx), "soft") : back(ctx), action(ctx, "发出邀请", invite)]);
}

function invitation(ctx) {
  ctx.show("确认邀约", [top(ctx, ctx.round.destination, "等她的答复"), quiet("查看原来的邀请，不会再次发送。")],
    [abandon(ctx), action(ctx, "查看答复", () => resolveInvitation(ctx))]);
}
async function resolveInvitation(ctx) {
  const { host, round:r } = ctx, cid = r.people[0];
  const user = await host.storeGet("messages", "user:" + r.inviteId);
  const reply = user?.requestId && (await host.messagesOf(cid)).find(m => m.role === "assistant" && m.requestId === user.requestId);
  if (!reply || !user || user.movementLocationId !== r.locationId) return invitation(ctx);
  const movement = reply.movementStatus, pending = waiting(ctx);
  const wait = movement?.status === "character_waiting";
  if (!movement || movement.location_id !== r.locationId || !wait && movement.status !== "applied") {
    const reason = { decline: "她婉拒了这次邀请。", defer: "她想改天再去。", clarify: "她想再确认目的地。" }[movement?.status] || "这次邀请没有达成约定。";
    r.phase = "ended";
    r.reason = reason;
    await saveRound(host, ctx.book, r);
    return ended(ctx, reason);
  }
  r.place = movement.location_name;
  if (wait) r.meeting = user.requestId + ":rendezvous_waiting";
  else delete r.meeting;
  if (wait && pending && pending.rendezvous_id === r.meeting) {
    r.phase = "meeting";
    await saveRound(host, ctx.book, r);
    return meetup(ctx);
  }
  if (!present(ctx, r.place) || pending) return ended(ctx, stopped);
  return arrive(ctx);
}
function meetup(ctx) {
  const { round:r, host } = ctx, cid = r.people[0];
  const pending = waiting(ctx);
  if (!pending && present(ctx, r.place)) return ctx.show("已经见面", [top(ctx, r.place, "继续这次约会")],
    [abandon(ctx), action(ctx, "继续", () => arrive(ctx))]);
  if (pending?.rendezvous_id !== r.meeting) return ended(ctx, stopped);
  ctx.show("她答应了", [top(ctx, r.place, "约定见面"), quiet("她在这里等你。赴约后才会留下这一站的记录。"),
    !demo(host) && quiet("见面回应最多调用 1 次。")], [abandon(ctx), action(ctx, "前往赴约", () => visit(ctx))]);
}
function encounter(ctx) {
  const { round:r } = ctx;
  const depart = async () => {
      if (r.slot !== [dayKey(), ctx.host.currentPeriod(), r.place, r.people[0]].join("|") || waiting(ctx)) return ended(ctx, stopped);
      if (!r.version) await saveRound(ctx.host, ctx.book, r);
      return visit(ctx);
  };
  if (!r.version && !r.online && !sceneCharge(ctx.host, false) && !ctx.busy && !ctx.host.busy()) return void ctx.act(depart);
  ctx.show("基地偶遇", [top(ctx, r.place, r.title), h("p", {}, r.question), cost(ctx, false).node],
    [back(ctx), action(ctx, "过去看看", depart)]);
}
async function visit(ctx) {
  const { host, round:r } = ctx, cid = r.people[0];
  if (host.busy()) return toast("等她说完再出发。");
  if (r.day !== dayKey() || host.presenceOf(cid).location !== r.place || waiting(ctx)?.rendezvous_id !== r.meeting) return ended(ctx, stopped);
  ctx.wait("正在前往" + r.place);
  const ok = await host.visitCharacter(cid);
  if (!ok || !present(ctx, r.place) || waiting(ctx)) {
    if (r.meeting && waiting(ctx)?.rendezvous_id === r.meeting) return meetup(ctx);
    return ended(ctx, stopped);
  }
  return arrive(ctx);
}
async function arrive(ctx) {
  const { host, round:r } = ctx;
  if (!present(ctx, r.place) || r.day !== dayKey()) return ended(ctx, stopped);
  r.period = host.currentPeriod();
  r.at = Date.now();
  r.look = host.wardrobe()?.current(r.people[0])?.title || "病号服";
  if (r.kind === "date") {
    const pool = sceneCards(host.sceneVisualKey(r.place), r.period);
    const cue = pool[roll(r.id + r.place, pool.length)];
    Object.assign(r, { card:cue.id, title:cue.title, question:cue.text, options:cue.options });
  }
  r.phase = r.improvise ? "topic" : "scene";
  await saveRound(host, ctx.book, r);
  if (r.improvise && ctx.isOpen()) return react(ctx);
  scene(ctx);
}
function enterEncounter(ctx) {
  const { host, round:r } = ctx;
  if (ctx.onStage || r.kind !== "encounter" || !ctx.isOpen()) return false;
  if (!present(ctx, r.place) || host.state.selected !== r.people[0] || host.currentThread()?.channel !== "in_person"
      || document.getElementById("chat-app").dataset.surface !== "in_person:") {
    ctx.show(r.title, [quiet("偶遇已暂停。回到" + r.place + "、见到" + ctx.name(r.people[0]) + "后可以接着聊。")],
      [abandon(ctx), r.stops.length > 0 && host.canRecordNotebook() ? action(ctx, "记入手账", () => keep(ctx)) :
        action(ctx, "回到她身边", async () => {
          if (host.presenceOf(r.people[0]).location !== r.place || waiting(ctx)) return ended(ctx, stopped);
          if (await host.visitCharacter(r.people[0])) scene(ctx);
        })]);
    return true;
  }
  ctx.box.close();
  void host.openActivities({ resume:r.id, onStage:true });
  return true;
}
function scene(ctx) {
  const { round:r } = ctx;
  if (enterEncounter(ctx)) return;
  if (!present(ctx, r.place)) return ended(ctx, stopped);
  const choose = async text => {
    if (!present(ctx, r.place) || dayKey() !== r.day) return ended(ctx, stopped);
    r.lines = [{ cid:"", text }];
    return react(ctx);
  };
  ctx.show(ctx.onStage ? "偶遇 · " + r.title : nameOf(r.kind), [!ctx.onStage && top(ctx, r.place, r.title), h("p.play-story", {}, r.question),
    h("div.play-options", {}, r.options.map(text => action(ctx, text, () => choose(text), "soft"))),
    ctx.onStage ? h("details.play-custom", {}, h("summary", {}, "自己回应这次偶遇"), compose(ctx, "也可以自己说，或写一个动作", choose)) :
      compose(ctx, "也可以自己说，或写一个动作", choose), r.warning && quiet(r.warning),
    quiet(r.online ? "选择后调用 1 次角色回应。" : "本地模拟回应")],
    [abandon(ctx), r.stops.length > 0 && action(ctx, "到这里就好", () => keep(ctx))]);
}

async function react(ctx, recovering = false) {
  const { round:r, host } = ctx;
  const topic = r.phase === "topic", cid = r.people[0];
  if (!recovering && !present(ctx, r.place)) return ended(ctx, stopped);
  ctx.wait(topic ? "正在准备这次的小插曲" : ctx.name(cid) + "在想怎么回应");
  const result = await invoke(ctx, topic ? "topic" : "react", [cid], recovering);
  const answer = result.answers?.[0];
  if (topic) {
    if (answer) { r.question = answer.text; r.options = answer.options; r.title = "意外的小插曲"; }
    else r.warning = "即兴剧情没有生成，使用本地情境。";
    r.phase = "scene";
    await saveRound(host, ctx.book, r);
    return scene(ctx);
  }
  if (answer) r.lines.push({ cid, text:answer.text, beat:answer.beat });
  else r.warning = "没有收到角色回应，未重复发送。";
  r.stops.push({ place:r.place, title:r.title, locationId:r.locationId, at:r.at, look:r.look, lines:r.lines, question:r.question });
  r.phase = "after";
  await saveRound(host, ctx.book, r);
  after(ctx);
}
function after(ctx) {
  const { round:r } = ctx;
  if (enterEncounter(ctx)) return;
  const more = r.kind === "date" && r.stops.length < 3 && dayKey() === r.day && present(ctx, r.place);
  const save = ctx.host.canRecordNotebook() && action(ctx, r.kind === "date" ? "结束并记入手账" : "记入手账", () => keep(ctx), more ? "soft" : "primary");
  ctx.show(r.title, [!ctx.onStage && top(ctx, r.place, r.kind === "date" ? "同行 " + r.stops.length + " 站" : "偶遇"),
    lineNodes(ctx, r.lines), r.warning && quiet(r.warning),
    !save && quiet("登录或接通 API 后才能记入手账。"),
    quiet(r.online ? "剧情与回应已调用 " + r.calls + " 次" + (r.unknown ? " · 有结果待核对" : "") : "本地模拟回应"),
    h("button.link", { onclick: () => ctx.act(async () => {
      await saveRound(ctx.host, ctx.book, r, { remove:true });
      ctx.box.close();
    }) }, "不记手账，回到聊天")],
    [save, more && action(ctx, "商量下一站", () => choosePlace(ctx))]);
}
function ended(ctx, reason) {
  const { round:r } = ctx;
  const control = r.version ? abandon(ctx) : back(ctx);
  ctx.show(nameOf(r.kind), [h("p.play-story", {}, reason),
    h("button.link", { onclick: () => { ctx.box.close(); void ctx.host.openCharacter(r.people[0]); } }, icon("msg"), "回到聊天")],
    [control, ctx.host.canRecordNotebook() && r.stops.length > 0 && action(ctx, "保存已走过的足迹", () => keep(ctx))]);
}
async function keep(ctx) {
  const { round:r } = ctx, last = r.stops.at(-1);
  if (!last) return;
  const item = await finish(ctx, { title:r.kind === "date" ? "和" + ctx.name(r.people[0]) + "的约会" : last.title,
    place:last.place, card:r.card, slot:r.slot, at:r.stops[0].at,
    stops:r.stops.map(({place,title,look,at,lines,question}) => ({ place, title, look, at, lines, question })) }, present(ctx, last.place) && r.day === dayKey());
  ctx.go({ entry:item });
}
