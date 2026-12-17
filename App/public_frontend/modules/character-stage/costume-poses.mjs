// Keep conversation poses on the current skeleton. An outfit's own loop can
// include a dramatic lighting effect or a smile that conflicts with the line.
// Only reuse complete, compatible tracks already shipped on the same actor.
export function conversationPoses(mapping, gameId, lookId) {
  if (!mapping?.neutral?.loop) return mapping;
  const result = { ...mapping };
  function use(state, body, face = body) {
    const original = mapping[state], base = mapping[body], expression = mapping[face];
    if (!original || !base?.loop || !expression) return;
    result[state] = { ...original, loop: base.loop, hold: expression.hold || null,
      face: expression.face || null, talk_source: original.talk_source || original.loop };
  }
  for (const state of ["focused", "serious"]) {
    const loop = mapping[state]?.loop || "";
    // Preserve expressive brows and lips, without flashes over eyes or glasses.
    if (/_stand_shenge$/i.test(loop)) use(state, "neutral", state);
    if (/_stand_fanguang$/i.test(loop)) use(state, "serious");
  }
  if (/_stand_kuxiao$/i.test(mapping.disappointed?.loop || "")) use("disappointed", "sad", "concerned");
  if (gameId === "004" && /_stand_kaixin$/i.test(mapping.gentle_smile?.loop || ""))
    use("gentle_smile", "neutral", "teasing");
  if (gameId === "016") use("sad", "sad", "concerned");
  if (gameId === "011") use("confused", "skeptical", "confused");
  // 小天师's doubt idle contains an incomplete mouth fade. Its own
  // thinking speech track articulates on the same slots without changing the eyes.
  if (lookId === "look-020" && mapping.thinking?.talk_source) {
    for (const state of ["confused","skeptical"]) if (result[state]) {
      result[state] = {...result[state], talk_source:mapping.thinking.talk_source};
    }
  }
  if (lookId === "look-002b") {
    use("focused", "neutral", "serious");
    use("disappointed", "sad", "concerned");
  }
  return result;
}

// Ratios of the measured spine-chain travel in the primary rig and each
// longer replacement rig. Keep timing, pivots and the actor's own idle.
const travel = { "look-013a": .90, "look-013b": .93, "look-013b-02": .92, "look-024": .91 };

export function costumeMotion(lookId, skeleton, entry) {
  const parents = new Map(skeleton.bones.map(b => [b.name, b.parent]));
  const chain = Object.keys(entry.motions?.lean_in?.bones || {});
  if (chain.length !== 5 || parents.size !== skeleton.bones.length) return 0;
  // A name match alone could animate a sleeve on a replacement skeleton.
  const valid = chain.some(start => {
    const seen = new Set();
    for (let name = start; name; name = parents.get(name)) {
      if (seen.has(name) || !parents.has(name)) return false;
      seen.add(name);
    }
    return chain.every(name => seen.has(name));
  });
  if (!valid || !Object.values(entry.motions).every(clip => {
    const keys = Object.keys(clip.bones || {});
    return keys.length === chain.length && keys.every(k => chain.includes(k));
  })) return 0;
  return Object.hasOwn(travel, lookId) ? travel[lookId] : 1;
}
