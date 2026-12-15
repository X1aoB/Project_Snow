import test from "node:test";
import assert from "node:assert/strict";
import { actorFrame, placePortrait } from "../../public_frontend/modules/character-stage/framing.mjs";
import { conversationPoses, costumeMotion } from "../../public_frontend/modules/character-stage/costume-poses.mjs";

test("a long cape does not leave a gap under the legs, on stills or on the animated rig", () => {
  for (const view of ["home", "fitting", "solo", "gathering"]) {
    for (const [id, hair, legs] of [["look-002b", .028, .723], ["look-017a", .026, .938]]) {
      const still = actorFrame("", id, view);
      const live = actorFrame("", id, view, true);
      assert.deepEqual(live, still);
      assert.ok(still.top + hair * still.zoom >= .03);
      assert.ok(still.top + legs * still.zoom > 1.02);
      assert.ok(Math.abs(still.x - .5) < .06);
    }
  }
});

test("an unknown outfit never inherits the previous pose's zoom or calibration", () => {
  const props = {};
  const img = { style: {setProperty(name, value) { props[name] = Number(value); }}, dataset: {} };
  assert.ok(placePortrait(img, "", "look-002b", "solo"));
  assert.ok(props["--actor-zoom"] > 1.4);
  assert.equal(placePortrait(img, "", "look-new", "solo"), false);
  assert.deepEqual(props, {"--actor-anchor-x": .5, "--actor-top": 0, "--actor-zoom": 1});
  assert.equal(actorFrame("toString", "", "solo"), null);
});

test("an unsuitable native effect never replaces an expression or its speech cycle", () => {
  const data = { neutral: { loop: "stand" }, serious: { loop: "own_stand_serious" },
    focused: { loop: "own_stand_fanguang", talk_source: "focus_lips", lip_cycle: "cycle" },
    sad: { loop: "own_stand_sad" }, concerned: { loop: "own_stand_down", hold: "xj_brows" },
    disappointed: { loop: "own_stand_kuxiao" }, happy: { loop: "laugh" } };
  const copy = structuredClone(data);
  const result = conversationPoses(data, "018", "look-018a");
  assert.equal(result.focused.loop, data.serious.loop);
  assert.equal(result.focused.lip_cycle, "cycle");
  assert.equal(result.focused.talk_source, "focus_lips");
  assert.equal(result.disappointed.loop, data.sad.loop);
  assert.equal(result.disappointed.hold, "xj_brows");
  assert.deepEqual(result.happy, data.happy);
  assert.deepEqual(data, copy);
});

test("a motion can only move a compatible chain on this particular costume", () => {
  const names = ["pelvis","body","chest","neck","head"];
  const rig = { bones: names.map((name,i) => ({ name, parent: names[i-1] })) };
  const bones = Object.fromEntries(names.map(name => [name, {translate: []}]));
  const entry = { motions: { lean_in: {bones}, startle: {bones} } };
  assert.equal(costumeMotion("look-013a", rig, entry), .90);
  assert.equal(costumeMotion("look-017a", rig, entry), 1);
  assert.equal(costumeMotion("look-017a", rig, {motions:{...entry.motions, tremble:{bones:{sleeve:{}}}}}), 0);
  rig.bones.at(-1).parent = "pelvis";
  assert.equal(costumeMotion("look-013a", rig, entry), 0);
  rig.bones.at(-1).parent = "head";
  assert.equal(costumeMotion("look-013a", rig, entry), 0);
  assert.equal(costumeMotion("look-013a", {bones:[]}, entry), 0);
});
