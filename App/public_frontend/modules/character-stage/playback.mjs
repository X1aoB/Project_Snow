import { motionAt } from './animation.mjs';

// Used by the renderer, independent of WebGL so stale/history/pause behavior is testable.
export class ActorPlayback {
  constructor(animation) { this.animation = animation; this.eventKey = null; this.motion = 'none'; this.motionTime = Infinity; }
  update(value, paused, dt) {
    if (value) {
      const fresh = !!value.eventKey && value.eventKey !== this.eventKey;
      this.animation?.sync(value, fresh && value.live && !paused);
      if (fresh) { this.eventKey = value.eventKey; this.motion = value.live ? value.stageMotion : 'none'; this.motionTime = 0; }
    } else this.animation?.mouthTo(false);
    if (paused) { this.motion = 'none'; this.animation?.mouthTo(false); }
    else this.motionTime += dt;
    return motionAt(this.motion, this.motionTime);
  }
}

export function slotPosition(characterId, previous, next, elapsed, live = true, initial = null) {
  const old = previous.indexOf(characterId), current = next.indexOf(characterId);
  const start = initial?.[characterId] ?? (old < 0 ? previous.length : old);
  const end = current < 0 ? -1 : current;
  const p = live ? Math.min(1, Math.max(0, elapsed / 0.5)) : 1;
  return start + (end - start) * p * p * (3 - 2 * p);
}

export function failureReason(error) {
  if(error?.message==='stage_context_lost')return 'webgl_lost';
  return ['stage_residency_budget', 'stage_texture_budget', 'stage_canvas_budget'].includes(error?.message) ? 'memory_budget' : 'resource_failure';
}
