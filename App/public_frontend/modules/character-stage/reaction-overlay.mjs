// Called after the current expression and speech have been sampled on their own clock.
// The renderer restores touched slots after drawing, including mesh deforms which some
// approved controllers deliberately retain between successive base frames.
export function reactionWeight(time, {attack, releaseStart, end}) {
  if (!(time > 0 && time < end)) return 0;
  const x = Math.min(1, time / attack, (end - time) / (end - releaseStart));
  return x * x * (3 - 2 * x);
}

const fields = ['x','y','rotation','scaleX','scaleY','shearX','shearY'];
export function captureReactionBones(skeleton, indices) {
  return indices.map(i => {
    const bone = skeleton.bones[i];
    return {bone, values: fields.map(key => bone[key])};
  });
}
export function restoreReactionBones(saved) {
  for (const {bone,values} of saved) fields.forEach((key,i) => {bone[key] = values[i];});
}

export function createReactionOverlay(spine, reader, data, entry, rules, currentEyes = () => null) {
  const bodies = new Map(), faces = new Map();
  const replace = spine.MixBlend.replace, add = spine.MixBlend.add, direction = spine.MixDirection.mixIn;
  const group = names => (names || []).map(name => data.findSlotIndex(name)).filter(i => i >= 0);
  const eyeSlots = group(entry.slotGroups?.eyes), mouthSlots = group(entry.slotGroups?.mouth);
  const saved = [], savedBones = [];
  const boneIndices = raw => Object.keys(raw.bones || {}).map(name => data.findBoneIndex(name));
  function compile(raw, name) {
    reader.readAnimation(raw, 'mo_' + name, data);
    // Each overlay belongs to one concrete rig. Do not add its tracks to the approved controller.
    return data.animations.pop();
  }
  function facePart(raw, name, slots) {
    if (!raw || !Object.keys(raw).length) return null;
    const visible = raw.slots || {};
    return {
      discrete: compile({slots: visible}, name + '_art'),
      continuous: compile({bones: raw.bones || {}, deform: raw.deform || {}}, name + '_pose'),
      bones: boneIndices(raw),
      slots,
      hide: slots.filter(index => !Object.hasOwn(visible, data.slots[index].name)),
    };
  }
  function ownEyes(expression) {
    // A null rule explicitly keeps the existing face. Bring its native blink
    // forward without ever replacing the art or touching the mouth.
    const sample = currentEyes(expression);
    if (!sample) return null;
    if (!faces.has(sample)) {
      const {time,tracks} = sample;
      function part(brow) {
        const select = group => Object.fromEntries(Object.entries(group).filter(([name])=>name.includes('meimao')===brow));
        const bones=select(tracks.bones),deform={};
        for (const [skin, meshes] of Object.entries(tracks.deform)) deform[skin]=select(meshes);
        const slots=group([...new Set(Object.values(deform).flatMap(skin=>Object.keys(skin)))]);
        if(!slots.length&&!Object.keys(bones).length)return null;
        return {slots,bones:boneIndices({bones}),continuous:compile({bones,deform},expression+(brow?'_brow':'_blink'))};
      }
      faces.set(sample, {time, native:true, eyes:part(false), brows:part(true)});
    }
    return faces.get(sample);
  }
  function prepare(motion, expression, variant = 'standard') {
    const row = rules[motion]?.[expression];
    if (!row || !Object.hasOwn(row, variant) || !entry.motions[motion]) return null;
    if (!bodies.has(motion)) {
      const raw = entry.motions[motion];
      bodies.set(motion, {clip: compile(raw, motion), bones: boneIndices(raw)});
    }
    const state = row[variant];
    if (state && !faces.has(state)) {
      const donor = entry.faces[state];
      if (!donor) throw Error('stage_reaction_donor_missing');
      faces.set(state, {
        time: donor.sampleTime,
        eyes: facePart(donor.eyes, state + '_eyes', eyeSlots),
        mouth: facePart(donor.mouth, state + '_mouth', mouthSlots),
      });
    }
    const face = state === null && entry.gameId === '020' ? ownEyes(expression) : faces.get(state);
    return {body: bodies.get(motion), face, timing: entry.timing[motion]};
  }
  function applyPart(part, skeleton, time, weight) {
    if (!part) return;
    savedBones.push(...captureReactionBones(skeleton, part.bones));
    for (const index of part.slots) {
      const slot = skeleton.slots[index], {r,g,b,a} = slot.color;
      saved.push({slot, attachment:slot.getAttachment(), deform:slot.deform.slice(), r,g,b,a});
    }
    // A swap of eyelashes or a mouth must take all of its mutually exclusive layers in
    // one frame. The brow/eye bones and meshes on the same attachment still mix continuously.
    if (part.discrete && weight >= 0.5) {
      part.discrete.apply(skeleton, 0, time, false, null, 1, replace, direction);
      for (const index of part.hide) skeleton.slots[index].color.a = 0;
    }
    part.continuous.apply(skeleton, 0, time, false, null, weight, replace, direction);
  }
  function restore() {
    restoreReactionBones(savedBones);
    savedBones.length = 0;
    for (const {slot,attachment,deform,r,g,b,a} of saved) {
      slot.setAttachment(attachment);
      slot.color.set(r,g,b,a);
      slot.deform.length = deform.length;
      for (let i = 0; i < deform.length; ++i) slot.deform[i] = deform[i];
    }
    saved.length = 0;
  }
  function apply(skeleton, {motion, expression, time, variant = 'standard', speaking = false, mouthDisabled = false, motionGain = 1}) {
    const selected = prepare(motion, expression, variant);
    if (!selected || !Number.isFinite(time) || time < 0) return false;
    const {body,face,timing} = selected;
    if (time > 0 && time < Math.min(body.clip.duration,timing.end)) {
      savedBones.push(...captureReactionBones(skeleton, body.bones));
      body.clip.apply(skeleton, 0, time, false, null, motionGain, add, direction);
    }
    const weight = reactionWeight(time, timing);
    if (face && weight) {
      if (face.native) {
        // Keep the gaze open at the peak of a startle or recoil. Only the
        // eyebrows hold through the gesture; the eyelids flinch and release.
        const blink = reactionWeight(time, {attack:.075,releaseStart:.09,end:.19});
        const focus = motion === 'lean_in' ? weight * .28 : motion === 'tremble' ? weight * .15 : 0;
        const lids = motion === 'lean_in' ? focus : Math.max(focus,blink);
        if(lids)applyPart(face.eyes, skeleton, face.time, lids);
        applyPart(face.brows, skeleton, face.time, weight);
      } else applyPart(face.eyes, skeleton, face.time, weight);
      if (!speaking && !mouthDisabled && !['007','015'].includes(entry.gameId)) {
        applyPart(face.mouth, skeleton, face.time, weight);
      }
    }
    return true;
  }
  return {prepare, apply, restore};
}
