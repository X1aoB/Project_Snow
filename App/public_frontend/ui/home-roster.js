// Only a deliberate tap needs the full list of birthdays or outfits.
import { setImage } from "/modules/native-ios.mjs";
import { h, icon, sheet } from "/ui/dom.js";
import { placePortrait } from "/modules/character-stage/framing.mjs";

export function showRoster(view, outfits, face, birthdayLine) {
  const rows = outfits ? view.people.map(character => ({ character })) : view.calendar;
  const pending = new Map(), visible = new Set(), active = new Set();
  let observer, closed = false;
  function entry({ character, days, ...date }) {
    const pick = () => {
      box.close();
      if (outfits) view.actions.dress(character);
      else view.actions.wish(character);
    };
    const name = h("b", {}, character.display_name);
    if (!outfits) return h(days === 0 ? "button.access-point.today" : "button.access-point", { onclick: pick },
      face(view, character, {}), h("span", {}, name, h("small", {}, birthdayLine({ days, ...date }))), icon("chev"));
    const frame = h("span.roster-figure", { "aria-hidden": "true" }, icon("outfit"));
    pending.set(frame, character);
    return h("button.outfit-pick", { onclick: pick }, frame, name, h("small", {}, view.outfit(character.character_id)));
  }
  const box = sheet({ title: outfits ? "切换皮肤" : "生日提醒", className: outfits ? "roster-sheet wide" : "roster-sheet",
    note: outfits ? "选一位角色试穿，确认后才会换上。" : "按下次生日排序，采用北京时间。点角色可以写祝福。",
    body: h(outfits ? "div.home-roster.outfit-roster" : "div.home-roster", {}, rows.map(entry)),
    onclose: () => {
      closed = true;
      observer?.disconnect(); pending.clear(); visible.clear();
      for (const image of active) setImage(image, null);
    } });
  if (!outfits) { view.bindImages(box.body); return; }
  // Bound parallel downloads. Desktop can fit four rows into one observer
  // callback, each with its own expression manifest and a full stage image.
  let running = 0;
  function pump() {
    while (!closed && running < 3 && visible.size) {
      const frame = visible.values().next().value;
      visible.delete(frame);
      if (!pending.has(frame)) continue;
      running++;
      void reveal(frame).catch(() => {}).finally(() => { running--; pump(); });
    }
  }
  async function reveal(frame) {
    const character = pending.get(frame);
    if (!character) return;
    pending.delete(frame);
    observer?.unobserve(frame);
    const id = character.character_id, look = view.lookId(id);
    const src = await view.portrait(character, { thumbnail: true });
    if (!src || closed || !frame.isConnected) return;
    const image = h("img", { alt: "", decoding: "async" });
    placePortrait(image, id, look, "fitting");
    active.add(image);
    try {
      await new Promise(resolve => {
        const timer = setTimeout(resolve, 12000);
        image.onload = image.onerror = () => {
          clearTimeout(timer);
          if (!closed && frame.isConnected && image.naturalWidth) frame.replaceChildren(image);
          resolve();
        };
        void setImage(image, src);
      });
    } finally { active.delete(image); }
  }
  if (window.IntersectionObserver) observer = new IntersectionObserver(entries => {
    for (const entry of entries) {
      if (entry.isIntersecting) visible.add(entry.target);
      else visible.delete(entry.target);
    }
    pump();
  }, { root: box.body, rootMargin: "32px" });
  for (const frame of pending.keys()) {
    if (observer) observer.observe(frame);
    else visible.add(frame);
  }
  if (!observer) pump();
}
