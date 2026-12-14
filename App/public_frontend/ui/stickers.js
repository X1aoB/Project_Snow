// 选一个表情。点一下就放进输入栏，发送时单独成一条。
import { h, icon, sheet, loadStyles } from "/ui/dom.js";

const TABS = [["character", "她的"], ["generic", "通用"], ["recent", "最近"], ["favorites", "收藏"], ["all", "全部"]];

export async function openStickers(host, anchor, { onPick = null } = {}) {
  await loadStyles("/ui/forms.css");
  const { state } = host, tabs = h("div.seg", { role: "tablist", "aria-label": "表情分类" }), list = h("div.stickers", { role: "list", "aria-label": "表情" });
  const more = h("button.btn.sm.load-more", { hidden: true, onclick: () => void host.stickers.load() }, "再来一些");
  const search = h("input", { type: "search", placeholder: "搜索名字或心情", "aria-label": "搜索表情", autocomplete: "off" });
  let timer = 0;
  search.oninput = () => {
    clearTimeout(timer);
    timer = setTimeout(async () => { await state.stickerLoadPromise; state.stickerQuery = search.value.trim(); await host.stickers.load({ reset: true }); }, 180);
  };
  const choose = async section => {
    await state.stickerLoadPromise;
    Object.assign(state, { stickerSection: section, stickers: [], stickerCursor: null, stickerHasMore: true });
    paint();
    await host.stickers.load({ reset: true });
  };
  tabs.append(...TABS.map(([id, label]) => h("button", { role: "tab", dataset: { id }, onclick: () => void choose(id) }, label)));
  tabs.addEventListener("keydown", event => {
    const step = { ArrowRight: 1, ArrowLeft: -1 }[event.key];
    if (!step) return;
    event.preventDefault();
    const next = tabs.children[([...tabs.children].indexOf(document.activeElement) + step + TABS.length) % TABS.length];
    next.focus();
    next.click();
  });
  const favorite = async sticker => {
    const id = sticker.asset_id;
    if (state.favoriteStickerIds.has(id)) {
      state.favoriteStickerIds.delete(id);
      if (!state.recentStickerIds.includes(id)) state.favoriteStickers.delete(id);
    } else { state.favoriteStickerIds.add(id); state.favoriteStickers.set(id, sticker); }
    await host.saveUiPreferences();
    if (state.stickerSection === "favorites") state.stickers = host.stickers.catalogue("favorites").filter(host.stickers.matches);
    paint();
  };
  const take = sticker => {
    state.recentStickerIds = [sticker.asset_id, ...state.recentStickerIds.filter(id => id !== sticker.asset_id)].slice(0, 24);
    state.favoriteStickers.set(sticker.asset_id, sticker);
    void host.saveUiPreferences();
    if (onPick) onPick(sticker);
    else {
      state.selectedSticker = sticker;
      host.updateComposerAvailability();
      document.getElementById("message-input").focus({ preventScroll: true });
    }
    box.close();
  };
  function paint() {
    for (const tab of tabs.children) { const on = tab.dataset.id === state.stickerSection; tab.setAttribute("aria-selected", String(on)); tab.tabIndex = on ? 0 : -1; }
    const rows = state.stickers.slice(-80), loading = Boolean(state.stickerLoadPromise);
    more.hidden = !state.stickerHasMore || loading;
    list.setAttribute("aria-busy", String(loading));
    list.replaceChildren(...rows.map(sticker => {
      const name = sticker.caption || "表情", kept = state.favoriteStickerIds.has(sticker.asset_id);
      return h("div.sticker", { role: "listitem" },
        h("button", { title: name, "aria-label": name, onclick: () => take(sticker) }, h("img", { src: sticker.thumbnail_src || sticker.display_src || sticker.src || "", alt: "", loading: "lazy", decoding: "async" })),
        h("button.keep", { "aria-pressed": String(kept), "aria-label": `${kept ? "取消收藏" : "收藏"}${name}`, onclick: () => void favorite(sticker) }, icon("star", kept)));
    }));
    if (!rows.length) list.append(loading ? h("span.loader") : h("p.empty", {}, { recent: "还没有用过表情。", favorites: "点星星就能收藏表情。" }[state.stickerSection] || "没有找到，换个词试试。"));
  }
  if (state.stickerSection === "character" && !state.selected) state.stickerSection = "generic";
  const stop = host.on("stickers-changed", paint);
  anchor?.setAttribute("aria-expanded", "true");
  const box = sheet({ title: "表情", className: "wide", onclose: () => { stop(); clearTimeout(timer); state.stickerQuery = ""; anchor?.setAttribute("aria-expanded", "false"); },
    body: [h("div.sticker-tools", {}, tabs, h("label.field", {}, icon("search"), search)), list, more] });
  paint();
  if (!state.stickers.length) await host.stickers.load({ reset: true });
}
