// 新建群聊、改成员、发起小聚，还有右边的群资料。
import { h, icon, sheet, toast, menu, segmented, loadStyles, fullTime } from "/ui/dom.js";
import { box, face, photo, row, toggle } from "/ui/parts.js";
import { newGroup, editedMembers } from "/modules/group-protocol.mjs";
import { artFor } from "/ui/scene.js";

const styles = () => Promise.all([loadStyles("/ui/forms.css"), loadStyles("/ui/panels.css")]);

/** A grid of faces. `locked` people cannot be left out. */
function people(context, ids, chosen, { locked = [], changed }) {
  const { ui, nameOf } = context, grid = h("div.picks", { role: "group", "aria-label": "选人" });
  grid.append(...ids.map(id => {
    const pick = h("button.pick", { "aria-pressed": String(chosen.has(id)), disabled: locked.includes(id), dataset: { id }, onclick: () => {
      if (chosen.has(id)) chosen.delete(id); else chosen.add(id);
      pick.setAttribute("aria-pressed", String(chosen.has(id)));
      changed();
    } }, face(ui, ui.characterById(id)), h("i", {}, icon("check")), h("span", {}, nameOf(id)));
    return pick;
  }));
  ui.bindAvatarImages(grid);
  return grid;
}

export async function openEditor(context, item = null, seed = []) {
  await styles();
  const { host, client, nameOf, attempt } = context, group = item?.group || null, chosen = new Set(group?.members || seed);
  const title = h("input", { maxLength: 80, placeholder: group ? "群名" : "群名（可以不填）", "aria-label": "群名", value: group?.title || "", autocomplete: "off" });
  const note = h("p.note", { role: "status" }), save = h("button.btn.primary", { type: "submit" }, group ? "保存" : "创建群聊");
  const changed = () => {
    save.disabled = chosen.size < 2 || !host.isWriter();
    const { simulated, voice } = context.chargeNotice(chosen);
    if (simulated) {
      note.textContent = chosen.size < 2 ? "至少选两位。" : `已选 ${chosen.size} 位。回复由本机模拟，不计费。`;
      return;
    }
    note.replaceChildren(...(chosen.size < 2 ? ["至少选两位。"] : [`已选 ${chosen.size} 位。每轮最多调用 `, h("b", {}, `${chosen.size + 2} 次`), "：每位回复 1 次，选人 1 次，需要时修正 1 次。", chosen.size > 5 ? "超过 5 位时费用会明显增加。" : "", voice].filter(Boolean)));
  };
  const form = h("form.stack", { id: "group-editor", onsubmit: event => {
    event.preventDefault();
    if (save.disabled) return;
    save.disabled = true;
    void attempt(async () => {
      const ids = [...chosen], next = group ? editedMembers(group, ids) : newGroup(ids, nameOf, title.value);
      if (!await context.confirmRoster(next) || !dialog.dialog.open) return;
      const saved = group ? await client.store.edit(group.groupId, ids, title.value) : await client.store.create(next);
      // Publish the saved roster before dismissing the editor. The new room
      // can then own the very first visible frame and keystroke.
      await client.refresh();
      dialog.close();
      if (!group) await context.open(saved.groupId);
    }).finally(changed);
  } }, h("label.field", {}, title), people(context, host.characters().map(character => character.character_id), chosen, { changed }), note);
  save.setAttribute("form", form.id);
  const dialog = sheet({ title: group ? "成员和群名" : "新建群聊", note: "被 @ 的、被点名的和想接话的都会回复。", className: "wide", body: [form], foot: [h("button.btn", { onclick: () => dialog.close() }, "取消"), save] });
  changed();
}

export async function openInvitation(context, item = null, seed = []) {
  await styles();
  const { host, ui, client, nameOf, attempt, gathering } = context, group = item?.group || null, period = ui.currentPeriod(), art = ui.state.config?.scene_art;
  const local = ui.hasActivities?.();
  const members = group ? group.members : host.characters().map(character => character.character_id);
  const chosen = new Set(gathering?.participants || (group ? members.slice(0, members.length > 4 ? 3 : members.length) : seed));
  const here = gathering?.location || host.here(), places = context.meetingPlaces(here);
  if (!places.length) return toast("暂时没有可用的公共场所。");
  let place = places[0] || "";
  // One page, one scroll: the chosen place as a picture on top, every place as a choice under it, then who comes.
  const banner = h("div.gather-banner", { "aria-hidden": "true" }, h("span.shot"), h("b"), h("small"));
  const cards = h("div.place-pills", { role: "radiogroup", "aria-label": "在哪里" });
  const paintBanner = () => {
    const picture = artFor(art, ui.sceneVisualKey(place), period);
    banner.querySelector(".shot").replaceChildren(...(picture ? [h("img", { src: picture.src, alt: "", decoding: "async", style: { "object-position": picture.focus } }), picture.tint ? h("i.tint", { dataset: { period: picture.tint } }) : null].filter(Boolean) : [icon("pin")]));
    banner.querySelector("b").textContent = place || "选一个地方";
    banner.querySelector("small").textContent = place === here && !gathering ? "你在这里" : "";
  };
  const choose = name => { place = name; for (const card of cards.children) { const on = card.dataset.place === name; card.setAttribute("aria-checked", String(on)); card.tabIndex = on ? 0 : -1; } paintBanner(); };
  cards.append(...places.map(name => h("button", { role: "radio", dataset: { place: name }, onclick: () => choose(name) }, name === here && !gathering ? icon("pin") : null, name)));
  cards.addEventListener("keydown", event => {
    const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[event.key];
    if (!step) return;
    event.preventDefault();
    const next = cards.children[([...cards.children].indexOf(document.activeElement) + step + cards.children.length) % cards.children.length];
    next.focus();
    choose(next.dataset.place);
  });
  choose(place);
  let submitting = false, retryTimer;
  const start = h("button.btn.primary", { onclick: () => {
    changed();
    if (start.disabled) return;
    submitting = true;
    start.disabled = true;
    if (local && !gathering) window.projectSnowVoice?.prime();
    void attempt(async () => {
      const participants = [...chosen], from = group ? "" : seed[0] || "";
      if (local && !gathering && !ui.configured()) { await ui.openConnect(); return; }
      const separate = local && !gathering;
      const next = group && !separate ? group : {
        ...newGroup(participants, nameOf, separate ? "小聚 · " + (place || "基地") : ""), createdFromGathering: true
      };
      if (!await context.confirmRoster(next, participants) || !dialog.dialog.open) return;
      const saved = next === group ? group : await client.store.create(next);
      if (decision) await context.chooseDay(saved.groupId, decision);
      dialog.close();
      await client.refresh();
      if (!group && !separate) await context.open(saved.groupId);
      await context.start(saved.groupId, { participants, location: place, from, backGroup:separate ? group?.groupId : "", greet:separate });
    }).finally(() => { submitting = false; if (dialog.dialog.open) changed(); });
  } }, gathering ? "就这样" : "开始小聚");
  const count = h("small.count");
  const warning = h("p.note.gather-warning", { role: "status", hidden: true }), costs = h("p.note");
  const changed = () => {
    clearTimeout(retryTimer);
    const ready = chosen.size >= 2 && !submitting;
    const blocked = !host.isWriter() || local && (client.active != null || client.unresolved || ui.busy());
    start.disabled = !ready || Boolean(blocked);
    const label = chosen.size < 2 ? `已选 ${chosen.size} 位，至少两位` : `已选 ${chosen.size} 位`;
    if (count.textContent !== label) count.textContent = label;
    warning.hidden = chosen.size <= 3;
    const { simulated, voice } = context.chargeNotice(chosen);
    warning.textContent = simulated ? "建议最多邀请 3 位。多人发言时，真实线路的模型用量可能增加。" :
      "建议最多邀请 3 位。人多会消耗更多额度，回复也更容易中断。";
    if (simulated) costs.textContent = "回复由本机模拟，不计费。";
    else costs.replaceChildren(local ? "开场和后续每轮最多调用 " : "每轮最多调用 ", h("b", {}, "4 次"), "。" + voice);
    // A background turn can finish while the picker is open. Recheck only while blocked.
    if (ready && blocked && dialog.dialog.open) retryTimer = setTimeout(changed, 180);
  };
  // The first round of a day decides how the day begins; a gathering can be that round.
  let decision = "";
  const day = group && !local && !gathering && context.dayOpen(item) ? h("div.named", {}, "新的一天", segmented("新的一天怎么聊", [["start_today", "从今天开始"], ["continue_previous", "接着上次聊"]], host.dayDecision(group), next => { decision = next; })) : null;
  const dialog = sheet({ title: gathering ? "换地方或换人" : "发起小聚", note: "大家到同一个地方，面对面聊。每轮最多 3 位说话。", className: "wide gather", body: [
    banner, h("h3.step", {}, "在哪里"), cards, h("h3.step", {}, "谁来", count), people(context, members, chosen, { locked: group ? [] : seed, changed }), day,
    local && !gathering && h("p.note", {}, "开始后她们会先打招呼。结束后可在「基地日常 → 小聚回忆」回看。"),
    costs].filter(Boolean),
  foot: [warning, h("button.btn", { onclick: () => dialog.close() }, "取消"), start],
    onclose: () => clearTimeout(retryTimer) });
  changed();
}

function openTopic(context) {
  const { group } = context.item, input = h("input", { maxLength: 100, value: group.topic || "", placeholder: "比如：周末去哪儿", "aria-label": "群话题", autocomplete: "off" });
  const form = h("form.stack", { id: "group-topic", onsubmit: event => {
    event.preventDefault();
    void context.updateLocal(item => { item.topic = [...input.value.trim()].slice(0, 100).join(""); }).then(() => dialog.close());
  } }, h("label.field", {}, input));
  const dialog = sheet({ title: "群话题", note: "她们聊天时会围着它转。留空就是随便聊。", body: [form], foot: [h("button.btn", { onclick: () => dialog.close() }, "取消"), h("button.btn.primary", { type: "submit", onclick: () => form.requestSubmit() }, "保存")] });
  input.focus();
}

function openReplays(context, sessions) {
  const dialog = sheet({ title: "小聚回放", note: "只是重新看一遍，不产生费用。", body: [h("div.replays", {}, sessions.map(({ rows, location }) =>
    h("button.sr.door", { onclick: () => { dialog.close(); context.ui.closeDrawers(); void context.replay(rows); } }, h("div", {}, h("b", {}, location || "小聚"), h("small", {}, `${fullTime(Date.parse(rows[0].createdAt))} · ${rows.length} 句`)), icon("play"))))] });
}

export async function renderGroupInfo(context, panel) {
  await loadStyles("/ui/panels.css");
  const { item, ui, host, caps, feature, nameOf, updateLocal } = context;
  if (!item || panel.hidden) return;
  const { group, messages, records } = item, writer = host.isWriter(), scroll = panel.dataset.character === group.groupId ? panel.scrollTop : 0;
  const sessions = new Map();
  for (const message of messages) {
    if (message.channel !== "in_person" || message.role !== "character") continue;
    const chat = records.find(record => record.requestId === message.requestId)?.snapshot?.envelope?.chat, id = chat?.gathering_id || message.requestId;
    if (!sessions.has(id)) sessions.set(id, { rows: [], location: chat?.location || "" });
    sessions.get(id).rows.push(message);
  }
  const member = id => h("div.member", {}, h("button", { onclick: () => void ui.openCharacter(id), "aria-label": `和${nameOf(id)}单独聊聊` }, face(ui, ui.characterById(id)), h("span", {}, h("b", {}, nameOf(id)), h("small", {}, ui.presenceOf(id).location ? `在${ui.presenceOf(id).location}` : ""))),
    h("button.ib.plain", { "aria-label": `${nameOf(id)}：更多`, "aria-haspopup": "menu", onclick: event => menu(event.currentTarget, [
      { label: "单独聊聊", icon: "msg", run: () => void ui.openCharacter(id) },
      group.members.length > 2 ? { label: "请她离开群聊", icon: "x", danger: true, run: () => void context.attempt(async () => { await context.client.store.edit(group.groupId, group.members.filter(other => other !== id), group.title); await context.client.refresh(); void renderGroupInfo(context, panel); }) } : null]) }, icon("more")));
  const again = () => void renderGroupInfo(context, panel);
  const plan = context.plan(group);
  const paused = ui.state.account?.group_speech?.all?.enabled === false;
  const setPlan = async patch => {
    const saved = await context.changeSpeech(group, patch);
    if (context.item?.group.groupId === group.groupId && panel.dataset.character === group.groupId) again();
    return saved;
  };
  const schedule = h("select.group-interval", {
    "aria-label": "群聊主动发言间隔", disabled: !writer || plan.muted || !plan.enabled || paused,
    onchange: event => {
      event.currentTarget.disabled = true;
      void setPlan({ minutes: Number(event.currentTarget.value) });
    }
  }, ...[0,120,240,360,720].map(n => h("option", { value:String(n), selected:n === plan.minutes },
    n ? `${n / 60} 小时` : "每天 1 轮")));
  delete panel.dataset.snowCharacter;
  panel.dataset.character = group.groupId;
  panel.replaceChildren(...[
    h("header.drawer-head", {}, h("h2", {}, "群资料"), h("button.ib.plain", { "aria-label": "关闭群资料", onclick: () => ui.closeDrawers() }, icon("x"))),
    h("div.pf", {}, h("span.fan.sm", {}, group.members.slice(0, 3).map(id => photo(ui, ui.characterById(id)))), h("h3", {}, group.title),
      feature("topic") ? h("p", {}, group.topic ? `话题：${group.topic} ` : "还没有话题 ", h("button.link", { disabled: !writer, onclick: () => openTopic(context) }, group.topic ? "改" : "定一个")) : null,
      caps().gathering ? h("div.pf-do", {}, h("button.btn.primary", { onclick: () => void openInvitation(context, item) }, "发起小聚")) : null),
    box("成员", `${group.members.length} 位`, group.members.map(member), h("button.btn.sm.soft", { disabled: !writer, onclick: () => void openEditor(context, item) }, icon("plus"), "加人或改群名")),
    h("section.bx", {},
      row("置顶", "", toggle("置顶", Boolean(group.pinned), next => updateLocal(target => { target.pinned = next; }), { disabled: !writer })),
      row("免打扰", "不显示未读，也不会主动说话。", toggle("免打扰", plan.muted, next => setPlan({ muted:next }), { disabled: !writer })),
      feature("proactive") ? row("群里主动说话", paused ? "总开关已关，可在设置里的「聊天」开启。" : plan.muted ? "免打扰期间暂停。" :
        "群里安静一阵后，她们会自己找话题聊。每轮最多 3 人，最多调用 4 次聊天线路，可能产生费用。",
        toggle("群里主动说话", plan.enabled, next => setPlan({ enabled:next }), { disabled: !writer })) : null,
      feature("proactive") ? row("发言间隔", "所有群合计每天最多 2 轮，至少相隔 30 分钟。", schedule) : null),
    feature("summary_view") && group.summary ? box("前情", "", h("p.prose-line", {}, group.summary), h("button.link", { onclick: () => void context.attempt(async () => { context.client.cancelSummary(); await context.client.store.clearSummary(group.groupId); await context.client.refresh(); toast("前情清掉了，聊天记录还在"); again(); }) }, "清掉前情")) : null,
    sessions.size ? box("小聚", `${sessions.size} 次`, h("button.link", { onclick: () => openReplays(context, [...sessions.values()].reverse()) }, "看回放", icon("chev"))) : null,
    h("div.pf-do.foot", {}, h("button.btn.sm", { onclick: () => void context.exportText() }, icon("out"), "导出"),
      h("button.btn.sm.danger", { disabled: !writer, "aria-haspopup": "menu", onclick: event => menu(event.currentTarget, [{ label: "清空记录", icon: "trash", danger: true, run: () => void context.forget(false) }, { label: "解散这个群", icon: "x", danger: true, run: () => void context.forget(true) }]) }, icon("trash"), "清空或解散"))].filter(Boolean));
  ui.bindAvatarImages(panel);
  panel.scrollTop = scroll;
}
