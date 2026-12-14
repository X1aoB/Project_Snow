import test from 'node:test';
import assert from 'node:assert/strict';
import {GroupInterfaceFixture, ids, tokenFields, utterance} from './support/group-interface-fixture.mjs';
import {ActorPlayback} from '../../public_frontend/modules/character-stage/playback.mjs';

const fixture = () => new GroupInterfaceFixture({enabled: true, userActivated: true});
const speakers = value => value.stage.snapshot().characters.filter(item => item.speaking).map(item => item.characterId);
const noOverlap = value => assert.ok(value.mouthSamples.every(sample => sample.length <= 1));

test('proposal: reverse audio readiness preserves utterance order and exactly one current speaker', () => {
  const f = fixture();
  for (let i = 0; i < 3; i++) assert.equal(f.accept(utterance(i)), true);
  f.supplier.ready('synthetic-voice-2'); f.supplier.ready('synthetic-voice-1');
  assert.deepEqual(f.supplier.played, []);
  f.supplier.ready('synthetic-voice-0'); assert.deepEqual(speakers(f), [ids[0]]);
  f.supplier.end('synthetic-voice-0'); assert.deepEqual(speakers(f), [ids[1]]);
  // A duplicate old completion must not close the new speaker or drain the queue.
  f.supplier.end('synthetic-voice-0'); assert.deepEqual(speakers(f), [ids[1]]);
  f.supplier.end('synthetic-voice-1'); assert.deepEqual(speakers(f), [ids[2]]);
  f.supplier.end('synthetic-voice-2'); assert.deepEqual(speakers(f), []);
  assert.deepEqual(f.supplier.played, ['synthetic-voice-0', 'synthetic-voice-1', 'synthetic-voice-2']);
  assert.deepEqual(f.trace.filter(x => x.type.startsWith('voice-')).map(x => [x.type, x.token.utteranceIndex]),
    [['voice-start', 0], ['voice-stop', 0], ['voice-start', 1], ['voice-stop', 1], ['voice-start', 2], ['voice-stop', 2]]);
  noOverlap(f);
});

test('proposal: each utterance applies its face then reaction intent and stage motion before audio', () => {
  const f = fixture();
  for (let i = 0; i < 3; i++) f.accept(utterance(i, i === 2 ? ids[0] : ids[i]));
  for (let i = 0; i < 3; i++) { f.supplier.ready(`synthetic-voice-${i}`); f.supplier.end(`synthetic-voice-${i}`); }
  for (let i = 0; i < 3; i++) {
    const trace = f.trace.filter(x => x.token.utteranceIndex === i && !x.type.endsWith('-cancel'));
    assert.deepEqual(trace.map(x => x.type), ['face', 'reaction', 'motion', 'voice-start', 'voice-stop']);
    assert.equal(trace[0].state, utterance(i).expressionState);
    assert.equal(trace[1].triggerState, utterance(i).expressionState);
    assert.equal(trace[1].characterId, i===2 ? ids[0] : ids[i]);
    assert.equal(trace[2].motion, utterance(i).stageMotion);
    assert.ok(tokenFields.every(field => trace.every(event => event.token[field] === trace[0].token[field])));
  }
  assert.equal(f.stage.snapshot().characters.find(x => x.characterId === ids[0]).expressionState, 'focused');
  assert.equal(f.accept(utterance(0)), false); assert.equal(f.supplier.requests.length, 3);
  noOverlap(f);
});

test('proposal: next utterance cancels old reaction before its new face; neutral keeps no reaction and speaking end keeps face', () => {
  const f = fixture(); f.accept(utterance(0)); f.supplier.ready('synthetic-voice-0'); f.supplier.end('synthetic-voice-0');
  assert.equal(f.stage.snapshot().characters.find(x => x.characterId === ids[0]).expressionState, 'happy');
  f.accept(utterance(1, ids[0], {expressionState: 'neutral'})); f.supplier.ready('synthetic-voice-1');
  const cancel = f.trace.findIndex(x => x.type === 'reaction-cancel');
  const face = f.trace.findIndex(x => x.type === 'face' && x.token.utteranceIndex === 1);
  assert.ok(cancel >= 0 && cancel < face); assert.equal(f.trace[cancel].fadeMs, 250);
  assert.equal(f.trace.some(x => x.type === 'reaction' && x.token.utteranceIndex === 1), false);
  assert.equal(f.stage.snapshot().characters.find(x => x.characterId === ids[0]).expressionState, 'neutral');
  noOverlap(f);
});

test('proposal: skip cancels pending or active work; late ready and end cannot resume it', () => {
  const f = fixture(); f.accept(utterance(0)); f.accept(utterance(1)); f.accept(utterance(2));
  f.skip(); assert.equal(f.supplier.jobs.get('synthetic-voice-0').signal.aborted, true);
  f.supplier.ready('synthetic-voice-0'); assert.deepEqual(f.supplier.played, []);
  f.supplier.ready('synthetic-voice-1'); f.supplier.ready('synthetic-voice-2');
  f.skip(); assert.deepEqual(f.supplier.stopped, ['synthetic-voice-1']);
  f.supplier.end('synthetic-voice-1'); assert.deepEqual(speakers(f), [ids[2]]);
  assert.deepEqual(f.supplier.played, ['synthetic-voice-1', 'synthetic-voice-2']); noOverlap(f);
});

for (const transition of ['mute', 'background']) test(`proposal: ${transition} closes mouth and discards backlog; restoration never replays`, () => {
  const f = fixture(); f.accept(utterance(0)); f.accept(utterance(1)); f.supplier.ready('synthetic-voice-0');
  const set = value => transition === 'mute' ? f.setMuted(value) : f.setHidden(value);
  set(true); assert.deepEqual(speakers(f), []); assert.equal(f.queue.length, 0);
  f.supplier.ready('synthetic-voice-1'); f.supplier.end('synthetic-voice-0'); set(false);
  assert.deepEqual(speakers(f), []); assert.deepEqual(f.supplier.played, ['synthetic-voice-0']);
  f.accept(utterance(2)); f.supplier.ready('synthetic-voice-2'); assert.deepEqual(speakers(f), [ids[2]]); noOverlap(f);
});

for (const mode of ['new-scene', 'member-epoch', 'dispose']) test(`proposal: ${mode} invalidates old audio callbacks without silencing a new owner`, () => {
  const f = fixture(); f.accept(utterance(0)); f.accept(utterance(1)); f.supplier.ready('synthetic-voice-0');
  if (mode === 'dispose') f.dispose();
  else {
    f.changeScene(mode === 'new-scene' ? 'next-scene' : 'synthetic-scene', [ids[1], ids[2]]);
    f.accept(utterance(2, ids[2], {...f.scope})); f.supplier.ready('synthetic-voice-2');
  }
  f.supplier.ready('synthetic-voice-1'); f.supplier.end('synthetic-voice-0');
  assert.deepEqual(speakers(f), mode === 'dispose' ? [] : [ids[2]]);
  assert.equal(f.accept(utterance(3)), false); noOverlap(f); f.dispose(); f.dispose();
});

test('proposal: new arrivals while hidden remain static history and cannot replay on foreground', () => {
  const f = fixture(); f.setHidden(true); assert.equal(f.accept(utterance(0)), true);
  assert.deepEqual(f.supplier.requests, []); assert.deepEqual(f.trace.map(x => x.type), ['history']);
  assert.equal(f.stage.snapshot().characters.find(x => x.characterId === ids[0]).live, false);
  f.setHidden(false); assert.equal(f.accept(utterance(0)), false); assert.deepEqual(speakers(f), []);
  f.accept(utterance(1)); f.supplier.ready('synthetic-voice-1'); assert.deepEqual(speakers(f), [ids[1]]);
});

test('proposal: recovered history records no audio or reaction; same key cannot later become live', () => {
  const f = fixture(), old = utterance(0, ids[0], {live: false});
  assert.equal(f.accept(old), true); assert.equal(f.accept({...old, live: true}), false);
  assert.deepEqual(f.supplier.requests, []); assert.deepEqual(f.trace.map(x => x.type), ['history']); assert.deepEqual(speakers(f), []);
  // Also exercise the actual renderer-neutral playback history/pause rule.
  const sync = [], mouth = [], playback = new ActorPlayback({sync: (value, live) => sync.push(live), mouthTo: v => mouth.push(v)});
  const snapshot = f.stage.snapshot().characters.find(x => x.characterId === ids[0]);
  assert.deepEqual(playback.update(snapshot, false, 0), {x: 0, y: 0, scale: 1});
  assert.deepEqual(sync, [false]);
  playback.update({...snapshot, eventKey: 'synthetic-live', live: true}, true, 0);
  assert.deepEqual(playback.update({...snapshot, eventKey: 'synthetic-live', live: true}, false, 0.2), {x: 0, y: 0, scale: 1});
  assert.ok(mouth.includes(false));
});

test('proposal: unknown paid outcome keeps the original voice request ID and only reconciles, even after cancellation', () => {
  const f = fixture(); f.accept(utterance(0)); f.changeScene('next'); f.supplier.unknown('synthetic-voice-0');
  assert.equal(f.ledger.get('synthetic-voice-0'), 'unknown');
  for (let i = 0; i < 3; i++) {
    assert.equal(f.reconcile('synthetic-voice-0').disposition, 'unknown');
    assert.deepEqual(f.supplier.requests, ['synthetic-voice-0']);
  }
  f.supplier.ready('synthetic-voice-0');
  assert.deepEqual(f.supplier.requests, ['synthetic-voice-0']);
  assert.deepEqual(f.supplier.reconciliations, Array(3).fill('synthetic-voice-0'));
  assert.deepEqual(f.supplier.played, []); assert.deepEqual(speakers(f), []);
});

test('proposal: an unknown or failed utterance does not block subsequent confirmed audio or trigger retry', () => {
  const f = fixture(); for (let i = 0; i < 3; i++) f.accept(utterance(i));
  f.supplier.ready('synthetic-voice-2'); f.supplier.unknown('synthetic-voice-0'); f.supplier.fail('synthetic-voice-1');
  assert.deepEqual(f.supplier.played, ['synthetic-voice-2']); assert.equal(f.supplier.requests.length, 3);
  assert.deepEqual(speakers(f), [ids[2]]); noOverlap(f);
});

test('proposal: default-off, no gesture, action-only and neutral never synthesize or invent a reaction', () => {
  for (const options of [{}, {enabled: true}, {enabled: false, userActivated: true}]) {
    const f = new GroupInterfaceFixture(options); f.accept(utterance(0)); assert.deepEqual(f.supplier.requests, []); assert.deepEqual(speakers(f), []);
  }
  const f = fixture(); f.accept(utterance(0, ids[0], {hasSpeech: false, expressionState: 'neutral', stageMotion: 'startle'}));
  assert.deepEqual(f.supplier.requests, []); assert.deepEqual(f.trace.map(x => x.type), ['face', 'motion']);
  assert.equal(f.trace[1].motion, 'startle'); assert.deepEqual(speakers(f), []);
});

test('actual StageModel: every token dimension rejects stale mouth writes; duplicate keys cannot substitute a character', () => {
  const f = fixture(), value = utterance(0); f.accept(value); f.supplier.ready(value.voiceRequestId);
  for (const [field, changed] of Object.entries({sceneKey: 'old', epoch: 0, requestId: 'other', utteranceIndex: 9, characterId: ids[1]})) {
    f.stage.setSpeaking({...value, [field]: changed, speaking: false}); assert.deepEqual(speakers(f), [ids[0]], field);
  }
  assert.equal(f.accept({...value, characterId: ids[1]}), false);
  const eventsBefore = f.trace.length;
  assert.equal(f.accept(utterance(1, ids[1], {expressionState: 'not-an-expression'})), false);
  assert.equal(f.accept(utterance(1, ids[1], {stageMotion: 'https://invalid.example/asset'})), false);
  assert.equal(f.trace.length, eventsBefore); assert.equal(f.supplier.requests.length, 1); noOverlap(f);
});
