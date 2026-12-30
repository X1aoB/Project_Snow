import test from "node:test";
import assert from "node:assert/strict";
import { beginGroupPresentation, mountGatheringStage } from "../../public_frontend/modules/group-stage.mjs";

function scene(dynamicEnabled = true) {
  let send;
  const view = mountGatheringStage({}, {
    mobile: true, dynamicEnabled, gathering: { id: "fixture", participants: ["first"] },
    createCharacterStage({ onStatus }) {
      send = reason => onStatus({ reason });
      send("initial");
      return { setParticipants() {}, dispose() {} };
    }
  });
  return { view, send };
}

test("a decoded greeting waits once, until the opening frame or a static fallback", async () => {
  for (const reason of ["ready", "resource_failure", "reduced_motion", "disposed"]) {
    const {view, send} = scene();
    let passed = false;
    const first = view.waitForFirstFrame().then(() => { passed = true; });
    assert.equal(view.waitForFirstFrame(), undefined);
    await Promise.resolve();
    assert.equal(passed, false);
    if (reason === "disposed") view.dispose();
    else send(reason);
    await first;
    assert.equal(passed, true);
    assert.equal(view.waitForFirstFrame(), undefined);
  }
  const {view, send} = scene();
  send("ready");
  assert.equal(view.waitForFirstFrame(), undefined);
  assert.equal(scene(false).view.waitForFirstFrame(), undefined);
});

test("audio samples update the stage only on a mouth transition", async () => {
  const samples = [];
  const lease = beginGroupPresentation({
    present: async () => ({}),
    setSpeaking: (_, speaking) => samples.push(speaking)
  }, {}, {}, true);
  await lease.done;
  for (const level of [false, true, true, true, false, false, true, false]) lease.setSpeaking(level);
  assert.deepEqual(samples, [false, true, false, true, false]);
});

test("a stalled renderer cannot strand the next speaker or rearm on late artwork", async t => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const {view, send} = scene();
  let starts = 0;
  const first = view.waitForFirstFrame().then(() => starts++);
  t.mock.timers.tick(2499);
  await Promise.resolve();
  assert.equal(starts, 0);
  t.mock.timers.tick(1);
  await first;
  send("ready");
  view.dispose();
  assert.equal(starts, 1);
  assert.equal(view.waitForFirstFrame(), undefined);
});
