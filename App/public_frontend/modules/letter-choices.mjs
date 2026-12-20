export function freeToWrite(host, id, now = Date.now(), presence = host.worldPresence(), here = host.here()) {
  // They may move or start chatting while we are looking up the shared schedule.
  const location = presence[id]?.location;
  const last = host.state.threads.get(id)?.messages.at(-1)?.createdAt || 0;
  return Boolean(location && location !== here && !host.signedPendingRendezvous(id).value &&
    !host.unread(id) && now - last > 2 * 3600000);
}
/** Whoever has been talking to the visitor lately is likelier to write; anybody may. */
export function whoMightWrite(host, now = Date.now()) {
  const here = host.here(), presence = host.worldPresence();
  return host.state.characters.map(({ character_id: id }) => {
    const last = host.state.threads.get(id)?.messages.at(-1)?.createdAt || 0, days = last ? (now - last) / 86400000 : Infinity;
    const free = freeToWrite(host, id, now, presence, here);
    return { id, order: free ? Math.random() ** (1 / (days < 3 ? 6 : days < 14 ? 3 : last ? 1.5 : 1)) : -1 };
  }).filter(item => item.order >= 0).sort((a, b) => b.order - a.order).map(item => item.id);
}

export function letterHistory(host, thread) {
  return thread.messages.filter(message => message.status === "sent" && !message.partial).slice(-6).map(message => ({
    role: message.role, communication_channel: message.communicationChannel, content_blocks: host.wireBlocks(message.contentBlocks), created_at: new Date(message.createdAt).toISOString() }));
}
