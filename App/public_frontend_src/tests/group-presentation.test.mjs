import test from 'node:test';
import assert from 'node:assert/strict';
import {beginGroupPresentation,mountGatheringStage} from '../../public_frontend/modules/group-stage.mjs';
import {StageModel} from '../../public_frontend/modules/character-stage/model.mjs';
const record={requestId:'request',snapshot:{envelope:{chat:{communication_channel:'in_person',gathering_id:'scene'}}}};
const utterance={utterance_index:0,character_id:'alice',performance:{expression_state:'happy',stage_motion:'lean_in'}};
function fixture(presentUtterance){
  const calls=[];
  const options={createCharacterStage:()=>({setParticipants(){},presentUtterance,setSpeaking:v=>calls.push(v),dispose(){}}),
    characters:['alice','bob'],gathering:{id:'scene',participants:['alice','bob']},epoch:3};
  return {stage:mountGatheringStage({},options),calls};
}
test('slow stage is independent of text and cannot start speaking after text ends',async()=>{
  let finish;
  const {stage,calls}=fixture(()=>new Promise(resolve=>finish=resolve));
  const lease=beginGroupPresentation(stage,record,utterance,true);
  lease.setSpeaking(true);
  await Promise.resolve();
  let text='';text+='readable immediately';assert.equal(text,'readable immediately');
  lease.stop();finish({applied:true});await lease.done;
  assert.equal(calls.filter(v=>v.speaking).length,0);
});
test('stage failure or a new scene never rejects the text lease or speaks late',async()=>{
  const failed=fixture(async()=>{throw Error('synthetic-art-failure');});
  assert.equal(await beginGroupPresentation(failed.stage,record,utterance,true).done,null);
  let finish,current=true;
  const {stage,calls}=fixture(()=>new Promise(resolve=>finish=resolve));
  const lease=beginGroupPresentation(stage,record,utterance,true,()=>current);
  await Promise.resolve();current=false;finish({applied:true});await lease.done;
  assert.equal(calls.filter(v=>v.speaking).length,0);
});
test('only live matching gathering metadata reaches the static controller; disposal closes the lease',async()=>{
  const presented=[];const {stage,calls}=fixture(async v=>{presented.push(v);return {applied:true};});
  await stage.present(record,utterance,false);
  await stage.present({...record,snapshot:{envelope:{chat:{communication_channel:'text'}}}},utterance,true);
  assert.equal(presented.length,0);
  const lease=beginGroupPresentation(stage,record,utterance,true);lease.setSpeaking(true);await lease.done;lease.stop();
  assert.deepEqual(calls.map(v=>v.speaking),[true,false]);
  assert.equal(presented[0].expressionState,'happy');assert.equal(presented[0].stageMotion,'lean_in');
  stage.dispose();await stage.present(record,utterance,true);assert.equal(presented.length,1);
});
test('static constructor failure leaves an explicit text fallback',async()=>{
  const child={remove(){}};let shown;
  const host={ownerDocument:{createElement:()=>child},replaceChildren:p=>shown=p.textContent};
  const stage=mountGatheringStage(host,{createCharacterStage(){throw Error('synthetic');},gathering:{id:'scene',participants:[]},epoch:1});
  assert.match(shown,/可以继续聊/);
  await beginGroupPresentation(stage,record,utterance,true).done;stage.dispose();
});
test('present only selects the actor; action-only and history never open a mouth',async()=>{
  const {stage,calls}=fixture(async()=>({applied:true}));
  await stage.present(record,utterance,true);
  assert.deepEqual(calls,[]);
  const action=beginGroupPresentation(stage,record,{...utterance,content_blocks:[{type:'action',text:'synthetic'}]},true);
  await action.done;action.stop();assert.equal(calls.some(value=>value.speaking),false);
  const history=beginGroupPresentation(stage,record,utterance,false);history.setSpeaking(true);await history.done;
  assert.equal(calls.some(value=>value.speaking),false);
});
for(const blocks of [['speech','action'],['action','speech']])test(`block mouth lease follows ${blocks.join(' then ')} without re-presenting the utterance`,async()=>{
  let presented=0;const {stage,calls}=fixture(async()=>{presented++;return {applied:true};});
  const lease=beginGroupPresentation(stage,record,utterance,true);await lease.done;
  const samples=[];
  for(const type of blocks){lease.setSpeaking(type==='speech');samples.push(calls.at(-1).speaking);lease.setSpeaking(false);samples.push(calls.at(-1).speaking);}
  lease.stop();lease.setSpeaking(true);
  assert.deepEqual(samples,blocks.flatMap(type=>[type==='speech',false]));assert.equal(presented,1);assert.equal(calls.at(-1).speaking,false);
});
test('late stage readiness observes the current block, not a speech block that already finished',async()=>{
  let finish;const {stage,calls}=fixture(()=>new Promise(resolve=>finish=resolve));
  const lease=beginGroupPresentation(stage,record,utterance,true);lease.setSpeaking(true);await Promise.resolve();
  lease.setSpeaking(false);finish({applied:true});await lease.done;
  assert.equal(calls.some(value=>value.speaking),false);
  lease.setSpeaking(true);assert.equal(calls.at(-1).speaking,true);lease.stop();assert.equal(calls.at(-1).speaking,false);
});
test('rejected or stale presentation cannot receive a speaking token',async()=>{
  for(const applied of [false]){
    const {stage,calls}=fixture(async()=>({applied}));
    const lease=beginGroupPresentation(stage,record,utterance,true);lease.setSpeaking(true);
    assert.equal(await lease.done,null);assert.deepEqual(calls,[]);
  }
  let current=true;const {stage,calls}=fixture(async()=>({applied:true}));
  const lease=beginGroupPresentation(stage,record,utterance,true,()=>current);await lease.done;current=false;
  lease.setSpeaking(true);assert.equal(calls.some(value=>value.speaking),false);lease.stop();
});
test('the actual StageModel keeps one speaker and rejects an old lease closing a newer utterance',async()=>{
  const ids=['000000000001','000000000002'],model=new StageModel({mode:'gathering',characterIds:ids});
  const stage=mountGatheringStage({}, {createCharacterStage:()=>({setParticipants:v=>model.setParticipants(v),
    presentUtterance:async v=>model.present(v),setSpeaking:v=>model.setSpeaking(v),dispose:()=>model.dispose()}),
    characters:ids,gathering:{id:'scene',participants:ids},epoch:3});
  const first=beginGroupPresentation(stage,record,{...utterance,character_id:ids[0]},true);first.setSpeaking(true);await first.done;
  assert.deepEqual(model.snapshot().characters.filter(v=>v.speaking).map(v=>v.characterId),[ids[0]]);
  const next=beginGroupPresentation(stage,record,{...utterance,utterance_index:1,character_id:ids[1]},true);next.setSpeaking(true);await next.done;
  first.stop();assert.deepEqual(model.snapshot().characters.filter(v=>v.speaking).map(v=>v.characterId),[ids[1]]);
  next.stop();assert.equal(model.snapshot().characters.some(v=>v.speaking),false);stage.dispose();
});

function coldStage(options={}) {
  let status;
  const view=mountGatheringStage({},{
    characters:['alice','bob'],gathering:{id:'scene',participants:['alice','bob']},epoch:4,
    dynamicEnabled:true,...options,
    createCharacterStage({onStatus}) {
      status=onStatus;
      onStatus({renderer:'static',reason:'initial'});
      return {setParticipants(){},dispose(){}};
    }
  });
  return {view,notify:reason=>status({renderer:reason==='ready'?'dynamic':'static',reason})};
}
test('only the first live voice waits for pending artwork, not a ready or static stage',async()=>{
  for(const options of [{dynamicEnabled:false},{reducedMotion:true}]) {
    assert.equal(coldStage(options).view.waitForFirstFrame(),undefined);
  }
  for(const reason of ['ready','disabled','resource_failure','webgl_lost','disposed']) {
    const {view,notify}=coldStage();
    let complete=false;
    const first=view.waitForFirstFrame().then(()=>{complete=true;});
    assert.equal(view.waitForFirstFrame(),undefined);
    await Promise.resolve();
    assert.equal(complete,false);
    if(reason==='disposed')view.dispose();else notify(reason);
    await Promise.resolve();
    assert.equal(complete,true);
    await first;
    assert.equal(view.waitForFirstFrame(),undefined);
  }
  const warm=coldStage();warm.notify('ready');
  assert.equal(warm.view.waitForFirstFrame(),undefined);
});
test('a renderer that never reports releases audio at the first-frame deadline',async t=>{
  let expire,ms;
  t.mock.method(globalThis,'setTimeout',(callback,delay)=>{expire=callback;ms=delay;});
  const {view}=coldStage();
  const pending=view.waitForFirstFrame();
  assert.equal(ms,2500);
  expire();await pending;
  assert.equal(view.waitForFirstFrame(),undefined);
});
test('identical analyser samples do not repaint the whole group',async()=>{
  const {stage,calls}=fixture(async()=>({applied:true}));
  const lease=beginGroupPresentation(stage,record,utterance,true);
  await lease.done;
  calls.length=0;
  for(const flag of [false,true,true,true,false,false])lease.setSpeaking(flag);
  assert.deepEqual(calls.map(v=>v.speaking),[true,false]);
  lease.stop();
});
