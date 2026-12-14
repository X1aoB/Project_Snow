// 资料卡、设置页和群资料共用的小零件。
import { h, icon } from "/ui/dom.js";

/** An on/off switch. `change(next)` may return false or throw to leave it as it was. */
export function toggle(label, on, change, { disabled = false } = {}) {
  const button = h("button.tg", { role: "switch", "aria-checked": String(on), "aria-label": label, disabled, onclick: async () => {
    if (button.hasAttribute("aria-busy")) return;
    const next = button.getAttribute("aria-checked") !== "true";
    button.setAttribute("aria-checked", String(next));
    button.setAttribute("aria-busy", "true");
    let kept = false;
    try { kept = await change(next) !== false; }
    finally {
      button.removeAttribute("aria-busy");
      if (!kept) button.setAttribute("aria-checked", String(!next));
    }
  } });
  button.show = next => button.setAttribute("aria-checked", String(next));
  return button;
}
/** One line of a settings group: a name, a sentence, and the control on the right. */
export const row = (title, note, ...control) => h("div.sr", {}, h("div", {}, h("b", {}, title), note && h("small", {}, note)), control);
export const group = (title, ...rows) => h("section.grp", {}, title && h("h3", {}, title), rows);
export const box = (title, note, ...content) => h("section.bx", {}, title && h("h3", {}, title, note && h("small", {}, note)), content);
/** A row that leads somewhere else. */
export const door = (title, value, open) => h("button.sr.door", { onclick: open }, h("b", {}, title), h("span", {}, value, icon("chev")));
/** A character's face from the engine's own escaped markup. */
export function face(host, character, options) {
  const holder = document.createElement("template");
  holder.innerHTML = host.avatarMarkup(character, options);
  return holder.content.firstElementChild;
}
export function photo(host, character, caption = "") {
  const holder = document.createElement("template");
  holder.innerHTML = host.polaroidMarkup(character, caption);
  return holder.content.firstElementChild;
}
export const bytes = size => size >= 1048576 ? `${(size / 1048576).toFixed(1)} MB` : size >= 1024 ? `${Math.round(size / 1024)} KB` : `${size} B`;
export function saveFile(blob, name) {
  const link = h("a", { href: URL.createObjectURL(blob), download: name });
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(link.href), 4000);
}
export const fileStamp = () => new Date().toISOString().slice(0, 16).replace(/[-:]/g, "").replace("T", "-");
