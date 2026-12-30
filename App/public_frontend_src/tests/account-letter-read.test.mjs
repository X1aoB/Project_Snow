import test from "node:test";
import assert from "node:assert/strict";
import { accountLetters } from "../../public_frontend/modules/background-letters.mjs";

function open() {
  const id = "77388324-1234-4000-8444-123456789012";
  const letter = requestId => ({
    characterId:"a", role:"assistant", source:"letter", communicationChannel:"text",
    status:"sent", requestId, id:"proactive:"+requestId, createdAt:Date.now(),
  });
  const one = letter(id), two = letter("a" + id.slice(1));
  const state = {
    config:{ accounts:{ enabled:true }, proactive_messages:{ letters:{ background:{ notice_version:"background-letter-cost-1" } } } },
    historyEpoch:1, account:{ signed_in:true, session_id:id }, writerOwned:true, storageAvailable:true,
    threads:new Map([["a",{messages:[one]}]]), persistedMessages:new Map([[one.id, true]]),
  };
  const reads = [];
  globalThis.window = { SnowPhone:{ accountLetters:true,
    acknowledgeAccountLetter(...fields) { reads.push(fields); },
  } };
  const host = {state, readingRoom:room=>room==="a", unread:()=>0};
  const api = accountLetters(host, {owner:()=>"b".repeat(64)});
  return {id,one,two,state,reads,host,api};
}

test("a durable read binds the visible message, never a later arrival in the same room", () => {
  const {api,one,two,state,reads,id} = open();
  const mark = api.readSnapshot("a");
  state.threads.get("a").messages.push(two);
  state.persistedMessages.set(two.id,true);
  assert.equal(reads.length, 0);
  mark();
  assert.deepEqual(reads,[["b".repeat(64),id,"a",one.id]]);
  api.readSnapshot("a", [two])();
  assert.equal(reads[1][3],two.id);
});

test("identity, foreground, persistence and concurrent unread changes invalidate a delayed read", () => {
  for (const change of [
    f=>f.state.historyEpoch++, f=>f.state.account.session_id=f.two.requestId, f=>f.state.writerOwned=false,
    f=>f.state.storageAvailable=false, f=>f.host.readingRoom=()=>false, f=>f.host.unread=()=>1,
    ()=>{window.SnowPhone={};},
  ]) {
    const fixture=open(), mark=fixture.api.readSnapshot("a");
    change(fixture);
    mark();
    assert.equal(fixture.reads.length,0);
  }
});

test("a thread read ignores undelivered, historical, imported and non-letter entries", () => {
  const {api,one,two,state} = open();
  const list = [
    {partial:true},{imported:true},{createdAtEstimated:true},{source:"proactive_reminder"},
    {role:"user"},{status:"pending"},{communicationChannel:"in_person"},{createdAt:1},
    {characterId:"other"},{requestId:"other"},{id:"other"},
  ].map(update=>({...one,...update}));
  state.threads.get("a").messages=[two,...list];
  assert.equal(api.readSnapshot("a"),undefined);
  assert.equal(api.readSnapshot("a", list),undefined);
});
