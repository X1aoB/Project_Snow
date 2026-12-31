// Literal, case-sensitive names. Never infer access from an extension or a directory listing.
import { createHash } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import { dirname, extname } from 'node:path';
import { openLocal } from './files.mjs';

const mime = new Map([
  ['.html', 'text/html; charset=utf-8'],
  ['.css', 'text/css; charset=utf-8'],
  ['.js', 'text/javascript; charset=utf-8'],
  ['.mjs', 'text/javascript; charset=utf-8'],
  ['.mp4', 'video/mp4'], ['.webp', 'image/webp'], ['.png', 'image/png'],
  ['.json', 'application/json; charset=utf-8'],
]);
export const typeFor = name => mime.get(extname(name));
export const sha = bytes => createHash('sha256').update(bytes).digest('hex');
const shots = keys => keys.map(key => 'media/screens/' + key + '.webp');
export const viewerFiles = Object.freeze([
  'index.html', 'main.css', 'main.js', 'access.css', 'access.js',
  'media/xiaoji.png', 'media/summit.webp', 'media/mia.webp',
  ...shots(['web-home', 'web-map', 'web-scenery', 'web-poll',
    'android-home', 'android-wardrobe', 'android-activities']),
]);
export const sourceFiles = Object.freeze([
  ...viewerFiles, 'stage.css', 'stage.js',
  ...shots(['web-face', 'web-gathering', 'web-journal', 'android-chat', 'android-group']),
]);
export const stageFiles = Object.freeze([
  'spine-webgl-3.8.95.mjs', 'controller.mjs', 'mia.json', 'mia.webp',
  'fenny.json', 'fenny.webp', 'tess.json', 'tess.webp',
].map(name => 'media/stage/' + name));
export const filmFiles = Object.freeze(['1080p.mp4', '720p.mp4', 'poster.webp'].map(name => 'media/film/' + name));
export const fullFiles = Object.freeze([...sourceFiles, ...stageFiles, ...filmFiles].sort());
const limit = name => filmFiles.includes(name) && name.endsWith('.mp4') ? 128 * 1024 ** 2 : 16 * 1024 ** 2;

export function readPins(text) {
  const pins = new Map();
  if (!text.endsWith('\n') || text.includes('\r')) throw Error('Invalid site inventory line endings');
  for (const line of text.slice(0, -1).split('\n')) {
    const [digest, path, ...extra] = line.split('  ');
    const name = path?.slice(5);
    if (!/^[a-f0-9]{64}$/.test(digest) || !path?.startsWith('site/') ||
        !fullFiles.includes(name) || pins.has(name) || extra.length) throw Error('Invalid site inventory');
    pins.set(name, digest);
  }
  const required = pins.size === fullFiles.length ? fullFiles : sourceFiles;
  const names = [...pins.keys()];
  if (pins.size !== required.length || !required.slice().sort().every((name, i) => names[i] === name)) {
    throw Error('Incomplete or unordered site inventory');
  }
  return pins;
}

export const stagePins = () => assetPins('stage', stageFiles);
export const filmPins = () => assetPins('film', filmFiles);

async function assetPins(group, allowed) {
  const { files } = JSON.parse(await readFile(new URL('../' + group + '/assets.json', import.meta.url), 'utf8'));
  const pins = new Map();
  for (const entry of files) {
    const name = entry.path.slice(5);
    if (!entry.path.startsWith('site/') || !allowed.includes(name) || pins.has(name) ||
        !/^[a-f0-9]{64}$/.test(entry.sha256) || !Number.isSafeInteger(entry.bytes) ||
        entry.bytes <= 0 || entry.bytes > limit(name)) throw Error('Invalid ' + group + ' asset');
    pins.set(name, entry);
  }
  if (pins.size !== allowed.length) throw Error('Incomplete ' + group + ' assets');
  return pins;
}

export async function inspect(root, name, digest, bytes) {
  const { file, info } = await openLocal(root, name);
  try {
    if (info.size < 1n || info.size > BigInt(limit(name)) || (bytes && Number(info.size) !== bytes) ||
        (viewerFiles.includes(name) && info.size >= 4n * 1024n ** 2n)) throw Error('Unexpected resource size');
    const data = await file.readFile();
    if (digest && sha(data) !== digest) throw Error('Local resource mismatch');
    return { data, info };
  } finally {
    await file.close();
  }
}

// A packaged preview pins every file before opening the listener. Tests may supply
// their own small site fixture. Stage assets always need all eight reviewed hashes.
export async function prepareMount(root, packaged) {
  const verified = new Map();
  let pins;
  if (packaged) {
    const manifest = await openLocal(dirname(root), 'site.sha256');
    try {
      if (manifest.info.size > 16384n) throw Error('Overlong site manifest');
      pins = readPins(await manifest.file.readFile('utf8'));
    } finally {
      await manifest.file.close();
    }
    for (const name of sourceFiles) {
      verified.set(name, (await inspect(root, name, pins.get(name))).info);
    }
  } else {
    const index = await openLocal(root, 'index.html');
    await index.file.close();
  }
  let hasStage = false;
  try {
    if (packaged && pins.size !== fullFiles.length) throw Error('Source inventory has no stage');
    const stage = await stagePins();
    for (const [name, { bytes, sha256 }] of stage) {
      if (pins?.has(name) && pins.get(name) !== sha256) throw Error('Stage inventory mismatch');
      verified.set(name, (await inspect(root, name, sha256, bytes)).info);
    }
    hasStage = true;
  } catch {
    // The checkout intentionally contains no licensed runtime or motion data.
    // Missing, damaged or unreviewed assets degrade together to the static portrait.
  }
  // A source-only checkout has no trailer. Never partially mount a damaged set.
  const hasFilm = packaged && pins.size === fullFiles.length;
  if (hasFilm) {
    for (const [name, { bytes, sha256 }] of await filmPins()) {
      if (pins.get(name) !== sha256) throw Error('Film inventory mismatch');
      verified.set(name, (await inspect(root, name, sha256, bytes)).info);
    }
  }
  return {
    hasStage, hasFilm,
    async open(name) {
      const extra = stageFiles.includes(name);
      if (!sourceFiles.includes(name) && !(extra && hasStage) && !(hasFilm && filmFiles.includes(name))) return null;
      const opened = await openLocal(root, name, verified.get(name));
      return { ...opened, type: typeFor(name) };
    },
  };
}
