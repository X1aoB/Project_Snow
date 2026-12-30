import test from "node:test";
import assert from "node:assert/strict";
import { readyChoices, latestRound, adoptVoices } from "../../public_frontend/modules/voice-rounds.mjs";

const old = "12345678-1234-4321-bbbb-099988877766", current = "55556666-1234-4321-bbbb-099988877766";
const card = (voice, round_id=current, state="ready", at=9) => ({voice, clip:"clip", state, at, round_id});
const rows = {
  first:{ kept:"", hand:[card("a"),card("b",old,"ready",2)] },
  second:{ kept:"old", paused:true, hand:[card("c")] },
  historical:{ kept:"", hand:[{voice:"d",state:"ready"}] },
  unknown:{ hand:[card("e",current,"unknown")] },
  ambiguous:{ hand:[card("f"),card("g")] },
  pending:{ hand:[card("h")],pending:true }
};

test("a confirmed subset never overwrites another choice or a pending enrollment", () => {
  const before = structuredClone(rows);
  assert.equal(latestRound(rows), current);
  const choices = readyChoices(rows, current);
  assert.deepEqual(choices, [
    {character_id:"first",voice_id:"a",previous:""}, {character_id:"second",voice_id:"c",previous:"old"}
  ]);
  assert.equal(readyChoices(rows, undefined).length, 0);
  const subset = adoptVoices(rows, current, choices.slice(0,1));
  assert.equal(subset.second.kept, "old");
  assert.equal(subset.second.paused, true);
  assert.equal(subset.first.hand[0].voice, "b");
  const all = adoptVoices(rows, current, choices, 12);
  assert.equal(all.second.kept, "c");
  assert.deepEqual(all.second.hand, [{voice:"old",state:"ready",saved:true,clip:"previous",at:12}]);
  assert.deepEqual(rows, before);
});

test("a changed previous voice, duplicate, stale round or missing candidate leaves the whole shelf alone", () => {
  const before = structuredClone(rows);
  const [first, second] = readyChoices(rows, current);
  for (const choices of [[],[first,first],[first,{...second,previous:""}],
    [first,{...second,voice_id:"absent"}],[first,{...second,character_id:"pending"}]]) {
    assert.throws(()=>adoptVoices(rows, current, choices), /voice_conflict/);
  }
  assert.throws(()=>adoptVoices(rows,old,[first,second]), /voice_conflict/);
  assert.deepEqual(rows,before);
});
