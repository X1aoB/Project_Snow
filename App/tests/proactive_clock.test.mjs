import test from "node:test";
import assert from "node:assert/strict";
import { MINUTE, invitationTime, nextInvitation, quietHours } from "../public_frontend/modules/proactive-clock.mjs";

const config = (timeZone, start = "00:00", end = "08:00", enabled = true) =>
  ({ viewPreferences: { quietHours: { timeZone, start, end, enabled } } });

test("existing profiles use their own wall clock, inclusive start and exclusive end", () => {
  for (const [hour, minute, quiet] of [[23, 59, false], [0, 0, true], [7, 59, true], [8, 0, false]]) {
    const now = new Date(2026, 11, 18, hour, minute);
    assert.equal(invitationTime({}, +now).quiet, quiet);
    assert.equal(invitationTime({}, +now).hour, hour);
  }
  assert.deepEqual(quietHours(config("invalid/zone", "27:04", "04:70")), quietHours(null));
  assert.equal(invitationTime(config("UTC", "23:20", "09:07", false), Date.parse("2026-12-15T00:30:00Z")).quiet, false);
});

test("cross-midnight and half-hour time zones use the same hour in the prompt and scheduler", () => {
  const kolkata = config("Asia/Kolkata", "21:45", "06:15");
  for (const [iso, local, quiet] of [["16:14", "21:44", false], ["16:15", "21:45", true],
    ["18:30", "00:00", true], ["00:44", "06:14", true], ["00:45", "06:15", false]]) {
    assert.deepEqual(invitationTime(kolkata, Date.parse(`2026-12-15T${iso}:00Z`)),
      { time: local, hour: Number(local.slice(0, 2)), quiet });
  }
});

test("DST changes do not move the local wake-up time", () => {
  const ny = config("America/New_York");
  for (const iso of ["2026-03-08T11:59", "2026-11-01T12:59"]) {
    const before = Date.parse(iso + ":00Z");
    assert.equal(invitationTime(ny, before).quiet, true);
    assert.equal(invitationTime(ny, before + MINUTE).quiet, false);
  }
});

test("reload and reconnect keep one time, without a burst after sleeping through several windows", () => {
  const now = Date.now();
  const first = nextInvitation(null, now);
  assert.ok(first >= now + MINUTE && first <= now + 8 * MINUTE);
  assert.equal(nextInvitation({ nextAt: first }, now), first);
  assert.equal(nextInvitation({ nextAt: first }, first + MINUTE), first);
  const morning = first + 480 * MINUTE;
  assert.equal(nextInvitation({ nextAt: first }, morning), first);
  assert.ok(nextInvitation({ nextAt: 0 }, morning) > morning);
  assert.ok(nextInvitation({ nextAt: morning + 360 * MINUTE }, morning) <= morning + 8 * MINUTE);
  assert.ok(nextInvitation({ startedAt: now, asked: ["one"] }, now) >= now + 30 * MINUTE);
});
