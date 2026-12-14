import test from 'node:test';
import assert from 'node:assert/strict';
import {randomUUID} from 'node:crypto';
import {buildGroupBackup,parseGroupBackup,MAX_BACKUP_BYTES,GROUP_BACKUP_LIMITS} from '../../public_frontend/modules/group-backup.mjs';
import {newGroup,chatSnapshot,completeRounds} from '../../public_frontend/modules/group-protocol.mjs';
import {GroupStore} from '../../public_frontend/modules/group-store.mjs';

const ids=['000000000001','000000000002','000000000003','000000000004'];
const context={provider:'private-provider',model:'private-model',credential:'private-credential',state_package:'private-world',local_day_key:'2026-11-16'};
const copy=value=>structuredClone(value);
async function history(){
  const store=new GroupStore({indexedDB:null,isWriter:()=>true});await store.ready;await store.claimWriter();
  let group=await store.create(newGroup(ids.slice(0,3),id=>id,'保留的群标题'));
  await store.create(newGroup(ids.slice(2),id=>id,'空群'));
  for(let round=0;round<3;round++){
    group=(await store.state()).groups.find(value=>value.groupId===group.groupId);
    const gathering=round===0?{id:randomUUID(),participants:group.members}:null;
    const snapshot=chatSnapshot(group,[],context,{blocks:[{type:gathering?'speech':'message',text:'合成用户历史 '+round}],gathering});
    const record=await store.begin(snapshot);
    if(round===1)await store.commit(record,[],{phase:'failed',errorCode:'generation_validation'});
    else await store.commit(record,[{utterance_index:0,character_id:ids[0],
      content_blocks:gathering?[{type:'speech',text:'合成说话历史'},{type:'action',text:'合成动作历史'}]:[{type:'message',text:'合成部分历史'}],
      ...(gathering?{performance:{expression_state:'happy',stage_motion:'lean_in'}}:{})}],
      {terminal:{disposition:round===0?'complete':'partial',usage:{provider_id:'private-provider-account',provider_calls:1}}});
  }
  const state=await store.state();store.close();
  const saved=state.groups.find(value=>value.groupId===group.groupId);saved.summary='合成摘要';saved.summaryThroughSeq=1;
  state.records.find(record=>state.messages.some(message=>message.requestId===record.requestId&&message.roundSeq===3)).phase='expired';
  state.records.push({operation:'summary',phase:'committed',requestId:randomUUID(),groupId:group.groupId,
    snapshot:{credential:'private-credential'},usage:{text:'private-usage'}});
  return state;
}
const invalid=action=>assert.throws(action,/invalid_group_backup/);
const large=action=>assert.throws(action,/group_backup_too_large/);

test('backup roundtrip projects history and summaries without private request or writer fields',async()=>{
  const state=await history(),before=copy(state);const backup=buildGroupBackup(state),raw=JSON.stringify(backup);
  const parsed=parseGroupBackup(raw);
  assert.deepEqual(parsed.backup,backup);assert.deepEqual(parsed.counts,{groups:2,messages:5,rounds:3,characters:4});
  assert.ok(raw.includes('合成用户历史')&&raw.includes('合成摘要'));
  for(const value of ['private-','snapshot','credential','state_package','writerFence','historyEpoch','usage','membershipRevision','importedAt'])assert.ok(!raw.includes(value),value);
  assert.deepEqual(state,before);
});

for(const phase of ['pending','recovering'])test(`any ${phase} operation including summary prevents the entire export`,async()=>{
  const state=await history();state.records.at(-1).phase=phase;
  assert.throws(()=>buildGroupBackup(state),/group_backup_pending/);
});
test('a durable clear marker also prevents an apparently empty export',()=>{
  assert.throws(()=>buildGroupBackup({groups:[],messages:[],records:[],meta:{clearPending:true}}),/group_backup_pending/);
});

test('unknown or private fields at every structural level are rejected on import',async()=>{
  const backup=buildGroupBackup(await history());
  for(const mutate of [b=>b.credential='bad',b=>b.writerFence=9,b=>b.groups[0].state_package='bad',b=>b.groups[0].epoch=randomUUID(),
    b=>b.rounds[0].snapshot={},b=>b.rounds[0].provider='bad',b=>b.rounds[0].usage={},b=>b.messages[0].accountId='bad',
    b=>b.messages[0].contentBlocks[0].model='bad',b=>b.messages.find(m=>m.performance).performance.url='bad']){
    const value=copy(backup);mutate(value);invalid(()=>parseGroupBackup(value));invalid(()=>parseGroupBackup(JSON.stringify(value)));
  }
  invalid(()=>parseGroupBackup(JSON.stringify(backup).replace('"version":1','"version":1,"__proto__":{"polluted":true}')));
  assert.equal({}.polluted,undefined);
});

test('strict format, version, field types, UUIDs, canonical character IDs and timestamps are required',async()=>{
  const backup=buildGroupBackup(await history());
  for(const mutate of [b=>b.version=3,b=>b.version='1',b=>b.format='single-chat-backup',b=>delete b.exportedAt,
    b=>b.groups[0].groupId='not-a-uuid',b=>b.groups[0].members[0]='007',b=>b.groups[0].formerMembers=[b.groups[0].members[0]],
    b=>b.messages[0].createdAt='2026-02-30T00:00:00Z',b=>b.rounds[0].phase='recovering',b=>b.rounds[0].requestId='provider/private',
    b=>b.messages[0].contentBlocks[0].text=14,b=>b.groups[0].summaryThroughSeq=1.5]){
    const value=copy(backup);mutate(value);invalid(()=>parseGroupBackup(value));
  }
});

test('cross-group and unknown request references cannot manufacture a different history',async()=>{
  const backup=buildGroupBackup(await history()),populated=backup.groups.find(group=>group.summary),empty=backup.groups.find(group=>!group.summary);
  for(const mutate of [b=>b.messages[0].groupId=empty.groupId,b=>b.rounds[0].groupId=empty.groupId,
    b=>b.messages[0].requestId=randomUUID(),b=>b.messages[0].groupId=randomUUID(),b=>b.groups=b.groups.filter(g=>g.groupId!==populated.groupId)]){
    const value=copy(backup);mutate(value);invalid(()=>parseGroupBackup(value));
  }
});

test('sequence, round, channel, user and utterance identities must agree without gaps or duplicates',async()=>{
  const backup=buildGroupBackup(await history());
  for(const mutate of [b=>b.messages[0].seq=2,b=>b.messages[0].roundSeq=2,b=>b.rounds[1].roundSeq=1,
    b=>b.messages[1].channel='text',b=>b.messages[1].utteranceIndex=2,b=>b.messages[1].id=randomUUID(),
    b=>b.messages.push(copy(b.messages[0])),b=>b.rounds.push(copy(b.rounds[0])),b=>b.messages.splice(0,1),
    b=>b.groups.find(group=>group.summary).summaryThroughSeq=4]){
    const value=copy(backup);mutate(value);invalid(()=>parseGroupBackup(value));
  }
});

test('body bounds and performance enums preserve the existing group protocol',async()=>{
  const backup=buildGroupBackup(await history());
  for(const mutate of [b=>b.messages.find(m=>m.role==='character'&&m.channel==='text').contentBlocks[0].text='文'.repeat(201),
    b=>b.messages[0].contentBlocks[0].text='文'.repeat(2001),b=>b.messages[1].performance.expression_state='arbitrary',
    b=>b.messages[1].performance.stage_motion='https://invalid.test/asset',b=>b.messages[0].performance={expression_state:'happy',stage_motion:'none'},
    b=>b.messages[1].contentBlocks.push(copy(b.messages[1].contentBlocks[0]))]){
    const value=copy(backup);mutate(value);invalid(()=>parseGroupBackup(value));
  }
  const boundary=copy(backup);boundary.messages[0].contentBlocks[0].text='文'.repeat(2000);parseGroupBackup(boundary);
});

test('at most three utterances and two per character are enforced while preserving their order',async()=>{
  const backup=buildGroupBackup(await history()),round=backup.rounds[0];
  backup.groups=backup.groups.filter(group=>group.groupId===round.groupId);backup.groups[0].summary='';backup.groups[0].summaryThroughSeq=0;
  backup.rounds=[round];backup.messages=backup.messages.filter(message=>message.requestId===round.requestId);
  const character=backup.messages.find(message=>message.role==='character');
  backup.messages=[backup.messages[0],...Array.from({length:3},(_,index)=>({...copy(character),
    id:round.requestId+':'+index,utteranceIndex:index,seq:index+2,characterId:ids[index===2?0:index]}))];
  assert.deepEqual(parseGroupBackup(backup).backup.messages.slice(1).map(message=>message.characterId),[ids[0],ids[1],ids[0]]);
  const repeated=copy(backup);repeated.messages[2].characterId=ids[0];invalid(()=>parseGroupBackup(repeated));
  const fourth=copy(backup);fourth.messages.push({...copy(character),id:round.requestId+':3',utteranceIndex:3,seq:5});invalid(()=>parseGroupBackup(fourth));
});

test('UTF-8 byte and depth limits apply equally to text and object imports',async()=>{
  const backup=buildGroupBackup(await history());large(()=>parseGroupBackup(' '.repeat(MAX_BACKUP_BYTES+1)));
  const oversized=copy(backup);oversized.groups[0].title='文'.repeat(Math.ceil(MAX_BACKUP_BYTES/3));
  large(()=>parseGroupBackup(oversized));large(()=>parseGroupBackup(JSON.stringify(oversized)));
  let nested={};for(let i=0;i<GROUP_BACKUP_LIMITS.depth+1;i++)nested={child:nested};
  large(()=>parseGroupBackup(nested));large(()=>parseGroupBackup(JSON.stringify(nested)));
});

test('explicit group/message/round safety limits reject a file without changing member rules',async()=>{
  const backup=buildGroupBackup(await history());
  for(const field of ['groups','messages','rounds']){
    const value=copy(backup);value[field]=Array(GROUP_BACKUP_LIMITS[field]+1).fill(null);large(()=>parseGroupBackup(value));
  }
  const value=copy(backup),empty=value.groups.find(group=>!group.summary);
  empty.members=Array.from({length:50},(_,i)=>(i+100).toString(16).padStart(12,'0'));
  assert.equal(parseGroupBackup(value).backup.groups.find(group=>group.groupId===empty.groupId).members.length,50);
});

test('non-JSON objects, accessors, cycles, sparse arrays and hidden extra fields are rejected without execution',async()=>{
  const backup=buildGroupBackup(await history());let called=0;
  const getter=copy(backup);Object.defineProperty(getter,'secret',{get(){called++;return 'bad';},enumerable:true});invalid(()=>parseGroupBackup(getter));
  const json=copy(backup);json.toJSON=()=>{called++;return backup;};invalid(()=>parseGroupBackup(json));assert.equal(called,0);
  const cycle=copy(backup);cycle.loop=cycle;invalid(()=>parseGroupBackup(cycle));
  const hidden=copy(backup);Object.defineProperty(hidden,'private',{value:'bad'});invalid(()=>parseGroupBackup(hidden));
  const sparse=copy(backup);delete sparse.messages[0];invalid(()=>parseGroupBackup(sparse));
  invalid(()=>parseGroupBackup(new Date()));invalid(()=>parseGroupBackup(undefined));invalid(()=>parseGroupBackup('not JSON'));
});

test('a history with nothing but a finished summary exports as empty',()=>{
  const state={groups:[],messages:[],records:[{operation:'summary',phase:'committed',snapshot:{credential:'private'}}]};
  const backup=buildGroupBackup(state);assert.deepEqual(parseGroupBackup(backup).counts,{groups:0,messages:0,rounds:0,characters:0});
});
