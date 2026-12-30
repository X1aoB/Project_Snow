// 小聚：和单人面对面用同一个舞台、同一个对白框，只是站着好几个人。一次一位说话，点一下轮到下一位。
import { h, icon } from "/ui/dom.js";
import { face } from "/ui/parts.js";
import { createCharacterStage } from "/modules/character-stage/character-stage.mjs";
import { mountGatheringStage, beginGroupPresentation } from "/modules/group-stage.mjs";

const $ = id => document.getElementById(id);
const text = (blocks, type) => blocks.filter(block => block.type === type).map(block => block.text.trim()).filter(Boolean).join("\n");
let epoch = 0;

export async function mountGathering(context) {
  const { host, ui, gathering, nameOf, messages, recordOf } = context, controller = new AbortController(), { signal } = controller;
  const logic = await ui.logic(), dialogue = $("stage-dialogue"), speech = $("stage-speech"), narration = $("stage-narration"), plate = $("stage-speaker");
  const ownsStage = () => ui.groups()?.gathering === gathering;
  if (!ownsStage()) return null;
  const place = gathering.location || host.here() || "基地", queue = [];
  let playing = false, waiting = null, replaying = false, round = 0, currentRound = "", closed = false, endLine = null;

  // ---------- 人和背景 ----------
  const actors = h("div.gathering-actors", { "aria-hidden": "true" });
  $("scene-stage").append(actors);
  const view = mountGatheringStage(actors, { createCharacterStage, characters: host.characters().map(item => item.character_id), prepareStatic: host.prepareStatic, ...host.stageOptions(),
    nameOf, gathering, epoch: ++epoch, mobile: matchMedia("(max-width: 600px), (pointer: coarse)").matches });

  // ---------- 上方 ----------
  const faces = new Map(gathering.participants.map(id => [id, h("button", { disabled: gathering.replay, title: `对${nameOf(id)}说`, "aria-label": `对${nameOf(id)}说`, dataset: { snowCharacter: id }, onclick: () => context.address(id) }, face(ui, ui.characterById(id)))]));
  const endLabel = h("span.end-label", {}, "结束小聚");
  const hud = h("header.scene-hud.gathering-hud", {},
    h("div.hud-group", {}, h("button.pill.glass", { disabled: gathering.replay, onclick: () => void context.adjust(), title: "换地方或换人" }, icon("pin"), h("span", {}, place, h("span.wide-only", {}, " · 小聚"))), h("div.pill.glass.hud-faces", {}, [...faces.values()])),
    h("div.hud-group", {}, h("button.ib.glass.hud-hide", { "aria-label": "隐藏界面", title: "隐藏界面（H）", onclick: () => $("toggle-stage-ui").click() }, icon("hide")),
      h("button.pill.glass.hud-end", { onclick: () => context.end() }, icon("x"), endLabel)));
  $("in-person-surface").append(hud);
  ui.bindAvatarImages(hud);
  const meter = h("small.round-meter", {role:"status", "aria-live":"polite"}), status = h("div.round.in-scene", { role: "status", hidden: true });
  plate.after(meter);
  $("in-person-surface").append(status);

  // ---------- 一句一句说 ----------
  const shown = new Set();
  let endMessage = "";
  function showSpeaker(id, active = true) {
    plate.textContent = nameOf(id);
    dialogue.dataset.snowCharacter = id;
    for (const [person, button] of faces) button.classList.toggle("speaking", active && person === id);
  }
  function quiet(line) {
    logic.reading.cancel();
    speech.classList.remove("is-typing", "is-revealing", "snow-paged");
    speech.textContent = line;
  }
  function thinking() {
    quiet("");
    narration.textContent = "";
    speech.classList.add("is-typing");
    plate.textContent = "小聚";
    delete dialogue.dataset.snowCharacter;
    meter.textContent = round ? `第 ${round} 轮 · 等待发言` : "";
    speech.append(h("span.typing-dots", { "aria-hidden": "true" }, h("i"), h("i"), h("i")), h("span.sr-only", {}, "她们正在想怎么说"));
    for (const button of faces.values()) button.classList.remove("speaking");
  }
  /** Until the reader moves on. Hurrying only helps when somebody is already waiting to speak. */
  const stageVisible = () => !document.hidden && location.hash === "#chat" && !document.querySelector("dialog[open]");
  function next(length) {
    return new Promise(resolve => {
      let timer = 0;
      const done = () => { clearTimeout(timer); waiting = null; signal.removeEventListener("abort", done); resolve(); };
      // On its own the scene moves on once the line has been read, aloud too when somebody is listening.
      waiting = { done, arm() {
        clearTimeout(timer);
        if (stageVisible() && (replaying || logic.reading.autoEnabled())) timer = setTimeout(async () => {
          await window.projectSnowVoice?.finished();
          if (waiting?.done === done && stageVisible() && (replaying || logic.reading.autoEnabled())) done();
        }, logic.reading.autoDelayMs(length));
      } };
      controls();
      waiting.arm();
      signal.addEventListener("abort", done, { once: true });
    });
  }
  async function perform({ record, utterance, live, original = null }) {
    endLine?.();
    const { character_id: id, content_blocks: blocks } = utterance, said = text(blocks, "speech"), done = text(blocks, "action"), key = `gathering:${record.requestId}:${utterance.utterance_index}`;
    const message = { id: `${record.requestId}:${utterance.utterance_index}`, characterId: id, requestId: record.requestId, contentBlocks: blocks, status: "sent" };
    const valid = () => !closed && (replaying || currentRound === record.requestId);
    let lease = null, heard = null, audio = null;
    const sync = () => lease?.setSpeaking(!document.hidden && (heard ?? speech.classList.contains("is-revealing")));
    const watch = new MutationObserver(sync);
    endLine = () => { endLine = null; watch.disconnect(); lease?.stop(); audio?.skip?.(); };
    quiet("");
    narration.textContent = "";
    showSpeaker(id, false);
    meter.textContent = round ? `第 ${round} 轮` : "";
    audio = said && window.projectSnowVoice?.line({
      message: original || { ...message, role: "character", performance: utterance.performance,
        utteranceIndex: utterance.utterance_index, voiceProof: utterance.voice_proof },
      beforeStart: live && !original ? view.waitForFirstFrame : null,
      live: live && !original, again: Boolean(original), notify: level => { heard = level; sync(); }
    });
    if (audio?.waiting) {
      view.cue(id);
      speech.textContent = "正在说话中…";
      controls();
    }
    // Start the performance on AudioBufferSource.start, not on a network receipt.
    // The promise also settles on refusal, cancellation and timeout.
    const track = audio && await audio.ready ? audio : null;
    if (!valid()) return;
    if (!track) heard = null;
    lease = beginGroupPresentation(view, record, utterance, live, valid);
    watch.observe(speech, { attributes: true, attributeFilter: ["class"] });
    showSpeaker(id);
    sync();
    const count = messages().filter(item => item.requestId === record.requestId && item.role === "character").length;
    meter.textContent = [round ? `第 ${round} 轮` : "", count > 1 ? `${utterance.utterance_index + 1} / ${count}` : ""].filter(Boolean).join(" · ");
    speech.classList.remove("is-typing");
    narration.textContent = done;
    const animate = live && !document.hidden && host.stageOptions().reducedMotion !== true && ui.currentMotionLevel() !== "off";
    if (!said || !logic.reading.present({ message, lead: done, key, animate, track })) { quiet(said || done); if (!said) narration.textContent = ""; $("stage-announcer").textContent = said || done; }
    else { controls(); await logic.reading.wait(key, signal); }
    if (track && !track.done) await window.projectSnowVoice?.finished();
    if (!valid()) return;
    controls();
    if (!closed && (queue.length || roundOpen || replaying)) await next([...(said || done)].length);
  }
  let roundOpen = false;
  async function play() {
    if (playing) return;
    playing = true;
    context.playbackChanged();
    try {
      while (queue.length && !closed) {
        const item = queue.shift();
        try { await perform(item); }
        catch {
          if (closed) break;
          // An unavailable renderer or decoder only affects its own line.
          endLine?.();
          showSpeaker(item.utterance.character_id);
          const words = text(item.utterance.content_blocks, "speech");
          quiet(words);
          narration.textContent = text(item.utterance.content_blocks, "action");
          if (queue.length) await next(words.length);
        }
      }
    } finally { playing = false; if (!closed) context.playbackChanged(); }
    if (!closed && roundOpen && !queue.length) thinking();
    controls();
  }
  function controls() {
    if (closed) return;
    if (endMessage && !playing && !queue.length && !roundOpen && !replaying) meter.textContent = endMessage;
    host.sceneControls({ next: Boolean(waiting), skippable: logic.reading.active() });
  }
  const onAdvance = event => {
    if (event.type === "click" && event.target.closest("button, a, .stage-direction, .snow-page-meter, .stage-quick-menu")) return;
    if (event.type === "keydown" && (event.target !== dialogue || !["Enter", " ", "ArrowRight", "PageDown"].includes(event.key))) return;
    if (waiting && !logic.reading.active()) waiting.done();
  };
  dialogue.addEventListener("click", onAdvance, { signal });
  dialogue.addEventListener("keydown", onAdvance, { signal });
  const autoOff = ui.on("reading-auto", () => waiting?.arm());
  // Settings can cover the meeting without disposing it. Drop only the old
  // presentation, including later utterances from that round, not its records.
  let interrupted = false;
  const routeOff = ui.on("route-changed", ({ view }) => {
    if (!ownsStage()) return;
    if (view === "chat") {
      if (interrupted) opening();
      interrupted = false;
      return;
    }
    interrupted = true;
    queue.length = 0;
    currentRound = "";
    roundOpen = false;
    waiting?.done();
    endLine?.();
    logic.reading.cancel();
  });
  const resume = () => { if (stageVisible()) waiting?.arm(); };
  document.addEventListener("close", resume, {capture:true, signal});
  document.addEventListener("visibilitychange", resume, {signal});
  window.addEventListener("popstate", resume, {signal});
  // Switching 自动 on while a line is already finished should move on too.
  dialogue.addEventListener("click", event => { if (event.target.closest('[data-stage-quick="auto"]')) waiting?.arm(); if (event.target.closest('[data-stage-quick="skip"]') && waiting) waiting.done(); }, { signal });

  function opening() {
    const before = messages().filter(item => item.contentBlocks.length && item.role === "character" && context.chatOf(recordOf(item))?.gathering_id === gathering.id).at(-1);
    if (before) window.projectSnowVoice?.line({ message: before });
    if (before) {
      showSpeaker(before.characterId, false);
      const lead = text(before.contentBlocks, "action"), words = text(before.contentBlocks, "speech");
      narration.textContent = lead;
      if (!words || !logic.reading.present({ message: before, lead, animate: false, key: "gathering-history:" + before.id })) quiet(words);
      return;
    }
    plate.textContent = "小聚";
    delete dialogue.dataset.snowCharacter;
    narration.textContent = "";
    quiet(`${gathering.participants.slice(0, 3).map(nameOf).join("、")}${gathering.participants.length > 3 ? "她们" : ""}都到了。说点什么吧。`);
  }
  await host.enterScene(place);
  if (ownsStage()) opening();

  return {
    presenting: () => !closed && (playing || queue.length > 0),
    available: () => !closed && !replaying && !roundOpen && !playing && !queue.length,
    waitForActivityFrame: view.waitForFirstFrame,
    cueActivity(cid) {
      if (closed || replaying || playing || roundOpen || !gathering.participants.includes(cid)) return;
      endLine?.();
      showSpeaker(cid, false);
      view.cue(cid);
    },
    activitySpeaker(cid, key, index, performance, live) {
      if (closed || replaying || playing || roundOpen) return;
      endLine?.();
      if (!cid || !gathering.participants.includes(cid)) {
        for (const button of faces.values()) button.classList.remove("speaking");
        return;
      }
      showSpeaker(cid);
      const lease = beginGroupPresentation(view, { requestId:key,
        snapshot:{ envelope:{ chat:{ communication_channel:"in_person", gathering_id:gathering.id } } } },
        { character_id:cid, utterance_index:index, performance: live ? performance :
          { expression_state:performance?.expression_state, stage_motion:"none" } }, true, () => !closed);
      endLine = () => { endLine = null; lease.stop(); };
      return lease;
    },
    restoreActivity() {
      if (!closed && !playing && !roundOpen) { endLine?.(); opening(); }
    },
    say(item) {
      if (closed || replaying || currentRound !== item.record.requestId) return;
      const key = item.utterance.utterance_index;
      if (shown.has(key)) return;
      shown.add(key);
      queue.push(item);
      void play();
    },
    roundStarted(id) {
      roundOpen = true;
      // Receipt lookups continue the same round, including any lines still on screen.
      if (currentRound === id) return;
      currentRound = id;
      shown.clear();
      endMessage = "";
      round += 1;
      queue.length = 0;
      waiting?.done();
      endLine?.();
      thinking();
      controls();
    },
    roundEnded(id, failed = false) {
      if (currentRound !== id) return;
      roundOpen = false;
      endMessage = failed ? "本轮已中断" : "本轮发言结束";
      if (!queue.length) waiting?.done();
      if (!playing && !queue.length && speech.classList.contains("is-typing")) opening();
      controls();
    },
    /** What the group view shows under the timeline appears above the dialogue box here. */
    refresh(item, active, unresolved) {
      const record = unresolved || item.records.filter(row => row.snapshot?.envelope?.chat?.gathering_id === gathering.id).at(-1), act = (label, run, style = "btn.sm") => h(`button.${style}`, { onclick: run }, label);
      const reason = record?.phase === "failed" && context.retryBlock?.(record);
      const kept = context.keptNotice?.(record);
      const parts = active ? [context.stopping() ? "正在停下……" : "", act("停止本轮", () => void context.stop(), "btn.sm.danger")]
        : !record || record.imported || replaying ? []
          : ["pending", "recovering"].includes(record.phase) ? ["上一轮的结果还没有确认。", act("看看结果", () => void context.recover(record.requestId))]
            : record.stopped ? [] : kept ? [kept] : reason ? [context.problem(reason)]
            : record.phase === "failed" ? [context.problem(record.errorCode), act("再发一次", () => void context.again(record.requestId))] : [];
      status.replaceChildren(...parts.filter(Boolean).map(part => typeof part === "string" ? h("span", {}, part) : part));
      status.hidden = !status.childNodes.length;
    },
    async replay(rows) {
      replaying = true;
      endLabel.textContent = "结束回放";
      for (const [index, message] of rows.entries()) queue.push({ live: true, original: message, utterance: { utterance_index: index, character_id: message.characterId, content_blocks: message.contentBlocks, performance: message.performance },
        record: { requestId: `replay-${message.requestId}`, snapshot: { envelope: { chat: { communication_channel: "in_person", gathering_id: gathering.id } } } } });
      await play();
      if (!closed) context.end();
    },
    dispose() {
      closed = true;
      queue.length = 0;
      routeOff();
      autoOff();
      controller.abort();
      endLine?.();
      view.dispose();
      for (const node of [actors, hud, meter, status]) node.remove();
      // enterScene may have resolved after another room took over the shared stage.
      if (!ownsStage()) return;
      logic.reading.cancel();
      window.projectSnowVoice?.leave();
      speech.classList.remove("is-typing", "is-revealing");
      delete dialogue.dataset.snowCharacter;
    } };
}
