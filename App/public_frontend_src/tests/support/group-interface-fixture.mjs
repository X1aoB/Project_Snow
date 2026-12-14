// C-N4 executable PROPOSAL, test-only. No product import, audio/network, or Spine.
import {StageModel, EXPRESSIONS, MOTIONS} from '../../../public_frontend/modules/character-stage/model.mjs';

export const ids = ['000000000001', '000000000002', '000000000003', '000000000004'];
export const tokenFields = ['sceneKey', 'epoch', 'requestId', 'utteranceIndex', 'characterId'];
const key = value => JSON.stringify([value.sceneKey, value.epoch, value.requestId, value.utteranceIndex]);
const sameToken = (a, b) => tokenFields.every(field => a?.[field] === b?.[field]);

export class FakeVoiceSupplier {
  constructor() { this.requests = []; this.reconciliations = []; this.jobs = new Map(); this.played = []; this.stopped = []; }
  request(value) {
    if (this.jobs.has(value.voiceRequestId)) throw Error('duplicate_paid_request');
    this.requests.push(value.voiceRequestId); this.jobs.set(value.voiceRequestId, value);
  }
  ready(id) {
    const job = this.jobs.get(id);
    // Deliberately deliver after abort as well: consumers must check ownership.
    job.onReady({play: onEnd => { this.played.push(id); job.onEnd = onEnd; },
      stop: () => this.stopped.push(id)});
  }
  unknown(id) { this.jobs.get(id).onUnknown(); }
  fail(id) { this.jobs.get(id).onFailure(); }
  end(id) { this.jobs.get(id).onEnd?.(); }
  reconcile(id) { this.reconciliations.push(id); return {voiceRequestId: id, disposition: 'unknown'}; }
}

export class GroupInterfaceFixture {
  constructor({supplier = new FakeVoiceSupplier(), enabled = false, userActivated = false} = {}) {
    this.supplier = supplier; this.enabled = enabled; this.userActivated = userActivated;
    this.stage = new StageModel({mode: 'gathering', characterIds: ids});
    this.scope = {sceneKey: 'synthetic-scene', epoch: 1};
    this.stage.setParticipants({...this.scope, characterIds: ids});
    this.queue = []; this.active = null; this.visualOwner = null; this.seen = new Map(); this.ledger = new Map();
    this.trace = []; this.mouthSamples = []; this.muted = false; this.hidden = false; this.disposed = false;
    this.turn = 0;
  }
  current(value) { return !this.disposed && sameToken({...value, ...this.scope}, value); }
  owned(entry) { return this.current(entry.token) && !entry.consumed && this.queue.includes(entry); }
  sample() {
    this.mouthSamples.push(this.stage.snapshot().characters.filter(value => value.speaking).map(value => value.characterId));
  }
  note(type, token, extra = {}) { this.trace.push({type, token: {...token}, ...extra}); }
  releaseVisual(reason) {
    if (!this.visualOwner) return;
    const {token, visual} = this.visualOwner; this.visualOwner = null;
    if (visual.expressionState !== 'neutral') this.note('reaction-cancel', token, {reason, fadeMs: 250});
    if (visual.stageMotion !== 'none') this.note('motion-cancel', token, {reason});
  }
  accept(value) {
    const token = Object.freeze(Object.fromEntries(tokenFields.map(field => [field, value[field]])));
    if (!this.current(token) || !this.stage.participants.includes(token.characterId)
        || typeof token.requestId !== 'string' || !token.requestId
        || !Number.isSafeInteger(token.utteranceIndex) || token.utteranceIndex < 0
        || !EXPRESSIONS.includes(value.expressionState) || !MOTIONS.includes(value.stageMotion)
        || typeof value.live !== 'boolean' || this.seen.has(key(token))) return false;
    this.seen.set(key(token), token);
    const visual = {...token, expressionState: value.expressionState, stageMotion: value.stageMotion, live: value.live};
    if (!value.live || this.hidden) {
      // History population is a separate phase; a late hydration cannot replace live playback.
      if (!this.active && !this.queue.length) this.stage.present({...visual, live: false});
      this.note('history', token); this.sample(); return true;
    }
    const eligible = value.hasSpeech && this.enabled && this.userActivated && !this.muted && !this.hidden;
    if (eligible && (!value.voiceRequestId || this.ledger.has(value.voiceRequestId))) return false;
    const entry = {token, visual, voiceRequestId: value.voiceRequestId, state: eligible ? 'pending' : 'silent',
      consumed: false, abort: new AbortController(), clip: null};
    this.queue.push(entry);
    if (eligible) {
      this.ledger.set(entry.voiceRequestId, 'pending');
      this.supplier.request({voiceRequestId: entry.voiceRequestId, token, signal: entry.abort.signal,
        onReady: clip => {
          if (!this.owned(entry) || entry.state !== 'pending') return;
          entry.clip = clip; entry.state = 'ready'; this.ledger.set(entry.voiceRequestId, 'confirmed'); this.pump();
        },
        onUnknown: () => {
          // Accounting survives cancellation; it can never enqueue or open a mouth.
          if (this.ledger.get(entry.voiceRequestId) !== 'pending') return;
          this.ledger.set(entry.voiceRequestId, 'unknown');
          if (this.owned(entry)) { entry.state = 'unknown'; this.pump(); }
        },
        onFailure: () => {
          if (!this.owned(entry) || entry.state !== 'pending') return;
          entry.state = 'failed'; this.ledger.set(entry.voiceRequestId, 'failed'); this.pump();
        }});
    }
    this.pump(); return true;
  }
  pump() {
    while (!this.disposed && !this.active && this.queue.length) {
      const entry = this.queue[0];
      if (entry.state === 'pending') return;
      this.queue.shift(); entry.consumed = true;
      if (!this.current(entry.token)) continue;
      this.releaseVisual('next-utterance');
      const presented = this.stage.present(entry.visual);
      if (!presented.applied) continue;
      this.visualOwner = entry;
      // These are semantic intents recorded by a spy, NOT runtime asset resolution.
      this.note('face', entry.token, {state: entry.visual.expressionState});
      if (entry.visual.expressionState !== 'neutral') this.note('reaction', entry.token, {triggerState: entry.visual.expressionState, characterId: entry.token.characterId});
      this.note('motion', entry.token, {motion: entry.visual.stageMotion}); this.sample();
      if (entry.state !== 'ready' || this.muted || this.hidden) continue;
      this.active = entry; const lease = ++this.turn;
      this.stage.setSpeaking({...entry.token, speaking: true}); this.note('voice-start', entry.token); this.sample();
      entry.clip.play(() => {
        if (this.active !== entry || lease !== this.turn || !this.current(entry.token)) return;
        this.finish('end');
      });
    }
  }
  finish(reason) {
    const entry = this.active;
    if (!entry) return;
    this.active = null; ++this.turn;
    this.stage.setSpeaking({...entry.token, speaking: false}); this.note('voice-stop', entry.token, {reason}); this.sample();
    if (reason !== 'end') entry.clip.stop();
    this.pump();
  }
  skip() {
    if (this.active) this.finish('skip');
    else if (this.queue.length) {
      const entry = this.queue.shift(); entry.consumed = true; entry.abort.abort();
      this.note('cancel', entry.token, {reason: 'skip'}); this.pump();
    }
  }
  cancel(reason) {
    // Empty pending work BEFORE closing active: no next entry can start during cancellation.
    for (const entry of this.queue.splice(0)) { entry.consumed = true; entry.abort.abort(); this.note('cancel', entry.token, {reason}); }
    this.finish(reason); this.releaseVisual(reason);
  }
  setMuted(value) { this.muted = value; if (value) this.cancel('mute'); }
  setHidden(value) { this.hidden = value; if (value) this.cancel('background'); this.stage.paused = value; this.sample(); }
  changeScene(sceneKey, characterIds = ids) {
    this.cancel('scene'); this.scope = {sceneKey, epoch: this.scope.epoch + 1}; this.seen.clear();
    this.stage.setParticipants({...this.scope, characterIds}); this.sample();
  }
  reconcile(voiceRequestId) {
    if (!['pending', 'unknown'].includes(this.ledger.get(voiceRequestId))) return null;
    return this.supplier.reconcile(voiceRequestId);
  }
  dispose() { if (this.disposed) return; this.cancel('dispose'); this.disposed = true; this.stage.dispose(); this.sample(); }
}

export function utterance(index, characterId = ids[index % ids.length], extra = {}) {
  return {sceneKey: 'synthetic-scene', epoch: 1, requestId: 'synthetic-chat-request', utteranceIndex: index,
    characterId, expressionState: ['happy', 'sad', 'focused'][index % 3],
    stageMotion: ['lean_in', 'recoil', 'none'][index % 3], live: true, hasSpeech: true,
    voiceRequestId: `synthetic-voice-${index}`, ...extra};
}
