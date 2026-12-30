// A tap is a hint, not a receipt. Both shells use the same signed-in lookup
// and exact local message. Never ask a model to generate missing content.
const uuid = /^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/;
const valid = value => typeof value === "string" && uuid.test(value);

export async function letterTarget(host, eventId, current, expectedRoom = undefined) {
  const { state } = host, session = state.account?.session_id, epoch = state.historyEpoch;
  const ready = () => current() && state.account?.signed_in && state.account.session_id === session &&
    !state.account.account?.purge_after_ms && !state.changingAccount && epoch === state.historyEpoch;
  if (!session || !valid(eventId) || !ready()) return null;
  try {
    const result = await host.v2("/notifications/events/" + eventId + "?message=1", {
      method: "GET", headers: { "X-Snow-Record-Session": session },
      cache: "no-store", redirect: "error", timeoutMs: 8000,
    });
    const id = result?.message_id, room = result?.room;
    if (!ready() || result?.event_id !== eventId || result.kind !== "thread" ||
        typeof room !== "string" || !/^[\w.-]{1,96}$/.test(room) || !host.characterById(room) ||
        (expectedRoom !== undefined && room !== expectedRoom) || typeof id !== "string" ||
        !id.startsWith("proactive:") || !valid(id.slice(10))) return null;
    if (await host.background?.pull(true) !== true || !ready()) return null;
    const message = await host.storeGet("messages", id);
    if (!ready() || message?.id !== id || message.characterId !== room || message.requestId !== id.slice(10) ||
        message.source !== "letter" || message.role !== "assistant" || message.status !== "sent") return null;
    return { event_id: eventId, kind: "thread", room };
  } catch { return null; }
}

export async function openPhoneLetter(host, detail, current) {
  const { room, remote, kind, eventId } = detail;
  const target = kind === "thread" && remote === true && typeof room === "string" &&
    await letterTarget(host, eventId, current, room);
  if (!current()) return;
  if (target) await host.openCharacter(target.room);
  else host.go("list", "", { replace: true });
}

const roomId = value => typeof value === "string" && /^[A-Za-z0-9_-]{1,56}$/.test(value);
function timestamp(at) {
  if (Number.isSafeInteger(at)) return at;
  if (typeof at !== "string" || at.length > 40) return 0;
  if (/^\d+$/.test(at)) return Number(at);
  return at.includes("T") && /(?:Z|[+-]\d\d:\d\d)$/.test(at) ? Date.parse(at) : 0;
}

// Mirror the records service's incoming-message projection. A surviving
// conversation, an old outgoing row, or a letter cannot stand in for this tap.
function incoming(row, kind, room, at, host) {
  if (timestamp(row?.createdAt) !== at || !row.id || typeof row.id !== "string" ||
      row.partial || row.imported || row.importedAt || row.createdAtEstimated ||
      !roomId(row.characterId) || !host.characterById(row.characterId) ||
      ![undefined, "chat", "proactive_reminder"].includes(row.source) ||
      row.id.startsWith("proactive:") && row.source !== "proactive_reminder" ||
      ![undefined, "text"].includes(row.channel) || ![undefined, "text"].includes(row.communicationChannel) ||
      !Array.isArray(row.contentBlocks) || !row.contentBlocks.some(b => b?.type === "sticker" ||
        b?.type === "message" && typeof b.text === "string" && b.text.trim())) return false;
  if (kind === "thread") return !row.groupId && row.characterId === room &&
    row.role === "assistant" && row.status === "sent";
  return row.groupId === room && row.role === "character" && row.status === "final" &&
    (!("requestId" in row || "utteranceIndex" in row) || typeof row.requestId === "string" && row.requestId &&
      Number.isSafeInteger(row.utteranceIndex) && row.utteranceIndex >= 0 &&
      row.id === row.requestId + ":" + row.utteranceIndex);
}

async function threadRows(host, openDB, room, at, ready) {
  const db = await openDB();
  if (!ready() || !db || db.name !== host.storageName("project-snow-public")) return [];
  return new Promise((resolve, reject) => {
    const tx = db.transaction("messages", "readonly");
    const request = tx.objectStore("messages").index("by_character_created").getAll([room, at], 2);
    tx.oncomplete = () => resolve(request.result);
    tx.onabort = tx.onerror = () => reject(Error("storage_unavailable"));
  });
}

export async function recordTarget(host, notice, current, synchronize, openDB) {
  const { kind, room, created_ms: at, cursor } = notice;
  const state = host.state, session = state.account?.session_id;
  const ready = () => current() && session && state.account?.signed_in && state.account.session_id === session &&
    !state.account.account?.purge_after_ms && !state.changingAccount && state.account.records?.enabled &&
    state.storageAvailable && state.writerOwned && !state.cloud?.paused && host.foreground() &&
    at >= Date.now() - 6 * 3600000 && at <= Date.now() + 120000;
  try {
    if (Object.keys(notice).sort().join() !== "created_ms,cursor,kind,room" ||
        !["thread", "group"].includes(kind) || !roomId(room) || !Number.isSafeInteger(at) || at <= 0 ||
        !ready() || await synchronize(cursor, ready) !== true || !ready()) return null;
    const epoch = state.historyEpoch;
    const same = () => ready() && epoch === state.historyEpoch;
    let rows;
    if (kind === "thread") {
      if (!host.characterById(room)) return null;
      rows = await threadRows(host, openDB, room, at, same);
    } else {
      const groups = host.groups?.(), store = groups?.client?.store;
      if (!host.groupHistoryAvailable() || !store || store.memory ||
          store.database !== host.storageName("project-snow-public-groups")) return null;
      const data = await store.state(room);
      if (!same() || groups !== host.groups() || !host.groupHistoryAvailable() || store.memory ||
          data.meta?.clearPending || !data.groups?.some(g => g.groupId === room) ||
          !groups.rows().some(g => g.id === room && !g.muted)) return null;
      rows = data.messages.filter(row => timestamp(row.createdAt) === at);
    }
    if (same() && rows.length === 1 && incoming(rows[0], kind, room, at, host)) return { kind, room };
  } catch { /* A disconnected or inaccessible store cannot prove a destination. */ }
  return null;
}
