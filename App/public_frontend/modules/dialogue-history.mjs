// Keep the original rows in IndexedDB. Pins are message keys, never copies of their contents.
const independent = new Set(["letter", "proactive_reminder", "presence_arrival", "activity"]);
export function restorePins(threads, messages) {
  const indexed = new Map(threads.map(t => [t.characterId, t]));
  const latest = new Map();
  for (const m of messages) {
    const thread = indexed.get(m.characterId);
    if (!thread || m.status !== "sent" || m.partial || m.conversationSegmentId !== thread.conversationSegmentId) continue;
    const type = origin(m);
    if (!type || type === "activity") continue;
    const key = type === "encounter" ? type : type === "presence_arrival" ? "arrival" : "letter";
    const cursor = m.characterId + key;
    if ((latest.get(cursor) || 0) > m.createdAt) continue;
    latest.set(cursor, m.createdAt);
    (thread.historyPins ||= {})[key] = m.id;
  }
}

export async function memberContext(host, group, input, context) {
  if (!host.feature?.("shared_memory") || !host.historyForMember) return;
  const people = input.gathering?.participants || group.members;
  const links = {}, memories = {};
  const fresh = group.siteDay !== context.site_day && context.continuity_decision === "start_today";
  await Promise.all(people.map(async cid => {
    const { thread, receipts, load, decision } = await host.historyForMember(cid);
    if (!input.opening) {
      const floor = fresh ? context.site_day : group.segmentStartDay;
      const common = receipts.filter(({memory:m}) => m?.memory_id?.startsWith("g:") && m.segment_id === group.groupId &&
        (!floor || m.occurred_at?.slice(0,10) >= floor));
      if (common.length) memories[cid] = common.slice(-6).reverse();
    }
    if (host.capability()?.dialogue_history !== true || !thread?.messages.length ||
        thread.localDayKey !== context.local_day_key && decision === "start_today") return;
    const rows = await historyRows(thread, "", load);
    const candidates = [rows.findLast(m => m.dialogueLink), rows.findLast(m => m.encounter && m.dialogueLink)];
    const signed = [...new Set(candidates.filter(Boolean).map(m => m.dialogueLink)
      .filter(link => typeof link === "string" && link.length <= 768 && /^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]{43}$/.test(link)))];
    if (signed.length) links[cid] = signed;
  }));
  if (Object.keys(memories).length) context.memories = memories;
  if (Object.keys(links).length) context.speakerLinks = links;
}
export function origin(message) {
  if (message.role !== "assistant" || !independent.has(message.source)) return;
  if ((message.communicationChannel === "text") !== ["letter", "proactive_reminder"].includes(message.source)) return;
  return message.source === "presence_arrival" && message.encounter ? "encounter" : message.source;
}

export async function historyRows(thread, excluded, load) {
  const { characterId, conversationSegmentId: segment, messages } = thread;
  const valid = m => m && m.id !== excluded && m.conversationSegmentId === segment && m.characterId === characterId &&
    m.status === "sent" && !m.partial && m.source !== "scene_action" && !m.anonymous;
  const recent = messages.slice(-60).filter(valid);
  const ids = new Set(recent.map(m => m.id));
  const older = await Promise.all(Object.values(thread.historyPins || {}).slice(0, 3)
    .filter(id => typeof id === "string" && !ids.has(id)).map(load));
  const rows = [...older.filter(m => valid(m) && origin(m)), ...recent].sort((a,b) => a.createdAt - b.createdAt);
  // Preserve whole exchanges. Reserve eight newest turns before older anchors.
  const turns = [];
  let user;
  for (const m of rows) {
    if (m.role === "user") { user = m; continue; }
    if (m.role !== "assistant") continue;
    turns.push(user && !origin(m) && user.communicationChannel === m.communicationChannel &&
      (!user.requestId || !m.requestId || user.requestId === m.requestId) ? [user, m] : [m]);
    user = null;
  }
  const keep = new Set(turns.slice(-8));
  for (const match of [
    m => origin(m) === "encounter",
    m => ["letter", "proactive_reminder"].includes(origin(m)),
    m => m.communicationChannel === "text",
    m => m.communicationChannel === "in_person"
  ]) {
    const turn = turns.findLast(pair => match(pair.at(-1)));
    if (turn) keep.add(turn);
  }
  for (let i = turns.length - 1; i >= 0 && keep.size < 12; --i) keep.add(turns[i]);
  return turns.filter(pair => keep.has(pair)).flat();
}
