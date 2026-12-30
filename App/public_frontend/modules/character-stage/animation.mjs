import { EXPRESSIONS } from './model.mjs';
import { setAnimationWithPhase } from './geometry.mjs';
import { consumeSteps, cloneJsonSteps } from './preparation.mjs';

// Per-character mapping retains A's loop/enter vocabulary. Optional face/hold and
// talk_source are adapter fields, pending A's final mapping; never confer approval.
export function prepareAnimations(input, mapping, options = {}) {
  return consumeSteps(prepareAnimationSteps(input, mapping, options));
}

// 020's own blink starts after the short body reactions have finished. For
// retain-original cells, sample only this expression and its own rig's idle.
// Never borrow another expression, swap attachments, or touch the speech layer.
export function bubuEyeMotion(loop, hold, idle) {
  const tracks = {bones:{}, deform:{}};
  const facial = /^(?:yan_[lr]\d*|meimao_[lr]\d*|(?:[a-z]+\/)?[a-z]+_(?:meimao|jiemao|yanpi)\d+)$/;
  for (const source of [loop, hold]) {
    for (const [name, curves] of Object.entries(source?.bones || {})) {
      if (facial.test(name)) tracks.bones[name] = {...tracks.bones[name], ...curves};
    }
    for (const [skin, slots] of Object.entries(source?.deform || {})) {
      for (const [name, mesh] of Object.entries(slots)) if (facial.test(name)) {
        const layer = tracks.deform[skin] ||= {};
        layer[name] = {...layer[name], ...mesh};
      }
    }
  }
  const keys = tracks.bones.yan_l7?.rotate || [];
  const peak = keys.findIndex(frame => frame.time > 0 && Math.abs(frame.angle || 0) > 0);
  if (peak < 1 || !(keys[peak-1].time < keys[peak].time)) return null;
  const time = keys[peak].time;
  // A smile can already have closed eyes and explicitly static, zero-offset
  // brows. Only there, allow the matching rig's own idle eyebrow motion through.
  // Move its key times with the current blink, preserving its authored offsets.
  const idlePeak = idle?.bones?.yan_l7?.rotate?.find(frame=>frame.time>0 && frame.angle)?.time;
  if (idlePeak) for (const name of ['meimao_l1','meimao_r1']) {
    for (const channel of ['translate','rotate']) {
      const curve=tracks.bones[name]?.[channel], native=idle.bones[name]?.[channel];
      if (curve?.length===1 && !curve[0].x && !curve[0].y && !curve[0].angle && native?.length>1) {
        tracks.bones[name][channel]=native.map(frame=>({...frame,time:(frame.time||0)*keys[peak].time/idlePeak}));
      }
    }
  }
  for (const group of [tracks.bones, ...Object.values(tracks.deform)]) {
    for (const [name, curves] of Object.entries(group)) {
      for (const [channel, frames] of Object.entries(curves)) if (frames.length < 2) delete curves[channel];
      if (!Object.keys(curves).length) delete group[name];
    }
  }
  return {time, tracks};
}

export function* prepareAnimationSteps(input, mapping, { gameId, allowDraft = false, localCostume = false, lookId } = {}) {
  const json = yield* cloneJsonSteps(input), original = input.animations;
  if (!mapping?.neutral?.loop || !original[mapping.neutral.loop]) throw Error('stage_mapping_neutral');
  const descendants = pattern => {
    const names = new Set(input.bones.filter(b => pattern.test(b.name)).map(b => b.name));
    for (let n = 0; n < input.bones.length; n++) for (const b of input.bones) if (names.has(b.parent)) names.add(b.name);
    return names;
  };
  const talkBones = descendants(/talk/i), closeBones = descendants(/close/i);
  const talkRoots = input.bones.filter(b => /talk/i.test(b.name)).map(b => b.name);
  const closeRoots = input.bones.filter(b => /close/i.test(b.name)).map(b => b.name);
  const talkSlots = new Set(input.slots.filter(s => talkBones.has(s.bone)).map(s => s.name));
  // Infinite Sight carries two extra pairs of mouth meshes on root.
  // Move the speaking half of each pair onto the existing speech track.
  const extraLips = localCostume && lookId === "look-002b" && gameId === "002";
  if (extraLips) for (const slot of input.slots) {
    if (slot.bone === "root" && /^(BS|YC)zui2$/.test(slot.name)) talkSlots.add(slot.name);
  }
  const lipCycle = localCostume && allowDraft && gameId === "008" && Boolean(mapping.neutral.lip_cycle);
  const mouthDisabled = ['007', '015'].includes(gameId) || (!talkSlots.size && !lipCycle);
  // Some costume mouth meshes are weighted to *both* a lip and the head.
  // Shrinking one bone to zero leaves a sliver of the other pose on screen.
  const slotMask = localCostume && talkSlots.size ? {
    talk:input.slots.flatMap((s,i)=>talkSlots.has(s.name)?[i]:[]),
    sameLayer:lipCycle,
    closed:input.slots.flatMap((s,i)=>closeBones.has(s.bone) ||
      (extraLips && s.bone==="root" && /^(BS|YC)zui$/.test(s.name)) ? [i] : []),
  } : null;
  const bodyNames = new Map(), mouthNames = new Map();
  function add(name, value) {
    if (Object.hasOwn(json.animations, name)) throw Error('stage_animation_collision');
    json.animations[name] = value; return name;
  }
  function* split(name) {
    if (!original[name]) throw Error('stage_mapping_animation');
    if (bodyNames.has(name)) return bodyNames.get(name);
    const body = yield* cloneJsonSteps(original[name]), mouth = {};
    for (const section of ['bones', 'slots']) {
      const selected = section === 'bones' ? talkBones : talkSlots;
      mouth[section] = {};
      for (const [key, value] of Object.entries(body[section] || {})) if (selected.has(key)) {
        mouth[section][key] = value; delete body[section][key];
      }
    }
    mouth.deform = {};
    for (const [skin, slots] of Object.entries(body.deform || {})) for (const name of Object.keys(slots)) if (talkSlots.has(name)) {
      (mouth.deform[skin] ||= {})[name] = slots[name]; delete slots[name];
    }
    // Visibility is explicit on BOTH versions, including when a prior track mixed out.
    body.bones ||= {}; mouth.bones ||= {};
    for (const name of talkRoots) {
      if (!slotMask) body.bones[name] = { scale: [{ x: 0, y: 0 }] };
      mouth.bones[name] = { ...mouth.bones[name], scale: mouth.bones[name]?.scale || [{ x: 1, y: 1 }] };
    }
    for (const name of closeRoots) {
      const scale = body.bones[name]?.scale;
      // A zero scale hides the closed group: reject this unknown recipe rather than reshape it.
      if (scale?.some(frame => (frame.x ?? 1) === 0 || (frame.y ?? 1) === 0)) throw Error('stage_closed_mouth_hidden');
      body.bones[name] = { ...body.bones[name], scale: scale || [{ x: 1, y: 1 }] };
      if (!slotMask) mouth.bones[name] = { scale: [{ x: 0, y: 0 }] };
    }
    const index = bodyNames.size;
    bodyNames.set(name, add(`xj_runtime_body_${index}`, body));
    mouthNames.set(name, mouthDisabled ? null : add(`xj_runtime_talk_${index}`, mouth));
    return bodyNames.get(name);
  }
  const entries = {};
  for (const state of EXPRESSIONS) {
    const requested = mapping[state], entry = requested && (allowDraft || requested.approved === true) ? requested : mapping.neutral;
    const loop = yield* split(entry.loop), enter = entry.enter ? yield* split(entry.enter) : null;
    const face = entry.face || null, hold = entry.hold || null;
    for (const name of [face, hold].filter(Boolean)) {
      const a = original[name];
      if (!name.startsWith('xj_') || !a || Object.keys(a.bones || {}).some(n => talkBones.has(n))
        || Object.keys(a.slots || {}).some(n => talkSlots.has(n))) throw Error('stage_face_track_invalid');
    }
    const talkSource = entry.talk_source || entry.loop; yield* split(talkSource);
    let talk = mouthNames.get(talkSource);
    if (lipCycle) {
      const clip = original[entry.lip_cycle];
      const lips = new Set(input.slots.filter(s=>s.bone==="fenni_58" || s.bone==="close_bone").map(s=>s.name));
      if (!clip?.slots || Object.keys(clip).some(k=>k!=="slots") || !Object.keys(clip.slots).length
        || Object.entries(clip.slots).some(([k,v])=>!lips.has(k) || Object.keys(v).some(type=>type!=="color")))
        throw Error("stage_lip_cycle_invalid");
      // The sorrowful idle on this suit detaches the meshes the color
      // cycle needs. Restore only its own named setup attachments, on track 2.
      let cycle = clip;
      if (lookId === "look-008c-02") {
        const slots = {...clip.slots};
        for (const slot of input.slots) {
          const track = slots[slot.name];
          if (track && slot.attachment && track.color?.some(f => !f.color.endsWith("00"))) {
            slots[slot.name] = {...track, attachment:[{time:0,name:slot.attachment}]};
          }
        }
        cycle={slots};
      }
      talk = add("xj_runtime_talk_cycle_"+state, cycle);
    }
    entries[state] = { loop, enter, face, hold, talk, sourceLoop: entry.loop,
      mix: entry.mix || {}, fallback: entry !== requested, tier: entry.tier || 'draft' };
    if (localCostume && gameId === '020' && ['look-020','look-020a'].includes(lookId) && entry === requested) {
      entries[state].eyeMotion = bubuEyeMotion(original[entry.loop], original[hold], original[mapping.neutral.loop]);
    }
    yield;
  }
  return { json, entries, bodyNames, bodyFor: name=>consumeSteps(split(name)), mouthDisabled, talkBones, closeBones, slotMask };
}

export class ActorAnimation {
  constructor(state, prepared) {
    this.state = state;
    // Parsed skeleton data owns the timelines. Do not retain source/clone JSON or the split closure.
    const { entries, mouthDisabled, talkBones, closeBones, slotMask } = prepared;
    this.masked = []; this.alphas = [];
    this.prepared = { entries, mouthDisabled, talkBones, closeBones, slotMask };
    this.expression = null; this.speaking = false; this.expressionTo('neutral');
  }
  expressionTo(name, live = false) {
    const entry = this.prepared.entries[name] || this.prepared.entries.neutral;
    if (this.expression === name && !(live && entry.enter)) return;
    const previous = this.entry; this.expression = name; this.entry = entry;
    const body = setAnimationWithPhase(this.state, 0, live && entry.enter ? entry.enter : entry.loop, !(live && entry.enter));
    body.mixDuration = entry.mix[previous?.sourceLoop] || 0.25;
    if (live && entry.enter) { const next = this.state.addAnimation(0, entry.loop, true, 0); next.mixDuration = body.mixDuration; }
    if (entry.face || entry.hold) {
      const face = !live && entry.hold ? entry.hold : entry.face || entry.hold;
      setAnimationWithPhase(this.state, 1, face, !live || !entry.hold);
      if (live && entry.face && entry.hold) this.state.addAnimation(1, entry.hold, true, 0).mixDuration = 0.25;
    } else if (this.state.getCurrent(1)) this.state.setEmptyAnimation(1, 0.25);
    this.mouthTo(this.speaking && !this.prepared.mouthDisabled, true);
  }
  mouthTo(speaking, force = false) {
    speaking = Boolean(speaking && this.entry?.talk && !this.prepared.mouthDisabled);
    if (!force && this.speaking === speaking) return;
    this.speaking = speaking;
    if (speaking && this.entry?.talk) setAnimationWithPhase(this.state, 2, this.entry.talk, true).mixDuration = 0;
    else if (this.state.getCurrent(2)) this.state.setEmptyAnimation(2, 0);
  }
  maskMouth(skeleton) {
    const mask = this.prepared.slotMask;
    if (!mask) return;
    // Some loops go fully transparent for a frame. Leave the resting lips
    // in place until there is a visible replacement on this skeleton.
    const hasLips = this.speaking && this.entry?.talk && !mask.sameLayer && mask.talk.some(i => {
      const slot = skeleton.slots[i];
      return slot.attachment && slot.color.a > .15;
    });
    const hidden = hasLips ? mask.closed : mask.talk;
    for (const i of hidden) {
      const color = skeleton.slots[i].color;
      this.masked.push(color); this.alphas.push(color.a); color.a = 0;
    }
  }
  unmaskMouth() {
    while (this.masked.length) this.masked.pop().a = this.alphas.pop();
  }
  sync(value, live = false) { this.expressionTo(value.expressionState, live); this.mouthTo(!!value.speaking); }
}

// Times are elapsed foreground seconds; no global canvas transform and no replay.
export function motionAt(name, time) {
  const duration = name === 'tremble' ? 0.65 : 0.5;
  if (!(time >= 0 && time < duration)) return { x: 0, y: 0, scale: 1 };
  const p = time / duration, wave = Math.sin(Math.PI * p);
  return { x: name === 'tremble' ? Math.sin(p * Math.PI * 12) * 3 * wave : 0,
    y: name === 'startle' ? 12 * wave : 0,
    scale: 1 + (name === 'lean_in' ? 0.035 : name === 'recoil' ? -0.035 : 0) * wave };
}
