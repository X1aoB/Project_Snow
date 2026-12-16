// Renderer-neutral B/C contract. No chat bodies, persistence, or world state.
export const EXPRESSIONS = Object.freeze(['neutral', 'gentle_smile', 'happy', 'amused', 'teasing', 'relieved', 'serious', 'focused', 'thinking', 'confused', 'skeptical', 'concerned', 'surprised', 'embarrassed', 'sad', 'disappointed', 'annoyed', 'angry']);
export const MOTIONS = Object.freeze(['none', 'lean_in', 'tremble', 'recoil', 'startle']);
const key = v => JSON.stringify([v.requestId, v.utteranceIndex]);
const sameKey = (a, b) => a && b && a.sceneKey === b.sceneKey && a.epoch === b.epoch && a.characterId === b.characterId && key(a) === key(b);

export class StageModel {
  constructor({ mode, characterIds }) {
    if (!['single', 'gathering'].includes(mode) || !Array.isArray(characterIds) || !characterIds.length
      || characterIds.some(id => !/^[a-f0-9]{12}$/.test(id)) || new Set(characterIds).size !== characterIds.length) throw Error('stage_registry_invalid');
    this.mode = mode; this.registry = new Set(characterIds); this.limit = mode === 'single' ? 1 : 3;
    this.scope = null; this.participants = []; this.visible = []; this.expressions = new Map();
    this.seen = new Set(); this.active = null; this.speaking = null; this.paused = false; this.disposed = false;
  }
  current(v) { return !this.disposed && v && this.scope && v.sceneKey === this.scope.sceneKey && v.epoch === this.scope.epoch; }
  setParticipants(v) {
    if (this.disposed) return false;
    if (!v || typeof v.sceneKey !== 'string' || !v.sceneKey || !Number.isSafeInteger(v.epoch) || v.epoch < 0
      || !Array.isArray(v.characterIds) || new Set(v.characterIds).size !== v.characterIds.length
      || v.characterIds.some(id => !this.registry.has(id))
      || (this.mode === 'single' ? v.characterIds.length !== 1 : v.characterIds.length < 2)) throw Error('stage_participants_invalid');
    if (this.scope && v.epoch <= this.scope.epoch) return false;
    const sameScene = this.scope?.sceneKey === v.sceneKey;
    if (!sameScene) this.limit = this.mode === 'single' ? 1 : 3;
    this.scope = { sceneKey: v.sceneKey, epoch: v.epoch };
    this.participants = [...v.characterIds];
    this.visible = sameScene ? this.visible.filter(id => this.participants.includes(id)) : [];
    for (const id of this.participants) if (this.visible.length < this.limit && !this.visible.includes(id)) this.visible.push(id);
    if (!sameScene) this.expressions.clear();
    for (const id of this.expressions.keys()) if (!this.participants.includes(id)) this.expressions.delete(id);
    this.seen.clear(); this.active = this.speaking = this.cue = null;
    return true;
  }
  // Reserve the next seat and dim the previous speaker while sound is
  // prepared. A cue is not an utterance and must not consume its animation.
  cueSpeaker(v) {
    if (this.mode !== "gathering" || !this.current(v) || !this.participants.includes(v.characterId)) return false;
    this.cue = v.characterId;
    this.active = this.speaking = null;
    if (!this.visible.includes(v.characterId)) this.visible = [...this.visible, v.characterId].slice(-this.limit);
    return true;
  }
  present(v) {
    if (!this.current(v)) return { applied: false, reason: 'stale' };
    if (!this.participants.includes(v.characterId) || typeof v.requestId !== 'string' || !v.requestId
      || !Number.isSafeInteger(v.utteranceIndex) || v.utteranceIndex < 0 || typeof v.live !== 'boolean'
      || !EXPRESSIONS.includes(v.expressionState) || !MOTIONS.includes(v.stageMotion)) return { applied: false, reason: 'invalid' };
    if (this.seen.has(key(v))) return { applied: false, reason: 'duplicate' };
    this.seen.add(key(v));
    this.active = { ...v }; this.speaking = this.cue = null;
    this.expressions.set(v.characterId, v.expressionState);
    if (!this.visible.includes(v.characterId)) this.visible = [...this.visible, v.characterId].slice(-this.limit);
    return { applied: true };
  }
  setSpeaking(v) {
    if (!this.current(v) || !sameKey(this.active, v) || !this.active.live) return;
    if (v.speaking === true) this.speaking = { ...this.active };
    else if (v.speaking === false) this.speaking = null;
  }
  lowerLimit() {
    if (this.limit !== 3) return false;
    this.limit = 2; this.visible = this.visible.slice(-2); return true;
  }
  snapshot() {
    return { scope: this.scope && { ...this.scope }, visibleLimit: this.limit, paused: this.paused,
      characters: this.visible.map(characterId => ({ characterId, expressionState: this.expressions.get(characterId) || 'neutral',
        ...(this.cue === characterId ? { focused: true } : {}),
        speaking: !this.paused && this.speaking?.characterId === characterId,
        eventKey: this.active?.characterId === characterId ? JSON.stringify([this.scope.sceneKey, this.scope.epoch, key(this.active)]) : null,
        live: this.active?.characterId === characterId && this.active.live,
        stageMotion: this.active?.characterId === characterId ? this.active.stageMotion : 'none' })) };
  }
  dispose() { this.disposed = true; this.visible = []; this.participants = []; this.seen.clear(); this.expressions.clear(); this.active = this.speaking = null; }
}

// Only foreground, fully loaded draw calls count. Reset on loading/pause/roster change.
export class PerformanceWindows {
  constructor() { this.reset(); }
  reset() { this.start = null; this.frames = 0; this.low = 0; }
  frame(now) {
    if (this.start === null) { this.start = now; return false; }
    this.frames++;
    const elapsed = now - this.start;
    if (elapsed < 5000) return false;
    this.low = this.frames * 1000 / elapsed < 24 ? this.low + 1 : 0;
    this.frames = 0; this.start = now;
    if (this.low < 2) return false;
    this.reset(); return true;
  }
}

export class FrameClock {
  // fps 0 (the stage's choice since 12-09) draws on every display refresh: a 60 FPS cap on a
  // 75, 144 or 165 Hz screen lands frames unevenly and the motion stutters. A positive fps still caps.
  constructor(fps = 0) {
    this.interval = fps > 0 ? 1000 / fps : 0;
    // Rounded RAF timestamps can land just before the ideal deadline. Keep the
    // deadline on its original grid, accepting at most 2 ms early (less than a
    // quarter of the target interval), without substituting callback wall time.
    this.earlyTolerance = Math.min(2, this.interval / 4);
    this.reset();
  }
  reset() { this.last = null; this.deadline = null; }
  tick(now) {
    if (this.last === null) { this.last = now; this.deadline = now + this.interval; return 0; }
    // Uncapped: a callback with no new time to show (the same vsync again) draws nothing.
    if (!this.interval) { if (now <= this.last) return null; const dt = (now - this.last) / 1000; this.last = now; return dt; }
    if (now + this.earlyTolerance < this.deadline) return null;
    const dt = (now - this.last) / 1000;
    this.last = now;
    // Skip missed deadlines past the same tolerance window, so a late frame
    // cannot cause a second catch-up draw for the identical timestamp.
    this.deadline += Math.max(1, Math.floor((now + this.earlyTolerance - this.deadline) / this.interval) + 1) * this.interval;
    return dt;
  }
}
