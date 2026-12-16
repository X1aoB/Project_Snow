import test from 'node:test';
import assert from 'node:assert/strict';
import {eligibleGroup, sendEligibleGroupRound} from '../../public_frontend/modules/group-proactive.mjs';

const day = '2026-12-03', old = '2026-12-03T01:00:00Z';
const group = (id, fields = {}) => ({groupId:id,members:['a','b'],createdAt:old,...fields});
function fixture() {
  const db = new Map(), calls = [];
  const host = {credential:'opaque-session-1', date:day, feature:() => true, day() {return this.date;},
    context() {return {provider:'test',model:'test',credential:this.credential};},
    get:async key => structuredClone(db.get(key)),save:async (key,val) => {db.set(key,structuredClone(val));}};
  const groups = [group('a'),group('b'),group('c')];
  const runtime = {client:{store:{state:async () => ({groups})}, send:async (id,input) => {await input.reserveRound(input.requestId); calls.push({id,input});}}};
  const attempt = (ready=()=>true) => sendEligibleGroupRound(runtime,host,ready);
  return {db,calls,host,runtime,attempt};
}
test('caps, DND, drafts and one hour of quiet are enforced by group and local day', () => {
  const now=Date.parse(old)+3600000;
  const groups=[group('dnd',{muted:true}),group('draft',{drafts:{text:'写到一半'}}),
    group('active',{lastMessageAt:new Date(now-3599999).toISOString()}),group('a'),group('b')];
  assert.equal(eligibleGroup(groups,{},now,day).groupId,'a');
  assert.equal(eligibleGroup(groups,{day,rounds:[{groupId:'a'}]},now,day).groupId,'b');
  assert.equal(eligibleGroup(groups,{day,rounds:[{groupId:'a'},{groupId:'b'}]},now,day),null);
  assert.equal(eligibleGroup(groups,{day:'previous',rounds:[{groupId:'a'},{groupId:'b'}]},now,day).groupId,'a');
});
test('it is on by default and every round is written down before it is sent', async t => {
  let now=Date.parse(old)+4*3600000;
  t.mock.method(Date, "now", () => now);
  const f=fixture(), ledger='group_proactive_daily_v1';
  await f.attempt(); await f.attempt();
  assert.equal(f.calls.length,1);
  now+=1800000; await f.attempt();
  assert.deepEqual(f.calls.map(x=>x.id),['a','b']);
  assert.deepEqual(f.db.get(ledger).rounds.map(r=>r.requestId),f.calls.map(x=>x.input.requestId));
  assert.equal(JSON.stringify(Object.fromEntries(f.db)).includes('opaque-session'),false);
  now+=86400000; f.host.date='2026-12-04'; f.host.credential='opaque-session-2';
  await f.attempt(); assert.equal(f.calls.length,3);
});
test('an old explicit opt-out remains effective through a model change', async () => {
  const f=fixture(), key='group_proactive_consent_v1';
  f.db.set(key,{disabled:true});
  await f.attempt();
  f.host.credential='other-session'; await f.attempt();
  assert.equal(f.calls.length,0);
  f.db.set(key,{}); await f.attempt();
  assert.equal(f.calls.length,1);
});
test('an uncertain request retains its slot; a page that became busy does not send', async () => {
  const f=fixture();
  f.runtime.client.send=async (id,input) => {await input.reserveRound(input.requestId);throw Error('interrupted');};
  await assert.rejects(f.attempt(),/interrupted/);
  assert.equal(f.db.get('group_proactive_daily_v1').rounds[0].groupId,'a');
  await f.attempt(()=>false);
  assert.equal(f.db.get('group_proactive_daily_v1').rounds.length,1);
});

test('one selected room can speak twice, never at the same time or with the same topic', async t => {
  const f = fixture();
  let now = Date.parse(old) + 3 * 3600000;
  t.mock.method(Date, 'now', () => now);
  const account = {signed_in:true,group_speech:{a:{enabled:true,minutes:120}}};
  f.host.account = () => account;
  f.runtime.client.lastState = {groups:[group('a')]};
  f.runtime.client.store.state = () => {throw Error('idle scans must not read the archives');};
  await f.attempt();
  now += 119*60000;
  await f.attempt();
  assert.equal(f.calls.length, 1);
  now += 60000;
  await f.attempt();
  assert.equal(f.calls.length, 2);
  const [first, second] = f.calls.map(x => x.input);
  assert.ok(first.topic && second.topic && first.topic !== second.topic);
  assert.deepEqual(second.blocks, []);
  now += 3*3600000;
  await f.attempt();
  assert.equal(f.calls.length, 2);
});

test('late quiet hours, expired credentials and busy composers cannot start an invitation', async () => {
  for (const stop of [f => {f.host.quiet=()=>true;}, f => {f.host.credential='';},
      f => {f.host.interrupted=()=>true;}, f => {f.host.account=()=>({signed_in:true});}]) {
    const f = fixture();
    f.runtime.client.send = async (_, input) => { stop(f); await input.reserveRound(input.requestId); };
    await assert.rejects(f.attempt(), /proactive_messages_disabled/);
    assert.equal(f.db.has('group_proactive_daily_v1'), false);
  }
});
