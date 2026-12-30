// Small DOM tools shared by the engine and every page that loads later. Text always goes in as text.
import { imageAttr } from "/modules/native-ios.mjs";
import { slideSelection } from "/ui/interaction.js";
const SVG = "http://www.w3.org/2000/svg";

/** Markup of one icon from the sprite in index.html. Names are constants in our own code. */
export const iconMarkup = (name, solid = false) => `<svg class="i${solid ? " solid" : ""}" aria-hidden="true"><use href="#i-${name}"/></svg>`;
export function icon(name, solid = false) {
  const svg = document.createElementNS(SVG, "svg"), use = document.createElementNS(SVG, "use");
  svg.setAttribute("class", solid ? "i solid" : "i");
  svg.setAttribute("aria-hidden", "true");
  use.setAttribute("href", `#i-${name}`);
  svg.append(use);
  return svg;
}

/** h("button.btn.primary", { onclick, "aria-label": "…" }, "text", node, [more]) */
export function h(description, ...rest) {
  const [tag, ...classes] = description.split(".");
  const node = document.createElement(tag || "div");
  if (classes.length) node.className = classes.join(" ");
  if (tag === "button") node.type = "button";
  const props = rest.length && rest[0]?.constructor === Object ? rest.shift() : {};
  for (const [key, value] of Object.entries(props)) {
    if (value === undefined || value === null) continue;
    if (key === "style") for (const [name, part] of Object.entries(value)) node.style.setProperty(name, part);
    else if (key === "dataset") Object.assign(node.dataset, value);
    else if (key === "src" && tag === "img") node.setAttribute(imageAttr, value);
    else if (key.includes("-") || key === "role" || key === "for") node.setAttribute(key, String(value));
    else node[key] = value;
  }
  node.append(...rest.flat(Infinity).filter(child => child !== null && child !== undefined && child !== false));
  return node;
}

// A failed module fetch stays in the document's module map. Only a failed
// import gets a fresh URL on the next attempt. All callers then share that
// instance, including its current voice selection or cloud write queue.
const optionalModules = new Map();
// A missing file often means the site has just been replaced. ui/web-app.js checks.
const missing = () => globalThis.dispatchEvent?.(new Event("snow-file-missing"));
export function loadOptionalModule(path) {
  let entry = optionalModules.get(path);
  if (!entry) {
    entry = { attempts: 0, loading: null };
    optionalModules.set(path, entry);
  }
  if (!entry.loading) {
    const source = entry.attempts ? path + "?retry=" + entry.attempts : path;
    entry.loading = import(source).catch(error => {
      entry.attempts++;
      entry.loading = null;
      missing();
      throw error;
    });
  }
  return entry.loading;
}

const sheets = new Map();
/** Styles of a page that is not part of the first screen. Resolves once they apply. */
export function loadStyles(href) {
  if (!sheets.has(href)) sheets.set(href, new Promise((resolve, reject) => {
    const link = h("link", { rel: "stylesheet", href });
    link.onload = () => resolve();
    link.onerror = () => { sheets.delete(href); link.remove(); missing(); reject(new Error("style_unavailable")); };
    document.head.append(link);
  }));
  return sheets.get(href);
}

let toastTimer = 0;
export function toast(text, options) {
  const root = document.getElementById("toast");
  // A modal dialog makes everything outside it inert, so the message moves inside.
  (document.querySelector("dialog[open]:last-of-type") || document.body).append(root);
  root.textContent = text;
  root.hidden = !text;
  root.toggleAttribute("data-until-compose", options?.untilCompose === true);
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { root.hidden = true; document.body.append(root); }, 3400);
}

let hand = null;
/** Most computers and iPhones have a Kai font. Other phones get one when she first writes something. */
export function loadHandwriting() {
  hand ||= (() => {
    const pen = document.createElement("canvas").getContext("2d"), width = family => { pen.font = `40px ${family}`; return pen.measureText("Kaiti 09").width; };
    const here = ["STKaiti", "KaiTi", "Kaiti SC"].some(name => ["serif", "monospace"].some(base => width(`"${name}", ${base}`) !== width(base)));
    return here ? Promise.resolve() : loadStyles("/ui/hand.css");
  })();
  return hand;
}

/** A dialog on a computer, a bottom sheet on a phone. It leaves the page when it closes. */
export function sheet({ title, note = "", body = [], foot = [], className = "", onclose = null, stack = false }) {
  const heading = h("h2", { id: `sheet-${crypto.randomUUID?.() || Math.random().toString(36).slice(2)}` }, title);
  const close = h("button.ib", { "aria-label": "关闭", onclick: () => dialog.close() }, icon("x"));
  const content = h("div.sheet-body", {}, body), footer = h(stack ? "div.sheet-foot.stack" : "div.sheet-foot", {}, foot);
  const dialog = h("dialog", { className: `sheet ${className}`.trim(), "aria-labelledby": heading.id },
    h("header.sheet-head", {}, h("div", {}, heading, note && h("p", {}, note)), close), content, footer);
  footer.hidden = !footer.childNodes.length;
  dialog.addEventListener("close", () => {
    const message = document.getElementById("toast");
    if (dialog.contains(message)) document.body.append(message);
    dialog.remove();
    onclose?.();
  }, { once: true });
  dialog.addEventListener("pointerdown", event => {
    if (event.target !== dialog) return;
    const box = dialog.getBoundingClientRect();
    if (event.clientX < box.left || event.clientX > box.right || event.clientY < box.top || event.clientY > box.bottom) dialog.close();
  });
  // Otherwise the close button would be the first thing with a ring around it.
  if (!dialog.querySelector("[autofocus]")) Object.assign(heading, { tabIndex: -1, autofocus: true });
  document.body.append(dialog);
  dialog.showModal();
  return { dialog, body: content, foot: footer, close: () => dialog.close() };
}

/** Ask once. Resolves true only for the named action. */
export function ask({ title, note, body, action, danger = false, cancel = "取消" }) {
  return new Promise(resolve => {
    let agreed = false;
    const box = sheet({ title, note, body, onclose: () => resolve(agreed), foot: [
      h("button.btn", { autofocus: danger, onclick: () => box.close() }, cancel),
      h(danger ? "button.btn.danger" : "button.btn.primary", { autofocus: !danger, onclick: () => { agreed = true; box.close(); } }, action)] });
  });
}

let openMenu = null;
/** A menu next to a button. Items: { label, icon, danger, run } or null for a line. */
export function menu(anchor, items) {
  if (openMenu?.anchor === anchor) return openMenu.close();
  openMenu?.close();
  const list = items.filter((item, index) => item || (index && items[index - 1] && items.slice(index + 1).some(Boolean)));
  const root = h("div.menu", { role: "menu" }, list.map(item => item
    ? h(item.danger ? "button.danger" : "button", { role: "menuitem", tabIndex: -1, onclick: () => { close(); item.run(); } }, item.icon && icon(item.icon), item.label)
    : h("hr")));
  const buttons = [...root.querySelectorAll("button")];
  function close(restore = true) {
    root.remove();
    anchor.setAttribute("aria-expanded", "false");
    document.removeEventListener("pointerdown", outside, true);
    removeEventListener("resize", away);
    if (openMenu?.root === root) openMenu = null;
    if (restore) anchor.focus({ preventScroll: true });
  }
  const away = () => close(false);
  const outside = event => { if (!root.contains(event.target) && !anchor.contains(event.target)) close(false); };
  root.addEventListener("keydown", event => {
    const at = buttons.indexOf(document.activeElement);
    const next = { ArrowDown: at + 1, ArrowUp: at - 1, Home: 0, End: buttons.length - 1 }[event.key];
    if (event.key === "Escape" || event.key === "Tab") { event.preventDefault(); event.stopPropagation(); close(); }
    else if (next !== undefined) { event.preventDefault(); buttons[(next + buttons.length) % buttons.length].focus(); }
  });
  (anchor.closest("dialog") || document.body).append(root);
  // During the opening animation the painted rectangle is smaller than the menu.
  const box = anchor.getBoundingClientRect(), width = root.offsetWidth, height = root.offsetHeight, edge = 8;
  const space = innerHeight - box.bottom - 6 - edge;
  const below = space >= height || space >= box.top - 6 - edge;
  const left = Math.max(edge, Math.min(box.right - width, innerWidth - width - edge));
  root.style.left = `${left}px`;
  root.style.top = `${Math.max(edge, Math.min(below ? box.bottom + 6 : box.top - height - 6, innerHeight - height - edge))}px`;
  root.style.transformOrigin = `${Math.max(0, Math.min(width, box.left + box.width / 2 - left))}px ${below ? "top" : "bottom"}`;
  anchor.setAttribute("aria-expanded", "true");
  openMenu = { anchor, root, close };
  document.addEventListener("pointerdown", outside, true);
  addEventListener("resize", away);
  buttons[0]?.focus({ preventScroll: true });
}

/** One of a few choices, like a row of radio buttons. */
export function segmented(label, options, value, choose) {
  const root = h("div.seg", { role: "radiogroup", "aria-label": label });
  let ticket = 0;
  const paint = current => {
    const previous = root.querySelector('[aria-checked="true"]');
    let selected;
    for (const button of root.children) {
      const on = button.dataset.value === String(current);
      if (on) selected = button;
      button.setAttribute("aria-checked", String(on));
      button.tabIndex = on ? 0 : -1;
    }
    slideSelection(root, previous, selected);
  };
  const pick = async next => {
    const mine = ++ticket;
    const commit = await choose(next);
    if (mine !== ticket) return;
    if (commit !== false) value = next;
    paint(value);
  };
  root.append(...options.map(([key, text]) => h("button", { role: "radio", dataset: { value: key }, onclick: () => void pick(key) }, text)));
  root.addEventListener("keydown", event => {
    const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[event.key];
    if (!step) return;
    event.preventDefault();
    const at = [...root.children].indexOf(document.activeElement), next = root.children[(at + step + root.children.length) % root.children.length];
    next.focus();
    next.click();
  });
  paint(value);
  root.show = next => { ++ticket; value = next; paint(next); };
  return root;
}

const SITE_DAY = new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Hong_Kong", year: "numeric", month: "2-digit", day: "2-digit" });
const OWN_DAY = new Intl.DateTimeFormat("en-CA", { year: "numeric", month: "2-digit", day: "2-digit" });
const CLOCK = new Intl.DateTimeFormat("zh-CN", { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
const WEEKDAYS = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"];
/** The site begins a new day at midnight in Hong Kong, wherever the visitor is. */
export const dayKey = (time = Date.now()) => SITE_DAY.format(time);
/** Everything a visitor reads as a time follows their own clock. */
export const ownDay = (time = Date.now()) => OWN_DAY.format(time);
export const clock = time => CLOCK.format(time);
// Xiaoji's salutation uses device time. Scenes retain their own six periods.
export const greetingPeriod = hour => hour < 5 || hour >= 17 ? "晚上" : hour < 11 ? "早上" : "中午";
export const daysBetween = (from, to) => Math.round((Date.parse(to) - Date.parse(from)) / 86400000);
export function dateLabel(key, { weekday = false } = {}) {
  const [year, month, day] = key.split("-").map(Number);
  return `${ownDay().startsWith(`${year}-`) ? "" : `${year}年`}${month}月${day}日${weekday ? ` ${WEEKDAYS[new Date(Date.UTC(year, month - 1, day)).getUTCDay()]}` : ""}`;
}
export const dayLabel = (time, options) => dateLabel(ownDay(time), options);
/** As short as it can be and still clear: 21:42, 昨天, 周五, 12月1日. */
export function shortTime(time, now = Date.now()) {
  const ago = daysBetween(ownDay(time), ownDay(now));
  return ago <= 0 ? clock(time) : ago === 1 ? "昨天" : ago < 7 ? WEEKDAYS[new Date(time).getDay()] : dayLabel(time);
}
export const fullTime = time => `${dayLabel(time)} ${clock(time)}`;
