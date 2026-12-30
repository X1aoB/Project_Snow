// 资料卡：照片、档案（全名、生日、身高、装甲，来自审过的角色事实卡）、她此刻在做什么、她的声音、约定、手账、共同的群。
// 「一起去」不放在这里：它是聊天里的事，在聊天顶上。
import { hasVoice } from "/ui/voice-access.js";
import { setImage } from "/modules/native-ios.mjs";
import { h, icon, loadOptionalModule, toast, sheet, loadStyles, loadHandwriting, clock, dayLabel } from "/ui/dom.js";
import { box, face, photo } from "/ui/parts.js";
import { loadFeed, daysUntil } from "/ui/feed.js";

const KINDS = { user_statement: "你说过", assistant_commitment: "答应你的", shared_scene_event: "一起做过", communicator_topic: "聊到过" };
const TILTS = [-1.2, .9, -.6, .7, -.9, 1.1];

/** What she wrote, without the bookkeeping the server puts in front of notes taken in a group. */
export function noteText(item, name) {
  const plain = item.text.replace(/^(?:群聊中|聚会中)/, "").replace(/[，、；,;\s]+$/, ""), said = /^([^：]{1,12}?)(?:说|聊到)：([\s\S]+)$/.exec(plain);
  if (said?.[1] === "分析员") return `「${said[2]}」`;
  if (said) return said[1] === name ? said[2] : `${said[1]}说：「${said[2]}」`;
  return item.kind === "user_statement" ? `「${plain}」` : plain;
}

function notePage(host, character, item, index, changed) {
  void loadHandwriting();
  const when = Date.parse(item.occurredAt), id = character.character_id;
  const foot = [KINDS[item.kind] || "记下来的", item.source && item.source !== "通讯器" ? item.source : "", Number.isFinite(when) ? dayLabel(when) : ""].filter(Boolean).join(" · ");
  const actions = h("div.pg-do", { hidden: true },
    (item.messageId || item.groupId) && h("button.btn.sm", { onclick: () => {
      page.closest("dialog")?.close();
      void (item.groupId ? host.openGroup(item.groupId, `${item.requestId}:0`) : host.showMessage(item.messageId));
    } }, "看当时的对话"),
    h("button.btn.sm.danger", { onclick: () => void forget() }, "请她忘掉"));
  const open = h("button.pg-text", { "aria-expanded": "false", onclick: () => {
    actions.hidden = !actions.hidden;
    open.setAttribute("aria-expanded", String(!actions.hidden));
  } }, h("span", {}, noteText(item, character.display_name)), h("small", {}, foot));
  const page = h("article.pg", { style: { "--tilt": `${TILTS[index % TILTS.length]}deg` } }, open, actions);
  async function forget() {
    const logic = await host.logic(), done = await logic.memories.remove(id, item.id).catch(() => null);
    if (!done?.ok) return toast(done?.reason === "busy" ? "等她说完这句再来。" : "没有撕掉，请再试一次。");
    const undo = h("button.link", { onclick: async () => {
      const back = await logic.memories.restore(id, item.id).catch(() => null);
      if (!back?.ok) return toast(back?.reason === "busy" ? "等她说完这句再来。" : "找不回来了。");
      page.replaceChildren(open, actions);
      page.classList.remove("torn");
      changed();
    } }, "反悔");
    page.classList.add("torn");
    page.replaceChildren(h("p", {}, "这一页撕掉了，她不会再提起。", undo));
    undo.focus({ preventScroll: true });
    changed();
  }
  return page;
}

async function openNotebook(host, character) {
  const logic = await host.logic(), notes = await logic.memories.list(character.character_id);
  const pages = h("div.notebook", { dataset: { snowCharacter: character.character_id } });
  sheet({ title: `${character.display_name}的手账`, note: "她自己记的。不想让她记着的，可以请她忘掉。", className: "wide paper", body: [pages] });
  // Long notebooks are written out a few pages at a time while scrolling.
  let shown = 0, folded = true;
  const more = h("button.btn.sm", { onclick: () => fill() }, "再往前翻");
  const fold = h("button.btn.soft", { onclick: () => {
    folded = !folded;
    if (!folded && shown === 3) fill();
    paint();
    if (folded) pages.closest(".sheet-body").scrollTop = 0;
  } });
  function paint() {
    fold.textContent = folded ? "展开更早的手账（" + (notes.length - 3) + "）" : "收起，只看最近 3 页";
    fold.setAttribute("aria-expanded", String(!folded));
    [...pages.children].forEach((node, i) => { if (i >= 3 && node !== fold) node.hidden = folded; });
  }
  const fill = () => {
    more.remove();
    const limit = folded ? 3 : shown + 40;
    pages.append(...notes.slice(shown, limit).map((item, at) => notePage(host, character, item, shown + at, () => {})));
    shown = Math.min(notes.length, limit);
    if (folded && notes.length > 3) pages.append(fold);
    if (shown < notes.length) pages.append(more);
  };
  if (notes.length) { fill(); paint(); } else pages.append(h("p.empty", {}, "还是空白的。聊得多了，她会自己记下来。"));
}

function armorCard(host, character) {
  const id = character.character_id, wardrobe = host.wardrobe?.();
  const current = wardrobe?.current(id), outfits = wardrobe?.list(id) || [];
  const names = [...new Set([...(character.profile?.armors || []), ...outfits.map(item => item.armor)])];
  if (!names.length && !outfits.length) return null;
  const worn = current && current.armor !== current.title ? `${current.armor} · ${current.title}` : current?.title || "病号服";
  const card = box("装甲", "", outfits.length > 0 && h("button.worn", {
    "aria-label": `当前穿戴${worn}，更换装甲`, onclick: () => void host.openWardrobe(character) },
    icon("outfit"), h("span", {}, h("small", {}, "当前穿戴"), h("b", {}, worn)),
    h("strong", {}, "换装", icon("chev"))),
    h("ul.armor-names", {}, names.map(name => {
      const choices = outfits.filter(c => c.armor === name);
      const item = choices.find(c => c.title === name);
      if (!item) return h("li", {}, h("span", {}, name));
      const image = h("img", { alt:"", loading:"lazy", decoding:"async" });
      image.onerror = () => image.remove();
      void setImage(image, wardrobe.image(item, true));
      return h("li", {}, h("button", { dataset: { equipped: String(current?.armor === name) },
        "aria-label": `试穿${name}`, onclick: () => void host.openWardrobe(character, item) }, image,
        h("span", {}, h("b", {}, name), choices.length > 1 && h("small", {}, `含 ${choices.length - 1} 款时装`))));
    })));
  card.classList.add("armory");
  return card;
}

let run = 0, listening = false;
export async function showProfile(host, panel, character) {
  const mine = ++run;
  await loadStyles("/ui/panels.css");
  // Her voice changes while the card is open: drawn, reviewed, kept.
  if (!listening) {
    listening = true;
    const redraw = () => { const shown = host.currentCharacter(); if (!panel.hidden && shown && panel.dataset.character === shown.character_id) void showProfile(host, panel, shown); };
    host.on("voices-changed", redraw);
    host.on("wardrobe-changed", redraw);
  }
  const voices = hasVoice(host, character.character_id) ? await loadOptionalModule("/ui/voices.js") : null;
  const id = character.character_id, name = character.display_name, logic = await host.logic();
  const [notes, feed] = await Promise.all([logic.memories.list(id), loadFeed().catch(() => null)]);
  if (mine !== run || panel.hidden || host.currentCharacter()?.character_id !== id) return;
  const card = character.profile || {}, born = feed?.birthdays.find(item => item.character_id === id) || card.birthday, ahead = born ? daysUntil(born) : null, kept = logic.favorites.list({ characterId: id }).length;
  const facts = [
    card.full_name && card.full_name !== name ? ["全名", card.full_name] : null,
    born ? ["生日", `${born.month}月${born.day}日${ahead === 0 ? " · 就是今天" : ahead <= 7 ? ` · 还有 ${ahead} 天` : ""}`] : null,
    card.height ? ["身高", card.height] : null,
    kept ? ["收藏", `${kept} 条她说过的话`] : null].filter(Boolean);
  const { activity } = host.presenceOf(id);
  const meeting = host.signedPendingRendezvous(id).value, reminder = meeting && logic.reminders.active().find(item => item.characterId === id && item.rendezvousId === meeting.rendezvous_id);
  const groups = (host.groups()?.rows?.() || []).filter(item => item.members.includes(id));
  const where = host.presenceOf(id).location, together = host.currentThread()?.channel === "in_person";
  const refresh = () => { if (panel.dataset.character === id) void logic.memories.count(id).then(count => { tally.textContent = count ? `${count} 页` : ""; }); };
  const tally = h("small", {}, notes.length ? `${notes.length} 页` : "");
  const scroll = panel.dataset.character === id ? panel.scrollTop : 0;
  panel.dataset.character = id;
  panel.dataset.snowCharacter = id;
  panel.replaceChildren(...[
    h("header.drawer-head", {}, h("h2", {}, "资料卡"), h("button.ib.plain", { "aria-label": "关闭资料卡", onclick: () => host.closeDrawers() }, icon("x"))),
    h("div.pf", {}, photo(host, character, where ? `在${where}` : name), h("h3", {}, name),
      together ? null : h("div.pf-do", {}, h("button.btn.primary", { onclick: () => { host.closeDrawers(); void host.visitCharacter(id); } }, "去见她"))),
    where || activity ? box("此刻", "", h("div.ln", {}, icon("pin"), h("span", {}, [where && `在${where}`, activity].filter(Boolean).join("，")))) : null,
    facts.length ? box("档案", "", h("dl.facts", {}, facts.flatMap(([label, value]) => [h("dt", {}, label), h("dd", {}, value)]))) : null,
    armorCard(host, character),
    voices?.voiceBox(host, character),
    meeting ? box("约定", "", h("div.ln", {}, icon("clock"), h("span", {}, meeting.location_name || "约好的地方", reminder ? ` · ${clock(reminder.remindAt)} 提醒你` : ""))) : null,
    h("section.bx.nb", {}, h("h3", {}, `${name}的手账`, tally),
      host.hasActivities?.() && h("button.ln", { onclick: () => { host.closeDrawers(); void host.openActivities({ notebook: id }); } }, icon("book"), h("span", {}, "一起经历的事"), icon("chev")),
      notes.length ? notes.slice(0, 3).map((item, at) => notePage(host, character, item, at, refresh)) : h("p.quiet", {}, "还是空白的。聊得多了，她会自己记下来。"),
      notes.length > 3 ? h("button.link", { onclick: () => void openNotebook(host, character) }, "翻开手账", icon("chev")) : null),
    groups.length ? box("共同的群", "", groups.map(item => h("button.ln", { onclick: () => void host.openGroup(item.id) }, h("span.faces", {}, item.members.slice(0, 3).map(member => face(host, host.characterById(member)))), h("span", {}, item.name)))) : null].filter(Boolean));
  host.bindAvatarImages(panel);
  panel.scrollTop = scroll;
}
