// Only a card with a matching draw receipt is eligible for bulk adoption.
// Legacy, recovered and individually-drawn voices remain individually selectable.
const roundPattern = /^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/i;
const valid = id => typeof id === "string" && roundPattern.test(id);
export function latestRound(voices) {
  let last = 0, id = "";
  for (const entry of Object.values(voices)) {
    for (const item of entry.hand || []) {
      if (valid(item.round_id) && Number.isFinite(item.at) && item.at > last) {
        last = item.at;
        id = item.round_id;
      }
    }
  }
  return id;
}

export function readyChoices(voices, round) {
  if (!valid(round)) return [];
  const choices = [];
  for (const [character_id, entry] of Object.entries(voices)) {
    const cards = (entry.hand || []).filter(item => item.round_id === round);
    if (cards.length !== 1 || entry.pending) continue;
    const [card] = cards;
    if (!card.voice || card.state !== "ready" || entry.kept === card.voice) continue;
    choices.push({ character_id, voice_id: card.voice, previous: entry.kept || "" });
  }
  return choices;
}

export function adoptVoices(voices, round, choices, now = Date.now()) {
  const available = new Map(readyChoices(voices, round).map(choice => [choice.character_id, choice]));
  const updated = { ...voices };
  if (!choices.length || choices.length > 22) throw Error("voice_conflict");
  for (const { character_id: id, voice_id: voice, previous } of choices) {
    const choice = available.get(id);
    if (!choice || choice.voice_id !== voice || previous !== choice.previous) throw Error("voice_conflict");
    available.delete(id);
    const entry = voices[id], kept = entry.hand.find(item => item.voice === voice);
    const hand = entry.hand.filter(item => item.voice !== voice);
    if (previous) hand.unshift({ voice: previous, state: "ready", saved: true, at: now,
      clip: entry.kept_clip || "previous" });
    updated[id] = { kept: voice, kept_clip: kept.clip, hand, pending: false, paused: false };
  }
  return updated;
}
