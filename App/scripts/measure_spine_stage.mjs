// Offline use of the pinned private 3.8.95 runtime: no WebGL, downloads or source writes.
import fs from 'node:fs/promises';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { createHash } from 'node:crypto';
import { applyExactGeometry, atlasAttachmentLoader, setAnimationWithPhase } from '../public_frontend/modules/character-stage/geometry.mjs';
import { prepareAnimations } from '../public_frontend/modules/character-stage/animation.mjs';
const [packagePath, draftPath, output] = process.argv.slice(2);
if (!output) throw Error('usage: node scripts/measure_spine_stage.mjs <W2 package> <mapping draft> <new output.json>');
const root = path.resolve(packagePath), raw = await fs.readFile(draftPath), draft = JSON.parse(raw).mapping;
const hash = b => createHash('sha256').update(b).digest('hex');
if (hash(raw) !== 'f646b9ed1f9d065148c8cfd2dac553b8767cd2f48f330dda67aaf69aa42630b7') throw Error('draft hash');
const runtime = path.join(root, 'modules/vendor/spine-webgl-3.8.95.mjs');
const runtimeBytes = await fs.readFile(runtime);
if (hash(runtimeBytes.subarray(0, -23)) !== '91ec70eca4973bb944622a24e9a64b37af7f48467fac960218c78909051bce0f') throw Error('runtime hash');
const spine = (await import(pathToFileURL(runtime))).default;
const manifest = JSON.parse(await fs.readFile(path.join(root, 'preview.json'))), rows = [], profiles = {};
async function read(file) { const bytes = await fs.readFile(path.join(root, file.path)); if (hash(bytes) !== file.sha256) throw Error('asset hash'); return bytes; }
function actor(data, animation) { const sk = new spine.Skeleton(data), st = new spine.AnimationState(new spine.AnimationStateData(data)); st.setAnimation(0, animation, true); return { sk, st }; }
function step(a, dt) { a.st.update(dt); a.st.apply(a.sk); a.sk.updateWorldTransform(); return a.sk.bones.flatMap(b => [b.worldX, b.worldY]); }
function distance(a, b) { let peak = 0; for (let i = 0; i < a.length; i += 2) peak = Math.max(peak, Math.hypot(a[i] - b[i], a[i+1] - b[i+1])); return peak; }
function baseline(data, name) {
  const a = actor(data, name), count = Math.max(160, Math.ceil(data.findAnimation(name).duration * 60) + 2);
  let prev = step(a, 0), peak = 0;
  for (let i = 0; i < count; i++) { const next = step(a, 1/60); peak = Math.max(peak, distance(prev, next)); prev = next; }
  return peak;
}
function switchPeak(data, from, to, mix) {
  let peak = 0;
  // Full source loop, including wraparound; 24 evenly spaced phases include Claude's k/12 probes.
  for (const phase of Array.from({length:24},(_,k)=>data.findAnimation(from).duration*k/24)) {
    const a = actor(data, from); step(a, phase);
    let prev = step(a, 0); setAnimationWithPhase(a.st, 0, to).mixDuration = mix;
    for (let i = 0; i < Math.ceil((mix + 0.1) * 60); i++) {
      const next = step(a, 1/60); peak = Math.max(peak, distance(prev, next)); prev = next;
    }
  }
  return peak;
}
for (const c of manifest.characters) {
  const v = c.variants['1024'];
  const atlas = new spine.TextureAtlas((await read(v.atlas)).toString(), () => ({ setFilters() {}, setWraps() {}, getImage: () => ({ width: 1024, height: 1024 }) }));
  applyExactGeometry(atlas, JSON.parse(await read(v.geometry)));
  const prepared = prepareAnimations(JSON.parse(await read(c.skeleton)),draft[c.gameId],{gameId:c.gameId,allowDraft:true});
  for(const name of c.animations.filter(n=>/_stand_/.test(n))) prepared.bodyFor(name);
  const data = new spine.SkeletonJson(atlasAttachmentLoader(spine, atlas)).readSkeletonData(prepared.json);
  const names = [...new Set(Object.values(draft[c.gameId]).map(e => e.loop))], pairs = new Set();
  for (const from of names) for (const to of names) if (from !== to) pairs.add(JSON.stringify([from,to]));
  for (const to of c.animations.filter(n => /_stand_/.test(n) && n !== c.animation)) pairs.add(JSON.stringify([c.animation,to]));
  const bases = new Map(), profile = profiles[c.gameId] = {};
  for (const pair of pairs) {
    const [from,to] = JSON.parse(pair);
    const bodyFrom=prepared.bodyNames.get(from),bodyTo=prepared.bodyNames.get(to);
    for (const name of [from,to]) if (!bases.has(name)) bases.set(name, baseline(data,prepared.bodyNames.get(name)));
    const normal = Math.max(bases.get(from),bases.get(to)), initial = switchPeak(data,bodyFrom,bodyTo,0.25);
    let peak = initial, mix = 0.25;
    for (const candidate of [0.5,1,2,4,8,16]) {
      if (peak <= normal * 2 + 1e-6) break;
      mix = candidate; peak = switchPeak(data,bodyFrom,bodyTo,mix);
    }
    if (peak > normal * 2 + 1e-6) throw Error(`unresolved pose ${c.gameId} ${from} -> ${to}`);
    (profile[to] ||= {})[from] = mix;
    const unit = 1024 / data.height;
    rows.push({ gameId:c.gameId, from,to, normal:normal*unit, initial:initial*unit, peak:peak*unit, mix });
  }
  console.log(`${c.gameId}: ${pairs.size} pairs measured`);
}
await fs.mkdir(path.dirname(path.resolve(output)), { recursive:true });
await fs.writeFile(output, JSON.stringify({ schema:'project-snow-spine-mix-profile-1', mappingSha256:hash(raw), runtimeSha256:hash(runtimeBytes),
  scriptSha256:hash(await fs.readFile(new URL(import.meta.url))), adapterSha256:hash(await fs.readFile(new URL('../public_frontend/modules/character-stage/animation.mjs',import.meta.url))),
  phases:24, units:'px/frame at 1024 exported-height / 60 Hz; actual split body tracks; all bone origins; full source loop k/24', profiles, rows },null,2)+'\n', { flag:'wx' });
