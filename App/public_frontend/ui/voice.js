// 她的声音只在两种时候出现：你在通讯器里请她发语音，她回一条语音消息；你们面对面时，她开口就是她的声音。
// 只有带服务器签名的角色台词可用你自己的百炼音色合成。
// 合成过的存在这台设备上，再听不花钱。
// 页面不能播放 blob 地址（安全策略），所以用 Web Audio 解码；顺便按声音大小带动嘴型。
import { icon, iconMarkup, toast, loadOptionalModule } from "/ui/dom.js";

const FILES = "project-snow-voice-1", LIMIT = 60 * 1024 * 1024, INDEX = "project-snow-public:voice-files", AUTO = "project-snow-public:voice-auto";
// What her face says becomes how the line is read.
const STYLE_OF = { happy: "happy", amused: "happy", teasing: "happy", gentle_smile: "gentle", relieved: "gentle", embarrassed: "gentle", sad: "sad", disappointed: "sad", concerned: "sad",
  annoyed: "angry", angry: "angry", serious: "serious", focused: "serious", skeptical: "serious", thinking: "serious" };
const time = seconds => `${Math.floor(seconds / 60)}:${String(Math.max(1, Math.round(seconds % 60))).padStart(2, "0")}`;
// Asking her for a voice message in so many words. Checked on what the visitor typed, before it is sent.
export const ASKS_FOR_VOICE = /(?:发|来|录|回|留|传|寄)(?:给我|我|一|个|条|段|句|下|小|点|你的|吧|次|一份|一则|则|份|首|张|几){0,9}(?:语音|声音|录音)|(?:语音|声音|录音)(?:消息|回复|回我|说|讲|发我|给我|来一条)|(?:用|以|通过)(?:你的)?(?:语音|声音|录音|音频).{0,8}(?:说|讲|回|发|告诉|念|读|唱|形式)|(?:想|要|让我)听(?:听)?你(?:的声音|亲口|说一|用语音)|(?:亲口|亲自)(?:说|念|读|告诉)|给我听听你的声音/;
export function requestsVoice(input) {
  const text = String(input || "").replace(/“[^”]*”|「[^」]*」|《[^》]*》|"[^"]*"|‘[^’]*’/gu, "").replace(/\s+/gu, "");
  let answer = false;
  for (const part of text.split(/[。！？!?，,；;]/u)) {
    if (/(?:别|不想|不用|不要|无需|不必|不许|不需要|停止|禁止|取消|拒绝|不喜欢|不可以).{0,10}(?:语音|声音|录音|亲口)|(?:语音|录音).{0,6}(?:关掉|取消|不用|不要)|(?:用|只要|还是|只发)文字/.test(part)) answer = false;
    else if (!/(?:怎么|如何|为什么|研究|讨论|关于|设置|功能|权限|按钮|教程|失败|上次|刚才|没收到|听不到|不能发|没发|发不了|是什么意思|有问题|没有声音|收费|别人|给他|给她|我给你|^(?:那|要不)?我(?:给你|现在|会|想|也|先|来|可以|能|要|在)?(?:发|录)|你听|我可以发)/.test(part)
      && ASKS_FOR_VOICE.test(part)) answer = true;
  }
  return answer;
}

import { hasVoices } from "/ui/voice-access.js";
export async function startVoice(host) {
  if (!hasVoices(host) || window.projectSnowVoice) return;
  // Finish the small playback dependency before opening the settings graph.
  // A disconnect here must not poison shared settings imports in WebKit.
  const { speechTimeline } = await loadOptionalModule("/modules/speech-timeline.js");
  if (navigator.onLine === false || !hasVoices(host)) return;
  const voices = await loadOptionalModule("/ui/voices.js");
  await voices.restoreVoiceLink(host);
  if (window.projectSnowVoice || !hasVoices(host)) return;
  voices.guardVoiceAccess(host);
  const offered = id => Boolean(voices.keptVoice(host, id));
  const canSpeak = id => Boolean(offered(id) && voices.voiceLine(host) && voices.autoAllowed(host));
  const { localPreferences: storage } = host, read = (key, fallback) => { try { return JSON.parse(storage.getItem(key)) ?? fallback; } catch { return fallback; } }, write = (key, value) => storage.setItem(key, JSON.stringify(value));
  const lengths = new Map(read(INDEX, []).map(item => [item.key, item])); // Also says which lines are free to hear again.
  const fileCache = host.storageName?.(FILES) || FILES;
  let context = null, current = null, cacheEpoch = 0;
  function cacheGuard() {
    const epoch = cacheEpoch, session = host.state.account?.session_id;
    return () => epoch === cacheEpoch && session === host.state.account?.session_id && !host.state.changingAccount;
  }
  // Recordings made a moment ago, also for browsers that keep no files; and the ones still being made.
  const fresh = new Map(), making = new Map(), prepareFailures = new Map(), transcripts = new Map();
  const hold = (key, audio) => { fresh.delete(key); fresh.set(key, audio); for (const old of fresh.keys()) { if (fresh.size <= 6) break; fresh.delete(old); } };

  // ---------- 哪一句 ----------
  const spoken = blocks => blocks.filter(block => block.type === "message" || block.type === "speech").map(block => String(block.text || "").trim()).filter(Boolean).join("\n");
  /** What a message from one chat or from a group gives to read out. Without the server's mark there is no button. */
  function lineOf(message) {
    if (!message?.voiceProof || message.partial || !(message.role === "character" || message.role === "assistant" && message.status === "sent") || !offered(message.characterId)) return null;
    const { characterId, requestId, voiceProof: proof, utteranceIndex: index = 0 } = message, text = spoken(message.contentBlocks);
    // A recording belongs to one voice: drawing another one means hearing the line anew.
    const voice = `:${voices.keptVoice(host, characterId).slice(-12)}`;
    return text ? { key: `${requestId}:${index}${voice}`, characterId, requestId, index, text, proof, style: STYLE_OF[message.expressionState || message.performance?.expression_state] || "neutral" } : null;
  }

  // ---------- 录音 ----------
  const address = key => `/voice-files/${encodeURIComponent(key)}`;
  async function keep(key, audio, seconds, valid) {
    if (!("caches" in window)) return;
    try {
      const files = await caches.open(fileCache);
      if (!valid()) return;
      await files.put(address(key), new Response(audio, { headers: { "Content-Type": "audio/wav" } }));
      if (!valid()) { await files.delete(address(key)); return; }
      lengths.delete(key);
      lengths.set(key, { key, size: audio.byteLength, seconds });
      let total = [...lengths.values()].reduce((sum, item) => sum + item.size, 0);
      for (const item of lengths.values()) { if (total <= LIMIT) break; total -= item.size; lengths.delete(item.key); await files.delete(address(item.key)); }
      if (valid()) write(INDEX, [...lengths.values()]);
    } catch { /* Full or private storage: the line can still be heard now. */ }
  }
  const kept = async key => "caches" in window && lengths.has(key) ? (await (await caches.open(fileCache)).match(address(key)))?.arrayBuffer() : undefined;
  const synthesize = (item, automatic, wanted) => voices.speak(host, item, { automatic, wanted });

  // ---------- 播放 ----------
  function changed() {
    const focused = document.activeElement?.dataset?.hear;
    host.renderTimeline({ preserveScroll: true });
    host.emit("voice-changed", {});
    paintStage();
    if (focused && !document.activeElement?.dataset?.hear) document.querySelector(`.voice-note[data-hear="${CSS.escape(focused)}"]`)?.focus({ preventScroll: true });
  }
  /** Stop, unless the one who is speaking is the one who stays on the page. */
  function hush(staying = "") {
    const last = current;
    if (!last || last.characterId === staying) return;
    current = null;
    clearInterval(last.watch);
    if (last.source) last.source.onended = null;
    try { last.source?.stop(); } catch { /* Not started yet. */ }
    try { last.source?.disconnect(); last.analyser?.disconnect(); } catch { /* The graph has closed. */ }
    last.track?.finish();
    last.mouth?.(last.track ? false : null);
    last.done();
    changed();
  }
  const foreground = () => new Promise(resolve => {
    const visible = () => { if (!document.hidden) { document.removeEventListener("visibilitychange", visible); resolve(); } };
    document.addEventListener("visibilitychange", visible);
    visible();
  });
  async function decode(audio) {
    let timer;
    try {
      return await Promise.race([context.decodeAudioData(audio.slice(0)),
        new Promise((_, reject) => { timer = setTimeout(() => reject(Error("voice_unavailable")), 8000); })]);
    } finally { clearTimeout(timer); }
  }
  const playable = () => !document.hidden && context?.state === "running" && !document.querySelector("dialog[open]")
    && (!host.hasActivities?.() || location.hash === "#chat");
  const autoReady = id => automatic() && canSpeak(id) && playable();
  async function play(item, { mouth = null, automatic: autoPlay = false, sync = false, cachedOnly = false, beforeStart = null } = {}) {
    hush();
    const valid = cacheGuard();
    // Browsers only let sound start from a click, so the context is opened inside it.
    let done;
    const finished = new Promise(resolve => { done = resolve; }), mine = current = { key: item.key, requestId: item.requestId, characterId: item.characterId, loading: true, mouth, done, finished, watch: 0, automatic: autoPlay };
    if (sync) {
      mine.track = speechTimeline(() => { if (current === mine) hush(); });
      mouth?.(false);
    }
    changed();
    try {
      if (!context || context.state === "closed") context = new AudioContext();
      void context.resume().catch(() => {});
      let saved = fresh.get(item.key) || await kept(item.key);
      saved ||= fresh.get(item.key);
      // Being recorded already (a voice message that just came in): wait for it instead of paying twice.
      const pending = making.get(item.key);
      if (!saved && pending) {
        await pending;
        saved = fresh.get(item.key) || await kept(item.key);
      }
      // Never follow a failed warm-up with another automatic or overlapping purchase.
      if (!saved && (mine.automatic || pending) && prepareFailures.has(item.key)) {
        throw Error(prepareFailures.get(item.key));
      }
      if (current !== mine) return;
      if (!saved && (cachedOnly || mine.automatic && !autoReady(item.characterId))) throw Error("cancelled");
      const audio = saved || await synthesize(item, mine.automatic, () => current === mine && (!mine.automatic || autoReady(item.characterId)));
      if (!valid()) throw Error("cancelled");
      if (!saved) hold(item.key, audio);
      const buffer = await decode(audio);
      if (!saved && valid()) void keep(item.key, audio, buffer.duration, valid);
      if (current !== mine) return;
      if (beforeStart && !document.hidden) {
        const frame = beforeStart();
        if (frame) await Promise.race([frame, finished]);
        if (current !== mine) return;
        if (!valid()) throw Error("cancelled");
      }
      if (document.hidden && sync) {
        await Promise.race([foreground(), finished]);
        if (current !== mine) return;
      }
      if (mine.automatic && (!automatic() || !canSpeak(item.characterId))) throw Error("cancelled");
      const source = context.createBufferSource(), analyser = context.createAnalyser(), wave = new Float32Array(1024);
      analyser.fftSize = 1024;
      source.buffer = buffer;
      source.connect(analyser).connect(context.destination);
      source.onended = () => { if (current === mine) hush(); };
      Object.assign(mine, { source, analyser });
      if (context.state !== "running") {
        await Promise.race([context.resume(),new Promise(resolve => setTimeout(resolve,450))]);
        if (current !== mine) return;
        if (context.state !== "running") throw Error("cancelled");
      }
      const at = context.currentTime;
      if (mine.automatic && !autoReady(item.characterId)) throw Error("cancelled");
      source.start(at);
      mine.loading = false;
      mine.track?.start(context, at, buffer.duration);
      // onended alone is not reliable after a device switch or a suspended tab.
      // Measure progress on the audio clock, with a separate foreground stall limit.
      let loud = -Infinity, progress = at, moved = performance.now(), prompted = false;
      mine.watch = setInterval(() => {
        if (current !== mine) return;
        const now = performance.now(), t = context.currentTime;
        if (document.hidden) { moved = now; mine.mouth?.(false); return; }
        if (t > progress) { progress = t; moved = now; prompted = false; }
        if (t >= at + buffer.duration + .12 || now - moved >= 3500 || context.state === "closed") { hush(); return; }
        if (now - moved > 450 && !prompted) { prompted = true; void context.resume().catch(() => {}); }
        let energy = 0;
        try {
          analyser.getFloatTimeDomainData(wave);
          for (const sample of wave) energy += sample * sample;
        } catch { /* A missing analyser must not block playback or subtitles. */ }
        if (context.state === "running" && Math.sqrt(energy / wave.length) > .008) loud = now;
        mine.mouth?.(now - loud < 125 && now - moved < 200);
      }, 50);
      changed();
    } catch (error) {
      if (current !== mine) return;
      hush();
      // Something she said on her own stays quiet about a missing key; a tap always hears why.
      if (error.message === "cancelled" || mine.automatic && ["sign_in_required", "voice_key_missing", "voice_not_kept", "credential_invalid", "credential_expired", "line_expired"].includes(error.message)) return;
      await explain(error.message);
    }
  }
  async function explain(code) {
    if (["voice_key_missing", "credential_invalid", "credential_expired"].includes(code)) { if (await voices.openVoiceKey(host)) toast("保存好了，再点一次就能听。"); return; }
    toast(voices.say(code));
  }
  const toggle = (item, options) => {
    if (!item) return;
    // A tap while her own recording is still being made means "I want to hear it", not "stop".
    if (current?.key === item.key && current.loading && current.automatic) { current.automatic = false; return; }
    if (current?.key === item.key) hush(); else void play(item, options);
  };

  // ---------- 语音消息 ----------
  /** Make the recording without playing it, so it is ready when she is shown or the bubble is tapped. */
  function prepare(item, forStage = false) {
    if (!item) return Promise.resolve(false);
    if (lengths.has(item.key) || fresh.has(item.key)) return Promise.resolve(true);
    if (prepareFailures.has(item.key)) return Promise.resolve(false);
    if (!making.has(item.key)) {
      const valid = cacheGuard();
      const work = (async () => {
        try {
          const audio = await synthesize(item, true, () => valid() && (!forStage || autoReady(item.characterId)));
          if (!context || context.state === "closed") context = new AudioContext();
          if (!valid()) return false;
          hold(item.key, audio);
          const buffer = await decode(audio);
          if (!valid()) return false;
          await keep(item.key, audio, buffer.duration, valid);
          return true;
        } catch (error) {
          if (!valid()) return false;
          prepareFailures.set(item.key, error.message || "network");
          if (prepareFailures.size > 64) prepareFailures.delete(prepareFailures.keys().next().value);
          return false;
        } finally { making.delete(item.key); changed(); }
      })();
      making.set(item.key, work);
      changed();
    }
    return making.get(item.key);
  }
  // Her reading speed, until the recording says how long it really is.
  const guess = text => Math.max(2, Math.round([...text].length / 4.2));
  const BARS = [40, 75, 55, 95, 60, 35, 80, 50, 90, 45, 70, 30, 65, 85, 50, 40];
  /** A voice message in the chat. While she is still recording it, only the dots show. */
  function note(message, { presenting = false } = {}) {
    const item = lineOf(message), text = spoken(message.contentBlocks || []);
    if (presenting || !message.contentBlocks?.length) return '<div class="voice-note recording" role="status"><span class="dots" aria-hidden="true"><i></i><i></i><i></i></span><span>正在录语音</span></div>';
    if (!item) {
      const choose = message?.voiceProof && voices.offered(host,message.characterId);
      return `<div class="voice-note-wrap"><div class="voice-note-foot">${choose ?
        '<button type="button" class="btn sm" data-select-voice="' + host.escapeHtml(message.characterId) + '">选择音色后收听</button>' :
        '本条语音暂时无法合成'}</div><p class="voice-text">${host.escapeHtml(text)}</p></div>`;
    }
    const on = current?.key === item.key, loading = on && current.loading || making.has(item.key), known = lengths.get(item.key), seconds = known?.seconds || guess(text), transcript = transcripts.get(message.id);
    const open = transcript === "open", pending = transcript === "pending";
    const label = open ? "收起文字" : pending ? "识别中…" : transcript === "failed" ? "读取失败，重试" : "转文字";
    const width = Math.round(Math.min(230, 104 + seconds * 6));
    return `<div class="voice-note-wrap"><button type="button" class="voice-note${on ? " on" : ""}${loading ? " loading" : ""}" data-hear="${host.escapeHtml(item.key)}" style="--w:${width}px" aria-label="${on && !loading ? "停下" : "听她的语音"}，${time(seconds)}">${iconMarkup(on && !loading ? "pause" : "play", true)}<span class="bars" aria-hidden="true">${BARS.slice(0, Math.min(BARS.length, 6 + Math.round(seconds))).map(size => `<i style="--h:${size}%"></i>`).join("")}</span><span class="len">${loading ? "合成中" : known ? time(known.seconds) : time(seconds)}</span></button><span class="voice-note-foot"><em>AI 语音</em><button type="button" class="link" data-transcript="${host.escapeHtml(message.id)}" aria-expanded="${open}" aria-busy="${pending}" aria-live="polite" title="显示合成语音的原文，不上传音频"${pending ? " disabled" : ""}>${label}</button></span>${open ? `<p class="voice-text">${host.escapeHtml(text)}</p>` : ""}</div>`;
  }

  // These are signed TTS messages with a local source text. There is no ASR
  // or audio upload. Simulate only its presentation, never delay a real request.
  async function transcript(message) {
    const id = message?.id;
    if (!id || transcripts.get(id) === "pending") return;
    if (transcripts.get(id) === "open") { transcripts.delete(id); changed(); return; }
    const epoch = host.state.historyEpoch, session = host.state.account?.session_id;
    transcripts.set(id, "pending");
    changed();
    await new Promise(resolve => setTimeout(resolve, 380));
    if (transcripts.get(id) !== "pending") return;
    const inPlace = () => epoch === host.state.historyEpoch && session === host.state.account?.session_id &&
      (message.groupId ? host.groups()?.selectedId === message.groupId && !host.groups()?.gathering :
        !host.groups()?.visible && host.state.selected === message.characterId);
    if (!inPlace()) {
      transcripts.delete(id);
    } else {
      try {
        const saved = message.groupId
          ? (await host.groups().client.store.state(message.groupId)).messages.find(row => row.id === id && row.groupId === message.groupId)
          : await host.storeGet("messages", id);
        if (transcripts.get(id) !== "pending") return;
        if (!inPlace()) { transcripts.delete(id); return; }
        transcripts.set(id, saved?.characterId === message.characterId && saved.requestId === message.requestId && spoken(saved.contentBlocks) ? "open" : "failed");
      } catch { if (transcripts.get(id) === "pending") transcripts.set(id, "failed"); }
    }
    changed();
  }

  // ---------- 面对面 ----------
  // Face to face she speaks with her voice, unless the visitor turned the sound off.
  const automatic = () => voices.autoAllowed(host) && ["on", "true", "1"].includes(storage.getItem(AUTO) ?? "on");
  const heard = new Set();
  const latest = () => { const item = host.groups()?.gathering ? null : lineOf(host.latestInPersonMessage("assistant")); return item && { item, notify: speaking => host.setMouth(item.requestId, speaking) }; };
  function paintStage() {
    const control = document.querySelector('[data-stage-quick="voice"]'), on = Boolean(current && !current.loading);
    if (control) {
      const talking = host.groups()?.gathering ? Boolean(stageLine) : offered(host.state.selected);
      control.hidden = !talking;
      control.setAttribute("aria-pressed", String(automatic()));
      control.title = automatic() ? "关掉她的声音" : "打开她的声音";
      control.querySelector("svg").replaceWith(icon(automatic() ? "sound" : "soundoff"));
      control.querySelector("span").textContent = automatic() ? "声音" : "静音";
    }
    const mark = document.querySelector(".speaking-now");
    if (mark) mark.hidden = !on;
  }
  let stageLine = null;
  window.projectSnowVoice = {
    // Plain text messages are not read out; only a voice message she sent has something to play.
    button: () => "", bar: () => "", note, toggle: message => toggle(lineOf(message)),
    offered, asks: requestsVoice, supports: id => voices.offered(host,id),
    choose: id => voices.openChoice(host,id),
    expects: id => Boolean(autoReady(id)),
    following: id => Boolean(current?.track && current.requestId === id),
    skipSpeech: () => current?.track?.skip(),
    transcript,
    /** Inside a click: browsers let sound start only from one, so the player is opened here for later. */
    prime() { try { if (!context || context.state === "closed") context = new AudioContext(); void context.resume().catch(() => {}); } catch { /* No sound here. */ } },
    /** Record on receipt. Listening always requires a tap. */
    arrived(message) {
      const item = lineOf(message);
      if (!item || !canSpeak(item.characterId) || !automatic()) return;
      void prepare(item);
    },
    /** Her first words face to face: recorded before the curtain goes up, so voice and words come together. */
    async ready(message, ms = 450) {
      const item = automatic() && !host.groups()?.gathering ? lineOf(message) : null;
      if (!item || !autoReady(item.characterId)) return false;
      return Promise.race([prepare(item, true), new Promise(resolve => setTimeout(() => resolve(false), ms))]);
    },
    hush, paintStage, automatic, setAutomatic(on) { storage.setItem(AUTO, on ? "on" : "off"); if (!on) hush(); paintStage(); return true; },
    /** A new sentence face to face. It is read out only when the visitor asked for that. */
    stage(message, live) {
      const item = lineOf(message);
      stageLine = null;
      if (live && item && !heard.has(item.key)) {
        heard.add(item.key);
        if (autoReady(item.characterId)) void play(item, { automatic: true, sync:true, mouth: latest()?.notify });
      }
      paintStage();
      return current?.key === item?.key ? current?.track : null;
    },
    /** One person's turn in a gathering. Looking back at an old one only plays what is already paid for. */
    line({ message, live = false, again = false, notify = null, beforeStart = null }) {
      const item = lineOf(message);
      stageLine = item && { item, notify };
      if (item && autoReady(item.characterId) && (live || again && (fresh.has(item.key) || lengths.has(item.key)))) {
        void play(item, { automatic: true, sync:true, mouth: notify, cachedOnly:again, beforeStart });
      }
      paintStage();
      return current?.key === item?.key ? current?.track : null;
    },
    /** The sound switch on the stage: her voice on or off from now on. */
    async toggleStage() {
      const next = !automatic();
      if (next) window.projectSnowVoice.prime();
      if (!await voices.permitAutomatic(host, next)) return;
      window.projectSnowVoice.setAutomatic(next);
    },
    finished: () => current?.finished || Promise.resolve(),
    leave: () => { stageLine = null; hush(); },
    async forget() {
      cacheEpoch++;
      hush();
      lengths.clear(); fresh.clear(); prepareFailures.clear(); transcripts.clear(); heard.clear();
      storage.removeItem(INDEX);
      try { if ("caches" in window) await caches.delete(fileCache); } catch { /* Browser storage may be disabled. */ }
    } };
  addEventListener("pagehide", event => { if (!event.persisted) hush(); });
  document.addEventListener("visibilitychange", () => {
    if (!current || !context) return;
    current.mouth?.(false);
    if (document.hidden && context.state === "running") {
      current.pausedByPage = true;
      void context.suspend?.().catch(() => {});
    } else if (!document.hidden && current.pausedByPage) {
      current.pausedByPage = false;
      void context.resume().catch(() => {});
    }
  });
  host.on("history-cleared", ({ all }) => { if (all) void window.projectSnowVoice.forget(); });
  host.on("voices-changed", () => changed());
  if (host.state.account?.private_voice) host.emit("voices-changed", {});
  host.renderTimeline({ preserveScroll: true });
  paintStage();
  host.on("account-changed", () => { transcripts.clear(); fresh.clear(); hush(); paintStage(); });
  host.emit("voice-changed", {});
}
