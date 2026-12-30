// 通讯器用 @ 和引用，小聚只在现场选人，不显示地点。
import { h, icon, sheet, toast } from "/ui/dom.js";
import { inlineMentions, mentionAt, EVERYONE, groupTags, expandEveryone } from "/modules/group-history.mjs";

const LIMIT = 2000, phone = matchMedia("(max-width: 820px)"), blank = () => ({ text: "", action: "", mentions: [], quote: null, quoteMention: "", sticker: null });

export function mountGroupComposer(ui, { feature, nameOf, send, save, edited, photoScope }) {
  let image = null, loadingImage = false, closed = false;
  async function attachImage() {
    if (closed || loadingImage || image || !ui.state.config?.image_input?.enabled) return;
    loadingImage = true;
    try {
      const { photoComposer } = await ui.photoTools();
      if (closed) return;
      image = photoComposer(ui, { form, input, scope: photoScope, group: true, changed: refresh });
      refresh();
    } catch { if (!closed) toast("图片工具未加载。可以继续发文字，重进对话后再试。"); }
    finally { loadingImage = false; }
  }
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
  const audienceButton = h("button.cbtn.wide.audience-button", { type: "button", hidden: true,
    title: "按顺序选择在场的人", "aria-label": "对她说", "aria-haspopup": "dialog", onclick: () => chooseAudience() }, "对她说");
  let audience = null;
  const stickerButton = h("button.cbtn", { "aria-label": "表情", title: "表情", "aria-haspopup": "dialog", onclick: () => void pickSticker() }, icon("smile"));
  let voiceRequested = false;
  const voiceButton = h("button.cbtn.wide.group-voice", { type: "button", "aria-label": "本轮用语音回复",
    title: "本轮有音色的成员回语音，其余成员发文字", "aria-pressed": "false", hidden: true,
    onclick: () => { voiceRequested = !voiceRequested; refresh(); input.focus(); } }, icon("sound"), h("span", {}, "语音回复"));
  const actionButton = h("button.cbtn", { "aria-label": "动作或神态", title: "动作或神态", "aria-expanded": "false", onclick: () => showAction(!actionOpen) }, icon("act"));
  const goOn = h("button.cbtn.wide", { "aria-label": "让她们接着聊", onclick: () => void send([], {}, "continue") }, h("span.wide-only", {}, "让她们"), "接着聊");
  const submit = h("button.csend", { type: "submit", "aria-label": "发送" }, icon("send"), h("span", {}, "发送")), count = h("span.input-count", { hidden: true });
  const form = h("form.composer.group-composer", { autocomplete: "off" }, actionField, chips, popup, h("div.composer-row", {}, atButton, audienceButton, stickerButton, voiceButton, actionButton, input, goOn, submit), count);

  // Turning the phone changes how many lines a draft needs. Height alone must not loop.
  let fittedWidth = 0;
  const widths = new ResizeObserver(([entry]) => {
    const width = entry.borderBoxSize?.[0]?.inlineSize ?? entry.contentRect.width;
    if (!width || width === fittedWidth) return;
    fittedWidth = width;
    // In the next frame: a new height inside this callback makes the other observers start over.
    requestAnimationFrame(() => { if (!closed) fit(); });
  });
  widths.observe(input);

  // ---------- 草稿 ----------
  function keep() {
    if (group) edited(group.groupId, channel);
    syncMentions();
    draft.text = input.value;
    draft.action = action.value;
    clearTimeout(timer);
    const owner = group, where = channel, copy = structuredClone(draft);
    timer = setTimeout(() => { timer = 0; if (owner) save(owner.groupId, where, copy); }, 400);
  }
  function flush() {
    clearTimeout(timer);
    timer = 0;
    if (group) save(group.groupId, channel, structuredClone(draft));
  }
  function fit() {
    for (const field of [input, action]) {
      if (!field.getClientRects().length) continue;
      const limit = parseFloat(getComputedStyle(field).maxHeight);
      if (field.value && field.offsetHeight >= limit && field.scrollHeight > field.clientHeight) continue;
      const top = field.scrollTop;
      field.style.height = "auto";
      if (field.value && field.scrollHeight) {
        const style = getComputedStyle(field);
        const borders = parseFloat(style.borderTopWidth) + parseFloat(style.borderBottomWidth);
        field.style.height = `${field.scrollHeight + borders}px`;
      }
      field.scrollTop = field.selectionStart === field.value.length ? field.scrollHeight : top;
    }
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
    audienceButton.classList.toggle("chosen", gathering() && draft.mentions.length > 0);
    audienceButton.title = gathering() && draft.mentions.length ?
      "对" + draft.mentions.map(nameOf).join("、") + "说" : "按顺序选择在场的人";
  }
  function chooseAudience() {
    if (!group || !gathering() || audience) return;
    const owner = group.groupId, people = [...scope], picked = [...draft.mentions];
    const grid = h("div.audience-choice", { role: "group", "aria-label": "在场的人" });
    const note = h("p.note", { role: "status" });
    function refreshChoice() {
      [...grid.children].forEach((button, index) => {
        const order = picked.indexOf(people[index]);
        button.setAttribute("aria-pressed", String(order >= 0));
        button.querySelector("small").textContent = order < 0 ? "" : String(order + 1);
        button.disabled = order < 0 && picked.length >= 3;
      });
      note.textContent = picked.length ? "先听" + picked.map(nameOf).join("、") + "说。" : "没有指定，大家都可以接话。";
    }
    for (const id of people) {
      const button = h("button", { type:"button", "aria-label": nameOf(id), onclick: () => {
        if (picked.includes(id)) picked.splice(picked.indexOf(id), 1); else if (picked.length < 3) picked.push(id);
        refreshChoice();
      } }, h("span", {}, nameOf(id)), h("small", { "aria-hidden":"true" }));
      const face = document.createElement("template");
      face.innerHTML = ui.avatarMarkup(ui.characterById(id), { className: "xs" });
      button.prepend(face.content);
      grid.append(button);
    }
    ui.bindAvatarImages(grid);
    refreshChoice();
    audience = sheet({ title:"对她说", note:"大家都能听见。最多选 3 位，按点选顺序先说。也可以在台词里直接叫名字。", body:[grid, note],
      onclose: () => { audience = null; }, foot: [
        h("button.btn", { onclick: () => { picked.length = 0; refreshChoice(); } }, "对大家说"),
        h("button.btn.primary", { onclick: () => {
          audience?.close();
          if (group?.groupId !== owner || !gathering() || scope.join() !== people.join()) return;
          draft.mentions = picked;
          draft.quoteMention = "";
          paintChips(); keep(); refresh(); input.focus();
        } }, "选好了")
      ] });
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
    if (gathering()) {
      if (draft.mentions.includes(id)) draft.mentions = draft.mentions.filter(item => item !== id);
      else if (draft.mentions.length < 3) draft.mentions.push(id);
      else return toast("这轮已选 3 位。点「对她说」可以换人。");
      draft.quoteMention = "";
      hide(); paintChips(); keep(); refresh(); input.focus();
      return;
    }
    const limit = feature("mentions") ? scope.length : 1;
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
    if (gathering()) return hide();
    range = mentionAt(input.value, input.selectionStart);
    options = range ? scope.filter(id => !draft.mentions.includes(id) && [nameOf(id), ...(ui.characterById(id)?.search_tokens || [])].some(text => text.includes(range.query.toLowerCase()))) : [];
    if (range && inline() && feature("mentions") && !everyone() && "所有人".includes(range.query)) options.push(EVERYONE);
    if (!options.length) return hide();
    at = 0;
    // Preserving mouse focus on pointerdown also cancels a touch tap in WebKit.
    popup.replaceChildren(...options.map((id, index) => {
      if (id === EVERYONE) return h("button", { role: "option", id: `group-mention-${index}`, tabIndex: -1,
        onmousedown: event => event.preventDefault(), onclick: () => mention(id) }, icon("users"), h("b", {}, "所有人"),
        h("small", {}, scope.length > 3 ? "本轮最多 3 位回复" : "请大家一起聊"));
      const item = h("button", { role: "option", id: `group-mention-${index}`, tabIndex: -1, onmousedown: event => event.preventDefault(), onclick: () => mention(id) }, h("b", {}, nameOf(id)), h("small", {}, ui.presenceOf(id).location ? `在${ui.presenceOf(id).location}` : ""));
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
    const raw = input.value.trim(), done = action.value.trim();
    // A pasted address is ordinary speech here. Keep e-mail addresses intact.
    const said = gathering() ? raw.replace(/(^|[\s，。！？、,!?])[@＠]+(?=\S|$)/gu, "$1").trim() : raw;
    return gathering() ? [done && { type: "action", text: done }, said && { type: "speech", text: said }].filter(Boolean) : [said && { type: "message", text: said }, draft.sticker].filter(Boolean);
  };
  form.onsubmit = event => {
    event.preventDefault();
    const content = blocks();
    if (image?.busy()) return;
    const attachment = image?.present() ? image : null;
    if (attachment && !content.length) content.push({type:gathering()?"speech":"message",text:"[图片]"});
    if (!configured()) return void ui.openConnect();
    if (submit.disabled || !content.length) return;
    const voice = window.projectSnowVoice;
    const asked = voiceRequested || voice?.asks(input.value);
    const voiceMembers = !gathering() && asked ? scope.filter(id => voice?.offered(id)) : [];
    void send(content, { fromComposer: true, attachment, mentions: draft.mentions, quote: draft.quote, everyone: everyone(), voiceMembers }, "user");
  };
  function refresh() {
    const busy = state.locked || ui.busy();
    atButton.hidden = gathering();
    audienceButton.hidden = !gathering();
    voiceButton.hidden = gathering() || !scope.some(id => window.projectSnowVoice?.offered(id));
    if (voiceButton.hidden) voiceRequested = false;
    voiceButton.disabled = busy;
    voiceButton.setAttribute("aria-pressed", String(voiceRequested));
    stickerButton.hidden = gathering() || !feature("stickers");
    actionButton.hidden = !gathering();
    // Leave the full line to a draft on phones. Continue is available again
    // as soon as both speech and action are empty.
    goOn.hidden = !gathering() || !feature("continue_chat") || phone.matches && Boolean(input.value || action.value || image?.present());
    goOn.disabled = stickerButton.disabled = busy;
    // Measure once the buttons are settled: they decide how wide the field is.
    fit();
    const interrupt = state.interruptible && configured();
    submit.setAttribute("aria-label", interrupt ? "插话" : "发送");
    submit.title = interrupt ? "停止当前一轮，接着发送这条消息" : "发送";
    submit.querySelector("span").textContent = interrupt ? "插话" : "发送";
    image?.update(busy && !interrupt || !group);
    submit.disabled = !!image?.busy() || busy && !interrupt || count.classList.contains("over") ||
      configured() && !blocks().length && !image?.present();
    input.placeholder = phone.matches ? "发点什么" : !configured() ? ui.missingLine() :
      gathering() ? "在小聚里说点什么……" : "发消息，输入 @ 找人";
  }

  return { form, refresh, mention, flush, stamp: () => JSON.stringify([group?.groupId,channel,draft,voiceRequested,image?.stamp()]),
    destroy() { closed = true; widths.disconnect(); image?.destroy(); },
    open(owner, where, members) {
      flush();
      void attachImage();
      const saved = owner.drafts?.[where];
      audience?.close();
      group = owner;
      channel = where;
      if (gathering()) {
        input.removeAttribute("aria-autocomplete");
        input.removeAttribute("aria-controls");
      } else {
        input.setAttribute("aria-autocomplete", "list");
        input.setAttribute("aria-controls", "group-mentions");
      }
      scope = members;
      voiceRequested = false;
      draft = { ...blank(), ...(saved && typeof saved === "object" ? structuredClone(saved) : {}) };
      draft.mentions = [...new Set((draft.mentions || []).filter(id => scope.includes(id)))].slice(0, gathering() ? 3 : scope.length);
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
    flushPending() { if (timer) flush(); },
    reset() { image?.reset(); clearTimeout(timer); timer = 0; voiceRequested = false; draft = blank(); input.value = action.value = ""; actionOpen = false; actionField.hidden = true; hide(); paintChips(); refresh(); },
    close() { image?.reset(); audience?.close(); hide(); if (group) flush(); group = null; },
    dirty: () => Boolean(group && (document.activeElement === input || document.activeElement === action || image?.present() || input.value.trim() || action.value.trim())) };
}
