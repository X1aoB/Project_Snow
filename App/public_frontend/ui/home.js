// 首页只展示一位角色。其他人的位置、偶遇和房间统一从基地地图进入。
// 宽屏上她和右边的面板站在同一个场景里；窄屏从上往下排。
import { setImage } from "/modules/native-ios.mjs";
import { h, icon, shortTime, dayLabel, clock, greetingPeriod, sheet, loadStyles, loadOptionalModule } from "/ui/dom.js";
import { actorFrame, placePortrait } from "/modules/character-stage/framing.mjs";

function names(people, limit = 2) {
  const list = people.slice(0, limit).map(item => item.display_name).join("、");
  return people.length > limit ? `${list}等 ${people.length} 位` : list;
}
function face(view, character, options) {
  const holder = document.createElement("template");
  holder.innerHTML = view.avatar(character, options); // Our own markup; every value in it is escaped by the engine.
  return holder.content.firstElementChild;
}
const clip = (text, limit) => [...text].length > limit ? `${[...text].slice(0, limit).join("")}……` : text;
function later(done) {
  if (window.requestIdleCallback) window.requestIdleCallback(done, { timeout: 2500 });
  else setTimeout(done, 900);
}

// Prepare only the UI of a visible, enabled route. No account requests, media,
// storage access or activity setup runs until the corresponding click.
const ready = new Set(), observed = new WeakSet();
const panels = () => loadStyles("/ui/panels.css");
const prepare = {
  map: () => [loadOptionalModule("/ui/map.js"), loadOptionalModule("/ui/floor-plan.js"), loadStyles("/ui/floor-plan.css"), loadStyles("/ui/forms.css")],
  activities: () => [loadOptionalModule("/ui/activities.js"), loadStyles("/ui/activities.css"), panels()],
  account: () => [loadOptionalModule("/ui/pages.js"), loadOptionalModule("/ui/account.js"), loadStyles("/ui/forms.css"), panels()],
  feedback: () => [loadOptionalModule("/ui/feedback.js")],
  wardrobe: () => [loadOptionalModule("/ui/wardrobe.js"), loadStyles("/ui/wardrobe.css")],
  profile: () => [loadOptionalModule("/ui/profile.js"), panels()],
};
// A long round trip alone can yield "3g". Keep an idle UI budget only on
// links with known throughput. Unknown or slower connections stay on demand.
export const roomToSpare = link => !link?.saveData && !["slow-2g", "2g"].includes(link?.effectiveType)
  && (link?.effectiveType !== "3g" || (link.downlink >= 1 && link.rtt <= 600));
function prepareHome(root) {
  const allowed = () => !document.hidden && navigator.onLine !== false && roomToSpare(navigator.connection);
  const warm = key => {
    if (!Object.hasOwn(prepare, key) || ready.has(key) || !allowed()) return;
    ready.add(key);
    void Promise.all(prepare[key]()).catch(() => ready.delete(key));
  };
  if (!observed.has(root)) {
    observed.add(root);
    const intent = event => warm(event.target.closest?.("[data-prepare]")?.dataset.prepare);
    for (const event of ["focusin", "pointerover", "pointerdown"]) root.addEventListener(event, intent, { passive: true });
  }
  const first = root.querySelector(".home-tiles");
  if (!first || !allowed()) return;
  // Stagger small groups after paint. Drop the queue on navigation or a new render.
  const queue = [["map", "activities"], ["profile", "account"], ["feedback", "wardrobe"]];
  const step = () => {
    if (!first.isConnected || !root.getClientRects().length || !allowed()) return;
    for (const key of queue.shift()) if (root.querySelector(`[data-prepare="${key}"]`)) warm(key);
    if (queue.length) setTimeout(() => later(step), root.querySelector(".spot-art:not(.drawn)") ? 680 : 200);
  };
  later(step);
}

/** Who stands in the light today, and why. */
function featured(view) {
  const born = view.birthdays[0];
  if (born) return { character: born, why: "birthday" };
  const letter = view.letters[0];
  if (letter) return { character: letter.character, why: "letter", at: letter.at, line: letter.lines.join(" ") };
  if (view.recent) return { character: view.recent.character, why: "recent", at: view.recent.at, line: view.recent.line };
  if (!view.people.length) return null;
  // The same one all day, a different one tomorrow.
  const day = dayLabel(view.now), seed = [...day].reduce((sum, char) => (sum * 31 + char.codePointAt(0)) >>> 0, 7);
  return { character: view.people[seed % view.people.length], why: "today" };
}

function spotlight(view, item) {
  const { character, why } = item, id = character.character_id, { location, activity } = view.presence(id);
  const key = location && view.art && view.sceneVisualKey(location);
  const backdrop = key && view.art.places?.[key]?.periods?.includes(view.period) ? h("img.spot-place", { alt: "", decoding: "async", fetchPriority: "low", hidden: true }) : null;
  const art = h("div.spot-art", { "aria-hidden": "true" }, face(view, character, { className: "xl", priority: true }));
  // Keep the avatar until the portrait decodes.
  const reveal = () => {
    if (!art.isConnected) return;
    if (document.hidden) { document.addEventListener("visibilitychange", reveal, { once: true }); return; }
    if (backdrop) {
      const src = `${view.art.base}/${key}/${view.period}.webp`;
      Promise.resolve(setImage(backdrop, src)).then(() => backdrop.decode())
        .then(() => { backdrop.hidden = false; }, () => backdrop.remove());
    }
    // Only the featured neutral still can outgrow its 768px catalog preview.
    // Outfits already use the full still. Keep faces and the roster on small assets.
    const look = view.lookId(id), link = navigator.connection;
    const full = !look && !link?.saveData && !/2g|3g/.test(link?.effectiveType)
      && art.clientHeight * (actorFrame(id, look, "home")?.zoom || 1) * devicePixelRatio > 768;
    const show = async (high, failed) => {
      const src = await view.portrait(character, { full: high });
      if (!src || src === failed || !art.isConnected) return;
      const image = h("img", { fetchPriority: "high", alt: "", decoding: "async" });
      placePortrait(image, id, look, "home");
      try { await setImage(image, src); await image.decode(); }
      catch { if (high && art.isConnected) await show(false, src); return; }
      if (art.isConnected) { art.replaceChildren(image); art.classList.add("drawn"); }
    };
    void show(full);
  };
  // The first portrait is visible content, including on browsers without
  // requestIdleCallback. Only the unselected pages use the idle queue.
  requestAnimationFrame(reveal);
  const tag = why === "birthday" ? "今天是她的生日" : why === "letter" ? `给你发来了消息 · ${shortTime(item.at, view.now)}` : why === "recent" ? "上次和你聊天的是她" : "今天轮到她";
  const primary = !view.ready ? h("button.btn.primary", { onclick: view.actions.connect }, "接通线路")
    : why === "birthday" ? h("button.btn.primary", { onclick: () => view.actions.wish(character) }, "说生日快乐")
    : h("button.btn.primary", { onclick: () => void view.actions.reply(id) }, why === "letter" ? "回复她" : "发消息");
  return h("section.spotlight", { dataset: { snowCharacter: id }, "aria-label": `此刻：${character.display_name}` }, backdrop, art, h("small.spot-tag", {}, tag),
    h("div.spot-copy", {},
      h("div.spot-name", {}, h("h2", {}, character.display_name),
        h("button.link.spot-more", { dataset: { prepare: "profile" }, onclick: () => view.actions.profile(id) }, "她的资料", icon("chev"))),
      location || activity ? h("p.spot-doing", {}, icon("pin"), h("span", {},
        backdrop ? h("button.spot-where", { title: "看这里的风景", onclick: () => view.actions.scenery(key) }, `在${location}`) : location && `在${location}`,
        location && activity && "，", activity)) : null,
      item.line ? h("p.spot-line", {}, `「${clip(item.line, 46)}」`) : null,
      !view.ready ? h("p.spot-note", {}, view.accounts && !view.username ?
        "请配置 API 或登录恢复已托管的线路。" : "请先配置 API，再去找她们。") : null,
      h("div.spot-do", {}, primary, view.ready ? h("button.btn", { dataset: { tour: "visit" }, onclick: () => void view.actions.visit(id) }, "去见她") : null)));
}

function tiles(view) {
  const entry = (glyph, title, run, dataset) => h("button.tile", { dataset, onclick: run }, icon(glyph), h("b", {}, title));
  return h("nav.home-tiles", { "aria-label": "去哪儿" },
    h("button.tile.map-key", { dataset: { prepare: "map" }, onclick: view.actions.map }, icon("map"),
      h("span", {}, h("b", {}, "基地地图"), h("small", {}, view.places.length ? `${view.places.length} 处有人 · 去找她们` : "看看她们都在哪")),
      h("span.faces", { "aria-hidden": "true" }, view.places.slice(0, 3).map(([, list]) => face(view, list[0]))), icon("chev")),
    h("div.quick", {},
      view.canGather && entry("users", "发起小聚", view.actions.gather, { tour: "gather" }),
      view.canGroup && entry("plus", "新建群聊", view.actions.group, { tour: "group" }),
      view.activitiesEnabled && [entry("star", "基地日常", () => view.actions.activities(), { prepare: "activities" }),
        entry("book", "活动手账", () => view.actions.activities({ notebook: "*" }), { prepare: "activities" })]));
}

function waiting(view, shown) {
  const others = view.letters.filter(item => item.character.character_id !== shown);
  if (!others.length && !view.writing) return null;
  return h("section.waiting", { "aria-label": "还在等你回复" },
    others.length ? h("h3", {}, "还在等你回复") : null,
    others.length ? h("div.waiting-list", {}, others.map(item => h("button.chip-face", { onclick: () => void view.actions.reply(item.character.character_id), "aria-label": `${item.character.display_name}发来了消息，去回复` },
      face(view, item.character, {}), h("span", {}, item.character.display_name), h("time", {}, shortTime(item.at, view.now))))) : null,
    view.writing ? h("p.writing", { role: "status" }, h("span.loader"), `${view.writing}好像要说什么……`) : null);
}

function birthdayLine(item) {
  return `${item.month} 月 ${item.day} 日 · ${item.days === 0 ? "今天" : item.days === 1 ? "明天" : "还有 " + item.days + " 天"}`;
}

async function openRoster(view, outfits) {
  await panels().catch(() => {});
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

function birthdayNote(view) {
  const next = view.calendar[0];
  if (!next) return null;
  const name = next.character.display_name;
  return h("button.birthday-note.access-point", { onclick: () => openRoster(view, false) },
    face(view, next.character, {}), h("span", {}, h("b", {}, next.days ? `下一位过生日的是${name}` : `今天是${name}的生日`),
      h("small", {}, birthdayLine(next))), h("b", {}, "生日提醒"), icon("chev"));
}

function terminal(view) {
  const entry = (glyph, title, note, run) => h("button.access-point", { onclick: run,
    dataset: { tour: glyph, prepare: ({ user: "account", outfit: "wardrobe", pen: "feedback" })[glyph] || "" } },
    icon(glyph), h("span", {}, h("b", {}, title), h("small", {}, note)), icon("chev"));
  return h("section.terminal-links", { "aria-label": "我的终端" },
    !view.offline && entry("line", "通讯线路", view.demo || !view.ready ? "接入 API" : "管理 API",
      () => view.demo || !view.ready ? view.actions.connect() : view.actions.settings("line")),
    view.privateVoices ? entry("mic", "角色声音", "管理和试听", () => view.actions.settings("voices")) :
      view.voices && entry("mic", "声音复刻", "抽取和试听", () => view.actions.settings("voices")),
    view.outfit ? entry("outfit", "切换皮肤", "挑选角色装束", () => openRoster(view, true)) :
      view.retryWardrobe && entry("outfit", "切换皮肤", view.wardrobePending ? "正在加载衣橱…" : "点此重新加载衣橱", async event => {
        const button = event.currentTarget, note = button.querySelector("small");
        if (button.disabled) return;
        button.disabled = true;
        button.setAttribute("aria-busy", "true");
        note.textContent = "正在加载衣橱…";
        try {
          const next = await view.retryWardrobe();
          if (next && !document.querySelector("dialog[open]")) openRoster(next, true);
        } finally {
          button.disabled = false;
          button.removeAttribute("aria-busy");
          note.textContent = "点此重新加载衣橱";
        }
      }),
    (view.accounts || view.connected || view.offline) && entry("user", view.username ? "账号与记录" : "登录或注册",
      !view.username && (view.offline || view.connected) ? "管理本机账号" : "同步与备份", () => view.actions.settings("account")),
    entry("pen", "写反馈", view.offline ? "保存本机反馈" : "问题与建议", view.actions.feedback));
}

let shown = "";
export function renderHome(root, view) {
  // Keep unread badges and stored messages intact. A previous day's unread
  // letter must not reappear via the otherwise independent "recent" fallback.
  const local = new Date(view.now), today = local.toDateString(), period = greetingPeriod(local.getHours());
  const letters = view.letters.filter(item => new Date(item.at).toDateString() === today);
  const recent = view.recent && view.letters.some(item =>
    item.character.character_id === view.recent.character.character_id && !letters.includes(item)) ? null : view.recent;
  const groups = (view.groupUnread || []).filter(item => new Date(item.at).toDateString() === today);
  const unread = letters.reduce((n, item) => n + item.count, 0) + groups.reduce((n, item) => n + item.unread, 0);
  view = { ...view, letters, recent, unread };
  const people = letters.map(item => item.character), star = featured(view);
  // The same content must not be rebuilt under the reader's finger.
  const signature = JSON.stringify([view.period, period, dayLabel(view.now), view.ready, view.loaded, view.offline, view.connected, view.demo, view.voices, view.privateVoices, view.accounts, view.activitiesEnabled, Boolean(view.outfit), Boolean(view.retryWardrobe), view.wardrobePending, view.username, view.art?.base, view.writing, view.canGather, view.canGroup, view.birthdays.map(item => item.character_id), view.update?.id,
    view.calendar.map(item => [item.character.character_id, item.days]), view.outfitRevision, star && [star.character.character_id, star.why, star.line, view.presence(star.character.character_id)],
    unread, view.letters.map(item => [item.character.character_id, item.at]), view.places.map(([place, list]) => [place, list.map(item => item.character_id)])]);
  if (signature === shown && root.childElementCount) {
    // Late summaries must not replace focused controls or a live tour anchor.
    if (view.circles && !root.contains(view.circles)) root.querySelector(".home-side")?.append(view.circles);
    return;
  }
  shown = signature;
  const scroll = root.scrollTop, mapFocused = root.querySelector(".map-key:focus");
  const line = people.length ? `${names(people)}给你发来了消息。` : "";
  const status = view.offline ? "本机前瞻 · 模拟回复" :
    view.connected ? view.demo ? "本机模拟回复" : view.ready ? "已接入 API" : "未接通" : "";
  root.replaceChildren(
    h("header.hello", {},
      h("div.welcome", {},
        h("button.xiaoji", { "aria-label": "和小吉打招呼", "aria-haspopup": "dialog", onclick: view.actions.xiaoji },
          h("img", { src: "/shared/brand/xiaoji-icon-64.png", width: 48, height: 48, alt: "" })),
        h("div.welcome-copy", {},
          h("small", {}, dayLabel(view.now, { weekday: true }), " ",
            h("span", {}, h("time", {}, clock(view.now)), " · ", h("span.local-period", {}, period)),
            status && [" ", h("span.line-status", {}, status)]),
          h("h1", {}, h("span.local-greeting", {}, period + "好，"), h("bdi", {}, view.username || "分析员")), line && h("p", {}, line))),
      h("div.home-tools", {},
        (view.offline || view.connected) && view.loaded && h("button.btn.sm.preview-guide", { onclick: () => view.actions.guide(star?.character) }, "前瞻指南", icon("chev")),
        view.update && h("button.today-card.update", { title: view.update.title, onclick: view.actions.update },
          h("span", {}, view.update.title.split(" · ")[0]), "更新记录", icon("chev")))),
    h("div.home-main", {}, !view.loaded ? h("div.calm", {}, h("span.loader")) : star && spotlight(view, star),
      h("div.home-side", {}, view.loaded && tiles(view), waiting(view, star?.character.character_id), view.circles),
      h("div.home-foot", {}, birthdayNote(view), view.loaded && terminal(view))));
  prepareHome(root);
  view.bindImages(root);
  root.scrollTop = scroll;
  if (mapFocused && document.hasFocus() && document.activeElement === document.body)
    root.querySelector(".map-key")?.focus({ preventScroll: true });
}
