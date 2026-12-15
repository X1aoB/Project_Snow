// Local receipts only. Neither text nor provider IDs belong in usage statistics.
// BYOK operations really run on each new request. Wallet re-downloads use the
// same server take and must never count as a second synthesis.
import { dayKey } from "/ui/dom.js";

const PREFIX = "voice_usage_v1:";
const empty = () => ({ speech: 0, preview: 0, draw: 0, characters: 0, missing: 0, uncertain: 0 });
const fields = Object.keys(empty());
let saving = Promise.resolve();

export function voiceReceipt(host, characterId, kind, take = "") {
  const { historyEpoch: epoch, account } = host.state, session = account?.session_id, day = dayKey();
  const current = () => host.state.historyEpoch === epoch && host.state.account?.session_id === session && !host.state.changingAccount;
  const key = PREFIX + (take ? `paid:${characterId}:${take}` : `${day}:${characterId}`);
  let finished = false;
  return (response, fallbackText) => {
    if (finished || !current()) return;
    finished = true;
    // Never delay playback or retry a charge because of a local write error.
    const length = Number(response?.headers?.get("X-Snow-Voice-Characters")) || Array.from(fallbackText || "").length;
    saving = saving.then(async () => {
      if (!current()) return;
      const previous = await host.storeGet("app_state", key);
      if (!current() || take && previous?.speech) return;
      const values = !take && previous ? { ...previous } : { key, day, characterId, ...empty() };
      if (response) {
        values[kind]++;
        if (kind !== "draw") {
          if (Number.isSafeInteger(length) && length > 0) values.characters += length;
          else values.missing++;
        }
      } else values.uncertain++;
      await host.storePut("app_state", values);
    }).catch(() => {});
  };
}

export async function voiceUsage(host, days) {
  await saving;
  const people = new Map(), total = empty();
  for (const entry of await host.storeAll("app_state")) {
    if (!entry.key?.startsWith(PREFIX) || !days.has(entry.day) || !entry.characterId) continue;
    const row = people.get(entry.characterId) || { characterId: entry.characterId, ...empty() };
    for (const name of fields) {
      const amount = entry[name];
      if (Number.isSafeInteger(amount) && amount > 0) { row[name] += amount; total[name] += amount; }
    }
    people.set(row.characterId, row);
  }
  return { total, rows: [...people.values()].sort((a, b) => (b.speech + b.preview) - (a.speech + a.preview)) };
}
