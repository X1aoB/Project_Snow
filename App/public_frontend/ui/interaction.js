// Keep the pressed surface and moving selection independent of routing and
// keyboard focus. All enhancement is optional. A real button commits a choice.
const fewer = () => document.hidden || document.documentElement.dataset.motionLevel === "off" ||
  matchMedia("(prefers-reduced-motion: reduce)").matches;
const light = () => document.documentElement.dataset.motionLevel === "light";
const sliding = new WeakMap();

export function slideSelection(group, from, to) {
  const running = sliding.get(group);
  running?.cancel();
  if (!from || !to || from === to || !group.isConnected || fewer() || !to.animate) return;
  const a = from.getBoundingClientRect(), b = to.getBoundingClientRect();
  if (!a.width || !b.width || !b.height) return;
  const dx = a.left + a.width / 2 - b.left - b.width / 2;
  const dy = a.top + a.height / 2 - b.top - b.height / 2;
  const scale = a.width / b.width;
  const stretch = Math.min(.35, Math.abs(dx) / b.width * .16);
  const soft = light() || Math.abs(dy) >= b.height;
  // Only animate the pill under the new label. The label does not move or stretch.
  const frames = soft ? [{opacity:.5}, {opacity:1}] : [
    { transform:`translate(${dx}px,${dy}px) scaleX(${scale})`, offset:0 },
    { transform:`translate(${dx * .55}px,${dy * .55}px) scale(${(1 + scale) / 2 + stretch},.93)`, offset:.24 },
    { transform:`translate(${Math.sign(dx) * -2}px,0) scale(.97,1.045)`, offset:.72 },
    { transform:"none", offset:1 },
  ];
  try {
    const animation = to.animate(frames, { pseudoElement:"::before", duration:soft ? 115 : 335, easing:"cubic-bezier(.22,.65,.29,1)" });
    sliding.set(group, animation);
    animation.onfinish = animation.oncancel = () => { if (sliding.get(group) === animation) sliding.delete(group); };
  } catch { /* Older engines keep the static CSS selection. */ }
}

export function installDock(nav) {
  if (!nav) return;
  let pointer = null, swallowed = null;
  const buttons = [...nav.querySelectorAll("[data-tab]")];
  const clamp = x => Math.max(0, Math.min(buttons.length - 1, x));
  function reset() {
    pointer = null;
    delete nav.dataset.dragging;
    nav.style.removeProperty("--finger");
    for (const button of buttons) delete button.dataset.touching;
  }
  nav.addEventListener("pointerdown", event => {
    if (!event.isPrimary || event.button !== 0 || fewer() || light()) return;
    const active = event.target.closest("[data-tab]");
    if (!active || buttons.length < 2 || !active.offsetWidth) return;
    const cell = buttons[0].getBoundingClientRect();
    pointer = {id:event.pointerId, x:event.clientX, y:event.clientY, left:cell.left, width:cell.width, drag:false};
    swallowed = null;
  }, { passive:true });
  nav.addEventListener("pointermove", event => {
    if (!pointer || event.pointerId !== pointer.id) return;
    const x = Math.abs(event.clientX - pointer.x), y = Math.abs(event.clientY - pointer.y);
    if (!pointer.drag && y > 7 && y > x) return reset();
    if (!pointer.drag && x < 7) return;
    if (!pointer.drag) {
      pointer.drag = true;
      nav.dataset.dragging = "true";
      try { nav.setPointerCapture(event.pointerId); } catch { return reset(); }
    }
    const at = clamp((event.clientX - pointer.left) / pointer.width - .5);
    nav.style.setProperty("--finger", String(at));
    buttons.forEach((button,i) => { button.dataset.touching = String(Math.round(at) === i); });
  }, { passive:true });
  nav.addEventListener("pointerup", event => {
    if (event.pointerId !== pointer?.id) return;
    const {drag, left, width} = pointer, rect = nav.getBoundingClientRect();
    reset();
    if (!drag) return;
    swallowed = {id:event.pointerId, time:performance.now()};
    // Dragging away cancels. The chosen button follows its normal navigation path.
    if (event.clientY < rect.top - 20 || event.clientY > rect.bottom + 20 ||
        event.clientX < rect.left - 20 || event.clientX > rect.right + 20) return;
    const index = clamp(Math.floor((event.clientX - left) / width));
    if (!buttons[index].hasAttribute("aria-current")) buttons[index].click();
  });
  nav.addEventListener("click", event => {
    if (event.isTrusted && event.detail && swallowed && performance.now()-swallowed.time < 500 &&
        (event.pointerId === undefined || event.pointerId === swallowed.id)) {
      event.stopImmediatePropagation();
      event.preventDefault();
      swallowed = null;
    }
  }, true);
  for (const type of ["pointercancel", "lostpointercapture", "pointerleave"]) nav.addEventListener(type, event => {
    if (event.pointerId === pointer?.id && (type !== "pointerleave" || !pointer.drag)) reset();
  });
  window.addEventListener("blur", reset);
  window.addEventListener("resize", reset, { passive:true });
  document.addEventListener("visibilitychange", reset);
}

// A short highlight at the exact contact point. No frame loop or global move listener.
// A browser may resize the layout, or just the visual area. Keep the actor's
// drawing surface at its pre-keyboard size and move only the editor and text.
// Do not treat a pinch zoom, a rotation or a browser toolbar as a keyboard.
export function installChatViewport(shell) {
  const vv = window.visualViewport;
  let saved = null, frame = 0, release = 0;
  const input = () => document.activeElement?.closest(".composer textarea");
  function clear() {
    saved = null;
    if (frame) cancelAnimationFrame(frame);
    frame = 0;
    delete shell.dataset.keyboard;
    delete shell.dataset.tightStage;
    delete shell.dataset.shortStage;
    for (const name of ["visible-height", "visible-top", "actor-height", "seats-height", "seats-top", "editor-lines"])
      shell.style.removeProperty("--" + name);
  }
  function capture() {
    if (!input() || shell.dataset.view !== "chat" || innerWidth > 1100) return;
    clearTimeout(release);
    if (saved && Math.abs(saved.width - innerWidth) < 16) return;
    const layer = shell.querySelector(".gathering-actors");
    saved = { width: innerWidth, height: innerHeight,
      stage: shell.querySelector(".scene-stage")?.offsetHeight || innerHeight,
      seats: layer?.offsetHeight, top: layer?.offsetTop };
  }
  function paint() {
    frame = 0;
    if (!saved) return;
    if (shell.dataset.view !== "chat" || Math.abs(saved.width - innerWidth) >= 16) { clear(); return; }
    if (vv && Math.abs(vv.scale - 1) > .05) return;
    // The Android host supplies only the area still overlaid after a window
    // resize. visualViewport may already exclude the exact same keyboard.
    const covered = document.documentElement.dataset.snowPhone === "android" ?
      Math.max(0, parseFloat(getComputedStyle(document.documentElement).getPropertyValue("--phone-ime")) || 0) : 0;
    const height = Math.round(Math.min(Math.max(1, innerHeight - covered), vv?.height || innerHeight));
    if (saved.height - height < 80) {
      delete shell.dataset.keyboard;
      delete shell.dataset.tightStage;
      delete shell.dataset.shortStage;
      if (!input()) clear();
      return;
    }
    shell.dataset.keyboard = "open";
    const set = (key, value) => shell.style.setProperty("--" + key, value + "px");
    set("visible-height", height);
    const face = shell.dataset.channel === "in_person";
    // The native CSS variable can be an unresolved max(env(...), ...).
    // Measure the resolved inset from the HUD, including when it is hidden.
    const hud = face && shell.querySelector(".scene-hud");
    const inset = hud ? parseFloat(getComputedStyle(hud).top) - 3 : 0;
    const room = height - shell.querySelector(".banners").offsetHeight - Math.max(0, inset || 0, parseFloat(getComputedStyle(shell).getPropertyValue("--safe-t")) || 0);
    const gathering = shell.dataset.surface === "in_person:gathering";
    // The extra audience/gesture row must never cover the speech or paging controls.
    const gesture = input()?.form?.querySelector(".action-composer:not([hidden])");
    if (face && room < (gesture ? 560 : gathering ? 470 : 420)) shell.dataset.tightStage = "true";
    else delete shell.dataset.tightStage;
    shell.toggleAttribute("data-short-stage", face && room < 310);
    const lines = face && room < 290 ? 1 : Math.max(1, Math.min(4, Math.floor((height - 70) / 110)));
    shell.style.setProperty("--editor-lines", String(lines));
    set("visible-top", Math.max(0, Math.round(vv?.offsetTop || 0)));
    set("actor-height", saved.stage);
    const field = input();
    if (field && field.selectionStart === field.value.length && field.scrollHeight > field.clientHeight) {
      field.scrollTop = field.scrollHeight;
    }
    if (saved.seats) { set("seats-height", saved.seats); set("seats-top", saved.top); }
  }
  const schedule = () => { if (saved && !frame) frame = requestAnimationFrame(paint); };
  shell.addEventListener("focusin", event => {
    if (event.target.closest(".composer")) {
      const tip = document.querySelector("#toast[data-until-compose]");
      if (tip) tip.hidden = true;
    }
    capture(); schedule();
  });
  shell.addEventListener("focusout", () => {
    clearTimeout(release);
    // Retain the framing for the close animation and when moving between speech and action.
    release = setTimeout(() => { if (!input()) clear(); }, 420);
  });
  // Some mobile browsers suspend animation frames during IME transitions.
  // Resize must move the editor before the next keystroke can scroll the page.
  function resize() {
    if (!saved) return;
    if (frame) cancelAnimationFrame(frame);
    paint();
  }
  window.addEventListener("resize", resize, { passive: true });
  vv?.addEventListener("resize", resize, { passive: true });
  vv?.addEventListener("scroll", schedule, { passive: true });
  window.addEventListener("pageshow", schedule);
  return clear;
}

export function installPressLight() {
  const selector = ".btn,.ib,.pill,.tile,.access-point,.spot,.chip,.outfit,.cbtn,.csend,.glass-action";
  const pulses = new WeakMap();
  document.addEventListener("pointerdown", event => {
    if (event.button !== 0 || !event.isPrimary || fewer() || light()) return;
    const button = event.target.closest?.(selector);
    if (!button || button.disabled || !button.animate || button.closest("[inert]")) return;
    const box = button.getBoundingClientRect();
    if (!box.width || !box.height) return;
    button.style.setProperty("--glint-x", `${Math.round(event.clientX - box.left)}px`);
    button.style.setProperty("--glint-y", `${Math.round(event.clientY - box.top)}px`);
    pulses.get(button)?.cancel();
    button.classList.add("pressed-light");
    try {
      const motion = button.animate([{opacity:.12}, {opacity:1, offset:.18}, {opacity:0}],
        {pseudoElement:"::after", duration:410, easing:"ease-out"});
      pulses.set(button,motion);
      motion.onfinish = motion.oncancel = () => {
        if (pulses.get(button) !== motion) return;
        pulses.delete(button);
        button.classList.remove("pressed-light");
        button.style.removeProperty("--glint-x");
        button.style.removeProperty("--glint-y");
      };
    } catch { button.classList.remove("pressed-light"); }
  }, {passive:true, capture:true});
}
