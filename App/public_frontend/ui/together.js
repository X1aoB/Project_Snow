// 「一起去」：挑个地方，现在就走，或者约个时间到点提醒。
import { h, icon, sheet, toast, clock, dayKey, loadStyles } from "/ui/dom.js";

// 每个地方一句去做什么。这里没写的地方用配置里的活动。
const GROUPS = [["基地里", ["observation", "base_lounge", "base_restaurant", "archive", "training"]], ["基地旁边", ["base_beach", "base_hot_spring", "base_arcade", "base_bar", "base_healing_center"]],
  ["出门", ["commercial_street", "shopping_mall", "park"]], ["房间", ["character_room", "analyst_room"]]];
const DOING = { observation: "看看风景，吹吹风", base_lounge: "坐下喝杯热茶", base_restaurant: "一起吃点东西", archive: "安静地翻翻资料", training: "活动活动身体", base_beach: "吹吹海风",
  base_hot_spring: "泡个温泉", base_arcade: "玩几局游戏", base_bar: "坐坐，聊聊天", base_healing_center: "放松一下", commercial_street: "逛逛街", shopping_mall: "随便看看", park: "散散步",
  character_room: "去她那里坐坐", analyst_room: "来我这里坐坐" };
const WHEN = [["now", "现在"], ["30", "30 分钟后"], ["60", "1 小时后"], ["pick", "定个时间"]];

function when(label, { withNow = true, at = null } = {}) {
  const time = h("input", { type: "time", "aria-label": "几点", value: at ? clock(at) : "" }), field = h("label.field.time", { hidden: !at }, icon("clock"), time);
  const seg = h("div.seg", { role: "radiogroup", "aria-label": label });
  let choice = at ? "pick" : withNow ? "now" : "30";
  const paint = () => {
    for (const button of seg.children) { const on = button.dataset.id === choice; button.setAttribute("aria-checked", String(on)); button.tabIndex = on ? 0 : -1; }
    field.hidden = choice !== "pick";
  };
  seg.append(...WHEN.filter(([id]) => withNow || id !== "now").map(([id, text]) => h("button", { role: "radio", dataset: { id }, onclick: () => { choice = id; paint(); if (id === "pick") time.focus(); } }, text)));
  paint();
  return { node: h("div.named", {}, label, seg, field), read() {
    if (choice === "now") return { at: null };
    const now = Date.now();
    let target = now + Number(choice) * 60000;
    if (choice === "pick") {
      const [hours, minutes] = (time.value || "").split(":").map(Number);
      if (!time.value) return { error: "选一个时间。" };
      target = new Date().setHours(hours, minutes, 0, 0);
      if (target <= now) target += 86400000; // The clock has passed this time today, so it means tomorrow's.
    }
    // A rendezvous belongs to the site's day, which ends at midnight in Hong Kong.
    if (dayKey(target) !== dayKey(now)) return { error: "约定当天有效，换一个早一点的时间。" };
    return { at: target };
  } };
}

export async function openTogether(host, preset = "") {
  await loadStyles("/ui/forms.css");
  const { state } = host, name = host.currentCharacter()?.display_name || "她", catalogue = host.movementCatalog(), characterId = state.selected;
  const title = item => String(item.display_name || item.name || item.location_name || "");
  const known = new Set(GROUPS.flatMap(([, ids]) => ids)), groups = [...GROUPS, ["别的地方", catalogue.map(item => item.location_id).filter(id => !known.has(id))]];
  let chosen = null;
  const places = h("div.places", { role: "radiogroup", "aria-label": "去哪里" }), preview = h("p.preview", {}), error = h("p.error", { role: "alert" });
  const send = h("button.btn.primary", { disabled: true }, "问问她"), time = when("什么时候", { withNow: true });
  time.node.querySelector(".seg").addEventListener("click", () => { error.textContent = ""; });
  const choose = (item, button) => {
    chosen = item;
    for (const other of places.querySelectorAll("[role=radio]")) { other.setAttribute("aria-checked", String(other === button)); other.tabIndex = other === button ? 0 : -1; }
    preview.textContent = host.movementInvitationFor(item, title(item));
    send.disabled = host.busy();
  };
  for (const [label, ids] of groups) {
    const rows = ids.map(id => catalogue.find(item => item.location_id === id)).filter(Boolean);
    if (!rows.length) continue;
    places.append(h("h3", {}, label), h("div", {}, rows.map(item => {
      const button = h("button", { role: "radio", "aria-checked": "false", tabIndex: -1, dataset: { id: item.location_id }, onclick: () => choose(item, button) },
        h("b", {}, item.location_id === "character_room" ? `${name}的房间` : title(item)), h("small", {}, DOING[item.location_id] || String(item.activity_name || "").replace(/^和分析员/, "")));
      return button;
    })));
  }
  const radios = [...places.querySelectorAll("[role=radio]")];
  if (radios[0]) radios[0].tabIndex = 0;
  places.addEventListener("keydown", event => {
    const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[event.key];
    if (!step) return;
    event.preventDefault();
    const next = radios[(radios.indexOf(document.activeElement) + step + radios.length) % radios.length];
    next.focus();
    next.click();
  });
  send.onclick = async () => {
    const at = time.read();
    error.textContent = at.error || "";
    if (at.error || !chosen || host.busy()) return;
    send.disabled = true;
    const place = chosen, text = host.movementInvitationFor(place, title(place)), logic = at.at ? await host.logic().catch(() => null) : null;
    // The reminder is tied to the request that really went out, once.
    const stop = logic && host.on("message-saved", async message => {
      if (message.role !== "user" || !message.requestId || message.characterId !== characterId || message.movementLocationId !== place.location_id) return;
      stop();
      const planned = await logic.reminders.plan({ characterId, locationId: place.location_id, locationName: title(place), remindAt: at.at, requestId: message.requestId }).catch(() => null);
      toast(planned?.ok ? `她答应的话，${clock(at.at)} 会提醒你` : "提醒没有设上，可以在约定上再设");
    });
    const channel = host.currentThread()?.channel === "in_person" ? "speech" : "message";
    host.go("chat");
    await host.submitUserBlocks([{ type: channel, text }], { onAccepted: () => box.close(), movementLocationId: place.location_id });
    stop?.();
    send.disabled = false;
  };
  const date = host.hasActivities?.() && h("button.btn.soft.date-link", { onclick: () => {
    box.close(); void host.openActivities({ date: characterId, preset: chosen?.location_id });
  } }, icon("heart"), "双人约会", h("small", {}, "一起走 1 至 3 站"), icon("chev"));
  const box = sheet({ title: `和${name}一起去哪儿？`, className: "wide", body: [date, places, time.node, error], foot: [preview, send] });
  if (!radios.length) places.append(h("p.empty", {}, "地点还没准备好，直接跟她说想去哪儿也行。"));
  const wanted = radios.find(button => button.dataset.id === preset);
  (wanted || radios[0])?.focus({ preventScroll: true });
  wanted?.click();
}

export async function openReminder(host, rendezvous, existing = null) {
  await loadStyles("/ui/forms.css");
  const logic = await host.logic(), characterId = rendezvous.character_id || host.state.selected, time = when("几点提醒", { withNow: false, at: existing ? Date.parse(existing.remindAt) : null });
  const error = h("p.error", { role: "alert" });
  const save = h("button.btn.primary", { onclick: async () => {
    const at = time.read();
    error.textContent = at.error || "";
    if (at.error) return;
    const done = await logic.reminders.set({ characterId, rendezvousId: rendezvous.rendezvous_id, remindAt: at.at }).catch(() => null);
    if (!done?.ok) { error.textContent = done?.reason === "limit" ? "今天的提醒太多了，先关掉几个。" : "这个约定刚刚变了，没有设上。"; return; }
    box.close();
    toast(`${clock(at.at)} 会提醒你`);
    host.renderTimeline({ preserveScroll: true });
  } }, "好");
  const box = sheet({ title: `约定 · ${rendezvous.location_name || "约好的地方"}`, note: "到点在页面上提醒，开了系统通知的话也会弹出来。不花钱。", body: [time.node, error], foot: [
    existing && h("button.btn.danger", { onclick: async () => { await logic.reminders.clear(existing.id).catch(() => null); box.close(); host.renderTimeline({ preserveScroll: true }); } }, "不用提醒了"), save] });
}
