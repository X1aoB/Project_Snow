// 她的声音只在两种时候出现：你在通讯器里请她发语音，她回一条语音消息；你们面对面时，她开口就是她的声音。
// 普通的文字消息不能拿来读。声音来自你在她资料卡里抽到的那个（用你自己的百炼账号），或者站内的声音额度。
// 合成过的存在这台设备上，再听不花钱。
// 页面不能播放 blob 地址（安全策略），所以用 Web Audio 解码；顺便按声音大小带动嘴型。
import { voiceReceipt } from "/ui/voice-usage.js";
import { speechTimeline } from "/modules/speech-timeline.js";
import { ask, icon, iconMarkup, toast } from "/ui/dom.js";

const FILES = "project-snow-voice-1", LIMIT = 60 * 1024 * 1024, INDEX = "project-snow-public:voice-files", TAKES = "project-snow-public:voice-takes", AUTO = "project-snow-public:voice-auto";
const PROBLEMS = { payer_daily_limit: "今天用到 20 元了，香港时间 0 点后再来听。", reconciliation_required: "上一句的结果还在查，查清前先不能再合成。", voice_result_unknown: "没有收到结果，这笔先冻结，查清后再结。", voice_not_submitted: "现在合成不了，没有扣钱。过一会儿再点。",
  voice_unavailable: "她的声音还没有准备好。", line_not_hers: "这句读不了，它是登录这个账号之前留下的。", rate_limit_exceeded: "听得太快了，歇一会儿再点。", price_changed: "价格刚刚变了，请再点一次。", network: "网络断了，请再点一次。已经合成的不会重复扣钱。" };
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
  const credit = new Set(host.state.config?.voice?.characters || []), drawn = !credit.size && hasVoices(host);
  if ((!credit.size && !drawn) || window.projectSnowVoice) return;
  const voices = drawn ? await import("/ui/voices.js") : null;
  if (voices) await voices.restoreVoiceLink(host);
  if (window.projectSnowVoice) return;
  voices?.guardVoiceAccess(host);
  const offered = id => voices ? Boolean(voices.keptVoice(host, id)) : credit.has(id);
  // Whether her voice can be made without asking anything first: a kept voice and a Bailian key, or an account for the credit.
  // Only then does she speak on her own; a tap on a voice message still says what is missing.
  const canSpeak = id => voices ? Boolean(voices.keptVoice(host, id) && voices.voiceLine(host) && voices.autoAllowed(host)) : credit.has(id) && Boolean(host.state.account?.signed_in);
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
    const voice = voices ? `:${voices.keptVoice(host, characterId).slice(-12)}` : "";
    return text ? { key: `${requestId}:${index}${voice}`, characterId, requestId, index, text, proof, style: STYLE_OF[message.expressionState] || "neutral" } : null;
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
  async function buy(item, automatic = false, wanted) {
    if (voices) return voices.speak(host, item, { automatic, wanted });
    for (let attempt = 0; ; attempt += 1) {
      const takes = read(TAKES, {}), take = takes[item.key] || 0;
      const receipt = voiceReceipt(host, item.characterId, "speech", `${item.requestId}:${item.index}:${take}`);
      let response;
      try {
        response = await fetch("/public/v2/voice/speak", { method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ character_id: item.characterId, request_id: item.requestId, utterance_index: item.index, text: item.text, proof: item.proof, take }) });
      } catch { receipt(null); throw Error("network"); }
      if (response.ok) {
        const data = await response.arrayBuffer().catch(() => { receipt(null); throw Error("network"); });
        receipt(response, item.text);
        return data;
      }
      const code = (await response.json().catch(() => null))?.detail?.code || "network", again = () => write(TAKES, Object.fromEntries([...Object.entries({ ...takes, [item.key]: take + 1 })].slice(-200)));
      // The same request asks for the same recording; only a finished or refused one needs a new number.
      if (code === "voice_in_progress" && attempt < 20) { await new Promise(resolve => setTimeout(resolve, 1500)); continue; }
      if (code === "voice_not_submitted") again();
      if (code === "voice_audio_gone") {
        if (!await ask({ title: "这句的录音已经不在了", note: "再听要重新合成，会再扣一次，通常不到 1 分钱。", action: "重新合成" })) throw Error("cancelled");
        again();
        continue;
      }
      if (["network", "voice_result_unknown", "voice_in_progress"].includes(code)) receipt(null);
      throw Error(code);
    }
  }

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
    try { last.source?.stop(); } catch { /* Not started yet. */ }
    last.track?.finish();
    last.mouth?.(last.track ? false : null);
    last.done();
    changed();
  }
  const playable = () => !document.hidden && context?.state === "running" && !document.querySelector("dialog[open]")
    && (!host.hasActivities?.() || location.hash === "#chat");
  const autoReady = id => automatic() && canSpeak(id) && playable();
  async function play(item, { mouth = null, automatic = false, sync = false, cachedOnly = false } = {}) {
    hush();
    const valid = cacheGuard();
    // Browsers only let sound start from a click, so the context is opened inside it.
    let done;
    const finished = new Promise(resolve => { done = resolve; }), mine = current = { key: item.key, characterId: item.characterId, loading: true, mouth, done, finished, watch: 0, automatic };
    if (sync) {
      mine.track = speechTimeline(() => { if (current === mine) hush(); });
      mouth?.(false);
    }
    changed();
    try {
      context ||= new AudioContext();
      void context.resume().catch(() => {});
      let saved = fresh.get(item.key) || await kept(item.key);
      // Being recorded already (a voice message that just came in): wait for it instead of paying twice.
      const pending = making.get(item.key);
      if (!saved && pending) {
        await pending;
        saved = fresh.get(item.key) || await kept(item.key);
      }
      // Never follow a failed warm-up with another automatic or overlapping purchase.
      if (!saved && (automatic || pending) && prepareFailures.has(item.key)) {
        throw Error(prepareFailures.get(item.key));
      }
      if (current !== mine) return;
      if (!saved && (cachedOnly || mine.automatic && !autoReady(item.characterId))) throw Error("cancelled");
      const audio = saved || await buy(item, mine.automatic, () => current === mine && (!mine.automatic || autoReady(item.characterId)));
      const buffer = await context.decodeAudioData(audio.slice(0));
      if (!saved && valid()) { hold(item.key, audio); await keep(item.key, audio, buffer.duration, valid); if (!voices) host.emit("credit-changed", {}); }
      if (current !== mine) return;
      if (mine.automatic && !autoReady(item.characterId)) throw Error("cancelled");
      const source = context.createBufferSource(), analyser = context.createAnalyser(), wave = new Float32Array(1024);
      analyser.fftSize = 1024;
      source.buffer = buffer;
      source.connect(analyser).connect(context.destination);
      source.onended = () => { if (current === mine) hush(); };
      Object.assign(mine, { loading: false, source });
      let loud = 0;
      mine.watch = setInterval(() => {
        analyser.getFloatTimeDomainData(wave);
        if (Math.sqrt(wave.reduce((sum, value) => sum + value * value, 0) / wave.length) > .012) loud = performance.now();
        mine.mouth?.(performance.now() - loud < 170);
      }, 70);
      if (context.state !== "running") {
        await Promise.race([context.resume(),new Promise(resolve => setTimeout(resolve,450))]);
        if (current !== mine) return;
        if (context.state !== "running") throw Error("cancelled");
      }
      const at = context.currentTime;
      mine.track?.start(context, at, buffer.duration);
      source.start(at);
      changed();
    } catch (error) {
      if (current === mine) hush();
      // Something she said on her own stays quiet about a missing key or credit; a tap always hears why.
      if (error.message === "cancelled" || mine.automatic && ["insufficient_balance", "sign_in_required", "voice_key_missing", "voice_not_kept", "credential_invalid", "credential_expired", "line_expired"].includes(error.message)) return;
      await explain(error.message);
    }
  }
  async function explain(code) {
    if (voices) {
      if (["voice_key_missing", "credential_invalid", "credential_expired"].includes(code)) { if (await voices.openVoiceKey(host)) toast("保存好了，再点一次就能听。"); return; }
      toast(voices.say(code));
      return;
    }
    if (code === "sign_in_required") { const { openLogin } = await import("/ui/login.js"); await openLogin(host, { why: "声音额度记在账号上，登录后才能用。" }); return; }
    if (code === "insufficient_balance") { if (await ask({ title: "声音额度不够了", note: "一句话通常不到 1 分钱，没用完的随时能退。", action: "去充值" })) host.go("page", "voice"); return; }
    toast(PROBLEMS[code] || "没有听到，请再点一次。已经合成的不会重复扣钱。");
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
          const audio = await buy(item, true, () => valid() && (!forStage || autoReady(item.characterId)));
          context ||= new AudioContext();
          const buffer = await context.decodeAudioData(audio.slice(0));
          if (!valid()) return false;
          hold(item.key, audio);
          await keep(item.key, audio, buffer.duration, valid);
          if (!voices) host.emit("credit-changed", {});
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
      const choose = voices && message?.voiceProof && voices.offered(host,message.characterId);
      return `<div class="voice-note-wrap"><div class="voice-note-foot">${choose ?
        '<button type="button" class="btn sm" data-select-voice="' + host.escapeHtml(message.characterId) + '">选择音色后收听</button>' :
        '本条语音暂时无法合成'}</div><p class="voice-text">${host.escapeHtml(text)}</p></div>`;
    }
    const on = current?.key === item.key, loading = on && current.loading || making.has(item.key), known = lengths.get(item.key), seconds = known?.seconds || guess(text), transcript = transcripts.get(message.id);
    const open = transcript === "open", pending = transcript === "pending";
    const label = open ? "收起文字" : pending ? "识别中（本机模拟）" : transcript === "failed" ? "读取失败，重试" : "转文字";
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
  const automatic = () => (!voices || voices.autoAllowed(host)) && ["on", "true", "1"].includes(storage.getItem(AUTO) ?? (voices ? "on" : "off"));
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
    offered, asks: requestsVoice, supports: id => voices ? voices.offered(host,id) : offered(id),
    choose: id => voices?.openChoice(host,id),
    expects: id => Boolean(autoReady(id)),
    skipSpeech: () => current?.track?.skip(),
    transcript,
    /** Inside a click: browsers let sound start only from one, so the player is opened here for later. */
    prime() { try { context ||= new AudioContext(); void context.resume().catch(() => {}); } catch { /* No sound here. */ } },
    /** Record on receipt. Listening always requires a tap. */
    arrived(message) {
      const item = lineOf(message);
      if (!item || !canSpeak(item.characterId) || (voices && !automatic())) return;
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
    line({ message, live = false, again = false, notify = null }) {
      const item = lineOf(message);
      stageLine = item && { item, notify };
      if (item && autoReady(item.characterId) && (live || again && lengths.has(item.key))) {
        void play(item, { automatic: true, sync:true, mouth: notify, cachedOnly:again });
      }
      paintStage();
      return current?.key === item?.key ? current?.track : null;
    },
    /** The sound switch on the stage: her voice on or off from now on. */
    async toggleStage() {
      const next = !automatic();
      if (next) window.projectSnowVoice.prime();
      if (voices && !await voices.permitAutomatic(host, next)) return;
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
  addEventListener("pagehide", () => hush());
  document.addEventListener("visibilitychange", () => { if (document.hidden) hush(); });
  host.on("history-cleared", ({ all }) => { if (all) void window.projectSnowVoice.forget(); });
  host.on("voices-changed", () => changed());
  if (host.state.account?.private_voice) host.emit("voices-changed", {});
  host.renderTimeline({ preserveScroll: true });
  paintStage();
  host.on("account-changed", () => { transcripts.clear(); fresh.clear(); hush(); paintStage(); });
  host.emit("voice-changed", {});
}
