import { createHash } from 'node:crypto';
import { constants } from 'node:fs';
import { lstat, open } from 'node:fs/promises';
import { join, resolve } from 'node:path';

const HASH = /^[0-9a-f]{64}$/;
const SIGNER = '503d1b127919245b48662d0a325fb4db5f5905fb2e5fb15f905112795d4ad5ce';

function unchanged(a, b) {
  return ['dev', 'ino', 'size', 'mtimeNs', 'ctimeNs'].every(key => a[key] === b[key]);
}

// Only exact allowlisted paths and an APK filename derived from validated fields.
export async function openLocal(root, relative, expected) {
  let path = resolve(root);
  if (/^[\\/]{2}/.test(path)) throw Error();
  for (const name of relative.split('/')) {
    if (!/^[a-zA-Z0-9_-][a-zA-Z0-9_.-]*$/.test(name)) throw Error();
    // lstat also rejects symlinks and Windows junctions at directory boundaries.
    if (!(await lstat(path)).isDirectory()) throw Error();
    path = join(path, name);
  }
  const info = await lstat(path, { bigint: true });
  if (!info.isFile() || info.nlink !== 1n || (expected && !unchanged(info, expected))) throw Error();
  const file = await open(path, constants.O_RDONLY | (constants.O_NOFOLLOW ?? 0));
  try {
    if (!unchanged(info, await file.stat({ bigint: true }))) throw Error();
    return { file, info };
  } catch (error) {
    await file.close();
    throw error;
  }
}

// This is a local projection of release.py's seven-field feed. The directory
// must already have passed signing review. Metadata alone cannot prove a signer.
function parseRelease(data) {
  const { version, package: product, code, sha256, signer_sha256, debuggable, apk_bytes } = data;
  const supported = version === '2.1.0' ? code === 13 : version === '2.0.0' && code <= 12;
  if (!supported || product !== 'com.projectsnow.mobile' || debuggable !== false ||
      !Number.isSafeInteger(code) || code < 1 || code > 2100000000 ||
      !Number.isSafeInteger(apk_bytes) || apk_bytes < 1 || apk_bytes > 768 * 1024 ** 2 ||
      typeof sha256 !== 'string' || !HASH.test(sha256) || signer_sha256 !== SIGNER ||
      !Array.isArray(data.signed_schemes) || ![2, 3].every(v => data.signed_schemes.includes(v))) {
    throw Error();
  }
  return { version, package: product, code, sha256, signer_sha256, debuggable, apk_bytes };
}

export async function loadCandidate(root) {
  if (!root) return null;
  const manifest = await openLocal(root, 'release.json');
  let feed;
  try {
    if (manifest.info.size > 16384n) throw Error();
    feed = parseRelease(JSON.parse(await manifest.file.readFile('utf8')));
  } finally {
    await manifest.file.close();
  }

  const name = 'Xiaoji-' + feed.version + '-' + feed.code + '.apk';
  const apk = await openLocal(root, name);
  try {
    if (Number(apk.info.size) !== feed.apk_bytes) throw Error();
    const hash = createHash('sha256');
    for await (const chunk of apk.file.createReadStream({ autoClose: false })) hash.update(chunk);
    if (hash.digest('hex') !== feed.sha256 || !unchanged(apk.info, await apk.file.stat({ bigint: true }))) {
      throw Error();
    }
  } finally {
    await apk.file.close();
  }

  return {
    feed, name,
    // Never switch to a new package under a running preview. Both routes
    // close on deletion, replacement or modification until the next start.
    async openApk() {
      const current = await openLocal(root, 'release.json', manifest.info);
      await current.file.close();
      return openLocal(root, name, apk.info);
    },
  };
}
