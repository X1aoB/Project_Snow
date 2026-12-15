// Start timing only once a verified bubble is ready. Network and replay time
// do not count as typing. The same request is paced identically after recovery.
const segmenter = typeof Intl.Segmenter === "function" ? new Intl.Segmenter(undefined, { granularity: "grapheme" }) : null;
export function typingDelay(block, request, index = 0) {
  if (block?.type === "sticker") return 580;
  const text = String(block?.text || "").trim();
  let n = 0, pauses = 0;
  for (const entry of segmenter ? segmenter.segment(text) : text) {
    const ch = entry.segment ?? entry;
    if (/[，。！？、；…,.!?\n]/u.test(ch)) pauses++;
    else if (/\S/u.test(ch)) n++;
    if (n + pauses >= 70) break;
  }
  // Slight, stable variation. A single long paragraph never holds up the next
  // bubble indefinitely. Reduced-motion users get the same pauses without motion.
  let seed = 17;
  for (const ch of String(request) + "/" + index) seed = Math.imul(seed ^ ch.codePointAt(0), 16777619);
  const beat = 86 + ((seed >>> 0) % 19);
  return Math.min(4700, Math.max(640, 400 + n * beat + Math.min(pauses, 4) * 138 + (index > 0 ? 150 : 0)));
}
