// One visible-page queue for both invitation types. No catch-up loops or
// background work. Retain absolute deadlines, even if the browser freezes.
const MINUTE = 60000;
export function invitationWake({ visible, checkLetter, checkGroup, clock = globalThis }) {
  const now = () => clock.Date.now();
  let letterAt = now() + 1500, groupAt = now() + 20000;
  let timer, checking = false, nextWake = 0, nextAttempt = 0;
  function arm() {
    clock.clearTimeout(timer);
    if (!visible() || checking) return;
    const time = now();
    // A system clock correction must not pin a wake check hours ahead.
    nextWake = Math.min(nextWake, time + 1500);
    nextAttempt = Math.min(nextAttempt, time + MINUTE);
    letterAt = Math.min(letterAt, time + MINUTE);
    groupAt = Math.min(groupAt, time + MINUTE);
    const due = Math.max(nextAttempt, Math.min(letterAt, groupAt));
    timer = clock.setTimeout(run, Math.max(0, Math.min(MINUTE, due - now())));
  }
  // Reserve before crossing a provider boundary. Even an uncertain result
  // defers the other channel. Per-channel durable reservations survive reload.
  const reserve = () => { nextAttempt = now() + MINUTE; };
  async function run() {
    if (!visible() || checking) return;
    checking = true;
    nextWake = now() + 1500;
    try {
      if (letterAt <= now() && nextAttempt <= now()) {
        letterAt = now() + MINUTE;
        const due = await checkLetter(reserve);
        if (due > now()) letterAt = Math.min(letterAt, due);
      }
      if (visible() && groupAt <= now() && nextAttempt <= now()) {
        groupAt = now() + MINUTE;
        await checkGroup(reserve);
      }
    } catch { /* No immediate retry of an uncertain request. */ }
    finally { checking = false; arm(); }
  }
  arm();
  return () => {
    // Coalesce focus, pageshow, online and repeated foreground transitions.
    // An event can advance a check, never postpone one already scheduled.
    if (visible()) {
      const at = Math.max(now(), nextWake);
      letterAt = Math.min(letterAt, at);
      groupAt = Math.min(groupAt, at);
    }
    arm();
  };
}
