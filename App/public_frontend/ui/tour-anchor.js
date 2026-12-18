// A transparent native dialog confines focus. The highlight is a hole in the
// scrim around the actual control, never a duplicate of its label or image.
import { h, icon } from "/ui/dom.js";

const clamp = (n, low, high) => Math.max(low, Math.min(high, n));
const px = n => n + "px";
const visible = node => node && !node.disabled && node.getAttribute("aria-disabled") !== "true" &&
  node.getClientRects().length && getComputedStyle(node).visibility === "visible";

function viewport(layer) {
  const v = window.visualViewport, style = getComputedStyle(layer);
  return {
    left: (v?.offsetLeft || 0) + parseFloat(style.paddingLeft),
    top: (v?.offsetTop || 0) + parseFloat(style.paddingTop),
    right: (v ? v.offsetLeft + v.width : innerWidth) - parseFloat(style.paddingRight),
    bottom: (v ? v.offsetTop + v.height : innerHeight) - parseFloat(style.paddingBottom)
  };
}

// Scroll only the list/cover holding the control. A docked tab must never
// obscure the target. Restore the visitor's original scroll offsets on close.
function reveal(target, area, initial, offsets) {
  const scroller = target.closest(".home,.rows");
  if (!scroller) return;
  if (!offsets.has(scroller)) offsets.set(scroller, scroller.scrollTop);
  const rect = target.getBoundingClientRect(), box = scroller.getBoundingClientRect();
  const dock = document.querySelector(".tabs");
  const top = Math.max(area.top, box.top + 6);
  const bottom = Math.min(area.bottom, box.bottom - 6, visible(dock) ? dock.getBoundingClientRect().top - 8 : Infinity);
  const preferred = initial && area.right - area.left < 760 ? top + 24 : rect.top;
  const delta = rect.top - clamp(preferred, top, bottom - rect.height);
  if (Math.abs(delta) > 1) scroller.scrollTop += delta;
}

function position(target, area, ring, bubble, arrow) {
  const rect = target.getBoundingClientRect(), gap = 22;
  const cx = (rect.left + rect.right) / 2, cy = (rect.top + rect.bottom) / 2;
  Object.assign(ring.style, { left: px(rect.left - 4), top: px(rect.top - 4),
    width: px(rect.width + 8), height: px(rect.height + 8) });
  const rooms = { right: area.right - rect.right, left: rect.left - area.left,
    above: rect.top - area.top, below: area.bottom - rect.bottom };
  const side = Math.max(rooms.left, rooms.right) >= 286 + gap
    ? rooms.left > rooms.right ? "left" : "right"
    : rooms.above > rooms.below ? "above" : "below";
  const horizontal = side === "left" || side === "right";
  const width = Math.min(350, horizontal ? rooms[side] - gap : area.right - area.left);
  const space = horizontal ? area.bottom - area.top : rooms[side] - gap;
  Object.assign(bubble.style, { width: px(width), maxHeight: px(space) });
  const height = bubble.getBoundingClientRect().height;
  const left = horizontal ? side === "right" ? rect.right + gap : rect.left - gap - width
    : clamp(cx - width / 2, area.left, area.right - width);
  const top = horizontal ? clamp(cy - height / 2, area.top, area.bottom - height)
    : side === "below" ? rect.bottom + gap : rect.top - gap - height;
  Object.assign(bubble.style, { left: px(left), top: px(top) });
  const x = horizontal ? rect[side] : clamp(cx, left + 16, left + width - 16);
  const y = horizontal ? clamp(cy, top + 16, top + height - 16) : side === "below" ? rect.bottom : rect.top;
  arrow.dataset.tipX = String(x);
  arrow.dataset.tipY = String(y);
  Object.assign(arrow.style, { left: px(x), top: px(y - 1), width: px(gap + 1),
    transform: "rotate(" + ({ left: 180, right: 0, above: -90, below: 90 })[side] + "deg)" });
}

export function guide(pages, start, remember, onclose) {
  let index = Number.isInteger(start) && start >= 0 && start < pages.length ? start : 0;
  let target, described, frame = 0, initial = true;
  const offsets = new Map(), events = new AbortController();
  const stop = () => layer.close();
  const finish = () => { remember("done"); stop(); };
  const ring = h("div.tour-ring", { "aria-hidden": "true" });
  const arrow = h("span.tour-arrow", { "aria-hidden": "true" });
  const progress = h("small");
  const title = h("h2", { id: "xiaoji-tour-title" });
  const copy = h("p", { id: "xiaoji-tour-copy" });
  const skip = h("button.link", { onclick: finish }, "跳过教程");
  const back = h("button.btn", { onclick: () => change(-1) }, "上一步");
  const next = h("button.btn.primary", { autofocus: true, onclick: () => index === pages.length - 1 ? finish() : change(1) });
  const bubble = h("div.tour-bubble", {},
    h("div.tour-step", { "aria-live": "polite", "aria-atomic": "true" },
      h("header", {}, h("img", { src: "/shared/brand/xiaoji-icon-64.png", width: 36, height: 36, alt: "" }),
        h("div", {}, progress, title),
        h("button.ib", { "aria-label": "关闭", onclick: stop }, icon("x"))),
      copy),
    h("footer", {}, skip, back, next));
  const layer = h("dialog.xiaoji-tour", { "aria-labelledby": title.id, "aria-describedby": copy.id }, ring, arrow, bubble);
  function release() {
    if (!target) return;
    target.removeAttribute("data-tour-active");
    if (described === null) target.removeAttribute("aria-describedby");
    else target.setAttribute("aria-describedby", described);
    resize.unobserve(target);
    target = null;
  }
  function layout() {
    frame = 0;
    if (!layer.open) return;
    const page = pages[index], node = page.targets.map(selector => document.querySelector(selector)).find(visible);
    if (!node) { stop(); return; }
    if (node !== target) {
      release();
      target = node;
      described = target.getAttribute("aria-describedby");
      target.setAttribute("aria-describedby", [described, copy.id].filter(Boolean).join(" "));
      target.dataset.tourActive = String(index + 1);
      resize.observe(target);
      initial = true;
      copy.textContent = page.copy(target);
    }
    const area = viewport(layer);
    reveal(target, area, initial, offsets);
    position(target, area, ring, bubble, arrow);
    initial = false;
    layer.dataset.step = String(index + 1);
  }
  function schedule() {
    if (!frame && layer.open) frame = requestAnimationFrame(layout);
  }
  function change(direction) {
    release();
    index += direction;
    progress.textContent = "小吉教程 · " + (index + 1) + " / " + pages.length;
    title.textContent = pages[index].title;
    back.hidden = !index;
    next.textContent = index === pages.length - 1 ? "知道了" : "下一步";
    bubble.scrollTop = 0;
    if (frame) cancelAnimationFrame(frame);
    layout();
    if (layer.open) {
      next.focus({ preventScroll: true });
      remember(String(index + 1));
    }
  }
  const resize = new ResizeObserver(schedule);
  const changes = new MutationObserver(schedule);
  for (const id of ["home-surface", "contact-panel", "chat-app"]) {
    changes.observe(document.getElementById(id), { subtree: id !== "chat-app", childList: true,
      attributes: true, attributeFilter: ["hidden", "disabled", "aria-disabled", "class"] });
  }
  for (const [surface, type] of [[window, "resize"], [window, "scroll"], [window, "animationend"],
    [window.visualViewport, "resize"], [window.visualViewport, "scroll"]])
    surface?.addEventListener(type, schedule, { signal: events.signal, capture: true, passive: true });
  layer.addEventListener("close", () => {
    events.abort();
    cancelAnimationFrame(frame);
    changes.disconnect();
    release();
    resize.disconnect();
    layer.remove();
    for (const [element, scrollTop] of offsets) element.scrollTop = scrollTop;
    onclose();
  }, { once: true });
  document.body.append(layer);
  layer.showModal();
  resize.observe(bubble);
  change(0);
  return stop;
}
