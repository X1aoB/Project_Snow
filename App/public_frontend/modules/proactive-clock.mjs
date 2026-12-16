// Wall time is for quiet hours and the tone of an invitation. Intervals are
// elapsed time, shared across devices by the server, independent of DST.
export const MINUTE = 60000;
const VALID_TIME = /^(?:[01]\d|2[0-3]):[0-5]\d$/;
const DEFAULT = { enabled: true, start: "00:00", end: "08:00", timeZone: "local" };
const clocks = new Map();

function clock(zone) {
  if (!clocks.has(zone)) {
    const value = new Intl.DateTimeFormat("en-GB", { timeZone: zone, hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
    if (clocks.size >= 12) clocks.clear();
    clocks.set(zone, value);
  }
  return clocks.get(zone);
}

export function quietHours(preferences) {
  const input = preferences?.viewPreferences?.quietHours;
  if (!input) return { ...DEFAULT };
  let { start, end, timeZone } = input;
  if (!VALID_TIME.test(start) || !VALID_TIME.test(end) || start === end) ({ start, end } = DEFAULT);
  if (typeof timeZone !== "string" || !timeZone || timeZone.length > 80) timeZone = "local";
  if (timeZone !== "local") {
    try { clock(timeZone); } catch { timeZone = "local"; }
  }
  return { start, end, timeZone, enabled: input.enabled !== false };
}

export function invitationTime(preferences, now = Date.now()) {
  const { enabled, start, end, timeZone } = quietHours(preferences);
  const date = new Date(now);
  const time = timeZone === "local"
    ? [date.getHours(), date.getMinutes()].map(n => String(n).padStart(2, "0")).join(":")
    : clock(timeZone).format(date);
  const quiet = enabled && (start < end ? time >= start && time < end : time >= start || time < end);
  return { quiet, hour: Number(time.slice(0, 2)), time };
}

export const delayMinutes = (min, max) => Math.round((min + Math.random() * (max - min)) * MINUTE);

// Never flush a backlog after a night away. Keep the previously drawn time
// across reloads. A legacy visit may already have spent one or more slots.
export function nextInvitation(before, now = Date.now()) {
  if (Number.isFinite(before?.nextAt) && before.nextAt >= now - 15 * MINUTE && before.nextAt <= now + 130 * MINUTE)
    return before.nextAt;
  const recent = Number.isFinite(before?.startedAt) && before.asked?.length && before.startedAt <= now
    && before.startedAt > now - 30 * MINUTE;
  return (recent ? before.startedAt + 30 * MINUTE : now) + delayMinutes(1, 8);
}
