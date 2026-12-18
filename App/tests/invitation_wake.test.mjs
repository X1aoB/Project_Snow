import test from "node:test";
import assert from "node:assert/strict";
import { invitationWake } from "../public_frontend/modules/invitation-wake.mjs";
import { sendEligibleGroupRound } from "../public_frontend/modules/group-proactive.mjs";

function harness(letter, group) {
  let time = 0, active = true, timer;
  const clock = {
    Date: { now: () => time },
    setTimeout(run, delay) {
      assert.equal(timer, undefined);
      timer = { run, at: time + delay };
      return 1;
    },
    clearTimeout() { timer = undefined; }
  };
  const wake = invitationWake({ clock, visible: () => active, checkLetter: letter, checkGroup: group });
  return {
    wake, now: () => time, due: () => timer?.at, visible(on) { active = on; wake(); },
    async jump(to) {
      time = to;
      if (timer?.at <= to) {
        const fire = timer.run;
        timer = undefined;
        await fire();
      }
    }
  };
}

test("switching tabs cannot extend the original deadline, including a short remaining interval", async () => {
  const deadline = 4800;
  let paid = 0;
  const h = harness(reserve => {
    if (h.now() < deadline) return deadline;
    reserve(); paid++;
  }, () => {});
  await h.jump(1500);
  assert.equal(h.due(), deadline);
  await h.jump(4700);
  h.visible(false);
  assert.equal(h.due(), undefined);
  h.visible(true);
  for (let count = 0; count < 20; count++) h.wake();
  assert.ok(h.due() <= deadline);
  await h.jump(4700);
  assert.equal(paid, 0);
  assert.equal(h.due(), deadline);
  await h.jump(4800);
  assert.equal(paid, 1);
  assert.equal(h.due(), 64800);
});

test("a frozen night coalesces wake signals and only one channel reserves a turn on return", async () => {
  let letters = 0, groups = 0;
  const h = harness(reserve => { if (++letters === 1) reserve(); }, reserve => { groups++; reserve(); });
  const morning = 8 * 3600000;
  h.visible(false);
  await h.jump(morning);
  assert.equal(letters + groups, 0);
  for (let index = 0; index < 10; index++) h.visible(true);
  await h.jump(morning);
  assert.deepEqual([letters, groups], [1, 0]);
  h.wake();
  await h.jump(morning + 59999);
  assert.deepEqual([letters, groups], [1, 0]);
  await h.jump(morning + 60000);
  assert.deepEqual([letters, groups], [2, 1]);
});

test("a delayed eligibility check cannot start the second channel in the background", async () => {
  let release, count = 0;
  const h = harness(() => new Promise(done => { release = done; }), () => { ++count; });
  const pending = h.jump(21000);
  h.wake();
  h.visible(false);
  release();
  await pending;
  assert.equal(h.due(), undefined);
  assert.equal(count, 0);
});

for (const reason of ["hidden", "disabled"]) {
  test("no group dispatch when " + reason + " while persisting the reservation", async () => {
    let sent = 0, hidden = false, disabled = false;
    const group = { groupId: "one", createdAt: new Date(Date.now() - 7200000).toISOString(), members: ["a", "b"] };
    const runtime = { client: { lastState: { groups: [group] }, async send(room, input) {
      await input.reserveRound("request");
      sent++;
    } } };
    const host = { context: () => ({ credential: true }), day: () => "today", get: async () => ({ disabled }),
      interrupted: () => hidden, feature: () => false, save: async () => { hidden = reason === "hidden"; disabled = !hidden; } };
    await assert.rejects(sendEligibleGroupRound(runtime, host, () => true), /proactive_messages_disabled/);
    assert.equal(sent, 0);
  });
}

test("unapproved large rosters never enter send or starve an approved invitation", async () => {
  const rooms = [], sent = [];
  const runtime = { client: {
    host: { approvedRoster: group => group.members.length <= 5 },
    lastState: { groups: rooms }, async send(room) { sent.push(room); }
  } };
  const host = { context: () => ({ credential: true }), day: () => "today", get: async () => null,
    feature: () => false };
  const check = () => sendEligibleGroupRound(runtime, host, () => true);
  rooms.push({ groupId: "large", members: Array(6), createdAt: new Date(Date.now() - 4 * 3600000).toISOString() });
  for (let i = 0; i < 10; i++) await check();
  assert.deepEqual(sent, []);
  rooms.push({ groupId: "small", members: Array(5), createdAt: new Date(Date.now() - 2 * 3600000).toISOString() });
  await check();
  assert.deepEqual(sent, ["small"]);
});
