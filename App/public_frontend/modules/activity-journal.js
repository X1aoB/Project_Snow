// One writer, one local notebook per owner. Never merge into synced chat rows or export API credentials.
const keyOf = host => {
  const me = host.state.account;
  return "activity_book_v1:" + (me?.signed_in ? me.records?.owner_tag || me.history_scope || "session-" + me.session_id : "guest");
};
const empty = () => ({ entries: [], rounds: [], seen: [] });
const current = new WeakMap();

export function readBook(host) {
  const book = current.get(host);
  return book?.key === keyOf(host) && book.epoch === host.state.historyEpoch ? book.value : empty();
}
export function memoriesFor(host, cid) {
  return readBook(host).entries.filter(entry => entry.people.includes(cid) && entry.kind !== "story")
    .map(entry => entry.memories?.[cid]).filter(Boolean).slice(0, 3).reverse();
}
export function session(host) {
  const book = current.get(host);
  if (!book || readBook(host) !== book.value) throw Error("history_busy");
  return book;
}
export function active(host, book) {
  return current.get(host) === book && book.key === keyOf(host) && book.epoch === host.state.historyEpoch;
}

export function writeBook(host, book, operation) {
  const result = book.chain.then(async () => {
    if (!active(host, book) || !host.state.writerOwned) throw Error("history_busy");
    const next = structuredClone(book.value);
    operation(next);
    next.entries = next.entries.slice(0, 150);
    next.seen = next.seen.slice(0, 90);
    if (host.canRecordNotebook()) {
      await host.saveFeatureState(book.key, next);
      book.saved = next;
    } else {
      // A guest can finish a game in memory and delete existing notes. Never persist a
      // new draft, card or seen marker through an unrelated edit after losing the line.
      const saved = book.saved;
      if (next.entries.some(item => !saved.entries.some(old => old.id === item.id))) throw Error("notebook_locked");
      const remaining = {
        entries: saved.entries.filter(old => next.entries.some(entry => entry.id === old.id)),
        rounds: saved.rounds.filter(old => next.rounds.some(round => round.id === old.id)),
        seen: saved.seen.filter(old => next.seen.some(item => item.slot === old.slot && item.card === old.card)),
      };
      if (Object.keys(remaining).some(name => remaining[name].length !== saved[name].length)) {
        await host.saveFeatureState(book.key, remaining);
        book.saved = remaining;
      }
    }
    if (!active(host, book)) throw Error("history_busy");
    book.value = next;
    host.emit("activities-changed");
  });
  book.chain = result.catch(() => {});
  return result;
}
export function ensureBook(host, reset = false) {
  const book = current.get(host), key = keyOf(host);
  if (!reset && book && active(host, book)) return book.ready;
  const next = { key, value: empty(), epoch: host.state.historyEpoch, chain: Promise.resolve() };
  current.set(host, next);
  next.ready = host.storeGet("app_state", key).then(record => {
    if (!active(host, next)) return;
    if (record) {
      if (!["entries","rounds","seen"].every(k => Array.isArray(record[k]))) throw Error("activity_book_invalid");
      next.value = record;
    }
    next.saved = next.value;
    host.emit("activities-changed");
  }).catch(error => {
    // Allow the next read to retry. Never overwrite an unreadable notebook with an empty one.
    if (current.get(host) === next) current.delete(host);
    throw error;
  });
  return next.ready;
}

export function saveRound(host, book, round, { remove = false, entry = null } = {}) {
  const data = structuredClone(round);
  return writeBook(host, book, value => {
    const previous = value.rounds.find(item => item.scope === data.scope);
    if ((previous?.id || "") !== (data.version ? data.id : "") || (previous?.version || 0) !== (data.version || 0)) throw Error("activity_changed");
    value.rounds = value.rounds.filter(item => item.scope !== data.scope);
    if (!remove) value.rounds.unshift({ ...data, version: (data.version || 0) + 1 });
    if (entry) {
      if (!host.canRecordNotebook()) throw Error("notebook_locked");
      value.entries.unshift(entry);
      if (entry.slot) value.seen.unshift({ slot: entry.slot, card: entry.card, people: entry.people });
    }
  }).then(() => { round.version = (data.version || 0) + 1; });
}

export async function clearActivities(host, streams) {
  await ensureBook(host);
  const book = session(host);
  const remove = item => streams.includes(item.scope) || item.room?.id && streams.includes("group:" + item.room.id)
    || [...item.people, ...(item.room?.members || [])].some(id => streams.includes("thread:" + id));
  if (!["entries", "rounds", "seen"].some(name => book.value[name].some(remove))) return;
  await writeBook(host, book, value => {
    for (const name of ["entries", "rounds", "seen"]) value[name] = value[name].filter(item => !remove(item));
  });
}

export function installBook(host) {
  const refresh = () => void ensureBook(host, true).catch(() => {});
  host.on("account-changed", () => { void ensureBook(host).catch(() => {}); });
  host.on("history-cleared", change => { if (change.all) refresh(); });
  host.on("history-changed", () => { if (!host.state.writerOwned) refresh(); });
  return ensureBook(host);
}
