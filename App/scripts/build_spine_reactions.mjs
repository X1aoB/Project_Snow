// Build the review overlay from sealed C-N9 expressions and C-N12 body clips.
// The product can consume these small posed facial parts on its existing rigs.
import {createHash, randomUUID} from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import {fileURLToPath, pathToFileURL} from 'node:url';
import {loadApprovedController} from '../public_frontend/modules/character-stage/approved-source.mjs';

const seals = {
  approvals: '44ff60d3297408c9480545a1db0b3bd3ecdc1020ecd218676677445e5631adfe',
  index: '17fb3f983d8db6e571d855f46c831ac9fe96bc60d91c112f1fbf785e15e68a04',
  motions: 'a010841fe018b110871540dcc20f034e5411109db703df091b9159523846fcb6',
  bodyManifest: '14a85666eacc4748d67565b94e96e29ba8f6944d19e763f896408a516017d9e5',
  runtime: '62f3a75e5514e0d88235d0d6d8f9205bc2cbfdf65902a2db17ce64cc5f881686',
};
const donors = ['surprised', 'concerned', 'focused', 'gentle_smile'];
const expressions = ['neutral', 'happy', 'embarrassed', 'angry', 'amused', 'annoyed',
  'concerned', 'confused', 'disappointed', 'focused', 'gentle_smile', 'relieved',
  'sad', 'serious', 'skeptical', 'surprised', 'teasing', 'thinking'];
const motions = ['lean_in', 'tremble', 'recoil', 'startle'];
// Align the attack with the first C-N12 impulse. The face can linger after
// the body is at rest. All releases last eight frames on the 30 Hz grid.
const timingFrames = {lean_in:[8,10,18], tremble:[5,12,20], recoil:[4,8,16], startle:[3,8,16]};

export function faceRule(motion, expression) {
  if (!expressions.includes(expression)) throw Error('Unknown expression ' + expression);
  switch (motion) {
    case 'lean_in':
      return ['neutral','serious'].includes(expression) ? {standard:'focused',soft:'gentle_smile'} : {standard:null};
    case 'tremble':
      return {standard:['embarrassed','concerned','sad'].includes(expression) ? null : 'concerned'};
    case 'recoil':
      return ['annoyed','angry','confused','surprised'].includes(expression)
        ? {standard:null} : {standard:'surprised',soft:expression === 'concerned' ? null : 'concerned'};
    case 'startle':
      return {standard:expression === 'surprised' ? null : 'surprised'};
    default: throw Error('Unknown motion ' + motion);
  }
}

const sha = bytes => createHash('sha256').update(bytes).digest('hex');
function verified(file, hash) {
  const bytes = fs.readFileSync(file);
  if (sha(bytes) !== hash) throw Error('Input digest mismatch: ' + file);
  return bytes;
}
function packed(root, ref) {
  if (ref.path !== 'objects/' + ref.sha256 + '.json') throw Error('Unsealed object path');
  return JSON.parse(verified(path.join(root,ref.path), ref.sha256));
}
function defaultSkin(rig) {
  return rig.skins.find(skin => skin.name === 'default').attachments;
}
function slotGroups(descriptor, state, rig) {
  const {eye=[], brow=[], mouth=[], talk=[]} = descriptor.face_groups;
  const item = descriptor.items.find(item => item.state === state);
  const eyes = new Set([...eye, ...brow, ...(item.eye_slots || [])]);
  const lips = new Set([...mouth, ...talk]);
  for (const slot of rig.slots) {
    if (/^xj_.*(?:lip|mouth)/i.test(slot.name)) lips.add(slot.name);
    if (/^xj_.*(?:eye|brow|pupil|lash|iris)/i.test(slot.name)) eyes.add(slot.name);
  }
  return {eyes, mouth:lips};
}
function union(groups, part) {
  return [...new Set(groups.flatMap(group => [...group[part]]))].sort();
}
const round = value => Math.round(value * 1e5) / 1e5;
const sample = values => [Object.fromEntries(Object.entries(values).map(([k,v]) => [k,round(v)]))];
const colorByte = value => Math.max(0,Math.min(255,Math.round(value*255))).toString(16).padStart(2,'0');

// A face bone may also parent clothing or a whole head. Only accept subtrees
// whose bound slots all belong to this face part. Explicitly check weighted
// mesh influences as well as the slot parent. Some eyelid helper bones have
// no slots directly attached to them.
function influenceMap(rig) {
  const parent = new Map(rig.bones.map(bone => [bone.name,bone.parent]));
  const slots = new Map(rig.bones.map(bone => [bone.name,new Set()]));
  const add = (name,slot) => {
    while (name && !slots.get(name).has(slot)) {
      slots.get(name).add(slot);
      name = parent.get(name);
    }
  };
  for (const slot of rig.slots) add(slot.bone,slot.name);
  for (const [slot,attachments] of Object.entries(defaultSkin(rig))) {
    for (const attachment of Object.values(attachments)) {
      const {vertices,uvs,vertexCount} = attachment;
      if (!vertices || vertices.length === (uvs?.length ?? 2*vertexCount)) continue;
      let offset = 0;
      while (offset < vertices.length) {
        const count = vertices[offset++];
        if (!Number.isInteger(count) || count < 1 || offset + 4*count > vertices.length) throw Error('Invalid weighted mesh');
        for (let i=0; i<count; i++,offset+=4) add(rig.bones[vertices[offset]].name,slot);
      }
    }
  }
  return slots;
}

export function rigInfo(rig) {
  return {
    rig, influences:influenceMap(rig), slots:new Set(rig.slots.map(s=>s.name)),
    skin:defaultSkin(rig), setup:new Map(rig.bones.map(bone=>[bone.name,bone])),
  };
}

function compatibleMesh(infos, slot, key) {
  const first = infos[0].skin[slot]?.[key];
  if (!first) return false;
  // Retain deforms only for the same mesh binding on every approved rig.
  return infos.every(info => {
    const mesh = info.skin[slot]?.[key];
    return mesh && JSON.stringify([mesh.vertices,mesh.uvs]) === JSON.stringify([first.vertices,first.uvs]);
  });
}

export function capturePart(skeleton, source, infos, accepted, sourceGroups) {
  const bones = {}, slots = {}, meshes = {};
  let allVisibleAvailable = true, visible = 0;
  for (const bone of skeleton.bones) {
    const name = bone.data.name, data = bone.data;
    if (!infos.every(info => {
      const bound = info.influences.get(name);
      return bound?.size && [...bound].every(slot => accepted.has(slot)) &&
        JSON.stringify(source.setup.get(name)) === JSON.stringify(info.setup.get(name));
    })) continue;
    bones[name] = {
      rotate:sample({angle:bone.rotation-data.rotation}), translate:sample({x:bone.x-data.x,y:bone.y-data.y}),
      scale:sample({x:data.scaleX ? bone.scaleX/data.scaleX : 1,y:data.scaleY ? bone.scaleY/data.scaleY : 1}),
      shear:sample({x:bone.shearX-data.shearX,y:bone.shearY-data.shearY}),
    };
  }
  for (const slot of skeleton.slots) {
    const name = slot.data.name;
    if (!accepted.has(name)) continue;
    const attachment = slot.getAttachment();
    // Attachment.name can be a display name, distinct from its skin lookup key.
    const keys = source.skin[name] || {};
    const key = attachment ? Object.keys(keys).find(k => skeleton.getAttachment(slot.data.index,k) === attachment) : null;
    if (attachment && key === undefined) throw Error('Unresolved attachment ' + name);
    const shown = attachment && slot.color.a > .02;
    if (shown) visible++;
    if (!infos.every(info => info.slots.has(name) && (!key || info.skin[name]?.[key]))) {
      if (shown && sourceGroups.has(name)) allVisibleAvailable = false;
      // A hidden custom attachment can safely become a hidden native slot.
      if (infos.every(info => info.slots.has(name))) slots[name] = {attachment:[{name:null}], color:[{color:'ffffff00'}]};
      continue;
    }
    slots[name] = {attachment:[{name:key}],color:[{color:['r','g','b','a'].map(k=>colorByte(slot.color[k])).join('')}]};
    if (!key || !attachment.vertices || !compatibleMesh(infos,name,key)) continue;
    const values = Array.from(slot.deform, (value,index) =>
      round(value - (attachment.bones ? 0 : attachment.vertices[index])));
    // Empty deform also resets a lower expression's mesh distortion.
    meshes[name] = {[key]:[{vertices:values.some(v=>v!==0) ? values : []}]};
  }
  return {raw:{bones,slots,deform:{default:meshes}},complete:allVisibleAvailable && visible > 0};
}

function writeJson(file, value) {
  const bytes = Buffer.from(JSON.stringify(value)+'\n');
  fs.writeFileSync(file,bytes,{flag:'wx'});
  return {bytes:bytes.length,sha256:sha(bytes)};
}

async function actorData(cid, manifest, body, pub, spine, stub) {
  const rigCache = new Map(), groups = {}, descriptors = {};
  for (const state of expressions.filter(s => s !== 'neutral')) {
    const recipe = manifest.states[state];
    if (!recipe) throw Error('Missing approved state ' + state);
    const key = recipe.rig.sha256;
    if (!rigCache.has(key)) rigCache.set(key,rigInfo(packed(pub,recipe.rig)));
    descriptors[state] = packed(pub,recipe.descriptor);
    groups[state] = slotGroups(descriptors[state],state,rigCache.get(key).rig);
  }
  const infos = [...rigCache.values()];
  const groupSets = Object.values(groups);
  const slotNames = {eyes:union(groupSets,'eyes'),mouth:union(groupSets,'mouth')};
  const restricted = ['007','015'].includes(manifest.gameId);
  const faces = {}, mouths = {};
  for (const donor of donors) {
    const recipe = manifest.states[donor], desc = descriptors[donor];
    const source = rigCache.get(recipe.rig.sha256);
    const reader = new spine.SkeletonJson(stub(spine));
    const clips = Object.fromEntries(Object.entries(recipe.clips).map(([n,ref])=>[n,packed(pub,ref)]));
    const data = reader.readSkeletonData({...source.rig,animations:clips});
    const create = await loadApprovedController(recipe, async file => {
      verified(path.join(pub,file),path.basename(file,'.mjs'));
      return import(pathToFileURL(path.join(pub,file)));
    });
    const controller = create(spine,data,desc), skeleton = new spine.Skeleton(data);
    // Native approved reactions reach their readable face after the entrance.
    // A snapshot avoids borrowing their body performance or blinking on cue.
    const sourceTime = .6;
    controller.trigger(recipe.trigger,0);
    controller.apply(skeleton,sourceTime);
    const eye = capturePart(skeleton,source,infos,new Set(slotNames.eyes),groups[donor].eyes);
    if (!eye.complete) throw Error('Eyes incompatible across rigs: ' + manifest.gameId + '/' + donor);
    faces[donor] = {eyes:eye.raw, mouth:{}, sampleTime:0, sourceTime,
      descriptorSha256:recipe.descriptor.sha256};
    if (!restricted) mouths[donor] = capturePart(skeleton,source,infos,new Set(slotNames.mouth),groups[donor].mouth);
  }
  if (!restricted) {
    // A few donors use a newly drawn lip that only exists in one expression
    // rig. Use another of the actor's approved, portable mouths in that case.
    for (const donor of donors) {
      const order = [donor,...(donor === 'gentle_smile' ? ['focused','concerned','surprised'] :
        donor === 'surprised' ? ['concerned','focused','gentle_smile'] : ['focused','concerned','gentle_smile','surprised'])];
      const mouthSource = order.find(state=>mouths[state]?.complete);
      if (!mouthSource) throw Error('No compatible approved mouth: ' + manifest.gameId);
      faces[donor].mouth = mouths[mouthSource].raw;
      faces[donor].mouthSource = mouthSource;
    }
  }
  const timing = Object.fromEntries(motions.map(motion => {
    const [attack,releaseStart,end] = timingFrames[motion].map(f=>f/30);
    return [motion,{attack,releaseStart,end}];
  }));
  return {characterId:cid,gameId:manifest.gameId,name:body.name,motions:body.motions,faces,
    timing,slotGroups:slotNames};
}

async function build(reserve, approved, bodies, out) {
  // Build into a new sibling and publish only a completed version.
  if (fs.existsSync(out)) throw Error('Use a new output directory');
  const pub = path.resolve(approved,'public');
  const sourceIndex = JSON.parse(verified(path.join(pub,'index.json'),seals.index));
  const base = JSON.parse(verified(path.join(bodies,'public','motions.json'),seals.motions));
  verified(path.join(bodies,'SHA256SUMS'),seals.bodyManifest);
  const runtimeFile = path.join(pub,'spine-webgl-3.8.95.mjs');
  verified(runtimeFile,seals.runtime);
  const spine = (await import(pathToFileURL(runtimeFile))).default;
  const {stubLoader} = await import(pathToFileURL(path.resolve(reserve,'prototype/tools/anim-style/lib.mjs')));
  if (sourceIndex.approvals !== seals.approvals || Object.keys(sourceIndex.characters).length !== 22)
    throw Error('Unexpected approval set');
  const temp = out + '.building-' + randomUUID();
  const publicDir = path.join(temp,'public');
  fs.mkdirSync(path.join(publicDir,'actors'),{recursive:true});
  const characters = {}, checksumRows = [];
  try {
    for (const [cid,file] of Object.entries(sourceIndex.characters)) {
      const data = await actorData(cid,packed(pub,file),base[cid],pub,spine,stubLoader);
      const actorPath = 'actors/' + cid + '.json';
      const record = writeJson(path.join(publicDir,actorPath),data);
      characters[cid] = {name:data.name,path:actorPath,...record};
      checksumRows.push(record.sha256+'  public/'+actorPath);
    }
    const rules = Object.fromEntries(motions.map(motion=>[motion,
      Object.fromEntries(expressions.map(expr=>[expr,faceRule(motion,expr)]))]));
    const index = {schema:'snow.spine.reactions/1',candidate:'mo.01',expressions,motions,rules,characters,
      sources:seals};
    const record = writeJson(path.join(publicDir,'index.json'),index);
    checksumRows.push(record.sha256+'  public/index.json');
    fs.writeFileSync(path.join(temp,'SHA256SUMS'),checksumRows.sort().join('\n')+'\n',{flag:'wx'});
    fs.renameSync(temp,out);
    console.log('mo.01 index SHA256',record.sha256);
  } catch (error) {
    // Keep the unique, partial build for diagnosis. The candidate path is untouched.
    throw new Error('Unpublished workspace '+temp,{cause:error});
  }
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const [reserve, approved, bodies, out] = process.argv.slice(2);
  if (!out) throw Error('Usage: node build_spine_reactions.mjs RESERVE C-N9-DIR C-N12-DIR NEW-OUTPUT');
  await build(reserve,approved,bodies,path.resolve(out));
}
