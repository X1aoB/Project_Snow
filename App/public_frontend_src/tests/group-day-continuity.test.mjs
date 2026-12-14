import test from "node:test";
import assert from "node:assert/strict";
import {chatSnapshot, summarySnapshot, freezeDaySnapshot, newGroup, siteDay, wire} from "../../public_frontend/modules/group-protocol.mjs";

const old = "2026-12-05T15:59:59Z", current = "2026-12-05T16:00:00Z";
const nonce = "2c541699-f02d-4918-95b3-a4ea966f8688";
const group = {...newGroup(["000000000001","000000000002"], id=>id), summary:"old summary", nextRoundSeq:16};
const context = {v2:true, model:"synthetic",provider:"openai",credential:"synthetic",local_day_key:"2026-12-06",
  site_day:siteDay(current), continuity_decision:"start_today"};
const rounds = Array.from({length:15}, (_,i)=>({round_id:crypto.randomUUID(),round_seq:i+1,communication_channel:"text",
  user:{created_at:i<3?old:current,content_blocks:[{type:"message",text:"synthetic"}]},utterances:[],status:"complete"}));
const input = {requestId:nonce,blocks:[{type:"message",text:"synthetic"}]};

test("midnight projects chat, gathering, proactive and summary into one Hong Kong day", () => {
  assert.equal(siteDay(old),"2026-12-05"); assert.equal(context.site_day,"2026-12-06");
  for(const extra of [{},{trigger:"proactive", blocks:[]},{gathering:{participants:group.members,id:crypto.randomUUID()},
    blocks:[{type:"speech",text:"synthetic"}]}]){
    const {chat}=chatSnapshot(group,rounds,context,{...input,...extra}).envelope;
    assert.equal(chat.history_summary,""); assert.equal(chat.continuity_decision,"start_today");
    assert(chat.recent_history.every(r=>r.round_seq>3));
  }
  const {summary}=summarySnapshot(group,rounds,[],context).envelope;
  assert.equal(summary.history_summary,"");assert.equal(summary.recent_history[0].round_seq,4);
  const continued=summarySnapshot(group,rounds,[],{...context,continuity_decision:"continue_previous"}).envelope.summary;
  assert.equal(continued.history_summary,"old summary");assert.equal(continued.recent_history[0].round_seq,1);
});

test("frozen snapshot has rc.05 wire shape and binds every new field to its request UUID",async()=>{
  const snap=await freezeDaySnapshot(chatSnapshot(group,rounds,context,input));
  const oldClientBody=structuredClone(snap.envelope);
  assert.equal(oldClientBody.chat.request_id,"279d7421-a847-875b-a595-719c107a3d31");
  assert.deepEqual(wire(snap,"",true),oldClientBody);
  assert(!Object.hasOwn(oldClientBody.chat,"continuity_decision"));
  assert.equal(wire(snap,"synthetic").chat.continuity_decision,"start_today");
  const changed=await freezeDaySnapshot(chatSnapshot(group,rounds,{...context,continuity_decision:"continue_previous"},input));
  assert.notEqual(changed.envelope.chat.request_id,oldClientBody.chat.request_id);
  const again=await freezeDaySnapshot(chatSnapshot(group,rounds,context,input));assert.deepEqual(again,snap);
  const {site_day, ...priorHost}=context;
  const legacy=chatSnapshot(group,rounds,priorHost,input), baseline=structuredClone(legacy);
  assert.deepEqual(await freezeDaySnapshot(legacy),baseline);
});
