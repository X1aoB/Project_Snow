// A chance encounter is one verified opening in the real in-person stream.
// Only the boundary and an optional local clipping belong to the notebook.
import { h, toast, loadStyles, dayKey } from "/ui/dom.js";
import { active, readBook, saveRound, session } from "/modules/activity-journal.js";
import { finish, invoke } from "/modules/activity-turn.js";
import { abandon, action, back, checkPending, landscape, lineNodes, nearby, newRound, person, quiet } from "/ui/activity-parts.js";

const installed = new WeakSet();
const samePlace = (host, r) => host.here() === r.place && host.presenceOf(r.people[0]).location === r.place;
const arrived = (host, r) => host.state.selected === r.people[0] && host.currentThread()?.channel === "in_person"
  && document.getElementById("chat-app").dataset.surface === "in_person:" && samePlace(host, r);
const opening = (messages, r) => messages.findIndex(m => m.source === "presence_arrival" && m.requestId === r.id);

// The active tab may only have the newest page. A later visit to the same
// room is a different scene even if the character and time of day match.
function otherVisit(thread, r) {
  if (!thread) return false;
  if (r.segment && thread.conversationSegmentId !== r.segment) return true;
  const last = thread.messages.findLast(m => m.source === "scene_action" || m.source === "presence_arrival");
  return !!last && last.requestId !== r.id && (r.phase === "chat" || opening(thread.messages, r) >= 0);
}

async function transcript(host, r) {
  let messages = host.state.threads.get(r.people[0])?.messages || [];
  if (opening(messages, r) < 0) messages = await host.messagesOf(r.people[0]);
  const at = opening(messages, r);
  if (at < 0) return [];
  const lines = [];
  for (const m of messages.slice(at)) {
    if (m.conversationSegmentId !== messages[at].conversationSegmentId || m.communicationChannel !== "in_person"
        || (m !== messages[at] && ["scene_action","presence_arrival"].includes(m.source))) break;
    if (m.status !== "sent" || m.partial || !["user","assistant"].includes(m.role)) continue;
    const text = host.renderBlocksText(m.contentBlocks);
    if (text) lines.push({ cid: m.role === "user" ? "" : r.people[0], text });
  }
  return lines;
}

async function archive(host, book, round, live = false) {
  const lines = await transcript(host, round);
  if (!active(host, book) || !host.state.writerOwned) throw Error("history_busy");
  if (!lines.length) return null;
  // An older scene may be clipped locally but may never mint a new meeting
  // memory on the strength of the current location.
  const remember = live && arrived(host, round) && !otherVisit(host.currentThread(), round) && dayKey() === round.day;
  return finish({host, book, round}, { title:"在" + round.place + "遇见" + host.characterById(round.people[0]).display_name,
    lines, place:round.place, slot:round.slot, card:round.id, at:round.createdAt }, remember);
}

export function installEncounter(host) {
  if (installed.has(host)) return;
  installed.add(host);
  void loadStyles("/ui/activities.css").catch(() => {});
  let view, pending = false;
  const sync = () => {
    const r = readBook(host).rounds.find(row => row.kind === "encounter" && row.native);
    const visible = r && arrived(host, r) && dayKey() === r.day && host.state.writerOwned &&
      !otherVisit(host.currentThread(), r) && (r.phase === "chat" || opening(host.currentThread().messages, r) >= 0);
    const canSave = visible && host.canRecordNotebook();
    if (visible && view?.r === r && view.canSave === canSave) return;
    view?.bar.remove();
    view = null;
    if (!visible) return;
    const book = session(host);
    async function end(save) {
      if (pending || !active(host, book) || !arrived(host, r)) return;
      if (host.busy()) return toast("等这句说完就可以结束。");
      pending = true;
      try {
        const round = structuredClone(r);
        if (save) {
          if (!await archive(host, book, round, true)) return toast("没有取到这次偶遇的开场，原聊天仍在。");
        } else await saveRound(host, book, round, { remove: true });
        toast(save ? "已记入活动手账，可以接着聊。" : "偶遇结束，刚才的话题还在。");
      } catch { toast("未能保存，请检查当前标签页和存储空间。"); }
      finally { pending = false; }
    }
    const bar = h("div.encounter-strip", { role:"group", "aria-label":"当前偶遇" },
      h("strong", {}, r.online ? "偶遇中" : "偶遇 · 本地模拟"),
      canSave && h("button.btn.sm.soft", { type:"button", onclick: () => void end(true) }, "记入手账"),
      h("button.btn.sm", { type:"button", onclick: () => void end(false) }, "结束偶遇"));
    view = { r, bar, canSave };
    document.getElementById("composer").prepend(bar);
  };
  for (const name of ["selected-changed","channel-changed","surface-changed","world-changed","history-cleared",
      "account-changed","line-changed","activities-changed","history-changed","busy-changed"]) host.on(name, sync);
  sync();
}

// Older activity sheets may still contain an uncollected paid response.
// Offer receipt-only recovery and archival without generating a replacement.
function previous(ctx) {
  const { round:r, host } = ctx;
  if (r.pending && checkPending(ctx, async () => {
    const result = await invoke(ctx, r.pending.phase, r.pending.members, true);
    const answer = result.answers?.[0];
    if (answer?.text) r.lines.push({ cid:r.people[0], text:answer.text });
    await saveRound(host, ctx.book, r);
    previous(ctx);
  })) return;
  ctx.show("之前的偶遇", [quiet("旧版的进度还在。可以把这段经历留下来，再从地图开始新的偶遇。"),
    h("p", {}, r.question), lineNodes(ctx, r.lines)], [abandon(ctx), host.canRecordNotebook() && action(ctx, "记入手账", async () => {
      const entry = await finish(ctx, { title:r.title || r.place, place:r.place, slot:r.slot, card:r.card, lines:r.lines,
        subtitle:r.question }, false);
      ctx.go({ entry });
    })]);
}

export function openEncounter(ctx, event) {
  const { host, book } = ctx;
  if (ctx.round && !ctx.round.native) return previous(ctx);
  if (!ctx.round) {
    const fresh = nearby(host, book.value).find(item => item.slot === event.slot);
    if (!fresh) { ctx.go({}); return toast("她的日程更新了，看看别的地点吧。"); }
    ctx.round = { ...newRound(ctx, "encounter", "encounter", [fresh.cid]), native:true, phase:"opening",
      slot:fresh.slot, place:fresh.place, online:host.configured() && host.state.credential !== host.constants.LOCAL_DEMO_SESSION };
  }
  const r = ctx.round, cid = r.people[0], name = ctx.name(cid), resume = Boolean(r.version);
  const same = () => r.day === dayKey() && host.presenceOf(cid).location === r.place && !host.signedPendingRendezvous(cid).value;
  const controls = [back(ctx), resume && abandon(ctx)];
  const stale = () => !same() || !resume && r.period !== host.currentPeriod() || otherVisit(host.state.threads.get(cid), r);
  const receipt = host.state.dialogueByCharacter.get(cid)?.arrivalSnapshot;
  const expired = receipt?.envelope?.arrival_id === r.id && receipt.status === "unavailable";
  if (resume && r.phase === "chat" && host.canRecordNotebook()) {
    controls.push(action(ctx, "把上次偶遇记入手账", async () => {
      if (host.busy()) throw Error("activity_busy");
      const entry = await archive(host, book, r);
      if (entry) ctx.go({entry});
      else toast("这次偶遇的开场记录已经不在本机，原聊天仍在。");
    }, "soft"));
  }
  const go = async () => {
    if (host.busy()) return toast("等她说完再出发。");
    if (stale() || !host.configured()) return openEncounter(ctx);
    if (!resume) await saveRound(host, book, r);
    if (!ctx.isOpen() || !active(host, book)) return;
    ctx.box.close();
    installEncounter(host);
    try {
      const ok = await host.visitEncounter(r);
      if (!active(host, book)) return;
      if (ok && arrived(host, r) && !otherVisit(host.currentThread(), r) &&
          (r.phase === "chat" || opening(host.currentThread().messages, r) >= 0)) {
        if (r.phase !== "chat") {
          r.phase = "chat";
          r.segment = host.currentThread().conversationSegmentId;
          await saveRound(host, book, r);
        }
      } else toast("未能接上这次偶遇。可在「基地日常」查看进度或结束。");
    } catch { toast("偶遇暂时中断，已保留进度。"); }
  };
  let detail;
  if (expired) {
    detail = "这次的开场已经无法取回。可以结束偶遇，原聊天仍在。";
  } else if (stale()) {
    detail = "地点、日程或对话已变化。这次不会生成新的开场。";
  } else if (!host.state.config?.features?.encounter_arrival) {
    detail = "服务器还不支持即兴偶遇，请更新后再试。";
  } else if (!host.configured()) {
    detail = host.missingLine();
    controls.push(action(ctx, "配置 API", () => { ctx.box.close(); host.openConnect(); }));
  } else {
    detail = resume && r.phase === "chat" ? "接回刚才的面对面聊天。已经生成的开场不会重发。" :
      resume && receipt?.envelope?.arrival_id === r.id && receipt.dispatched ? "只查询原开场，不会重复调用模型。" :
      r.online ? "见面时，她会即兴说起眼前的一件事。开场调用当前模型 1 次，后续使用当前线路的用量。" :
      "本地模拟，使用面对面对话流程。不会调用付费模型。";
    controls.push(action(ctx, resume ? "回到她身边" : "过去看看", go));
  }
  ctx.show(resume ? "上次的偶遇" : "即兴偶遇", [
    landscape(ctx, r.place, name, r.place, person(ctx, cid)), h("p", {}, detail),
    quiet("结束偶遇后，还能在原对话里接着聊。")], controls);
}
