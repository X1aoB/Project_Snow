// 面对面长台词分页器（按需加载）。只负责排版和绘制：逐字节奏、翻页时机、自动计时和已读都在
// host.logic.reading（modules/snow-reading-logic.js）。说明见 docs/snow-adv-ui-notes.md「第二批界面」。
const SENTENCE_END = /[。！？!?…]/u;
const CLOSERS = /[」』”’）)】》〉"'\]]/u;
const SOFT_BREAK = /[，、；：,;:—～]/u;
const SPACE = /\s/u;
// 断点优先级：放得下的范围里，句末标点至少用到 60% 才在句末断；否则在逗号等处断（至少 45%）；
// 再不行退回到 30% 以上的句末；都没有就按字切。这样既尽量整句翻页，又不会出现只用了半框的页。
const BREAK_RULES = [[SENTENCE_END, 0.6], [SOFT_BREAK, 0.45], [SENTENCE_END, 0.3]];

function segments(text) {
  const Segmenter = globalThis.Intl?.Segmenter;
  const parts = typeof Segmenter === "function"
    ? [...new Segmenter(undefined, { granularity: "grapheme" }).segment(text)].map(row => row.segment) : Array.from(text);
  const ends = [];
  let offset = 0;
  for (const part of parts) { offset += part.length; ends.push(offset); }
  return { parts, ends };
}

// 纯函数：给定「放得下的最远位置」，挑一个更自然的断点。ends 是每个字素结束处的 UTF-16 偏移。
export function chooseBreak(parts, ends, first, last) {
  if (last >= parts.length - 1) return parts.length - 1;
  const span = last - first + 1;
  const after = index => {
    let end = index;
    while (end + 1 < parts.length && CLOSERS.test(parts[end + 1])) end += 1;
    return end;
  };
  for (const [test, fill] of BREAK_RULES) {
    const floor = first + Math.ceil(span * fill) - 1;
    for (let index = last; index >= floor; index -= 1) {
      if (!test.test(parts[index])) continue;
      const end = after(index);
      if (end <= last) return end;
    }
  }
  return last;
}

export function installSnowPager(host, { icon, onPage = () => {} }) {
  const $ = id => document.getElementById(id);
  const dialogue = $("stage-dialogue"), speech = $("stage-speech"), surface = $("in-person-surface");
  if (!dialogue || !speech || typeof host.stage?.setPager !== "function") return null;
  const copy = speech.parentElement;
  const advanceListeners = new Set(), autoListeners = new Set(), backListeners = new Set();
  let geometry = null, last = null, frame = 0, disposed = false, pageKey = "";

  surface?.setAttribute("data-snow-pager", "1");
  if (!dialogue.hasAttribute("tabindex")) dialogue.tabIndex = 0;
  const hint = Object.assign(document.createElement("span"), { id: "snow-pager-hint", className: "sr-only",
    textContent: "点对白框展开本页，再点继续。可用上一页、下一页或方向键翻页，不会打断台词。" });
  dialogue.setAttribute("aria-describedby", hint.id);
  // 翻页键单独一行，只在有第二页时出现；同一段台词的每一页一样高，所以按键不会跟着翻页移动。
  const meter = Object.assign(document.createElement("span"), { className: "snow-page-meter is-single" });
  const prev = Object.assign(document.createElement("button"), { type: "button", className: "snow-page-prev", title: "上一页（←）", disabled: true });
  prev.setAttribute("aria-label", "上一页");
  prev.append(icon("chevron-left"));
  prev.addEventListener("click", event => { event.stopPropagation(); back(); });
  const count = Object.assign(document.createElement("span"), { className: "snow-page-count" });
  count.setAttribute("role", "status");
  count.setAttribute("aria-atomic", "true");
  const next = Object.assign(document.createElement("button"), { type: "button", className: "snow-page-next", title: "下一页（→）", disabled: true });
  next.setAttribute("aria-label", "下一页");
  next.append(icon("chevron-left"));
  next.addEventListener("click", event => { event.stopPropagation(); advance(true); });
  meter.append(prev, count, next);
  // A page turn while composing must not blur the editor. Blur drops the
  // keyboard frame and repaginates the words between two taps. Keep the
  // native click and keyboard navigation, suppress only the focus transfer.
  meter.addEventListener("pointerdown", event => {
    if (event.isPrimary && event.button === 0 && event.target.closest("button") &&
        document.activeElement?.matches(".composer textarea")) event.preventDefault();
  });
  const progress = document.createElement("span");
  progress.className = "snow-auto-progress";
  progress.hidden = true;
  progress.setAttribute("aria-hidden", "true");
  progress.append(document.createElement("i"));
  // 看不见的尺子：高度就是一页最多能有多高（--speech-max），变了就重新分页。
  const capacity = Object.assign(document.createElement("i"), { className: "snow-capacity" });
  capacity.setAttribute("aria-hidden", "true");
  copy.append(meter, capacity);
  dialogue.append(hint, progress);

  const page = document.createElement("p");
  page.className = "snow-page";
  const words = document.createTextNode("");
  page.append(words);

  // ---------- 快捷菜单里的「自动」 ----------
  const autoButton = document.createElement("button");
  autoButton.type = "button";
  autoButton.dataset.stageQuick = "auto";
  autoButton.title = "自动翻页";
  autoButton.setAttribute("aria-label", "自动");
  autoButton.setAttribute("aria-pressed", String(host.logic.reading.autoEnabled()));
  const autoLabel = Object.assign(document.createElement("span"), { className: "stage-quick-label", textContent: "自动" });
  autoButton.append(icon("play"), autoLabel);
  autoButton.addEventListener("click", event => {
    event.stopPropagation();
    for (const listener of autoListeners) listener();
    autoButton.setAttribute("aria-pressed", String(host.logic.reading.autoEnabled()));
  });
  function mountAuto() {
    const menu = $("stage-quick-menu");
    if (menu && autoButton.parentElement !== menu) menu.prepend(autoButton);
  }
  mountAuto();

  // ---------- 排版测量 ----------
  function px(value) { return Number.parseFloat(value) || 0; }
  // The box hugs the words, so its present height says nothing about how much
  // would fit. Only the ruler does, and the width.
  const measureBox = () => ({ width: speech.offsetWidth, height: capacity.getBoundingClientRect().height });
  // Every page of one line uses the exact same text rectangle, including the
  // last page and manual rereading.
  function measurer(width, height, lineHeight) {
    const box = document.createElement("div");
    box.className = "stage-speech snow-paged snow-measure";
    // The real row has an id-specific line height when the IME is open.
    // A taller measuring row would make every single character a page.
    box.style.lineHeight = lineHeight;
    box.setAttribute("aria-hidden", "true");
    Object.assign(box.style, { position: "absolute", left: "0", top: "0", width: `${width}px`, height: "auto",
      boxSizing: "border-box", visibility: "hidden", pointerEvents: "none", overflow: "visible", contain: "layout style" });
    const p = document.createElement("p");
    p.className = "snow-page";
    p.style.height = `${height}px`;
    const node = document.createTextNode("");
    p.append(node);
    box.append(p);
    copy.append(box);
    return { fits: value => { node.data = value; return p.scrollHeight <= height + 0.5 && p.scrollWidth <= width + 1; },
      remove: () => box.remove() };
  }

  // 按「放得下」逐页切开 value；fitFor(第几页) 给出那一页用的测量器。
  function split(value, fitFor) {
    const { parts, ends } = segments(value), pages = [];
    let first = 0;
    while (first < parts.length) {
      const fit = fitFor(pages.length);
      const startOffset = first ? ends[first - 1] : 0;
      let low = first, high = parts.length - 1, best = first;
      if (fit(value.slice(startOffset, ends[high]))) best = high;
      else {
        while (low <= high) {
          const middle = (low + high) >> 1;
          if (fit(value.slice(startOffset, ends[middle]))) { best = middle; low = middle + 1; } else high = middle - 1;
        }
      }
      let end = chooseBreak(parts, ends, first, best);
      // 断点后面的空白和换行并进本页，下一页不以空行开头。
      while (end + 1 < parts.length && SPACE.test(parts[end + 1])) end += 1;
      pages.push({ start: startOffset, end: ends[end] });
      first = end + 1;
    }
    return pages;
  }
  function paginate(text) {
    const value = String(text || "");
    if (!value) return [{ start: 0, end: 0 }];
    speech.classList.add("snow-paged");
    geometry = measureBox();
    const lineHeight = getComputedStyle(speech).lineHeight, line = px(lineHeight) || 32;
    if (geometry.width < 60 || geometry.height + 0.5 < line) {
      geometry.pending = true;
      return [{ start: 0, end: value.length }];
    }
    const pagesOf = rows => {
      const tool = measurer(geometry.width, rows * line, lineHeight);
      try { return split(value, () => tool.fits); } finally { tool.remove(); }
    };
    let rows = Math.max(1, Math.floor((geometry.height + 0.5) / line)), pages = pagesOf(rows);
    // Two even pages read better than a full one and a single leftover word,
    // and the lower box shows more of her.
    while (pages.length > 1 && rows > 2) {
      const lower = pagesOf(rows - 1);
      if (lower.length > pages.length) break;
      pages = lower;
      rows -= 1;
    }
    speech.style.setProperty("--page-rows", rows);
    return pages;
  }

  // ---------- 绘制 ----------
  // 「已读」只标这段台词这次出现之前就读过的页。logic 在一页显示完就记已读，
  // 若照搬 state.read，第一次读的每一页读完也会写「已读」。freshFrom 是这次出现时第一处未读的位置。
  let readText = null, freshFrom = Infinity;
  function render(state) {
    if (disposed) return;
    const current = state.pages[state.index];
    const revealing = state.revealedEnd < current.end;
    if (state.key !== readText) { readText = state.key; freshFrom = Infinity; }
    if (!state.read) freshFrom = Math.min(freshFrom, current.start);
    const readBefore = state.read && current.end <= freshFrom;
    last = { ...state, current };
    mountAuto();
    if (speech.firstElementChild !== page || speech.childNodes.length !== 1) speech.replaceChildren(page);
    speech.classList.add("snow-paged");
    speech.classList.remove("is-typing");
    speech.classList.toggle("is-revealing", revealing);
    speech.dataset.page = state.waitingForSound ? "" : state.text.slice(current.start, current.end).trimEnd();
    page.classList.toggle("is-revealing", revealing);
    speech.setAttribute("aria-busy", String(revealing));
    words.data = state.waitingForSound ? "正在准备声音…" : state.text.slice(current.start, state.revealedEnd);
    const multi = state.pages.length > 1;
    meter.classList.toggle("is-single", !multi);
    dialogue.classList.toggle("has-pages", multi);
    const position = `${state.index + 1} / ${state.pages.length}`;
    const label = multi ? `第 ${state.index + 1} 页，共 ${state.pages.length} 页${readBefore ? "，已读" : ""}` : "";
    if (count.textContent !== (multi ? position : "")) count.textContent = multi ? position : "";
    count.setAttribute("aria-label", label);
    meter.classList.toggle("read-before", Boolean(readBefore));
    prev.disabled = state.index === 0;
    next.disabled = state.index === state.pages.length - 1;
    autoButton.setAttribute("aria-pressed", String(state.auto));
    const showProgress = state.auto && !state.browsing && !revealing && state.index < state.pages.length - 1;
    progress.hidden = !showProgress;
    progress.style.setProperty("--snow-auto", String(showProgress ? Math.max(0, Math.min(1, state.autoProgress || 0)) : 0));
    const key = `${state.key || ""}:${current.start}:${current.end}`;
    if (key !== pageKey) { pageKey = key; onPage(currentPage()); }
  }
  // 当前页在原文中的位置（canonical 文字的 UTF-16 偏移），给收藏「当前这一页」用。
  function currentPage() {
    if (!last || last.current.lead || speech.firstElementChild !== page) return null;
    return { text: last.text, start: last.current.start, end: last.current.end, index: last.index, count: last.pages.length };
  }
  // 宿主改走旧呈现（打字提示、场景占位、没有 pager 的回复）时，收起分页专用的状态。
  function reset() {
    last = null;
    speech.classList.remove("snow-paged");
    delete speech.dataset.page;
    dialogue.classList.remove("has-pages");
    meter.classList.add("is-single"); count.textContent = ""; prev.disabled = next.disabled = true;
    meter.classList.remove("read-before");
    count.removeAttribute("aria-label");
    progress.hidden = true;
    if (pageKey) { pageKey = ""; onPage(null); }
  }
  const speechObserver = new MutationObserver(() => { if (speech.firstElementChild !== page) reset(); });
  speechObserver.observe(speech, { childList: true });

  // ---------- 翻页输入 ----------
  function advance(nextPage = false) { for (const listener of advanceListeners) listener(nextPage); }
  function back() { for (const listener of backListeners) listener(); }
  function onClick(event) {
    if (event.target.closest("button, a, input, textarea, select, details, summary, label, .snow-pop, .stage-direction, .snow-page-meter, .stage-quick-menu")) return;
    const selection = getSelection?.();
    if (selection && !selection.isCollapsed && dialogue.contains(selection.anchorNode) && String(selection).trim()) return;
    advance();
  }
  function onKey(event) {
    if (event.target !== dialogue || event.altKey || event.ctrlKey || event.metaKey) return;
    if (["ArrowLeft", "PageUp"].includes(event.key)) { event.preventDefault(); back(); return; }
    if (!["Enter", " ", "ArrowRight", "PageDown"].includes(event.key)) return;
    event.preventDefault();
    advance(event.key === "ArrowRight" || event.key === "PageDown");
  }
  // The page keys need no press on the words first. They also work from an empty message box, where the focus stays after sending.
  function onAnyKey(event) {
    const field = document.activeElement, free = !field || field === document.body, shell = $("chat-app");
    if (event.defaultPrevented || event.isComposing || event.altKey || event.ctrlKey || event.metaKey || dialogue.dataset.play ||
      shell.dataset.channel !== "in_person" || shell.classList.contains("ui-hidden") || document.querySelector("dialog[open], .menu")) return;
    if (!free && (field.value || !field.closest("#talk"))) return;
    if (!/^(Arrow(Left|Right)|Page(Up|Down))$/.test(event.key) && !(free && /^(Enter| )$/.test(event.key))) return;
    event.preventDefault();
    dialogue.dispatchEvent(new KeyboardEvent("keydown", { key: event.key }));
  }
  dialogue.addEventListener("click", onClick);
  dialogue.addEventListener("keydown", onKey);
  window.addEventListener("keydown", onAnyKey);

  // ---------- 尺寸或字体变化后重新分页 ----------
  let size = "";
  function reflowSoon() {
    if (frame || disposed) return;
    frame = requestAnimationFrame(() => { frame = 0; if (last || geometry?.pending) host.logic.reading.reflow(); });
  }
  // Her words resize the row all the time. Only a new width, line height or
  // ruler (text size, keyboard, rotation) can change where a page ends.
  const resizeObserver = new ResizeObserver(() => {
    const next = `${speech.clientWidth}x${Math.round(capacity.getBoundingClientRect().height)}:${getComputedStyle(speech).lineHeight}`;
    if (next === size) return;
    size = next;
    reflowSoon();
  });
  resizeObserver.observe(speech);
  resizeObserver.observe(capacity);
  const fonts = document.fonts;
  fonts?.addEventListener?.("loadingdone", reflowSoon);
  fonts?.ready?.then(reflowSoon).catch(() => {});

  const pager = {
    paginate,
    render,
    onAdvance(listener) { advanceListeners.add(listener); return () => advanceListeners.delete(listener); },
    onToggleAuto(listener) { autoListeners.add(listener); return () => autoListeners.delete(listener); },
    onBack(listener) { backListeners.add(listener); return () => backListeners.delete(listener); },
  };
  host.stage.setPager(pager);
  return {
    currentPage,
    dispose() {
      disposed = true;
      host.stage.setPager(null);
      speechObserver.disconnect(); resizeObserver.disconnect();
      fonts?.removeEventListener?.("loadingdone", reflowSoon);
      dialogue.removeEventListener("click", onClick);
      dialogue.removeEventListener("keydown", onKey);
      window.removeEventListener("keydown", onAnyKey);
      cancelAnimationFrame(frame);
      reset();
      autoButton.remove(); meter.remove(); capacity.remove(); progress.remove(); hint.remove();
      surface?.removeAttribute("data-snow-pager");
    },
  };
}
