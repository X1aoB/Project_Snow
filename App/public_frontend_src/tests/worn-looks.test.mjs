import test from "node:test";
import assert from "node:assert/strict";
import { CHAT, CHAT_V2, chatSnapshot, newGroup, wire } from "../../public_frontend/modules/group-protocol.mjs";

const members = Array.from({length:22}, (_, i) => (i + 1).toString(16).padStart(12, "0"));
const context = { provider:"openai", model:"demo", credential:"synthetic-only",
  local_day_key:"2026-12-26", state_package:"synthetic" };
const input = { blocks:[{type:"message", text:"一起出发吧。"}] };
const group = () => newGroup(members, () => "伙伴");

test("legacy and unselected requests do not carry a wardrobe field", () => {
  const legacy = chatSnapshot(group(), [], context, input, () => { throw Error("unexpected lookup"); });
  assert.equal(legacy.envelope.protocol, CHAT);
  assert.equal("worn_looks" in legacy.envelope.chat, false);
  for (const value of [undefined, {}, {look_id:null}, {look_id:"试穿"}, {look_id:"look-x!"}, {look_id:"look-"+"x".repeat(37)}]) {
    const snap = chatSnapshot(group(), [], {...context,v2:true}, input, () => value);
    assert.equal(snap.envelope.protocol, CHAT_V2);
    assert.equal("worn_looks" in snap.envelope.chat, false);
  }
});

test("22 picks remain bound to a frozen snapshot, gatherings resolve participants only", () => {
  const room = group(), seen = [];
  let base = "look-a-";
  const read = cid => { seen.push(cid); return {look_id:base+cid, title:"local only"}; };
  const full = chatSnapshot(room, [], {...context,v2:true}, input, read);
  assert.deepEqual(seen, members);
  assert.equal(Object.keys(full.envelope.chat.worn_looks).length, 22);
  seen.length=0;
  const participants = [members[21], members[2]];
  const small = chatSnapshot(room, [], {...context,v2:true},
    { blocks:[{type:"speech",text:"出发吧"}], gathering:{id:crypto.randomUUID(), participants} }, read);
  assert.deepEqual(seen, participants);
  base = "look-b-";
  for (const recovery of [false,true]) {
    const request=wire(small,context.credential,recovery);
    assert.deepEqual(request.chat.worn_looks,Object.fromEntries(participants.map(id=>[id,"look-a-"+id])));
    assert.ok(!JSON.stringify(request).includes("local only"));
  }
  assert.deepEqual(seen, participants);
});
