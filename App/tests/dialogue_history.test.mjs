import test from "node:test";
import assert from "node:assert/strict";
import {historyRows, memberContext, restorePins} from "../public_frontend/modules/dialogue-history.mjs";
import {witnessed} from "../public_frontend/modules/group-client.mjs";
import {editedMembers} from "../public_frontend/modules/group-protocol.mjs";

const [a, b, c] = ["aaaaaaaaaaaa", "bbbbbbbbbbbb", "cccccccccccc"];
const link = "fixture." + "a".repeat(43);
const row = {role:"assistant", characterId:a, communicationChannel:"in_person", id:"seed",
  status:"sent", source:"presence_arrival", encounter:true, conversationSegmentId:"now", createdAt:1, dialogueLink:link};
const thread = {characterId:a, conversationSegmentId:"now", messages:[row], localDayKey:"2026-12-17"};

test("pin lookup checks deletion, owner, segment and audience even after restore", async () => {
  const synced = {...thread, messages:[]};
  restorePins([synced], [row, {...row, id:"newer", conversationSegmentId:"old", createdAt:10}]);
  assert.deepEqual(synced.historyPins, {encounter:row.id});
  for (const found of [undefined, {...row, characterId:b}, {...row, conversationSegmentId:"old"},
    {...row, anonymous:true}, {...row, partial:true}, {...row, status:"failed"}]) {
    assert.deepEqual(await historyRows(synced, "", async () => found), []);
  }
  assert.deepEqual(await historyRows(synced, "", async () => row), [row]);
});

test("speaker context respects roster, old-day choices, group scope and feature gates", async () => {
  const group = {members:[a,b,c], siteDay:"2026-12-17", groupId:"room"};
  const owner = {memory:{memory_id:"g:valid",segment_id:"room",occurred_at:"2026-12-18"}};
  const input = {gathering:{participants:[a,b]}};
  const host = {feature:()=>true, capability:()=>({dialogue_history:true}),
    async historyForMember(id) {
      assert.notEqual(id, c);
      return {thread:id===a ? thread : null, decision:"continue_previous", load:async () => null, receipts:id===a ? [owner,
        {memory:{...owner.memory,occurred_at:"2026-12-16"}}, {memory:{...owner.memory,segment_id:"unrelated"}},
        {memory:{...owner.memory,memory_id:"private"}}] : []};
    }};
  const today = {site_day:"2026-12-18",local_day_key:"2026-12-18",continuity_decision:"start_today"};
  const now = {...today};
  await memberContext(host, group, input, now);
  assert.deepEqual(now.memories, {[a]:[owner]});
  assert.deepEqual(now.speakerLinks, {[a]:[link]});
  const noLinks = async changed => {
    const context = {...today};
    await memberContext({...host,...changed}, group, {...input,opening:true}, context);
    assert.deepEqual(context,today);
  };
  await noLinks({historyForMember: async () => ({thread, decision:"start_today", receipts:[]})});
  await noLinks({feature:()=>false});
  await noLinks({capability:()=>({})});
});

test("changing membership clears quotes and summaries while protecting draft text", () => {
  const group = {members:[a,b], formerMembers:[], membershipRevision:2, summary:"旧摘要", summaryThroughSeq:9,
    drafts:{text:{quote:{id:"q"},quoteMention:a,text:"草稿"}}};
  const saved = editedMembers(group, [a,c]);
  assert.equal(saved.membershipRevision, 3);
  assert.equal(saved.summary,"");
  assert.equal(saved.summaryThroughSeq,0);
  assert.deepEqual(saved.drafts.text,{quote:null,quoteMention:"",text:"草稿"});
  assert.ok(group.drafts.text.quote);
  const record = (chat, revision=3) => ({membershipRevision:revision,snapshot:{envelope:{chat}}});
  const text = {communication_channel:"text",members:[c,a]};
  const open = record(text);
  const meet = record({communication_channel:"in_person",participants:[a,c],gathering_id:"fresh"});
  const old = [record({...text,members:[a,b]}), record(text,2), {...open,imported:true},
    record({communication_channel:"text"}),record({participants:[a,c],gathering_id:"expired"})];
  assert.deepEqual(witnessed([...old,open,meet],saved),[open]);
  assert.deepEqual(witnessed([...old,open,meet],saved,{id:"fresh",participants:[a,c]}),[meet]);
});
