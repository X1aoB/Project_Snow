// 群聊和小聚的输入栏：@ 人、引用、表情、动作。外观和单聊的输入栏一样。
import { h, icon } from "/ui/dom.js";
import { inlineMentions, mentionAt, EVERYONE, groupTags, expandEveryone } from "/modules/group-history.mjs";

const LIMIT = 2000, phone = matchMedia("(max-width: 820px)"), blank = () => ({ text: "", action: "", mentions: [], quote: null, quoteMention: "", sticker: null });

export function mountGroupComposer(ui, { feature, nameOf, send, save }) {
  let group = null, channel = "text", scope = [], draft = blank(), state = { locked: true, ready: true }, range = null, options = [], at = 0, timer = 0, actionOpen = false;
  const gathering = () => channel === "in_person", configured = () => state.ready;
  const inline = () => !gathering() && Boolean(ui.hasActivities?.());
  const tags = () => inline() && feature("mentions") ? groupTags(input.value, scope, nameOf) : inlineMentions(input.value, scope, nameOf);
  const everyone = () => inline() && tags().some(tag => tag.id === EVERYONE);
  function syncMentions() {
    if (!inline()) return;
    const written = tags();
    if (written.some(tag => tag.id === draft.quoteMention)) draft.quoteMention = "";
    const ids = expandEveryone(written, scope, draft.quoteMention)
      .slice(0,feature("mentions") ? scope.length : 1);
    const all = written.some(tag => tag.id === EVERYONE);
    if (ids.join() !== draft.mentions.join() || all !== chips.hasAttribute("data-everyone")) {
      draft.mentions = ids;
      paintChips();
    }
  }

  const input = h("textarea", { rows: 1, maxLength: 4000, "aria-label": "输入消息", "aria-autocomplete": "list", "aria-controls": "group-mentions" });
  const action = h("textarea", { rows: 1, maxLength: 1200, placeholder: "比如：把甜点推到大家中间", id: "group-action" });
  const actionField = h("div.action-composer", { hidden: true }, h("label", { for: "group-action" }, "你的动作或神态"), h("button.ib.plain", { "aria-label": "收起动作", onclick: () => showAction(false) }, icon("x")), action);
  const chips = h("div.draft-chips", { hidden: true }), popup = h("div.mentions", { id: "group-mentions", role: "listbox", "aria-label": "想找谁", hidden: true });
  const atButton = h("button.cbtn", { "aria-label": "@ 一位成员", title: "@ 一位成员", onclick: () => insertAt() }, icon("at"));
  const stickerButton = h("button.cbtn", { "aria-label": "表情", title: "表情", "aria-haspopup": "dialog", onclick: () => void pickSticker() }, icon("smile"));
  let voiceRequested = false;
  const voiceButton = h("button.cbtn.wide.group-voice", { type: "button", "aria-label": "本轮用语音回复",
    title: "本轮有音色的成员回语音，其余成员发文字", "aria-pressed": "false", hidden: true,
    onclick: () => { voiceRequested = !voiceRequested; refresh(); input.focus(); } }, icon("sound"), h("span", {}, "语音回复"));
  const actionButton = h("button.cbtn", { "aria-label": "动作或神态", title: "动作或神态", "aria-expanded": "false", onclick: () => showAction(!actionOpen) }, icon("act"));
  const goOn = h("button.cbtn.wide", { "aria-label": "让她们接着聊", onclick: () => void send([], {}, "continue") }, h("span.wide-only", {}, "让她们"), "接着聊");
  const submit = h("button.csend", { type: "submit" }, icon("send"), h("span", {}, "发送")), count = h("span.input-count", { hidden: true });
  const form = h("form.composer.group-composer", { autocomplete: "off" }, actionField, chips, popup, h("div.composer-row", {}, atButton, stickerButton, voiceButton, actionButton, input, goOn, submit), count);

  // ---------- 草稿 ----------
  function keep() {
    syncMentions();
    draft.text = input.value;
    draft.action = action.value;
    clearTimeout(timer);
    const owner = group, where = channel, copy = structuredClone(draft);
    timer = setTimeout(() => { if (owner) save(owner.groupId, where, copy); }, 400);
  }
  function flush() {
    clearTimeout(timer);
    if (group) save(group.groupId, channel, structuredClone(draft));
  }
  function fit() {
    for (const field of [input, action]) { field.style.height = "auto"; if (field.value && field.scrollHeight) field.style.height = `${field.scrollHeight + 3}px`; }
    const length = input.value.trim().length + action.value.trim().length;
    count.hidden = length < LIMIT - 200;
    count.textContent = `${length} / ${LIMIT}`;
    count.classList.toggle("over", length > LIMIT);
  }
  function dropQuote() {
    if (draft.quoteMention) draft.mentions = draft.mentions.filter(id => id !== draft.quoteMention);
    draft.quoteMention = "";
    draft.quote = null;
  }
  function paintChips() {
    const chip = (label, name, remove) => h("button.chip.on", { "aria-label": `去掉${name}`, onclick: () => { remove(); paintChips(); keep(); refresh(); input.focus(); } }, h("span", {}, label), icon("x"));
    const all = everyone();
    chips.toggleAttribute("data-everyone", all);
    const broadcast = chip("@所有人" + (scope.length > 3 ? " · 本轮最多 3 位回复" : ""), "所有人", () => {
      for (const tag of tags().reverse()) if (tag.id === EVERYONE) input.setRangeText("", tag.start, tag.end, "preserve");
    });
    chips.replaceChildren(...(all ? [broadcast] : draft.mentions.map(id => chip(gathering() ? `对${nameOf(id)}说` : `@${nameOf(id)}`, nameOf(id), () => { if (draft.quoteMention === id) draft.quoteMention = ""; draft.mentions = draft.mentions.filter(item => item !== id); if (inline()) for (const tag of inlineMentions(input.value, [id], nameOf).reverse()) {
        input.setRangeText("", tag.start, tag.end, "preserve");
      } }))),
      ...(draft.quote ? [chip(`引用 ${draft.quote.character_id ? nameOf(draft.quote.character_id) : "我"}：${draft.quote.text}`, "引用", dropQuote)] : []),
      ...(draft.sticker ? [chip(`表情：${draft.sticker.caption || "已选好"}`, "表情", () => { draft.sticker = null; })] : []));
    chips.hidden = !chips.childElementCount;
  }
  function showAction(open) {
    actionOpen = open && gathering();
    actionField.hidden = !actionOpen;
    actionButton.setAttribute("aria-expanded", String(actionOpen));
    (actionOpen ? action : input).focus({ preventScroll: true });
    fit();
  }
  async function pickSticker() {
    const owner = group?.groupId;
    const { openStickers } = await import("/ui/stickers.js");
    if (!owner || owner !== group?.groupId || gathering()) return;
    await openStickers(ui, stickerButton, { members: scope, onPick: sticker => {
      if (owner !== group?.groupId || gathering()) return;
      draft.sticker = { type: "sticker", asset_id: sticker.asset_id, caption: sticker.caption || "表情" }; paintChips(); keep(); refresh(); input.focus(); } });
  }

  // ---------- @ ----------
  function hide() { popup.hidden = true; input.removeAttribute("aria-activedescendant"); options = []; range = null; }
  function mention(id) {
    const all = id === EVERYONE && inline() && feature("mentions");
    if (!all && !scope.includes(id)) return;
    const limit = gathering() ? 3 : feature("mentions") ? scope.length : 1;
    if (id === draft.quoteMention) draft.quoteMention = "";
    if (!all) draft.mentions = [...draft.mentions.filter(item => item !== id), id].slice(-limit);
    if (inline()) {
      const start = range?.start ?? input.selectionStart;
      const lead = start && !/[\s，。？！、]/.test(input.value[start-1]) ? " " : "";
      input.setRangeText(lead+"@"+(all ? "所有人" : nameOf(id))+" ", start, range?.end ?? input.selectionEnd, "end");
    } else if (range) input.setRangeText("", range.start, range.end, "end");
    hide();
    paintChips();
    keep();
    refresh();
    input.focus();
  }
  function mark() {
    [...popup.children].forEach((item, index) => item.setAttribute("aria-selected", String(index === at)));
    const item = popup.children[at];
    if (item) { input.setAttribute("aria-activedescendant", item.id); item.scrollIntoView({ block: "nearest" }); }
  }
  function suggest() {
    range = mentionAt(input.value, input.selectionStart);
    options = range ? scope.filter(id => !draft.mentions.includes(id) && [nameOf(id), ...(ui.characterById(id)?.search_tokens || [])].some(text => text.includes(range.query.toLowerCase()))) : [];
    if (range && inline() && feature("mentions") && !everyone() && "所有人".includes(range.query)) options.push(EVERYONE);
    if (!options.length) return hide();
    at = 0;
    popup.replaceChildren(...options.map((id, index) => {
      if (id === EVERYONE) return h("button", { role: "option", id: `group-mention-${index}`, tabIndex: -1,
        onpointerdown: event => event.preventDefault(), onclick: () => mention(id) }, icon("users"), h("b", {}, "所有人"),
        h("small", {}, scope.length > 3 ? "本轮最多 3 位回复" : "请大家一起聊"));
      const item = h("button", { role: "option", id: `group-mention-${index}`, tabIndex: -1, onpointerdown: event => event.preventDefault(), onclick: () => mention(id) }, h("b", {}, nameOf(id)), h("small", {}, ui.presenceOf(id).location ? `在${ui.presenceOf(id).location}` : ""));
      const face = document.createElement("template");
      face.innerHTML = ui.avatarMarkup(ui.characterById(id), { className: "xs" });
      item.prepend(face.content);
      return item;
    }));
    ui.bindAvatarImages(popup);
    popup.hidden = false;
    mark();
  }
  function insertAt() {
    const before = input.value.slice(0, input.selectionStart);
    input.focus();
    input.setRangeText(/\w$/.test(before) ? " @" : "@", input.selectionStart, input.selectionEnd, "end");
    keep();
    refresh();
    suggest();
  }

  // ---------- 打字和发送 ----------
  input.addEventListener("input", event => { keep(); refresh(); if (!event.isComposing) suggest(); });
  input.addEventListener("compositionend", suggest);
  input.addEventListener("blur", hide);
  action.addEventListener("input", () => { keep(); refresh(); });
  input.addEventListener("keydown", event => {
    if (event.isComposing || event.keyCode === 229) return;
    if (!popup.hidden) {
      const step = { ArrowDown: 1, ArrowUp: -1 }[event.key];
      if (step) { event.preventDefault(); at = (at + step + options.length) % options.length; return mark(); }
      if (event.key === "Tab" && event.shiftKey) return hide();
      if (event.key === "Enter" || event.key === "Tab") { event.preventDefault(); return mention(options[at]); }
      if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); return hide(); }
    }
    if (event.key === "Backspace" && !input.value && draft.mentions.length) { if (draft.mentions.pop() === draft.quoteMention) draft.quoteMention = ""; paintChips(); keep(); }
    if (event.key === "Enter" && !event.shiftKey && !phone.matches) { event.preventDefault(); form.requestSubmit(); }
  });
  const blocks = () => {
    const said = input.value.trim(), done = action.value.trim();
    return gathering() ? [done && { type: "action", text: done }, said && { type: "speech", text: said }].filter(Boolean) : [said && { type: "message", text: said }, draft.sticker].filter(Boolean);
  };
  form.onsubmit = event => {
    event.preventDefault();
    const content = blocks();
    if (!configured()) return void ui.openConnect();
    if (submit.disabled || !content.length) return;
    const voice = window.projectSnowVoice;
    const asked = voiceRequested || voice?.asks(input.value);
    const voiceMembers = !gathering() && asked ? scope.filter(id => voice?.offered(id)) : [];
    void send(content, { mentions: draft.mentions, quote: draft.quote, everyone: everyone(), voiceMembers }, "user");
  };
  function refresh() {
    fit();
    const busy = state.locked || ui.busy();
    atButton.hidden = gathering();
    voiceButton.hidden = gathering() || !scope.some(id => window.projectSnowVoice?.offered(id));
    if (voiceButton.hidden) voiceRequested = false;
    voiceButton.disabled = busy;
    voiceButton.setAttribute("aria-pressed", String(voiceRequested));
    stickerButton.hidden = gathering() || !feature("stickers");
    actionButton.hidden = !gathering();
    goOn.hidden = !gathering() || !feature("continue_chat");
    goOn.disabled = stickerButton.disabled = busy;
    const interrupt = state.interruptible && configured();
    submit.title = interrupt ? "停止当前一轮，接着发送这条消息" : "发送";
    submit.querySelector("span").textContent = interrupt ? "插话" : "发送";
    submit.disabled = busy && !interrupt || count.classList.contains("over") || configured() && !blocks().length;
    input.placeholder = !configured() ? ui.missingLine() : gathering() ? phone.matches ? "说点什么" : "在小聚里说点什么……" : "发消息，输入 @ 找人";
  }

  return { form, refresh, mention, flush, stamp: () => JSON.stringify([group?.groupId,channel,draft,voiceRequested]),
    open(owner, where, members, saved) {
      if (group) flush();
      group = owner;
      channel = where;
      scope = members;
      voiceRequested = false;
      draft = { ...blank(), ...(saved && typeof saved === "object" ? structuredClone(saved) : {}) };
      draft.mentions = (draft.mentions || []).filter(id => scope.includes(id));
      if (draft.quote?.character_id && !scope.includes(draft.quote.character_id)) dropQuote();
      if (draft.quoteMention !== draft.quote?.character_id || !draft.mentions.includes(draft.quoteMention)) draft.quoteMention = "";
      input.value = draft.text || "";
      if (inline()) {
        const written = new Set(inlineMentions(input.value, scope, nameOf).map(item => item.id));
        const old = draft.mentions.filter(id => id !== draft.quoteMention && !written.has(id));
        if (!everyone() && old.length) input.value = old.map(id=>"@"+nameOf(id)+" ").join("") + input.value;
        syncMentions();
      }
      action.value = draft.action || "";
      actionOpen = Boolean(draft.action) && gathering();
      actionField.hidden = !actionOpen;
      hide();
      paintChips();
      refresh();
      if (!phone.matches) input.focus({ preventScroll: true });
    },
    patch(change) {
      if ("quote" in change) {
        dropQuote();
        const id = change.quote?.character_id, limit = gathering() ? 3 : feature("mentions") ? scope.length : 1;
        if (id && !scope.includes(id)) return;
        if (id && !draft.mentions.includes(id) && draft.mentions.length < limit) {
          draft.quoteMention = id;
          draft.mentions.push(id);
        }
      }
      Object.assign(draft, change);
      hide(); paintChips(); keep(); refresh(); input.focus();
    },
    update(next) { state = next; refresh(); },
    /** The message has left; what was typed for it is gone with it. */
    reset() { clearTimeout(timer); voiceRequested = false; draft = blank(); input.value = action.value = ""; actionOpen = false; actionField.hidden = true; hide(); paintChips(); refresh(); },
    close() { if (group) flush(); group = null; },
    dirty: () => Boolean(group && (document.activeElement === input || document.activeElement === action || input.value.trim() || action.value.trim())) };
}
