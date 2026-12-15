// A round borrows the open timeline or stage and its composer. Its inputs
// never enter the conversation draft, retry snapshot, search index or cloud.
import { h, toast, icon, ask } from "/ui/dom.js";
import { active, saveRound } from "/modules/activity-journal.js";
import { typingDelay } from "/modules/reply-pace.mjs";
import { nameOf, person } from "/ui/activity-parts.js";

const $ = id => document.getElementById(id);
const drafts = new WeakMap();
const matches = (a,b) => a?.length === b?.length && a.every(id => b.includes(id));
let current = null;

export function activeRoom(host, r) {
  if (!r.room || $("chat-app").dataset.view !== "chat" || !host.state.writerOwned) return null;
  const { type, id, revision, meeting, members, segment } = r.room;
  if (type === "face") {
    const thread = host.currentThread();
    return $("chat-app").dataset.surface === "in_person:" && host.state.selected === id && thread?.conversationSegmentId === segment
      && thread.channel === "in_person" && host.state.scene?.co_located ? { form:$("composer"), ready:true } : null;
  }
  const place = host.groups()?.activityRoom();
  if (!place || place.id !== id || revision !== place.group.membershipRevision || !matches(members, place.group.members)) return null;
  if (type === "meeting" ? meeting !== place.meeting?.id || !matches(r.room.present, place.meeting.participants) : place.meeting) return null;
  return place;
}

// The room lock includes the membership revision, even if someone leaves and
// rejoins. A finished gathering is read-only and cannot be reopened as a group.
export async function enterRoom(ctx, destination) {
  const { host, book, round:r } = ctx, groups = host.groups();
  if (host.busy() || current || !host.state.writerOwned) throw Error("activity_busy");
  const live = () => ctx.isOpen() && active(host, book) && host.state.writerOwned;
  if (r.room) {
    if (!activeRoom(host, r)) {
      if (r.room.type === "group") await host.openGroup(r.room.id);
      else if (r.room.type === "face") await host.openCharacter(r.room.id);
    }
  } else {
    const { type, from } = destination;
    let id = destination.id;
    if (type === "face") {
      if (host.state.selected !== id || $("chat-app").dataset.surface !== "in_person:" || r.people.length !== 1 || r.people[0] !== id) throw Error("activity_changed");
      r.room = { type, id, segment:host.currentThread().conversationSegmentId };
    } else {
      if (!id) id = await groups.startActivityRoom([...r.people], type === "meeting", from);
      else if (type === "group" && (groups.selectedId !== id || groups.gathering || $("chat-app").dataset.view !== "chat")) await host.openGroup(id);
      if (!live()) return;
      const room = groups.activityRoom();
      if (room?.id !== id || !room.ready || Boolean(room.meeting) !== (type === "meeting")
        || !r.people.every(cid => (room.meeting?.participants || room.group.members).includes(cid))) throw Error("activity_changed");
      r.room = { type, id, revision:room.group.membershipRevision, members:[...room.group.members],
        ...(room.meeting ? { meeting:room.meeting.id, place:room.meeting.location || host.here(), present:[...room.meeting.participants] } : {}) };
    }
    if (!r.version) r.scope = (type === "face" ? "face:" : "group:") + id;
    if (book.value.rounds.some(item => item.id !== r.id && (item.scope === r.scope || item.room?.id === id))) throw Error("activity_changed");
    if (live()) await saveRound(host, book, r);
  }
  if (!live()) return;
  const place = activeRoom(host, r);
  if (!place?.ready) throw Error("activity_changed");
  return place;
}

function message(ctx, line) {
  const user = line.cid === "", leader = line.cid == null;
  const avatar = leader ? h("img", { src:"/shared/brand/xiaoji-icon-192.png", alt:"", width:36, height:36 }) :
    user ? icon("user") : person(ctx, line.cid);
  return h("article.message." + (user ? "user" : "assistant"), { dataset:{ speaker:line.cid ?? "host" } },
    h("div.message-avatar", {}, avatar),
    h("div.message-body", {}, !user && h("span.who-said", {}, leader ? "小吉 · " + nameOf(ctx.round.kind) : ctx.name(line.cid)),
      h("div.message-content-stack", {}, h("div.content-message", {}, line.text))));
}

function continueHere(ctx, form) {
  const { host, round:r } = ctx;
  if (!activeRoom(host, r) || !r.question || r.room.members && !matches(r.room.members, r.people)) return;
  const input = form.querySelector(".composer-row textarea");
  if (!input || input.value || form.querySelector(".chip")) return;
  // Explicit opt-in. Only the public question is copied; no participant answer
  // or individual vote crosses the boundary. Never auto-submit this draft.
  const clear = () => { note.remove(); cleanup.abort(); off.forEach(dispose => dispose()); };
  const cleanup = new AbortController(), off = ["route-changed","room-changed","selected-changed","channel-changed","history-cleared",
    "account-changed","activity-start"].map(event => host.on(event, clear));
  const note = h("div.play-after", {}, h("span", {}, nameOf(r.kind) + "已结束"),
    h("button.link", { type:"button", title:"只把题目填进输入框，不会自动发送", onclick:() => {
      clear();
      if (!activeRoom(host, r) || input.value) return;
      input.value = "刚才" + nameOf(r.kind) + "那题「" + r.question + "」，你觉得呢？";
      input.dispatchEvent(new Event("input",{bubbles:true}));
      input.focus();
    } }, "把题目带回草稿"),
    h("button.ib", { type:"button", "aria-label":"收起活动提示", onclick:clear }, icon("x")));
  input.addEventListener("input", clear, { once:true, signal:cleanup.signal });
  form.prepend(note);
}

export function mountPlay(parent, place, render) {
  const { host, book, round:r, name } = parent, form = place.form, group = r.room.type === "group";
  const controller = new AbortController(), {signal} = controller, off = [];
  const panel = h("div.play-chat-controls", { role:"group", "aria-label":nameOf(r.kind) + "本局操作" });
  const feed = group && h("section.play-chat-feed", { "aria-label":nameOf(r.kind), "aria-live":"polite", "aria-relevant":"additions" });
  const stage = group ? null : $("stage-dialogue");
  const copy = !group && h("div.stage-dialogue-copy.play-chat-stage", { "aria-label":nameOf(r.kind) });
  let latest = [], cursor = 0, fast = null;
  const showing = () => !signal.aborted && current === ctx && active(host, book) && activeRoom(host, r)?.form === form;
  const close = () => {
    if (signal.aborted) return;
    controller.abort();
    off.splice(0).forEach(dispose => dispose());
    fast?.();
    if (feed) feed.remove();
    if (copy) copy.remove();
    panel.remove();
    if (form.dataset.play === r.id) delete form.dataset.play;
    if (stage?.dataset.play === r.id) delete stage.dataset.play;
    if (current === ctx) { current = null; host.state.playingActivity = ""; }
    if (activeRoom(host, r)) {
      place.stage?.restoreActivity();
      place.restore?.();
      if (!group && !place.meeting) host.renderStage();
    }
    host.updateComposerAvailability();
  };
  const check = () => { if (!showing()) close(); };
  const pause = () => {
    close();
    toast(host.canRecordNotebook() ? "已暂停。回到这段对话可以继续。" : "已暂停。关闭此页后模拟进度会消失。");
  };
  const end = async () => {
    if (r.phase !== "done" && !await ask({ title:"结束" + nameOf(r.kind) + "？",
      note:"未记入手账的内容会移除。已发出的请求仍可能产生费用。", action:"结束", danger:true })) return;
    // A confirmed end applies to this exact saved revision even when the user
    // switches rooms as the native dialog closes. Never apply it to a new owner.
    if (!active(host, book) || !host.state.writerOwned) return;
    await saveRound(host, book, r, {remove:true});
    ctx.finish(r.phase === "done");
  };
  const stopControls = stop => stop ? [h("button.btn.sm", { onclick:event => {
    stop();
    event.currentTarget.disabled = true;
    toast("收到这一句就停下。");
  } }, "停在这句")] : [];
  const data = drafts.get(book) || new Map();
  drafts.set(book, data);
  const ctx = {
    host, book, round:r, name, busy:false, isOpen:showing, close,
    async act(run) {
      if (ctx.busy || !showing()) return;
      ctx.busy = true;
      try { await run(); }
      catch (error) {
        if (!showing()) return;
        const saved = book.value.rounds.find(item => item.id === r.id);
        if (!saved) { close(); return; }
        for (const k of Object.keys(r)) delete r[k];
        Object.assign(r, structuredClone(saved));
        render(ctx);
        toast(parent.problem?.[error.message] || "这一步没有完成，进度已保留。");
      } finally { ctx.busy = false; }
    },
    finish(follow = true) {
      data.delete(r.id);
      const here = showing();
      close();
      if (here && follow) continueHere(ctx, form);
    },
    input(label, button, send) {
      const input = h("textarea", { rows:1, placeholder:label, "aria-label":label, maxLength:130 });
      input.value = data.get(r.id) || "";
      input.oninput = () => data.set(r.id, input.value);
      const submit = () => {
        const text = input.value.trim();
        if (!text) return input.focus();
        void ctx.act(async () => { await send(text); data.delete(r.id); });
      };
      input.onkeydown = event => {
        if (!event.isComposing && event.key === "Enter" && !event.shiftKey && !matchMedia("(max-width: 700px), (pointer: coarse)").matches) {
          event.preventDefault(); submit();
        }
      };
      return h("div.composer-row", {}, input, h("button.csend", { type:"button", onclick:submit }, icon("send"), h("span", {}, button)));
    },
    paint({ lines=[], status="", controls=[], input=null, waiting=false, extra=null } = {}) {
      if (!showing()) return;
      latest = [{ text:r.phase === "topic" ? "我来想个题目。" : r.question }, ...lines];
      cursor = latest.length - 1;
      const badge = h("strong", {}, nameOf(r.kind));
      const cost = h("small", {}, r.online ? `已调用 ${r.calls || 0} 次` + (r.unknown ? " · 待核对" : "") : "本地模拟");
      const bar = h("div.play-chat-bar", {}, badge, cost,
        h("button.link", { type:"button", onclick:pause }, "暂停"),
        !waiting && h("button.link", { type:"button", onclick:() => void ctx.act(end) }, r.phase === "done" ? "结束并继续聊" : "结束本局"));
      if (group) {
        const followed = place.timeline.scrollHeight - place.timeline.scrollTop - place.timeline.clientHeight < 80;
        if (!feed.isConnected) place.timeline.append(feed);
        let start = 0;
        while (start < latest.length && feed.children[start]?.dataset.speaker === (latest[start].cid ?? "host")
          && feed.children[start].querySelector(".content-message")?.textContent === latest[start].text) start++;
        while (feed.children.length > start) feed.lastElementChild.remove();
        feed.append(...latest.slice(start).map(line => message(ctx, line)));
        host.bindAvatarImages(feed);
        if (followed || !start) place.timeline.scrollTop = place.timeline.scrollHeight;
      } else {
        const prev = h("button.ib", { type:"button", "aria-label":"前一句", onclick:() => show(cursor - 1) }, icon("back"));
        const next = h("button.ib", { type:"button", "aria-label":"后一句", onclick:() => show(cursor + 1) }, icon("chev"));
        const position = h("small");
        const show = index => {
          if (!showing() || !latest[index]) return;
          cursor = index;
          const line = latest[index], label = line.cid == null ? "小吉" : line.cid ? name(line.cid) : "我";
          prev.disabled = !index;
          next.disabled = index === latest.length - 1;
          position.textContent = (index + 1) + " / " + latest.length;
          copy.replaceChildren(h("div.stage-speaker-line", {}, h("strong.plate", {}, label),
            latest.length > 1 && h("div.play-chat-pager", {}, prev, position, next)),
            h("div.stage-speech", { role:"status", tabIndex:0 }, line.text));
          place.stage?.activitySpeaker(line.cid, r.id, index);
          $("stage-announcer").textContent = label + "，" + line.text;
        };
        show(cursor);
      }
      const description = [status, r.warning, !host.canRecordNotebook() && "本页模拟进度不写入手账"].filter(Boolean).join(" · ");
      panel.replaceChildren(bar);
      if (description) panel.append(h("div.play-chat-note", {role:"status"}, description));
      if (extra) panel.append(extra);
      const list = controls.filter(Boolean);
      for (const button of list) button.type = "button";
      if (list.length) panel.append(h("div.play-chat-choices", {}, list));
      if (input) panel.append(input);
      if (group) {
        const timeline = place.timeline;
        if (timeline.scrollHeight - timeline.scrollTop - timeline.clientHeight < 180 || waiting) timeline.scrollTop = timeline.scrollHeight;
      }
    },
    wait(status, stop) {
      ctx.paint({ status, lines:r.kind === "poll" || r.kind === "match" ? [] : r.lines, waiting:true, controls:stopControls(stop) });
    },
    async typing(line, stop) {
      if (!showing() || !line?.text || line.skipped) return;
      const button = h("button.btn.sm", { onclick:() => fast?.() }, "直接看");
      ctx.paint({ status:name(line.cid) + (group ? "正在输入…" : "想了想…"), lines:r.lines.slice(0,-1), controls:[...stopControls(stop), button], waiting:true });
      await new Promise(resolve => {
        const timer = setTimeout(() => fast?.(), typingDelay(line, r.id, r.step));
        fast = () => { clearTimeout(timer); fast = null; resolve(); };
      });
    }
  };
  parent.box.close();
  toast("");
  host.emit("activity-start", {});
  current = ctx;
  host.state.playingActivity = r.id;
  form.dataset.play = r.id;
  form.append(panel);
  form.addEventListener("submit", event => { event.preventDefault(); event.stopImmediatePropagation(); }, { capture:true, signal });
  window.projectSnowVoice?.hush();
  if (!group) {
    if (!place.meeting) host.finishReceivedPresentation();
    stage.dataset.play = r.id;
    stage.append(copy);
    copy.addEventListener("click", event => event.stopPropagation(), { signal });
  }
  for (const event of ["room-changed","channel-changed","selected-changed","surface-changed","account-changed",
      "history-changed","history-cleared","group-changed","route-changed","world-changed"]) off.push(host.on(event, check));
  off.push(host.on("activities-changed", () => {
    if (!ctx.busy && !book.value.rounds.some(item => item.id === r.id)) close();
  }));
  document.addEventListener("keydown", event => {
    if (event.key !== "Escape" || document.querySelector("dialog[open]") || !showing()) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    pause();
  }, { signal, capture:true });
  render(ctx);
  return ctx;
}
