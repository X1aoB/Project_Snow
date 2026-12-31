// Owner-selected website distribution for exactly two 2.1.0 builds. Never a
// Developer ID, notarization or unattended-update receipt. These inputs came
// from the two native macOS jobs of run 52762163536, checked independently.
import { createHash } from 'node:crypto';
import { createWriteStream } from 'node:fs';
import { mkdir } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { pipeline } from 'node:stream/promises';
import { isDeepStrictEqual as equal } from 'node:util';
import { openLocal } from './preview/files.mjs';

const commit = 'f199af505e82642fd91b012891f4417e65a5f50d';
const lockSha256 = 'd9e2db2283ef18bcebc83591042397d7d4e9a1390a3b4dd3cae3618b9d2793d7';
const builds = [
  {
    arch: 'arm64', bytes: 426472962,
    sha256: '6f63ab06be7f13b6df0723425e2de28f43bebdff7c0874a1ba0896002a6771a6',
    receipt: 'f10b7c7c2313580f948ff21c9db5b2af29de4ccb0130737b07eebe2c73ba0d75',
  },
  {
    arch: 'x64', bytes: 432057960,
    sha256: '7a40dd7b578a83760d894af143c46cd1625ed4daa629538102f158c61d3e7f70',
    receipt: '556d23dc771be12e9cd7a041ce3c67b40a121636ab646f40bee9ab8af7a25c34',
  },
];
const original = arch => 'Xiaoji-2.1.0-darwin-' + arch + '-adhoc.dmg';
const output = arch => 'private/downloads/desktop/Xiaoji-2.1.0-darwin-' + arch + '.dmg';
function need(ok, message) { if (!ok) throw Error(message); }

async function pinnedJson(root, name, pin) {
  const { file, info } = await openLocal(root, name);
  try {
    need(info.size > 0n && info.size < 16384n, 'invalid Mac evidence length');
    const data = await file.readFile();
    need(BigInt(data.length) === info.size && createHash('sha256').update(data).digest('hex') === pin,
      'Mac evidence checksum mismatch');
    return JSON.parse(data);
  } finally { await file.close(); }
}

// Independent checks on the meaning of the native receipt. This validator by
// itself does not authorize copying, even for a well-formed synthetic receipt.
export function checkMacReceipt(source, arch, lock, r) {
  const build = builds.find(item => item.arch === arch);
  need(source === commit && build && lock.schema === 'project-snow-desktop-payload-1' &&
    lock.format === 'project-snow-desktop-resident-1' && lock.mode === 'public' &&
    lock.payload.source === commit && lock.payload.files === 4016 && !('candidate' in lock.payload) &&
    r.lockSha256 === lockSha256 && equal(r.payload, lock.payload) &&
    r.client.commit === commit && r.client.clean === true, 'wrong Mac source or edition');
  need(r.platform === 'darwin' && r.arch === arch && r.version === '2.1.0' && r.native === true &&
    r.mode === 'adhoc' && r.notarized === false && /^[0-9a-f]{40}$/.test(r.codeHash) &&
    r.file === original(arch) && r.bytes === build.bytes && r.sha256 === build.sha256,
    'wrong Mac image identity');
  need(equal(r.launch, { status: 'ok', version: r.version, packaged: true, electron: '44.9.3',
    platform: 'darwin', arch, entries: lock.payload.files, offline: true }), 'Mac launch evidence missing');
}

async function openImage(root, name, build) {
  const source = await openLocal(root, name);
  try {
    need(source.info.size === BigInt(build.bytes), 'wrong Mac image size');
    const magic = Buffer.alloc(4);
    const count = await source.file.read(magic, 0, magic.length, build.bytes - 512);
    need(count.bytesRead === magic.length && magic.toString('ascii') === 'koly', 'missing DMG footer');
    return source.file;
  } catch (err) { await source.file.close(); throw err; }
}

async function copyImage(root, stage, build) {
  const name = output(build.arch), path = join(stage, name);
  const file = await openImage(root, original(build.arch), build);
  try {
    await mkdir(dirname(path), { recursive: true });
    await pipeline(file.createReadStream({ start: 0, autoClose: false }), createWriteStream(path, { flags: 'wx' }));
  } finally { await file.close(); }
  const saved = await openImage(stage, name, build);
  try {
    const hash = createHash('sha256');
    for await (const chunk of saved.createReadStream({ start: 0, autoClose: false })) hash.update(chunk);
    need(hash.digest('hex') === build.sha256, 'Mac image checksum mismatch');
  } finally { await saved.close(); }
  return { name, bytes: build.bytes, sha256: build.sha256 };
}

// Called only in a new staging directory. No destination is published until
// both native receipts and both entire disk images have passed.
export async function prepareManualMac(source, images, evidence, stage) {
  need(source === commit, 'wrong source for Mac 2.1.0');
  const lock = await pinnedJson(evidence, 'payload-lock.json', lockSha256);
  for (const b of builds) {
    const r = await pinnedJson(evidence, original(b.arch) + '.json', b.receipt);
    checkMacReceipt(source, b.arch, lock, r);
  }
  const files = [];
  for (const b of builds) files.push(await copyImage(images, stage, b));
  return { files, proof: { channel: 'website-manual', signing: 'adhoc', notarized: false,
    automaticUpdates: false, lockSha256, nativeRun: '52762163536',
    receipts: Object.fromEntries(builds.map(b => [b.arch, b.receipt])) } };
}
