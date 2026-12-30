// Read the decoded samples before start() transfers them to the playback graph.
// This is the same recording the listener hears. No microphone, second decode,
// network request or copy of the recording. Keep only one RMS value per 20 ms.
export function speechEnvelope(buffer) {
  const { length, sampleRate, numberOfChannels } = buffer;
  if (!Number.isSafeInteger(length) || length < 1 || !Number.isFinite(sampleRate) ||
      sampleRate < 1000 || !(numberOfChannels > 0) || !buffer.getChannelData) return null;
  const step = Math.round(sampleRate / 50);
  const levels = new Float32Array(Math.ceil(length / step));
  let peak = 0;
  try {
    for (let c = 0; c < Math.min(2, numberOfChannels); ++c) {
      const data = buffer.getChannelData(c);
      if (data.length !== length) return null;
      for (let start = 0, i = 0; start < length; start += step, ++i) {
        const end = Math.min(start + step, length);
        let sum = 0;
        for (let j = start; j < end; ++j) sum += data[j] * data[j];
        const rms = Math.sqrt(sum / (end - start));
        if (rms > levels[i]) levels[i] = rms;
        if (rms > peak) peak = rms;
      }
    }
  } catch { return null; }
  const threshold = Math.min(.008, Math.max(.0005, peak * .05));
  return seconds => {
    if (!(seconds >= 0 && seconds < length / sampleRate)) return false;
    const i = Math.floor(seconds * sampleRate / step);
    // A short consonant can fall between two 50 ms ticks.
    return levels[i] > threshold || levels[i - 1] > threshold || levels[i - 2] > threshold;
  };
}

// One clock per signed line. AudioContext time freezes when playback is suspended.
// Length here is a UTF-16 offset into the same string the pager measured.
export function speechTimeline(stop, schedule = globalThis) {
  let audio = null, start = 0, duration = 0, button = null, closed = false, slow, timeout;
  let announce;
  const ready = new Promise(resolve => { announce = resolve; });
  let sourceText = "", offsets = [], weights = [], total = 0;
  function clear() {
    schedule.clearTimeout(slow);
    schedule.clearTimeout(timeout);
    button?.remove();
    button = null;
  }
  function finish() {
    closed = true;
    announce(false);
    clear();
  }
  function skip() {
    if (closed) return;
    finish();
    stop();
  }
  slow = schedule.setTimeout(() => {
    if (closed || audio || typeof document === "undefined") return;
    button = document.createElement("button");
    button.type = "button";
    button.className = "speech-text-now";
    button.textContent = "先看文字";
    button.onclick = event => { event.stopPropagation(); skip(); };
    document.querySelector(".stage-quick-menu")?.prepend(button);
  }, 4000);
  // While a provider is slow the reader may switch to text. A late success
  // stays in the cache and can never start over the next speaker.
  timeout = schedule.setTimeout(skip, 25000);
  function measure(text) {
    sourceText = text; total = 0; offsets = []; weights = [];
    const chunks = globalThis.Intl?.Segmenter ? new Intl.Segmenter("zh", {granularity:"grapheme"}).segment(text) : Array.from(text);
    let end = 0;
    for (const it of chunks) {
      const s = it.segment ?? it;
      weights.push(total);
      total += /[。！？…!?\n]/.test(s) ? 2.35 : /[，、：；,;:]/.test(s) ? 1.55 : /[\s“”‘’「」]/.test(s) ? .16 : 1;
      offsets.push(end += s.length);
    }
  }
  return {
    ready,
    start(context, at, seconds) { if (!closed) { clear(); audio = context; start = at; duration = seconds; announce(true); } },
    // The clip is decoded, but iOS requires a gesture before it can play.
    // The player's continue/skip buttons now own this wait, not the provider timer.
    hold: clear, finish, skip,
    get done() { return closed; },
    get started() { return Boolean(audio); },
    get waiting() { return !audio && !closed; },
    offset(text) {
      if (closed) return text.length;
      if (!audio || audio.currentTime < start) return 0;
      if (text !== sourceText) measure(text);
      const weight = total * Math.min(1, (audio.currentTime - start) / Math.max(.001,duration));
      let lo = 0, hi = weights.length;
      while (lo < hi) {
        const mid = (lo + hi) >>> 1;
        if (weights[mid] <= weight) lo = mid + 1; else hi = mid;
      }
      return offsets[lo - 1] || 0;
    }
  };
}
