import test from 'node:test';
import assert from 'node:assert/strict';
import {PreparationWork,yieldOrdinaryTask} from '../spine-stage/preparation.mjs';
import {WarmSlot} from '../spine-stage/warm-slot.mjs';

test('ordinary queue is serviced during boosted continuations, before preparation ends',async()=>{
  let now=0,lastNormal=0,maximum=0,normalTurns=0,boosts=0;
  const work=new PreparationWork({now:()=>now,yieldNow:async()=>{boosts++;},ordinaryYield:async()=>{maximum=Math.max(maximum,now-lastNormal);lastNormal=now;normalTurns++;}});
  await work.steps('synthetic',(function*(){for(let i=0;i<1000;i++){now++;yield;}})());
  assert.ok(normalTurns>20);assert.ok(boosts>20);assert.ok(maximum<=32);
});

test('wall-clock timer runs before a long cooperative task completes',async()=>{
  let ran=false,done=false,observed=false;
  const timer=setTimeout(()=>{ran=true;observed=!done;},0);
  const start=performance.now();
  const work=new PreparationWork({budgetMs:2,fairnessMs:8,yieldNow:()=>Promise.resolve()});
  try{await work.steps('cpu',(function*(){while(performance.now()-start<60)yield;})());done=true;
    assert.ok(ran&&observed,'normal timers must not wait for the whole task');
  }finally{clearTimeout(timer);}
});

test('prepared actor is consumed without preparing twice and released once on eviction',async()=>{
  let calls=0,releases=0;
  const slot=new WarmSlot({prepare:async asset=>{calls++;return {id:asset.characterId};},release:()=>releases++,canFit:()=>true});
  assert.equal(await slot.offer({characterId:'fourth'}),true);
  assert.equal((await slot.take('fourth')).id,'fourth');assert.equal(calls,1);
  assert.equal(await slot.take('fourth'),null);
  await slot.offer({characterId:'fifth'});await slot.dispose();assert.equal(releases,1);
});

test('speculation refuses insufficient budget before preparation and frees oversize result',async()=>{
  let calls=0,releases=0,fit=false;
  const slot=new WarmSlot({prepare:async()=>{calls++;return {};},release:()=>releases++,canFit:(_,actor)=>fit&&!actor});
  assert.equal(await slot.offer({characterId:'a'}),false);assert.equal(calls,0);
  fit=true;assert.equal(await slot.offer({characterId:'a'}),false);assert.equal(calls,1);assert.equal(releases,1);assert.equal(slot.actor,null);
});

test('disposal rejects late prepared ownership and never leaks its resources',async()=>{
  let resolve,releases=0;
  const slot=new WarmSlot({prepare:()=>new Promise(r=>resolve=r),release:()=>releases++,canFit:()=>true});
  const pending=slot.offer({characterId:'a'});await Promise.resolve();const dispose=slot.dispose();resolve({});
  assert.equal(await pending,false);await dispose;assert.equal(releases,1);assert.equal(slot.actor,null);
});
