(() => {
  "use strict";
  const one = selector => document.querySelector(selector);
  const html = document.documentElement;
  const home = one("#home");
  const native = location.hostname === "appassets.androidplatform.net";
  // Only the new, isolated GET-only viewer can route the extended inventory.
  // The capability does not grant access. The host authenticates each resource.
  const nativeStage = location.origin === "https://appassets.androidplatform.net" &&
    location.pathname === "/official/" && !location.search &&
    /(?:^|\s)XiaojiOfficialStage\/1$/.test(navigator.userAgent);
  const official = location.origin === "https://snow.xiaob.dev";
  const loopback = ["http:", "https:"].includes(location.protocol) &&
    (["localhost", "127.0.0.1"].includes(location.hostname) ||
    (location.port && location.hostname === 'snow-preview-' + location.port + '.localhost'));
  const motion = one("#motion-toggle");
  const reduce = matchMedia("(prefers-reduced-motion: reduce)");
  let paused = false;
  let stageOnly = false;
  let stageUnavailable = !loopback && !official && !nativeStage;
  let stageRequested = false;
  function stageAllowed() {
    return !stageUnavailable && (reduce.matches ? stageOnly : !paused);
  }
  function staticStage() {
    stageUnavailable = true;
    stageOnly = false;
    updateMotion();
  }
  async function loadStage() {
    if (stageRequested || !stageAllowed()) return;
    stageRequested = true;
    try {
      // A checkout without the private artwork stays on its approved still.
      if (loopback) {
        const result = await fetch("./stage.js", {
          method: "HEAD", credentials: "same-origin", mode: "same-origin",
          cache: "no-store", redirect: "error", referrerPolicy: "no-referrer"
        });
        // Drain the empty HEAD response before requesting the same URL as a script.
        await result.arrayBuffer();
        if (result.status !== 200 || result.headers.get("X-Snow-Stage") === "static") return staticStage();
      }
      if (!stageAllowed()) {
        stageRequested = false;
        return;
      }
      const css = document.createElement("link");
      css.rel = "stylesheet";
      css.href = "./stage.css";
      css.addEventListener("error", staticStage, { once: true });
      css.addEventListener("load", () => {
        if (!stageAllowed()) {
          stageRequested = false;
          css.remove();
          return;
        }
        const script = document.createElement("script");
        script.src = "./stage.js";
        script.addEventListener("error", staticStage, { once: true });
        document.head.append(script);
      }, { once: true });
      document.head.append(css);
    } catch {
      // No resource or access retry. Navigation and the static preview remain usable.
      staticStage();
    }
  }

  function updateMotion() {
    const on = !paused && !reduce.matches;
    const stage = stageAllowed();
    html.classList.toggle("moving", on);
    html.toggleAttribute("data-stage-motion", stage);
    if (reduce.matches && stageUnavailable) motion.setAttribute("aria-disabled", "true");
    else motion.removeAttribute("aria-disabled");
    if (!reduce.matches) motion.title = on ? "暂停动效" : "开启动效";
    else if (stageUnavailable) motion.title = "当前仅支持静态角色预览";
    else motion.title = stage ? "暂停本页角色演出" : "仅播放本页角色演出";
    motion.setAttribute("aria-label", motion.title);
    motion.setAttribute("aria-pressed", String(on || stage));
    if (!on) delete home.dataset.light;
    if (stage) void loadStage();
    document.dispatchEvent(new CustomEvent("official:motion", { detail: { enabled: on, stage } }));
  }
  document.addEventListener("official:stage-unavailable", staticStage, { once: true });
  motion.addEventListener("click", () => {
    if (reduce.matches) {
      if (stageUnavailable) return;
      stageOnly = !stageOnly;
      if (!stageOnly) paused = true;
    } else paused = !paused;
    updateMotion();
  });
  // A gesture can opt into this performance, never the site's ambient effects.
  // Revoke that choice on a preference change and before a bfcache restore.
  reduce.addEventListener?.("change", () => {
    stageOnly = false;
    updateMotion();
  });
  window.addEventListener("pagehide", () => {
    if (!stageOnly) return;
    stageOnly = false;
    updateMotion();
  });
  motion.hidden = false;
  updateMotion();

  if ("IntersectionObserver" in window) {
    new IntersectionObserver(([entry]) => {
      home.classList.toggle("out-of-view", !entry.isIntersecting);
    }).observe(home);
  }
  home.addEventListener("pointermove", event => {
    if (event.pointerType !== "mouse" || paused || reduce.matches) return;
    const unit = event.clientX / window.innerWidth;
    const side = unit < .38 ? "left" : unit > .62 ? "right" : "middle";
    if (side !== home.dataset.light) home.dataset.light = side;
  }, { passive: true });
  home.addEventListener("pointerleave", () => { delete home.dataset.light; });

  // The isolated Android page never fetches film assets. Only a marked host
  // can hand a trusted tap on this exact URL to the system browser.
  const filmURL = "https://snow.xiaob.dev/official/#trailer";
  const filmLink = nativeStage && /(?:^|\s)XiaojiOfficialFilm\/1 XiaojiOfficialStage\/1$/.test(navigator.userAgent);
  const filmSlot = one("#trailer-slot");
  if (filmLink || official) mountFilm();
  if (loopback) {
    fetch("./index.html", { method: "HEAD", redirect: "error", mode: "same-origin", cache: "no-store" })
      .then(response => {
        if (response.ok && response.headers.get("X-Snow-Film") === "ready") mountFilm();
      }).catch(() => {});
  }
  function mountFilm() {
    const trigger = document.createElement(filmLink ? "a" : "button");
    trigger.innerHTML = '<svg aria-hidden="true" viewBox="0 0 48 48"><circle cx="24" cy="24" r="22" fill="none" stroke="currentColor" stroke-width="1.5"/><path d="M19 14L34 24L19 34Z" fill="currentColor"/></svg>' +
      '<span><b>观看宣传片</b><small>2.0.0 正式发布 · 03:26</small></span>';
    if (filmLink) {
      trigger.href = filmURL;
      trigger.rel = "noreferrer";
      trigger.querySelector("b").textContent = "在浏览器观看";
      trigger.querySelector("small").textContent = "2.0.0 宣传片 · 03:26";
    } else {
      trigger.type = "button";
      trigger.setAttribute("aria-haspopup", "dialog");
      queueMicrotask(() => prepareFilm(trigger));
    }
    filmSlot.replaceChildren(trigger);
  }

  function prepareFilm(trigger) {
    const dialog = one("#film-player");
    const frame = dialog.querySelector(".film-frame");
    const close = dialog.querySelector(".film-bar button");
    const quality = dialog.querySelector("select");
    const notice = dialog.querySelector(".film-status");
    const retry = notice.querySelector("button");
    const bv = one('meta[name="film-bvid"]').content;
    if (/^BV[a-zA-Z0-9]{10}$/.test(bv)) {
      const link = document.createElement("a");
      link.textContent = "在 B 站观看";
      link.referrerPolicy = "no-referrer";
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.href = "https://www.bilibili.com/video/" + bv + "/";
      quality.before(link);
    }
    const network = navigator.connection;
    const lean = network?.saveData || /2g|3g/.test(network?.effectiveType) ||
      network?.downlink < 5 || matchMedia("(max-width: 900px), (pointer: coarse)").matches;
    quality.value = lean ? "720p" : "1080p";

    let player, position = 0;
    function release() {
      if (!player) return;
      const old = player;
      player = null;
      old.pause();
      old.removeAttribute("src");
      old.load();
      old.remove();
    }
    function select(play, restore) {
      const volume = player?.volume ?? 1;
      const muted = player?.muted ?? false;
      const rate = player?.playbackRate ?? 1;
      release();
      notice.hidden = true;
      const video = document.createElement("video");
      player = video;
      video.setAttribute("aria-label", "小吉终端 2.0.0 宣传片");
      video.controls = true;
      video.playsInline = true;
      video.preload = restore ? "metadata" : "none";
      video.poster = "./media/film/poster.webp";
      const resource = quality.value === "720p" ? "720p.mp4" : "1080p.mp4";
      video.src = "./media/film/" + resource;
      video.muted = muted;
      video.volume = volume;
      video.defaultPlaybackRate = video.playbackRate = rate;
      // Store the initial playback position before decode. Recheck after
      // metadata for WebKit versions that wait for a seekable range.
      if (restore && position > 0) {
        video.currentTime = position;
        video.addEventListener("loadedmetadata", () => {
          if (player === video && Math.abs(video.currentTime - position) > .08) video.currentTime = position;
        }, { once: true });
      }
      video.addEventListener("error", () => {
        if (player !== video || !dialog.open) return;
        if (video.currentTime) position = video.currentTime;
        notice.querySelector("span").textContent = "视频加载失败，请检查网络或切换清晰度。";
        notice.hidden = false;
      });
      frame.replaceChildren(video);
      // Use the click gesture immediately. Native controls remain available
      // when a browser blocks playback, including arrivals via #trailer.
      if (play) video.play().catch(() => {});
    }
    function openFilm(play) {
      if (dialog.open) return;
      dialog.showModal();
      notice.hidden = true;
      if (play) select(true, false);
      else {
        // A system-browser handoff has no media gesture. Render just the
        // cover until the viewer presses Play, even on preload-happy browsers.
        const cover = document.createElement("button");
        cover.type = "button";
        cover.className = "film-poster";
        cover.innerHTML = '<img src="./media/film/poster.webp" width="1280" height="720" alt="">' +
          '<span>播放宣传片 · 03:26</span>';
        cover.firstChild.addEventListener("error", () => { cover.firstChild.hidden = true; });
        cover.addEventListener("click", () => { select(true, false); player.focus(); });
        frame.replaceChildren(cover);
        cover.focus({ preventScroll: true });
      }
      document.dispatchEvent(new Event("official:dialog"));
    }
    function finish() {
      if (dialog.open) return;
      release();
      frame.replaceChildren();
      position = 0;
      if (location.hash === "#trailer") history.replaceState(history.state, "", location.pathname + location.search);
      trigger.focus({ preventScroll: true });
    }
    trigger.addEventListener("click", () => openFilm(true));
    close.addEventListener("click", () => dialog.close());
    dialog.addEventListener("click", e => { if (e.target === dialog) dialog.close(); });
    dialog.addEventListener("close", finish);
    quality.addEventListener("change", () => {
      if (!player) return;
      if (player.readyState && !player.seeking) position = player.ended ? 0 : player.currentTime;
      select(!player.paused || Boolean(player.error), true);
    });
    retry.addEventListener("click", () => { select(true, true); player.focus(); });
    document.addEventListener("visibilitychange", () => {
      if (document.hidden && !document.pictureInPictureElement) player?.pause();
    });
    window.addEventListener("pagehide", () => {
      if (dialog.open) { release(); dialog.close(); }
    });
    function followLink() {
      if (location.hash === "#trailer") openFilm(false);
      else if (dialog.open) dialog.close();
    }
    window.addEventListener("hashchange", followLink);
    followLink();
  }

  const nav = one("#site-nav");
  const menu = one("#nav-toggle");
  function expand(open) {
    nav.classList.toggle("open", open);
    menu.setAttribute("aria-expanded", String(open));
    menu.setAttribute("aria-label", open ? "收起导航" : "打开导航");
    if (open) nav.querySelector("a").focus({ preventScroll: true });
  }
  menu.hidden = false;
  menu.addEventListener("click", () => expand(!nav.classList.contains("open")));
  nav.addEventListener("click", event => {
    if (event.target.closest("a")) expand(false);
  });
  document.addEventListener("keydown", event => {
    if (event.key !== "Escape" || !nav.classList.contains("open")) return;
    expand(false);
    menu.focus();
  });
  for (const event of ["pointerdown", "focusin"]) {
    document.addEventListener(event, ({ target }) => {
      if (nav.classList.contains("open") && !nav.contains(target) && !menu.contains(target)) expand(false);
    });
  }

  const author = one("#jump-author");
  author.hidden = false;
  author.addEventListener("click", () => {
    expand(false);
    const heading = one("#author-title");
    heading.focus({ preventScroll: true });
    heading.scrollIntoView({ block: "center" });
  });
  one("#local-line-info").hidden = !(loopback || location.protocol === "file:");
  if (official) {
    one("#profile-note").textContent = "打开个人主页，或选中地址复制。";
    for (const profile of document.querySelectorAll("[data-profile]")) {
      const link = document.createElement("a");
      link.href = profile.querySelector("span").textContent;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.referrerPolicy = "no-referrer";
      link.append(...profile.childNodes);
      profile.replaceWith(link);
    }
  }
  if ("IntersectionObserver" in window) {
    const reveal = new IntersectionObserver(entries => {
      for (const entry of entries) {
        if (!entry.isIntersecting) continue;
        entry.target.classList.add("arrived");
        reveal.unobserve(entry.target);
      }
    }, { rootMargin: "0px 0px -6%" });
    for (const el of document.querySelectorAll(".entrance")) reveal.observe(el);
  }

  const gallery = one("#gallery");
  const catalogue = one("#gallery-slides").content;
  if (native && !nativeStage) catalogue.querySelectorAll("[data-extended]").forEach(el => el.remove());
  const slides = Array.from(catalogue.querySelectorAll("[data-slide]"));
  const viewer = one("#viewer");
  const open = one("#gallery-open");
  const feedback = one("#shot-feedback");
  const screen = one(".screen");
  const from = one(".flow-start");
  const example = one(".flow-image");
  let fade, startImage;

  // Small portrait screens keep the entire web capture and enlarge one
  // useful region of that very frame. No cloned URL or additional fetch.
  const detail = one(".shot-detail");
  const narrow = matchMedia("(max-width: 740px) and (max-aspect-ratio: 4/5)");
  const regions = {
    "web-home": ["生日祝福与见面入口", 510, 178, 470, 372],
    "web-face": ["偶遇中的手账入口", 1160, 1008, 408, 168],
    "web-gathering": ["选一位伙伴接话", 345, 1042, 496, 152],
    "web-map": ["查看在场伙伴", 1268, 309, 464, 490],
    "web-journal": ["重读相遇时的对话", 542, 428, 824, 511],
  };
  function focusDetail() {
    const region = regions[picture?.dataset.slide];
    detail.hidden = true;
    if (!narrow.matches || !region || gallery.dataset.imageState !== "ready" || gallery.dataset.flow) return;
    const [label, x, y, w, h] = region;
    const canvas = detail.querySelector("canvas");
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    canvas.width = w;
    canvas.height = h;
    ctx.drawImage(one("#shot"), x, y, w, h, 0, 0, w, h);
    detail.querySelector("span").textContent = label;
    detail.hidden = false;
  }
  narrow.addEventListener?.("change", focusDetail);

  // Carry the preceding, already validated frame into a two-step example.
  // No speculative request, no old preview if the next image is denied.
  function resetFlow() {
    from.hidden = true;
    example.replaceChildren();
    delete gallery.dataset.flow;
  }
  function pair() {
    if (!startImage) return;
    startImage.removeAttribute("id");
    startImage.className = "";
    startImage.alt = picture.dataset.before + "，" + startImage.alt;
    example.replaceChildren(startImage);
    startImage = null;
    from.hidden = false;
    gallery.dataset.flow = open.classList.contains("portrait") ? "phone" : "wide";
  }

  // The fade ends on the existing wall-clock boundary, including after
  // manual navigation. No animation callback owns the rotation timer.
  function dissolve() {
    fade?.cancel();
    if (!html.classList.contains("moving") || !screen.animate || !nextAt || document.hidden) return;
    const ms = nextAt - Date.now();
    if (ms < 420) return;
    const edge = Math.min(.32, 320 / ms);
    fade = screen.animate([{ opacity: 0 }, { opacity: 1, offset: edge },
      { opacity: 1, offset: 1 - edge }, { opacity: 0 }], { duration: ms });
  }
  document.addEventListener("official:motion", () => {
    if (gallery.dataset.imageState === "ready") dissolve();
    else fade?.cancel();
  });
  const largeFeedback = feedback.cloneNode(true);
  largeFeedback.id = "large-feedback";
  one(".large-frame").append(largeFeedback);
  const interval = 3000;
  const unavailable = new Set();
  let current = 0;
  let timer, nextAt = Date.now() + interval;
  let picture, pending, deadline;

  // A throttled timer may have missed many slots. Advance the clock once and
  // request only the final frame. A slow request keeps its own failure deadline.
  function elapsed(now) {
    if (!nextAt || now < nextAt) return 0;
    const steps = 1 + Math.floor((now - nextAt) / interval);
    nextAt += steps * interval;
    return steps;
  }
  function schedule() {
    clearTimeout(timer);
    // Hidden tabs keep their wall-clock position without fetching unseen images.
    if (!nextAt || pending || document.hidden) return;
    const steps = elapsed(Date.now());
    if (steps) {
      // After recovery on another slide, don't silently retry a denied URL.
      const playable = slides.filter(item => !unavailable.has(item));
      const next = playable[(playable.indexOf(picture) + steps) % playable.length];
      if (next !== picture) return show(slides.indexOf(next), true);
    }
    timer = setTimeout(schedule, nextAt - Date.now());
  }

  function imageState(state) {
    const failed = state === "error";
    const focused = document.activeElement === open;
    if (failed) {
      startImage = null;
      resetFlow();
      fade?.cancel();
      unavailable.add(picture);
      clearTimeout(timer);
      nextAt = 0;
    } else if (state === "ready") {
      unavailable.delete(picture);
      if (!nextAt) nextAt = Date.now() + interval;
    }
    gallery.dataset.rotation = nextAt ? "running" : "off";
    gallery.dataset.imageState = viewer.dataset.imageState = state;
    open.disabled = failed;
    focusDetail();
    for (const panel of [feedback, largeFeedback]) {
      panel.setAttribute("aria-live", failed ? "polite" : "off");
      panel.hidden = state === "ready";
      panel.querySelector("strong").textContent = failed ? "画面加载失败" : "正在加载画面…";
      panel.querySelector("[data-image-retry]").disabled = !failed;
    }
    if (focused && failed) feedback.querySelector("button").focus({ preventScroll: true });
    if (state === "ready") schedule();
  }
  function releaseImage(abort) {
    clearTimeout(deadline);
    deadline = undefined;
    if (!pending) return;
    pending.onload = pending.onerror = null;
    if (abort) pending.removeAttribute("src");
    pending = null;
  }
  function startDeadline(image) {
    deadline = setTimeout(() => {
      if (pending !== image) return;
      releaseImage(true);
      imageState("error");
    }, 12000);
  }
  function requestImage(id, url) {
    releaseImage(true);
    const previous = one("#" + id);
    // Each attempt owns a distinct node. A late load/error cannot resolve a
    // newer selection, including when a user returns to the very same URL.
    const image = url ? new Image() : previous;
    pending = image;
    if (url) {
      image.id = id;
      image.alt = picture.dataset.alt;
      previous.replaceWith(image);
    }
    startDeadline(image);
    const finish = event => {
      if (pending !== image) return;
      const portrait = picture.dataset.slide.startsWith("android-");
      const wrongImage = image.naturalWidth !== (portrait ? 780 : 1920) ||
        image.naturalHeight !== (portrait ? 1688 : 1200);
      const failed = event?.type === "error" || wrongImage;
      releaseImage(failed);
      if (failed) return imageState("error");
      if (id === "shot") {
        pair();
        if (!nextAt) nextAt = Date.now() + interval;
        dissolve();
        // Only populate the dialog after a successful preview, never in
        // parallel or following an access failure.
        if (viewer.open) return requestImage("large-shot", image.src);
      }
      imageState("ready");
    };
    image.onload = image.onerror = finish;
    imageState("loading");
    if (url) image.src = url;
    else if (image.complete) finish();
  }
  for (const panel of [feedback, largeFeedback]) {
    panel.querySelector("p").textContent = "网络连接可能中断，或图片暂时不可用。" +
      (native ? "请返回终端，重新打开官网。" : "请确认后重试。");
    const homeLink = panel.querySelector("a");
    if (native) homeLink.remove();
    else if (panel === largeFeedback) homeLink.addEventListener("click", () => viewer.close("home"));
    panel.querySelector("button").addEventListener("click", () => {
      if (pending || gallery.dataset.imageState !== "error") return;
      requestImage("shot", "./media/screens/" + picture.dataset.slide + ".webp");
      (viewer.open ? viewer.querySelector("[data-close]") : open).focus({ preventScroll: true });
    });
  }

  function sourceLabel(item) {
    return item.dataset.chapter + " · " + item.dataset.source;
  }
  function updateLarge() {
    const source = document.createElement("span");
    source.textContent = sourceLabel(picture);
    one("#large-label").replaceChildren(picture.textContent + "　", source);
  }
  function show(index, automatic = false) {
    // Manual navigation takes the current slot without moving the next deadline.
    if (!automatic) elapsed(Date.now());
    current = (index + slides.length) % slides.length;
    const item = slides[current];
    if (picture === item) return;
    const { slide, summary } = item.dataset;
    fade?.cancel();
    resetFlow();
    startImage = item.dataset.from && picture?.dataset.slide === item.dataset.from &&
      gallery.dataset.imageState === "ready" && !unavailable.has(picture) ? one("#shot") : null;
    const url = picture ? "./media/screens/" + slide + ".webp" : null;
    picture = item;
    gallery.dataset.current = slide;
    open.classList.toggle("portrait", slide.startsWith("android-"));
    one("#shot-title").textContent = item.textContent;
    one("#shot-source").textContent = sourceLabel(item);
    one("#shot-summary").textContent = summary;
    if (viewer.open) {
      one("#large-label").setAttribute("aria-live", automatic ? "off" : "polite");
      updateLarge();
    }
    requestImage("shot", url);
  }

  document.addEventListener("visibilitychange", () => {
    schedule();
    if (!document.hidden && gallery.dataset.imageState === "ready") dissolve();
  });
  window.addEventListener("pageshow", schedule);
  window.addEventListener("pagehide", () => clearTimeout(timer));

  open.addEventListener("click", () => {
    if (open.disabled || unavailable.has(picture)) return;
    if (typeof viewer.showModal !== "function") {
      if (!pending) location.assign(one("#shot").src);
      return;
    }
    viewer.returnValue = "";
    updateLarge();
    viewer.showModal();
    if (!pending) requestImage("large-shot", one("#shot").src);
  });
  viewer.querySelector("[data-close]").addEventListener("click", () => viewer.close());
  viewer.addEventListener("click", event => {
    if (event.target === viewer || event.target.classList.contains("preview")) viewer.close();
  });
  viewer.addEventListener("close", () => {
    if (viewer.open) return;
    if (pending?.id === "large-shot") {
      releaseImage(true);
      imageState("ready");
    }
    if (viewer.returnValue !== "home") {
      (open.disabled ? feedback.querySelector("button") : open).focus({ preventScroll: true });
    }
  });

  for (const el of [viewer, gallery]) {
    el.addEventListener("keydown", event => {
      if (event.altKey || event.metaKey || event.ctrlKey) return;
      if (!viewer.open && !event.target.closest("button")) return;
      let next;
      if (event.key === "ArrowLeft") next = current - 1;
      else if (event.key === "ArrowRight") next = current + 1;
      else if (event.key === "Home") next = 0;
      else if (event.key === "End") next = slides.length - 1;
      else return;
      event.preventDefault();
      show(next);
      // The focused retry control is hidden as soon as a new request starts.
      if (event.target.matches("[data-image-retry]") && !open.disabled) {
        (viewer.open ? viewer.querySelector("[data-close]") : open).focus({ preventScroll: true });
      }
    });
  }

  // Leave native scrolling and pinch zoom to the browser.
  for (const surface of [one(".shot-frame"), viewer.querySelector(".preview")]) {
    let start = null;
    surface.addEventListener("touchstart", event => {
      start = event.touches.length === 1 ? event.touches[0] : null;
    }, { passive: true });
    surface.addEventListener("touchcancel", () => { start = null; }, { passive: true });
    surface.addEventListener("touchend", event => {
      if (!start || event.touches.length) return;
      const end = event.changedTouches[0];
      const dx = end.clientX - start.clientX;
      const dy = end.clientY - start.clientY;
      start = null;
      if (Math.abs(dx) < 45 || Math.abs(dx) < Math.abs(dy) * 1.5) return;
      if (event.cancelable) event.preventDefault();
      show(current + (dx > 0 ? -1 : 1));
    }, { passive: false });
  }
  one("#shot").loading = "eager";
  show(0);
  html.classList.add("enhanced");
})();
