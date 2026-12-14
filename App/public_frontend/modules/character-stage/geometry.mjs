import { consumeSteps } from './preparation.mjs';
export const GEOMETRY_SCHEMA = 'project-snow-spine-atlas-geometry-1';
const pair = v => Array.isArray(v) && v.length === 2 && v.every(n => Number.isFinite(n) && n >= 0);

// Apply *before* SkeletonJson creates attachments/UVs. Preserve Spine 3.8's rotate convention.
export function applyExactGeometry(atlas, geo) {
  if (!geo || geo.schema !== GEOMETRY_SCHEMA || geo.required_geometry_adapter !== GEOMETRY_SCHEMA
    || geo.required_before_attachment_loading !== true || geo.skeleton_scale !== 1
    || !pair(geo.page_size) || !geo.page_size.every(n => Number.isInteger(n) && n > 0 && n <= 2048)
    || !pair(geo.source_page_size) || ![0.5, 1].includes(geo.texture_scale)
    || geo.page_size.some((n, i) => n !== geo.source_page_size[i] * geo.texture_scale)
    || atlas.pages.length !== 1 || atlas.pages[0].name !== geo.page
    || atlas.pages[0].width !== geo.page_size[0] || atlas.pages[0].height !== geo.page_size[1]
    || !geo.regions || Object.keys(geo.regions).length !== atlas.regions.length) throw Error('stage_geometry_invalid');
  const seen = new Set();
  // Validate the entire sidecar before mutating any region.
  for (const r of atlas.regions) {
    const name = r.name.trim(), g = Object.hasOwn(geo.regions, name) && geo.regions[name];
    if (seen.has(name) || !g || ![g.xy, g.size, g.orig, g.offset].every(pair)
      || ![0, 90, 180, 270].includes(g.degrees) || g.rotate !== (g.degrees === 90)
      || g.size.some(n => n <= 0) || g.orig.some(n => n <= 0)
      || g.offset.some((n, i) => n + g.size[i] > g.orig[i])
      || g.xy[0] + g.size[g.degrees % 180 ? 1 : 0] > geo.page_size[0]
      || g.xy[1] + g.size[g.degrees % 180 ? 0 : 1] > geo.page_size[1]) throw Error('stage_geometry_invalid');
    seen.add(name);
  }
  for (const r of atlas.regions) {
    r.name = r.name.trim(); const g = geo.regions[r.name];
    Object.assign(r, { degrees: g.degrees, rotate: g.rotate, x: g.xy[0], y: g.xy[1], width: g.size[0], height: g.size[1],
      originalWidth: g.orig[0], originalHeight: g.orig[1], offsetX: g.offset[0], offsetY: g.offset[1] });
    r.u = r.x / r.page.width; r.v = r.y / r.page.height;
    r.u2 = (r.x + (r.rotate ? r.height : r.width)) / r.page.width;
    r.v2 = (r.y + (r.rotate ? r.width : r.height)) / r.page.height;
  }
  return atlas;
}

export function setAnimationWithPhase(state, track, animation, loop = true) {
  const old = state.getCurrent(track);
  if (old?.animation.name === animation && old.loop === loop) return old;
  const oldTime = old?.trackTime || 0;
  const wasLoop = old?.loop;
  const next = state.setAnimation(track, animation, loop);
  next.mixDuration = 0.25;
  if (loop && wasLoop && next.animation.duration > 0) next.trackTime = oldTime % next.animation.duration;
  return next;
}

export function atlasAttachmentLoader(spine, atlas) {
  const loader = new spine.AtlasAttachmentLoader(atlas);
  for (const method of ['newRegionAttachment', 'newMeshAttachment']) {
    const original = loader[method];
    loader[method] = function(skin, name, path) { return original.call(this, skin, name, path.trim()); };
  }
  return loader;
}

// Exported skeleton bounds may include hidden effects. Freeze framing from the visible idle pose;
// never recompute it each animation frame (which would make the camera breathe or jump).
export function visibleBounds(spine, skeleton) {
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
  for (const slot of skeleton.drawOrder) {
    const attachment = slot.getAttachment();
    if (!attachment || slot.color.a <= 0 || attachment.color?.a <= 0 || slot.bone.active === false) continue;
    let vertices;
    if (attachment instanceof spine.RegionAttachment) {
      vertices = new Float32Array(8); attachment.computeWorldVertices(slot.bone, vertices, 0, 2);
    } else if (attachment instanceof spine.MeshAttachment) {
      vertices = new Float32Array(attachment.worldVerticesLength); attachment.computeWorldVertices(slot, 0, vertices.length, vertices, 0, 2);
    } else continue;
    for (let i = 0; i < vertices.length; i += 2) {
      minX = Math.min(minX, vertices[i]); maxX = Math.max(maxX, vertices[i]);
      minY = Math.min(minY, vertices[i + 1]); maxY = Math.max(maxY, vertices[i + 1]);
    }
  }
  if (![minX, minY, maxX, maxY].every(Number.isFinite) || maxX <= minX || maxY <= minY) throw Error('stage_visible_bounds');
  return { x: minX, y: minY, width: maxX - minX, height: maxY - minY };
}

// A separate sampler cannot disturb live tracks or the current pose.
export function idleBounds(spine, data, animation) {
  return consumeSteps(idleBoundsSteps(spine, data, animation));
}
export function* idleBoundsSteps(spine, data, animation) {
  const sk = new spine.Skeleton(data), st = new spine.AnimationState(new spine.AnimationStateData(data));
  const duration = data.findAnimation(animation).duration, count = Math.max(1, Math.ceil(duration * 30));
  st.setAnimation(0, animation, true);
  let x = Infinity, y = Infinity, right = -Infinity, top = -Infinity;
  for (let i = 0; i <= count; i++) {
    if (i) st.update(duration / count);
    st.apply(sk); sk.updateWorldTransform();
    const b = visibleBounds(spine, sk); x = Math.min(x, b.x); y = Math.min(y, b.y);
    right = Math.max(right, b.x + b.width); top = Math.max(top, b.y + b.height);
    yield;
  }
  const pad = (top - y) * 0.025;
  return { x: x - pad, y: y - pad, width: right - x + 2 * pad, height: top - y + 2 * pad };
}
