// 她的声音只在两种时候出现：你在通讯器里请她发语音，她回一条语音消息；你们面对面时，她开口就是她的声音。
// 只有带服务器签名的角色台词可用你自己的百炼音色合成。
// 合成过的存在这台设备上，再听不花钱。
// 页面不能播放 blob 地址（安全策略），所以用 Web Audio 解码；顺便按声音大小带动嘴型。
import { icon, iconMarkup, toast, loadOptionalModule } from "/ui/dom.js";
import { ios } from "/modules/native-ios.mjs";

const FILES = "project-snow-voice-1", LIMIT = 60 * 1024 * 1024, INDEX = "project-snow-public:voice-files";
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
  const { speechTimeline, speechEnvelope } = await loadOptionalModule("/modules/speech-timeline.js");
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

  // A replay only opens audio held by this browser and this account. It
  // remains playable after a costume or voice change, even without a new key.
  function recorded(message) {
    if (!message?.voiceProof || !message.requestId || message.partial ||
        !["character", "assistant"].includes(message.role)) return null;
    const prefix = `${message.requestId}:${message.utteranceIndex ?? 0}:`;
    const exact = lineOf(message);
    const key = exact && (fresh.has(exact.key) || lengths.has(exact.key)) ? exact.key :
      [...new Set([...lengths.keys(), ...fresh.keys()])].reverse().find(value =>
        value.startsWith(prefix) && (!lengths.get(value)?.speaker || lengths.get(value)?.speaker === message.characterId));
    return key ? { key, requestId: message.requestId, characterId: message.characterId } : null;
  }
  const replays = new WeakMap();
  function paintReplays() {
    for (const button of document.querySelectorAll("button.replay-speech")) {
      const item = replays.get(button);
      if (!item) continue;
      const playing = current?.replay && current.key === item.key;
      const paused = playing && current.paused;
      button.textContent = paused ? "继续回放" : playing ? "停止回放" : "回放声音";
      button.setAttribute("aria-pressed", String(Boolean(playing && !paused)));
      button.disabled = Boolean(current?.track && !current.track.done);
    }
  }
  function replayButtons(root, messages) {
    const rows = new Map(messages.map(row => [row.id, row]));
    for (const node of root.querySelectorAll("article[data-message-id], .play-audio[data-message-id]")) {
      const row = rows.get(node.dataset.messageId);
      if (!row || row.role === "user") continue;
      node.querySelector(".replay-speech, .replay-unavailable")?.remove();
      const item = recorded(row);
      if (!item) {
        if (row.replyAs !== "voice" && !(row.voiceProof && offered(row.characterId) &&
            (row.channel === "in_person" || row.communicationChannel === "in_person"))) continue;
        const note = document.createElement("small");
        note.className = "replay-unavailable";
        note.textContent = making.has(lineOf(row)?.key) ? "正在说话中…" : "本机暂无录音";
        node.append(note);
        continue;
      }
      const button = document.createElement("button");
      button.type = "button";
      button.className = "btn sm replay-speech";
      button.title = "播放本机保存的声音，不重新合成";
      replays.set(button, item);
      const valid = cacheGuard();
      button.onclick = event => {
        event.stopPropagation();
        if (!valid() || current?.track && !current.track.done) return;
        if (current?.replay && current.key === item.key && current.paused) void current.resume?.();
        else if (current?.replay && current.key === item.key) hush();
        else void play(item, { cachedOnly: true, replayRoot: root });
      };
      node.append(button);
    }
    paintReplays();
  }
  function stopReplay(root) { if (current?.replay === root) hush(); }

  // ---------- 录音 ----------
  const address = key => `/voice-files/${encodeURIComponent(key)}`;
  async function keep(key, audio, seconds, valid, speaker) {
    if (!("caches" in window)) return;
    try {
      const files = await caches.open(fileCache);
      if (!valid()) return;
      await files.put(address(key), new Response(audio, { headers: { "Content-Type": "audio/wav" } }));
      if (!valid()) { await files.delete(address(key)); return; }
      lengths.delete(key);
      lengths.set(key, { key, size: audio.byteLength, seconds, speaker });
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
    paintReplays();
    if (focused && !document.activeElement?.dataset?.hear) document.querySelector(`.voice-note[data-hear="${CSS.escape(focused)}"]`)?.focus({ preventScroll: true });
  }
  // Keep a failed *playback* independent of synthesis. This button can only
  // open the already returned clip and disappears with the owning turn.
  let replayOffer = null;
  function clearOffer() { replayOffer?.button.remove(); replayOffer = null; }
  function offerSaved(mine, item, valid) {
    if (!mine.track || !valid() || away() || !automatic() ||
        (!fresh.has(item.key) && !lengths.has(item.key))) return;
    const menu = document.querySelector("#stage-quick-menu");
    if (!menu) return;
    clearOffer();
    const button = document.createElement("button");
    button.className = "speech-replay";
    button.type = "button";
    button.title = "播放已生成的录音，不重新合成";
    button.setAttribute("aria-label", "播放这句已生成的语音");
    button.innerHTML = iconMarkup("play", true);
    button.onclick = event => {
      event.stopPropagation();
      if (replayOffer?.button !== button || !valid() || current || away()) return clearOffer();
      clearOffer();
      void play(item, { sync: true, cachedOnly: true, mouth: mine.mouth });
    };
    replayOffer = { button, requestId: item.requestId, characterId: item.characterId };
    menu.prepend(button);
    toast("语音已保存，点播放键就能听。");
  }
  // resume() may stay pending forever under mobile autoplay policy. Only
  // observe the audio context from this turn, even after a route change.
  async function resumeAudio(mine, device) {
    if (device.state === "running") return true;
    if (device.state === "closed" || current !== mine || away()) return false;
    let timer;
    try {
      await Promise.race([device.resume().catch(() => {}), mine.finished,
        new Promise(resolve => { timer = setTimeout(resolve, 900); })]);
    } finally { clearTimeout(timer); }
    return current === mine && device.state === "running";
  }
  function removeContinue(mine) {
    mine.continueButton?.remove();
    mine.skipButton?.remove();
    mine.continueButton = mine.skipButton = null;
  }
  function paintContinue(mine) {
    if (!mine?.paused || !mine.ready || !mine.track || mine.track.done) return;
    const menu = document.querySelector("#stage-quick-menu");
    if (!menu) return;
    const button = (label, image, action) => {
      const node = document.createElement("button");
      node.className = "speech-replay";
      node.type = "button";
      node.title = label;
      node.setAttribute("aria-label", label);
      node.innerHTML = iconMarkup(image, true);
      node.onclick = event => {
        event.stopPropagation();
        if (current === mine && mine.paused && !away()) action();
      };
      menu.prepend(node);
      return node;
    };
    // The regular skip control is optional. Interruptions must never trap a
    // reader behind a disabled audio session or force another speaker to play.
    const skip = menu.querySelector('[data-stage-quick="skip"]');
    if (skip && !skip.hidden) {
      mine.skipButton?.remove();
      mine.skipButton = null;
    } else if (!mine.skipButton?.isConnected) {
      mine.skipButton = button("只看文字，跳过这句声音", "skip", () => mine.track.skip());
    }
    if (!mine.continueButton?.isConnected) {
      mine.continueButton = button("从中断处继续播放这句语音", "play", mine.resume);
      mine.continueButton.classList.add("speech-continue");
    }
    mine.continueButton.disabled = mine.resuming;
  }
  function releaseSource(mine) {
    clearInterval(mine.watch);
    if (mine.source) mine.source.onended = null;
    try { mine.source?.stop(); } catch { /* Not started yet. */ }
    try { mine.source?.disconnect(); mine.analyser?.disconnect(); } catch { /* The graph has closed. */ }
    mine.source = mine.analyser = null;
    if (mine.nativeAudio) void ios.audio(false).catch(() => {});
    mine.nativeAudio = false;
  }
  // Native interruption and page suspension can both arrive for one call.
  // Detach the old source immediately, but keep the turn, decoded buffer and
  // clock together in memory. Only a user gesture may activate a new source.
  function interrupt() {
    const mine = current;
    if (!mine || mine.paused && !mine.resuming) return;
    if (mine.source) mine.offset = mine.position();
    if (mine.ready && mine.offset >= mine.duration) { hush(); return; }
    mine.pass = null;
    mine.paused = true;
    mine.resuming = false;
    releaseSource(mine);
    mine.mouth?.(false);
    if (mine.ready) mine.track?.hold();
    changed();
  }
  /** Stop, unless the one who is speaking is the one who stays on the page. */
  function hush(staying = "") {
    if (replayOffer && replayOffer.characterId !== staying) clearOffer();
    const last = current;
    if (!last || last.characterId === staying) return;
    current = null;
    removeContinue(last);
    releaseSource(last);
    last.track?.finish();
    last.mouth?.(last.track ? false : null);
    last.done();
    changed();
  }
  let frozen = false, suspended = null;
  const away = () => frozen || document.hidden || host.foreground?.() === false;
  const foreground = mine => new Promise(resolve => {
    mine.wake = resolve;
    if (!away()) resolve();
  });
  // Never restart a source on resume. In particular Android can interrupt
  // Web Audio *before* the browser dispatches visibilitychange.
  function visibility() {
    if (!context) return;
    const mine = current;
    if (away()) {
      if (!mine) return;
      if (ios.available) interrupt();
      mine.pausedByPage = true;
      mine.mouth?.(false);
      if (!suspended && context.state === "running") {
        suspended = context;
        void context.suspend?.().catch(() => {});
      }
      return;
    }
    const resume = suspended === context || mine?.pausedByPage || mine?.source && context.state === "interrupted";
    suspended = null;
    if (mine) {
      mine.pausedByPage = false;
      mine.resetWatch?.();
      mine.wake?.();
      mine.wake = null;
    }
    if (resume && !mine?.paused && context.state !== "closed") void context.resume().catch(() => {});
  }
  async function decode(audio) {
    let timer;
    try {
      return await Promise.race([context.decodeAudioData(audio.slice(0)),
        new Promise((_, reject) => { timer = setTimeout(() => reject(Error("voice_unavailable")), 8000); })]);
    } finally { clearTimeout(timer); }
  }
  // One short-lived handoff for the greeting under the curtain. Share both
  // an in-flight decode and its result, never a clip from another context.
  let greeting = null;
  function discardGreeting() {
    if (greeting) clearTimeout(greeting.timer);
    greeting = null;
  }
  function greetingDecode(audio) {
    discardGreeting();
    const clip = greeting = { audio, device: context, decoded: decode(audio) };
    clip.timer = setTimeout(() => { if (greeting === clip) discardGreeting(); }, 15000);
    return clip.decoded;
  }
  function playbackDecode(audio) {
    if (!greeting || greeting.audio !== audio || greeting.device !== context) return decode(audio);
    const decoded = greeting.decoded;
    discardGreeting();
    return decoded;
  }
  const visibleStage = () => !away() && !document.querySelector("dialog[open]") &&
    (!host.hasActivities?.() || location.hash === "#chat");
  const playable = () => visibleStage() && context?.state === "running";
  const mayResume = item => visibleStage() && canSpeak(item.characterId) &&
    (context && context.state !== "closed" || fresh.has(item.key) || lengths.has(item.key) || making.has(item.key));
  const autoReady = id => automatic() && canSpeak(id) && playable();
  // Starting the stored clip does not re-enter the purchase or decode path.
  async function startClip(mine, item, buffer, valid, manual = false) {
    if (current !== mine || !valid()) return;
    const pass = mine.pass = {};
    const owns = () => current === mine && mine.pass === pass;
    if (manual) {
      context = voices.audioOutput(context);
      void context.resume().catch(() => {});
    }
    const device = context;
    if (ios.available) {
      mine.nativeAudio = true;
      let active, timer;
      try {
        active = await Promise.race([ios.audio(true).catch(() => false), mine.finished,
          new Promise(resolve => { timer = setTimeout(() => resolve(false), 4000); })]);
      } finally { clearTimeout(timer); }
      if (!owns()) return;
      if (!active) throw Error("playback_blocked");
    }
    const running = await resumeAudio(mine, device);
    if (!owns()) return;
    if (!valid() || device !== context) { hush(); return; }
    if (ios.available && away()) { interrupt(); return; }
    if (!running) throw Error("playback_blocked");
    if (mine.automatic && !autoReady(item.characterId)) throw Error("cancelled");
    const { mouth, offset } = mine;
    const source = device.createBufferSource();
    const envelope = mouth ? speechEnvelope(buffer) : null;
    let analyser = null, wave = null;
    if (mouth && !envelope) {
      try {
        analyser = context.createAnalyser();
        analyser.fftSize = 1024;
        wave = new Float32Array(analyser.fftSize);
      } catch { analyser = null; }
    }
    source.buffer = buffer;
    if (analyser) source.connect(analyser).connect(context.destination);
    else source.connect(context.destination);
    Object.assign(mine, { source, analyser });
    const when = device.currentTime, at = when - offset;
    mine.position = () => mine.source === source
      ? Math.min(buffer.duration, Math.max(offset, device.currentTime - at)) : mine.offset;
    const progressed = t => {
      if (!owns() || !mine.loading || t <= when || device.state !== "running") return;
      mine.loading = false;
      // This clock follows the owning source, including a manual continuation.
      mine.track?.start({ get currentTime() { return mine.position(); } }, 0, buffer.duration);
      changed();
    };
    const interrupted = () => {
      if (!owns()) return;
      if (ios.available && mine.track?.started) { interrupt(); return; }
      hush();
      offerSaved(mine, item, valid);
    };
    source.onended = () => {
      if (!owns()) return;
      // Some WebKit routes end the node before delivering the native event.
      if (ios.available && mine.position() + .1 < buffer.duration) { interrupt(); return; }
      progressed(device.currentTime);
      if (mine.loading) interrupted(); else hush();
    };
    try {
      if (offset > 0) source.start(when, offset);
      else source.start(when);
    } catch {
      // A rejected start must never advance the saved offset.
      releaseSource(mine);
      throw Error("playback_blocked");
    }
    if (!owns()) return;
    mine.paused = mine.resuming = false;
    removeContinue(mine);
    // onended alone is not reliable after a device switch or a suspended tab.
    // Measure progress on the audio clock, with a separate foreground stall limit.
    let loud = -Infinity, progress = when, moved = performance.now(), prompted = false;
    mine.resetWatch = () => { moved = performance.now(); loud = -Infinity; prompted = false; };
    mine.watch = setInterval(() => {
      if (!owns()) return;
      const now = performance.now(), t = context.currentTime;
      if (away() || mine.pausedByPage) { moved = now; mine.mouth?.(false); return; }
      if (t > progress) { progress = t; moved = now; prompted = false; progressed(t); }
      if (t >= at + buffer.duration + .12) { hush(); return; }
      if (now - moved >= 3500 || context.state === "closed") { interrupted(); return; }
      if (now - moved > 450 && !prompted) { prompted = true; void context.resume().catch(() => {}); }
      if (!mine.mouth) return;
      let speaking = envelope?.(t - at) || false;
      if (analyser) {
        try {
          analyser.getFloatTimeDomainData(wave);
          let energy = 0;
          for (const sample of wave) energy += sample * sample;
          speaking = Math.sqrt(energy / wave.length) > .008;
        } catch { /* Keep audio and subtitles available on older players. */ }
      }
      if (context.state === "running" && speaking) loud = now;
      mine.mouth(context.state === "running" && t < at + buffer.duration && now - loud < 105 && now - moved < 200);
    }, 32);
    changed();
  }
  async function play(item, { mouth = null, automatic: autoPlay = false, sync = false, cachedOnly = false, beforeStart = null, replayRoot = null } = {}) {
    hush();
    const valid = cacheGuard();
    // Browsers only let sound start from a click, so the context is opened inside it.
    let done;
    const finished = new Promise(resolve => { done = resolve; }), mine = current = { valid, key: item.key, requestId: item.requestId, characterId: item.characterId, loading: true, mouth, done, finished, watch: 0, offset: 0, automatic: autoPlay, replay: replayRoot };
    if (sync) {
      mine.track = speechTimeline(() => { if (current === mine) hush(); });
      mouth?.(false);
    }
    changed();
    try {
      context = voices.audioOutput(context);
      const device = context;
      // Start the wake-up in the user gesture, before any cache I/O.
      void device.resume().catch(() => {});
      const expected = lengths.has(item.key);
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
      if (!saved && (cachedOnly || expected)) {
        lengths.delete(item.key);
        if (valid()) write(INDEX, [...lengths.values()]);
        throw Error("voice_not_cached");
      }
      if (!saved && mine.automatic && (!await resumeAudio(mine, device) || !autoReady(item.characterId)))
        throw Error("cancelled");
      if (!saved && mine.paused) throw Error("cancelled");
      const audio = saved || await synthesize(item, mine.automatic, () => current === mine && !mine.paused && (!mine.automatic || autoReady(item.characterId)));
      if (!valid()) throw Error("cancelled");
      if (!saved) hold(item.key, audio);
      const buffer = await playbackDecode(audio);
      if (!saved && valid()) void keep(item.key, audio, buffer.duration, valid, item.characterId);
      if (current !== mine) return;
      if (mine.paused) mine.track?.hold();
      if (away() && sync) {
        await Promise.race([foreground(mine), finished]);
        if (current !== mine) return;
      }
      if (beforeStart) {
        const frame = beforeStart();
        if (frame) await Promise.race([frame, finished]);
        if (current !== mine) return;
        if (!valid()) throw Error("cancelled");
      }
      if (away() && sync) {
        await Promise.race([foreground(mine), finished]);
        if (current !== mine) return;
      }
      if (mine.automatic && (!automatic() || !canSpeak(item.characterId))) throw Error("cancelled");
      mine.ready = true;
      mine.duration = buffer.duration;
      mine.resume = async () => {
        if (current !== mine || !mine.paused || mine.resuming || away()) return;
        if (!valid() || mine.replay && !mine.replay.isConnected) { hush(); return; }
        if (mine.track && !visibleStage()) return;
        mine.resuming = true;
        paintContinue(mine);
        try {
          await startClip(mine, item, buffer, valid, true);
        } catch {
          if (current !== mine || !mine.resuming) return;
          interrupt();
          toast("暂时不能播放，稍后可从这里继续。");
        }
      };
      if (mine.paused) {
        mine.track?.hold();
        changed();
        return;
      }
      await startClip(mine, item, buffer, valid);
    } catch (error) {
      if (current !== mine) return;
      hush();
      if (error.message === "playback_blocked") {
        if (mine.track) offerSaved(mine, item, valid);
        else toast("声音没有播出，点语音可重新播放。");
        return;
      }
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
    // A click can land after the account binding changed but before the
    // account-changed event disposed the old controls and voice selection.
    if (current && !current.valid()) { hush(); return; }
    if (!item) return;
    // A tap while her own recording is still being made means "I want to hear it", not "stop".
    if (current?.key === item.key && current.paused) { void current.resume?.(); return; }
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
      // Install the in-flight entry before a synchronous device failure
      // can reach finally. Otherwise the bubble stays in "recording".
      const work = Promise.resolve().then(async () => {
        try {
          if (!valid()) return false;
          context = voices.audioOutput(context);
          const audio = await synthesize(item, true, () => valid() && (!forStage || autoReady(item.characterId)));
          if (!valid()) return false;
          hold(item.key, audio);
          const buffer = await (forStage ? greetingDecode(audio) : decode(audio));
          if (!valid()) return false;
          await keep(item.key, audio, buffer.duration, valid, item.characterId);
          return true;
        } catch (error) {
          if (!valid()) return false;
          prepareFailures.set(item.key, error.message || "network");
          if (prepareFailures.size > 64) prepareFailures.delete(prepareFailures.keys().next().value);
          return false;
        } finally { making.delete(item.key); changed(); }
      });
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
    if (presenting || !message.contentBlocks?.length || item && making.has(item.key)) return '<div class="voice-note recording" role="status"><span class="dots" aria-hidden="true"><i></i><i></i><i></i></span><span>正在说话中…</span></div>';
    if (!item) {
      const choose = message?.voiceProof && voices.offered(host,message.characterId);
      return `<div class="voice-note-wrap"><div class="voice-note-foot">${choose ?
        '<button type="button" class="btn sm" data-select-voice="' + host.escapeHtml(message.characterId) + '">选择音色后收听</button>' :
        '本条语音暂时无法合成'}</div><p class="voice-text">${host.escapeHtml(text)}</p></div>`;
    }
    const paused = current?.key === item.key && current.paused && current.ready;
    const on = current?.key === item.key && !paused, loading = on && current.loading || making.has(item.key), known = lengths.get(item.key), seconds = known?.seconds || guess(text), transcript = transcripts.get(message.id);
    const open = transcript === "open", pending = transcript === "pending";
    const problem = !paused && !known && !fresh.has(item.key) && !loading && prepareFailures.get(item.key);
    const hint = paused ? "已暂停 · 点按继续" : problem === "voice_receipt_unknown" ? "上次合成结果待核对"
      : problem === "voice_output_unavailable" ? "暂时无法播放 · 可转文字" : problem ? "合成失败 · 点按重试，百炼计费"
      : known || fresh.has(item.key) || loading ? "AI 语音" : "点按合成收听 · 百炼计费";
    const label = open ? "收起文字" : pending ? "识别中…" : transcript === "failed" ? "读取失败，重试" : "转文字";
    const width = Math.round(Math.min(230, 104 + seconds * 6));
    return `<div class="voice-note-wrap"><button type="button" class="voice-note${problem ? " silent" : on ? " on" : ""}${loading ? " loading" : ""}" data-hear="${host.escapeHtml(item.key)}" style="--w:${width}px" aria-label="${paused ? "从中断处继续听语音" : on && !loading ? "停下" : "听她的语音"}，${time(seconds)}">${iconMarkup(problem ? "soundoff" : on && !loading ? "pause" : "play", true)}<span class="bars" aria-hidden="true">${BARS.slice(0, Math.min(BARS.length, 6 + Math.round(seconds))).map(size => `<i style="--h:${size}%"></i>`).join("")}</span><span class="len">${loading ? "合成中" : known ? time(known.seconds) : time(seconds)}</span></button><span class="voice-note-foot"><em>${hint}</em><button type="button" class="link" data-transcript="${host.escapeHtml(message.id)}" aria-expanded="${open}" aria-busy="${pending}" aria-live="polite" title="显示合成语音的原文，不上传音频"${pending ? " disabled" : ""}>${label}</button></span>${open ? `<p class="voice-text">${host.escapeHtml(text)}</p>` : ""}</div>`;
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
  const automatic = () => voices.autoAllowed(host);
  // This set fences purchases, not successful playback. An unprimed or hidden
  // view cannot consume the turn. Playback is confirmed by the audio clock.
  const attempted = new Set();
  function reservePlayback(item) {
    const id = `${item.characterId}:${item.requestId}:${item.index ?? 0}`;
    if (!mayResume(item) || attempted.has(id)) return false;
    attempted.add(id);
    if (attempted.size > 512) attempted.delete(attempted.values().next().value);
    return true;
  }
  const speaking = () => Boolean(current && !current.paused && !current.loading);
  function paintStage() {
    paintContinue(current);
    const control = document.querySelector('[data-stage-quick="voice"]');
    const on = speaking();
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
    speaking,
    skipSpeech: () => current?.track?.skip(),
    transcript, replayButtons, stopReplay,
    /** Inside a click: browsers let sound start only from one, so the player is opened here for later. */
    prime() { try { context = voices.audioOutput(context); void context.resume().catch(() => {}); } catch { /* No sound here. */ } },
    /** Record on receipt. Listening always requires a tap. */
    arrived(message) {
      const item = lineOf(message);
      if (!item || !canSpeak(item.characterId) || !automatic()) return;
      return prepare(item);
    },
    /** Her first words face to face: recorded before the curtain goes up, so voice and words come together. */
    async ready(message, ms = 450) {
      const item = automatic() && !host.groups()?.gathering ? lineOf(message) : null;
      if (!item || !autoReady(item.characterId)) return false;
      return Promise.race([prepare(item, true), new Promise(resolve => setTimeout(() => resolve(false), ms))]);
    },
    hush, interrupt, paintStage, automatic, async setAutomatic(on) {
      if (on) window.projectSnowVoice.prime();
      const saved = await voices.permitAutomatic(host, on);
      paintStage();
      return saved;
    },
    /** A new sentence face to face. It is read out only when the visitor asked for that. */
    stage(message, live) {
      const item = lineOf(message);
      stageLine = null;
      if (live && item && reservePlayback(item)) {
        // The item owns its playback. A second lookup of the newest visible
        // line can still see the previous turn while this one is being revealed.
        void play(item, { automatic: true, sync:true,
          mouth: host.groups()?.gathering ? null : speaking => host.setMouth(item.requestId, speaking) });
      }
      paintStage();
      return current?.key === item?.key ? current?.track : null;
    },
    /** One person's turn in a gathering. Looking back at an old one only plays what is already paid for. */
    line({ message, live = false, again = false, notify = null, beforeStart = null }) {
      const item = again ? recorded(message) : lineOf(message);
      stageLine = item && { item, notify };
      if (item && (again ? playable() && automatic() : live && reservePlayback(item))) {
        void play(item, { automatic: !again, sync:true, mouth: notify, cachedOnly:again, beforeStart });
      }
      paintStage();
      return current?.key === item?.key ? current?.track : null;
    },
    /** The sound switch on the stage: her voice on or off from now on. */
    async toggleStage() {
      const next = !automatic();
      await window.projectSnowVoice.setAutomatic(next);
    },
    finished: () => current?.finished || Promise.resolve(),
    leave: () => { stageLine = null; hush(); },
    async forget() {
      cacheEpoch++;
      discardGreeting();
      hush();
      lengths.clear(); fresh.clear(); prepareFailures.clear(); transcripts.clear(); attempted.clear();
      storage.removeItem(INDEX);
      try { if ("caches" in window) await caches.delete(fileCache); } catch { /* Browser storage may be disabled. */ }
    } };
  const freeze = () => { frozen = true; visibility(); };
  const resume = () => { frozen = false; visibility(); };
  addEventListener("pagehide", event => { if (event.persisted) freeze(); else hush(); });
  addEventListener("pageshow", resume);
  document.addEventListener("freeze", freeze);
  document.addEventListener("resume", resume);
  document.addEventListener("visibilitychange", visibility);
  host.on("phone-visibility", visibility);
  host.on("history-cleared", ({ all }) => { if (all) void window.projectSnowVoice.forget(); });
  host.on("voices-changed", () => changed());
  host.on("voice-choice-changed", () => {
    if (!automatic() && (current?.automatic || replayOffer)) hush();
    document.querySelectorAll('[role="switch"][aria-label="自动合成语音"]').forEach(control =>
      control.setAttribute("aria-checked", String(automatic())));
    paintStage();
  });
  if (host.state.account?.private_voice) host.emit("voices-changed", {});
  host.renderTimeline({ preserveScroll: true });
  paintStage();
  host.on("account-changed", () => { transcripts.clear(); fresh.clear(); discardGreeting(); hush(); paintStage(); });
  host.emit("voice-changed", {});
}
