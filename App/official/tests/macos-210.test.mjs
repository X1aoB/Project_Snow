import assert from 'node:assert/strict';
import { mkdtemp, rm, writeFile, link } from 'node:fs/promises';
import { join } from 'node:path';
import { tmpdir } from 'node:os';
import test from 'node:test';
import { checkMacReceipt, prepareManualMac } from '../macos-210.mjs';

const source = 'f199af505e82642fd91b012891f4417e65a5f50d';
const valid = () => {
  const lock = { schema: 'project-snow-desktop-payload-1', format: 'project-snow-desktop-resident-1',
    mode: 'public', payload: { source, files: 4016 } };
  const r = { platform: 'darwin', arch: 'arm64', version: '2.1.0', mode: 'adhoc', notarized: false,
    native: true, client: { commit: source, clean: true }, payload: { ...lock.payload },
    file: 'Xiaoji-2.1.0-darwin-arm64-adhoc.dmg', bytes: 426472962, codeHash: 'a'.repeat(40),
    sha256: '6f63ab06be7f13b6df0723425e2de28f43bebdff7c0874a1ba0896002a6771a6',
    lockSha256: 'd9e2db2283ef18bcebc83591042397d7d4e9a1390a3b4dd3cae3618b9d2793d7',
    launch: { status: 'ok', version: '2.1.0', packaged: true, electron: '44.9.3', platform: 'darwin',
      arch: 'arm64', entries: 4016, offline: true } };
  return { lock, r };
};

test('a matching manual Mac receipt describes a public, native, packaged launch', () => {
  const { lock, r } = valid();
  checkMacReceipt(source, 'arm64', lock, r);
  assert.throws(() => checkMacReceipt(source, 'x64', lock, r));
  assert.throws(() => checkMacReceipt(source, 'universal', lock, r));
  assert.throws(() => checkMacReceipt('b'.repeat(40), 'arm64', lock, r));
});

for (const [name, mutate] of Object.entries({
  candidate: ({ lock, r }) => { lock.payload.candidate = r.payload.candidate = true; },
  private: ({ lock }) => { lock.mode = 'test'; },
  dirty: ({ r }) => { r.client.clean = false; },
  mixed: ({ r }) => { r.client.commit = 'b'.repeat(40); },
  emulated: ({ r }) => { r.native = false; },
  notarized: ({ r }) => { r.notarized = true; },
  unsigned: ({ r }) => { r.mode = 'unsigned'; },
  renamed: ({ r }) => { r.file = r.file.replace('-adhoc', ''); },
  altered: ({ r }) => { r.sha256 = '0'.repeat(64); },
  truncated: ({ r }) => { r.bytes--; },
  architecture: ({ r }) => { r.launch.arch = 'x64'; },
  launch: ({ r }) => { r.launch.status = 'error'; },
  unpackaged: ({ r }) => { r.launch.packaged = false; },
  incomplete: ({ r }) => { r.launch.entries--; },
  online: ({ r }) => { r.launch.offline = false; },
})) {
  test('reject Mac receipt mismatch: ' + name, () => {
    const fixture = valid();
    mutate(fixture);
    assert.throws(() => checkMacReceipt(source, 'arm64', fixture.lock, fixture.r));
  });
}

test('untrusted evidence and duplicate file links cannot authorize any copy', async t => {
  const root = await mkdtemp(join(tmpdir(), 'snow-mac-evidence-'));
  t.after(() => rm(root, { recursive: true, force: true }));
  const path = join(root, 'payload-lock.json');
  await writeFile(path, JSON.stringify(valid().lock));
  await assert.rejects(prepareManualMac(source, root, root, root), /evidence checksum/);
  await link(path, join(root, 'duplicate.json'));
  await assert.rejects(prepareManualMac(source, root, root, root), err => !err.message.includes('checksum'));
});
