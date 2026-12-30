// 收藏夹：单聊、面对面和群里收藏的台词放在一起。
import { h, icon, toast, dayLabel } from "/ui/dom.js";
import { empty, fileStamp, photo, saveFile } from "/ui/parts.js";

let chosen = "all", query = "";
const fold = text => text.normalize("NFKC").toLocaleLowerCase("zh-CN");

export async function favoritesPage(host, redraw) {
  const logic = await host.logic(), groups = host.groups();
  const lines = [
    ...logic.favorites.list().map(item => ({ key: item.id, who: item.characterId, text: item.text, at: item.createdAt, where: item.channel === "in_person" ? item.locationName ? `面对面 · ${item.locationName}` : "面对面" : "单聊", group: false,
      open: () => void host.showMessage(item.messageId), drop: () => logic.favorites.toggle(item) })),
    ...(groups?.favorites() || []).filter(item => item.characterId).map(item => ({ key: item.messageId, who: item.characterId, text: item.text, at: Date.parse(item.createdAt), where: item.groupTitle, group: true,
      open: () => void host.openGroup(item.groupId, item.messageId), drop: () => groups.unfavorite(item.groupId, item.messageId) }))].filter(item => host.characterById(item.who)).sort((a, b) => b.at - a.at);
  const name = id => host.characterById(id).display_name, people = [...new Set(lines.map(item => item.who))], source = item => `${name(item.who)} · ${item.where} · ${dayLabel(item.at)}`;
  if (chosen !== "all" && chosen !== "group" && !people.includes(chosen)) chosen = "all";
  const list = h("div.favs"), search = h("input", { type: "search", placeholder: "搜索收藏的台词", "aria-label": "搜索收藏的台词", value: query, oninput: () => { query = search.value; paint(); } });
  const chips = h("div.chips", { role: "group", "aria-label": "看谁的" }, [["all", "全部"], ...people.map(id => [id, name(id)]), ...(lines.some(item => item.group) ? [["group", "群聊"]] : [])].map(([id, label]) => h("button.chip", { "aria-pressed": String(id === chosen), dataset: { id }, onclick: () => {
    chosen = id;
    for (const chip of chips.children) chip.setAttribute("aria-pressed", String(chip.dataset.id === id));
    paint();
  } }, label)));
  function paint() {
    const wanted = fold(query.trim()), shown = lines.filter(item => (chosen === "all" || (chosen === "group" ? item.group : item.who === chosen)) && (!wanted || fold(item.text).includes(wanted)));
    list.replaceChildren(...shown.map(item => h("article.fc", { dataset: { snowCharacter: item.who } }, photo(host, host.characterById(item.who)), h("div", {}, h("q", {}, `「${item.text}」`), h("footer", {}, h("span", {}, source(item)),
      h("button.link", { onclick: item.open }, "跳到原处", icon("chev")), h("button.ib.plain", { "aria-label": "取消收藏", title: "取消收藏", onclick: async () => { await item.drop(); toast("已取消收藏"); redraw(); } }, icon("star", true)))))));
    if (!shown.length) list.append(lines.length ? empty("search", "没有找到", "换个词试试。") :
      empty("star", "还没有收藏", "聊天时点一句话旁边的「…」，就能收藏。", h("button.btn", { onclick: () => host.go("list") }, "去找她们聊聊")));
  }
  paint();
  return [h("div.phead", {}, h("div", {}, h("h1", { tabIndex: -1 }, "收藏夹"), h("p", {}, "单聊、面对面和群里收藏的台词都在这里。")),
    lines.length ? h("button.btn.sm", { onclick: () => saveFile(new Blob([lines.map(item => `「${item.text}」\n${source(item)}\n`).join("\n")], { type: "text/plain;charset=utf-8" }), `小吉终端-收藏-${fileStamp()}.txt`) }, icon("out"), "导出") : null),
    lines.length ? h("div.fav-tools", {}, h("label.field", {}, icon("search"), search)) : null, lines.length ? chips : null, list];
}
