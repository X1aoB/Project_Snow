// Offline, additive projection only. Run release.py verify --with-feed and
// prepare_public_frontend --verify first. A hash here is not a signing check.
import { createHash } from 'node:crypto';
import { mkdir, readFile, realpath, rename, writeFile, mkdtemp, lstat } from 'node:fs/promises';
import { createWriteStream } from 'node:fs';
import { pipeline } from 'node:stream/promises';
import { dirname, join, relative, isAbsolute, resolve, sep } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { isDeepStrictEqual as equal } from 'node:util';
import { prepareManualMac } from './macos-210.mjs';
import { sourcePlan } from './assemble.mjs';
import { openLocal, loadCandidate } from './preview/files.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const sha = data => createHash('sha256').update(data).digest('hex');
function need(ok, reason) { if (!ok) throw Error(reason); }
const outside = (root, dest) => {
  const rel = relative(root, dest);
  return isAbsolute(rel) || rel.startsWith('..' + sep) || rel === '..';
};
async function bytes(root, name, max = 1024 * 1024) {
  const { file, info } = await openLocal(root, name);
  try {
    need(info.size <= max, 'size');
    const data = await file.readFile();
    need(BigInt(data.length) === info.size, 'file size changed');
    return data;
  } finally { await file.close(); }
}
const json = async (root, name) => JSON.parse(await bytes(root, name));
async function absent(root) {
  try { await lstat(root); }
  catch (error) { if (error.code === 'ENOENT') return; throw error; }
  throw Error('choose a new, empty destination outside all checkouts');
}

export function checkPins(pins, feed, release, audit, web, identity) {
  need(/^[a-f0-9]{40}$/.test(pins.commit) &&
    [pins.site, pins.apk, pins.audit, pins.selector].every(s => /^[a-f0-9]{64}$/.test(s)), 'missing independent pins');
  need(feed.version === '2.1.0' && feed.code === 13 && feed.sha256 === pins.apk &&
    feed.package === 'com.projectsnow.mobile' && feed.debuggable === false &&
    feed.signer_sha256 === '503d1b127919245b48662d0a325fb4db5f5905fb2e5fb15f905112795d4ad5ce' &&
    Object.entries(feed).every(([k, v]) => v === release[k]) &&
    equal(release.signed_schemes, [2, 3]) && release.head === pins.commit, 'wrong Android release');
  need(audit.schema_version === 'project-snow-android-pre-sign-1' &&
    release.audit_sha256 === pins.audit && audit.resident.source === pins.commit &&
    audit.expected_signer_sha256 === feed.signer_sha256 && audit.resident.index === release.pack_sha256 &&
    audit.unsigned_sha256 === release.unsigned_sha256 && equal(audit.resident.release, release.frontend),
  'audit receipt mismatch');
  need(identity.track === 'current' && web.source_commit === pins.commit && web.inputs.static_commit === pins.commit &&
    web.edition === 'current' && equal(web.identity, identity) &&
    identity.version === feed.version && identity.version === release.frontend.app_version &&
    identity.bundle_sha256 === release.frontend.bundle_sha256 &&
    pins.selector === web.inputs.selector_sha256 && pins.selector === release.frontend.selector_sha256 &&
    release.frontend.source_commit === pins.commit, 'not the verified formal web release');
}

export async function prepare(bundle, delivery, review, ui, dest, pins, mac = null) {
  const target = join(await realpath(dirname(resolve(dest))), resolve(dest).split(sep).at(-1));
  await absent(target);
  for (const dir of [join(here, '../..'), bundle, delivery, dirname(review), ui, ...(mac ? [mac.images, mac.evidence] : [])]) {
    need(outside(await realpath(dir), target), 'output inside an input tree');
  }
  const { files, full } = await sourcePlan();
  need(files.length === 33 && sha(full) === pins.site &&
    full === await readFile(join(here, 'full-site.sha256'), 'utf8') &&
    full === String(await bytes(bundle, 'site.sha256')), 'site pins');
  const mount = await json(bundle, 'mount.json');
  need(mount.access === 'private' && mount.version === '2.1.0' && mount.index === '/official/' && mount.siteSHA256 === pins.site && equal(mount.files, files), 'unexpected private file inventory');
  const candidate = await loadCandidate(delivery);
  const feedBytes = await bytes(delivery, 'current.json', 4096);
  need(equal(candidate.feed, JSON.parse(feedBytes)) &&
    feedBytes.equals(Buffer.from(JSON.stringify(candidate.feed, null, 2))) &&
    candidate.name === 'Xiaoji-2.1.0-13.apk', 'feed does not describe this APK');
  const receipt = await bytes(dirname(review), resolve(review).split(sep).at(-1), 16384);
  need(sha(receipt) === pins.audit, 'unexpected audit hash');
  checkPins(pins, candidate.feed, await json(delivery, 'release.json'), JSON.parse(receipt),
    await json(ui, 'frontend-bundle-manifest.json'), await json(ui, 'frontend-identity.json'));
  const staging = await mkdtemp(join(dirname(target), '.staging-210-'));
  const inventory = [];
  async function store(name, data, digest) {
    need(sha(data) === digest, 'source mismatch');
    const path = join(staging, name);
    await mkdir(dirname(path), { recursive: true });
    await writeFile(path, data, { flag: 'wx' });
    need(sha(await bytes(staging, name, data.length)) === digest, 'copy mismatch');
    inventory.push({ name, bytes: data.length, sha256: digest });
  }
  for (const item of files) {
    const data = await bytes(bundle, item.path, item.bytes);
    need(data.length === item.bytes, 'incorrect media size');
    await store('private/official/' + item.path.slice(5), data, item.sha256);
  }
  const folder = 'private/downloads/android/';
  const { file, info } = await candidate.openApk();
  try {
    need(info.size === BigInt(candidate.feed.apk_bytes), 'APK size changed');
    const name = folder + candidate.name;
    const path = join(staging, name);
    await mkdir(dirname(path), { recursive: true });
    await pipeline(file.createReadStream({ autoClose: false }), createWriteStream(path, { flags: 'wx' }));
    const saved = await openLocal(staging, name);
    try {
      const hash = createHash('sha256');
      for await (const chunk of saved.file.createReadStream({ autoClose: false })) hash.update(chunk);
      need(saved.info.size === info.size && hash.digest('hex') === pins.apk, 'APK copy mismatch');
      inventory.push({ name, bytes: candidate.feed.apk_bytes, sha256: pins.apk });
    } finally { await saved.file.close(); }
  } finally { await file.close(); }
  await store(folder + 'current.json', feedBytes, sha(feedBytes));
  const desktop = mac && await prepareManualMac(pins.commit, mac.images, mac.evidence, staging);
  if (desktop) inventory.push(...desktop.files);
  const report = { schema: 'local-site-projection-210', pins, count: inventory.length,
    ...(desktop ? { macOS: desktop.proof } : {}),
    bytes: inventory.reduce((n, entry) => n + entry.bytes, 0), inventory };
  await writeFile(join(staging, 'projection.json'), JSON.stringify(report, null, 2) + '\n', { flag: 'wx' });
  await absent(target);
  await rename(staging, target);
  return report;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const [bundle, delivery, review, ui, dest, commit, site, apk, audit, selector, option, images, evidence] = process.argv.slice(2);
  const mac = process.argv.length === 15 && option === '--macos-manual-210' && images && evidence;
  need(process.argv.length === 12 || mac, 'usage: node prepare-210.mjs assembled delivery audit.json public-ui new-output commit siteSHA apkSHA auditSHA selectorSHA [--macos-manual-210 images evidence]');
  const result = await prepare(bundle, delivery, review, ui, dest, { commit, site, apk, audit, selector },
    mac ? { images, evidence } : null);
  console.log(result.count + ' private files, ' + result.bytes + ' bytes. No publication performed.');
}
