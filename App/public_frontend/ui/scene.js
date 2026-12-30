// 面对面的舞台：背景跟着地点和时段换，换地方时过一下场。她名字那一行的右边是活动、声音、自动、跳过和回看。
// 有画好的背景就用画的（每个地点六个时段）；没有的地点退回 snow-world.js 的手绘场景。
import { setImage } from "/modules/native-ios.mjs";
import { h, icon, loadStyles, sheet } from "/ui/dom.js";
import { installSnowPager } from "/modules/snow-pager.js";

const PAGER_ICONS = { "chevron-left": "back", play: "auto" };
const $ = id => document.getElementById(id);

/** Where the picture for one place at one time of day lives, or null. "any" is one picture tinted by the hour. */
export function artFor(art, key, period) {
  const place = art?.places?.[key];
  if (!place?.periods?.length) return null;
  const has = name => place.periods.includes(name), picture = name => ({ src: `${art.base}/${key}/${name}.webp`, focus: place.focus || "50% 50%" });
  if (has(period)) return { ...picture(period), tint: "" };
  if (period === "late" && has("night")) return { ...picture("night"), tint: "dim" };
  return has("any") ? { ...picture("any"), tint: period } : null;
}

export async function mountScene(host, { speaking, busy }) {
  await loadStyles("/ui/scene.css");
  const stage = $("scene-stage"), dialogue = $("stage-dialogue"), logic = await host.logic();
  let period = host.currentPeriod(), shown = { key: "", location: "" }, visible = false, seen = false, world = null, worldLoading = null, layer = null, pending = null, timers = [], sequence = 0;

  // ---------- 背景 ----------
  async function drawnWorld(key) {
    worldLoading ||= Promise.all([import("/modules/snow-world.js"), import("/modules/snow-scenes.js"), loadStyles("/ui/drawn.css")]).then(([module, places]) => {
      places.installSnowScenes();
      return module.mountSnowWorld(stage, { visualKey: key, motionLevel: host.currentMotionLevel() });
    });
    world = await worldLoading;
    return world;
  }
  async function paint(key) {
    const art = artFor(host.state.config?.scene_art, key, period), run = ++sequence;
    async function fallback() {
      const drawn = await drawnWorld(key).catch(() => null);
      if (run !== sequence || !drawn) return;
      drawn.setScene(key);
      stage.dataset.backdrop = "drawn";
      layer?.remove();
      layer = null;
    }
    if (!art) return fallback();
    const image = h("img", { alt: "", decoding: "async", style: { "object-position": art.focus } });
    try { await setImage(image, art.src); await image.decode(); }
    catch { if (run === sequence) await fallback(); return; }
    if (run !== sequence) return;
    const next = h("div.backdrop", { "aria-hidden": "true" }, image, art.tint && h("i.tint", { dataset: { period: art.tint } })), last = layer;
    stage.prepend(next);
    layer = next;
    stage.dataset.backdrop = "art";
    if (!last) return;
    last.before(next);
    // The old picture stays on top and fades, so nothing behind both can shine through.
    next.after(last);
    const fade = host.stageMotionTier() === "off" ? null : last.animate([{ opacity: 1 }, { opacity: 0 }], { duration: 700, easing: "ease", fill: "forwards" });
    if (fade) fade.finished.catch(() => {}).finally(() => last.remove()); else last.remove();
  }

  // ---------- 换地方 ----------
  const card = h("div.arriving", { "aria-hidden": "true", hidden: true }, h("strong"), h("span"));
  stage.append(card);
  const clear = () => { for (const timer of timers.splice(0)) clearTimeout(timer); card.hidden = true; for (const animation of card.getAnimations()) animation.cancel(); };
  function commit() {
    const ready = pending;
    pending = null;
    ready?.();
  }
  function finish() { clear(); commit(); }
  function play(place, done) {
    clear();
    pending = done;
    card.children[0].textContent = place.location;
    card.children[1].textContent = place.activity;
    card.hidden = false;
    const light = host.stageMotionTier() !== "auto", rise = light ? 180 : 320;
    card.animate([{ opacity: 0 }, { opacity: 1 }], { duration: rise, fill: "both", easing: "ease-out" });
    timers.push(setTimeout(commit, rise), setTimeout(() => {
      const out = card.animate([{ opacity: 1 }, { opacity: 0 }], { duration: light ? 180 : 460, fill: "both", easing: "ease-in" });
      out.finished.then(() => { card.hidden = true; }, () => {});
    }, rise + (light ? 420 : 900)));
  }
  function move(place, label) {
    const done = () => { label(); shown = place; void paint(place.key); };
    const moved = seen && visible && shown.location && place.location && place.location !== shown.location && !document.hidden && host.stageMotionTier() !== "off";
    if (place.location) seen = true;
    if (!moved) { finish(); if (place.key !== shown.key || place.location !== shown.location || !sequence) done(); else label(); return; }
    if (!speaking()) { finish(); return play(place, done); }
    // She finishes her sentence before anybody walks anywhere.
    clear();
    pending = done;
    const since = performance.now(), wait = () => {
      if (pending !== done) return;
      if (busy() && performance.now() - since < 12000) return void timers.push(setTimeout(wait, 150));
      timers.push(setTimeout(() => { if (pending === done) { pending = null; if (visible && !document.hidden) play(place, done); else done(); } }, 650));
    };
    wait();
  }

  // ---------- 对白框 ----------
  const narration = $("stage-narration"), more = $("stage-action-more");
  function syncDirection() {
    if (!narration.textContent || !narration.clientHeight) { more.hidden = true; return; }
    // Test at the full width, so the button never keeps itself visible.
    if (!more.hidden && narration.scrollHeight <= narration.clientHeight + 1) more.hidden = true;
    more.hidden = narration.scrollHeight <= narration.clientHeight + 1;
  }
  new MutationObserver(() => { narration.scrollTop = 0; syncDirection(); })
    .observe(narration, { childList: true, characterData: true, subtree: true });
  new ResizeObserver(syncDirection).observe(narration);
  more.addEventListener("click", event => {
    event.stopPropagation();
    const text = narration.textContent;
    if (text) sheet({ title: "动作与神态", note: $("stage-speaker").textContent,
      body: [h("p.stage-action-copy", {}, text)] });
  });
  syncDirection();
  const advance = h("span.stage-advance", { "aria-hidden": "true" }, icon("down"));
  const skip = h("button", { type: "button", dataset: { stageQuick: "skip" }, hidden: true, title: "显示当前台词并停止语音", onclick: event => { event.stopPropagation(); if (logic.reading.preferences().skipEnabled) host.finishReceivedPresentation(); } }, icon("skip", true), h("span", {}, "跳过"));
  const back = h("button", { type: "button", dataset: { stageQuick: "backlog" }, title: "回看对话", onclick: event => { event.stopPropagation(); host.openDrawer("transcript-panel"); } }, icon("hist"), h("span", {}, "回看"));
  // Her voice face to face: on unless the visitor turned it off here.
  const hear = window.projectSnowVoice && h("button", { type: "button", dataset: { stageQuick: "voice" }, title: "关掉她的声音", hidden: true, "aria-pressed": "true", onclick: event => { event.stopPropagation(); window.projectSnowVoice.toggleStage(); } }, icon("sound"), h("span", {}, "声音"));
  if (hear) $("stage-speaker").after(h("span.speaking-now", { hidden: true }, h("i"), h("i"), h("i"), "AI 语音"));
  const syncSkip = () => { skip.hidden = !logic.reading.preferences().skipEnabled; };
  host.on("skip-setting", syncSkip);
  syncSkip();
  // The tools share the line with her name, so a short reply needs no second row.
  $("stage-activities").after(h("nav.stage-quick-menu", { id: "stage-quick-menu", "aria-label": "对白" }, hear, skip, back));
  dialogue.append(advance);
  // The box grows with the line. Whatever stands on top of it follows this height.
  new ResizeObserver(([entry]) => $("talk").style.setProperty("--dialogue-height",
    `${Math.round(entry.borderBoxSize?.[0]?.blockSize ?? entry.target.offsetHeight)}px`)).observe(dialogue);
  window.projectSnowVoice?.paintStage();
  installSnowPager({ logic, stage: { setPager: pager => { logic.reading.setPager(pager); if (pager) host.renderStage(); } } }, { icon: name => icon(PAGER_ICONS[name] || name, name === "play") });

  return {
    move, finish,
    playing: () => !card.hidden, waiting: () => Boolean(pending),
    show(on) { visible = on; if (!on) finish(); else if (!sequence) move({ key: host.state.scene?.visual_key || "generic", location: "", activity: "" }, () => {}); },
    /** `next`: a tap on the box lets the next person speak. */
    controls({ skippable, next = false }) { dialogue.classList.toggle("can-advance", next); syncSkip(); skip.disabled = !skippable; },
    setPeriod(next) {
      period = next;
      $("stage-time").textContent = ` · ${host.periodNames[next]}`;
      if (shown.key) void paint(shown.key);
    },
    setMotion(level) { world?.setMotion(level); },
  };
}
