// 更新内容和生日，来自一份静态文件 announcements.json。
const READ_KEY = "project-snow-public:announcements:read:v1", DAY = 86400000;
const shanghaiDay = (time = Date.now()) => new Date(time + 8 * 3600000).toISOString().slice(0, 10);
const keyOf = update => `update:${update.id}:${update.updated_at || update.published_at}`;
let pending = null;

function readFeed(payload) {
  if (payload?.schema_version !== 1 || payload.timezone !== "Asia/Shanghai" || !Array.isArray(payload.updates) || !Array.isArray(payload.birthdays)) throw new Error("invalid_announcement_feed");
  // Older cached feeds used the title for the version. Keep connector versions
  // inside a notice independent of the app's retired 1.x release history.
  const updates = payload.updates.filter(item => item?.id && typeof item.title === "string"
    && !/^v?1\.\d+\.\d+\b/i.test(item.version || item.title.trim())
    && Array.isArray(item.items) && Number.isFinite(Date.parse(item.published_at)))
    .sort((a, b) => Date.parse(b.published_at) - Date.parse(a.published_at));
  const birthdays = payload.birthdays.filter(item => {
    const date = new Date(Date.UTC(2024, item?.month - 1, item?.day)); // 2024 has a 29 February.
    return item?.character_id && typeof item.display_name === "string" && date.getUTCMonth() + 1 === item.month && date.getUTCDate() === item.day;
  });
  return { updates, birthdays };
}
/** Read once per visit; a failed read may be tried again. */
export function loadFeed(config) {
  pending ||= fetch("/announcements.json", { credentials: "same-origin" }).then(response => {
    if (!response.ok) throw new Error("announcements_unavailable");
    return response.json();
  }).then(readFeed).catch(error => { pending = null; throw error; });
  // The same cached feed serves the home card and the full update history.
  // Only show an invitation to draw a voice when this server actually offers it.
  return pending.then(feed => {
    const updates = feed.updates.filter(item => !item.requires ||
      (item.requires === "voice_draw" && config?.voice_draw?.characters?.length));
    return { ...feed, updates, allUpdates: feed.updates };
  });
}
export const published = (feed, now = Date.now()) => feed.updates.filter(item => Date.parse(item.published_at) <= now);
export function birthdaysToday(feed, now = Date.now()) {
  const [, month, day] = shanghaiDay(now).split("-").map(Number);
  return feed.birthdays.filter(item => item.month === month && item.day === day);
}
export function daysUntil(birthday, now = Date.now()) {
  const today = Date.parse(shanghaiDay(now)), year = Number(shanghaiDay(now).slice(0, 4));
  for (let ahead = 0; ahead <= 8; ahead += 1) {
    const date = new Date(Date.UTC(year + ahead, birthday.month - 1, birthday.day));
    if (date.getUTCDate() === birthday.day && date.getTime() >= today) return Math.round((date.getTime() - today) / DAY);
  }
  return null;
}

function receipts(storage) {
  try { const value = JSON.parse(storage.getItem(READ_KEY) || "[]"); return Array.isArray(value) ? value.filter(key => typeof key === "string" && key.length < 256) : []; }
  catch { return []; }
}
export function unreadUpdate(feed, storage) {
  const latest = published(feed)[0];
  return latest && !receipts(storage).includes(keyOf(latest)) ? latest : null;
}
export function markUpdateRead(feed, storage) {
  const latest = published(feed)[0];
  if (!latest) return;
  const visible = new Set((feed.allUpdates || feed.updates).map(keyOf));
  storage.setItem(READ_KEY, JSON.stringify([...new Set([...receipts(storage).filter(id => visible.has(id)), keyOf(latest)])].slice(-200)));
}
