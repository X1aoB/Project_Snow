// 在聊天内容里找一个词。只读这台设备上的记录。
const LIMIT = 40, AROUND = 14;
const fold = value => String(value || "").normalize("NFKC").toLocaleLowerCase("zh-CN");

function excerpt(text, query) {
  const flat = text.replace(/\s+/g, " "), at = fold(flat).indexOf(query);
  // Folding can change lengths; without an exact position the beginning is shown.
  if (at < 0 || fold(flat).length !== flat.length) return { before: flat.slice(0, AROUND * 2), match: "", after: "" };
  const start = Math.max(0, at - AROUND);
  return { before: (start ? "……" : "") + flat.slice(start, at), match: flat.slice(at, at + query.length), after: flat.slice(at + query.length, at + query.length + AROUND * 2) };
}

export async function findMessages(query, sources) {
  const wanted = fold(query);
  if (!wanted) return [];
  const [single, groups] = await Promise.all([sources.single(), sources.groups()]);
  const hits = single.filter(message => fold(message.content).includes(wanted)).map(message => ({
    characterId: message.characterId, messageId: message.id, at: message.createdAt, ...excerpt(message.content, wanted) }));
  for (const hit of groups) hits.push({ groupId: hit.groupId, messageId: hit.messageId, title: hit.groupTitle, at: Date.parse(hit.createdAt) || 0, ...excerpt(hit.text, wanted) });
  return hits.sort((a, b) => b.at - a.at).slice(0, LIMIT);
}
