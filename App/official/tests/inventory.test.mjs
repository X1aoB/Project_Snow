import assert from 'node:assert/strict';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { cp, mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { assemble, formatPins, sourcePlan } from '../assemble.mjs';
import { fullFiles, prepareMount, readPins, sha, sourceFiles, stageFiles, stagePins, filmPins, filmFiles, typeFor,
  viewerFiles } from '../preview/inventory.mjs';

const root = fileURLToPath(new URL('../', import.meta.url));
const gitFile = name => readFile(join(root, name), 'utf8');

async function scratch(t, full = false) {
  const dir = await mkdtemp(join(tmpdir(), 'official-test-'));
  t.after(() => rm(dir, {recursive:true,force:true,maxRetries:3}));
  const site = join(dir, 'site');
  await cp(join(root, 'site'), site, {recursive:true});
  await writeFile(join(dir, 'site.sha256'), await gitFile(full ? 'full-site.sha256' : 'site.sha256'));
  return {dir,site};
}

test('old 15, checked-in 22 and complete 33 paths have exact pins, lengths and MIME', async () => {
  const {base, full, source, files} = await sourcePlan();
  assert.equal(source.length, 22);
  assert.equal(files.length, 33);
  assert.equal(filmFiles.length, 3);
  assert.equal(files.filter(f=>f.android9).length, 15);
  assert.equal(stageFiles.length, 8);
  assert.deepEqual(files.map(f=>f.path.slice(5)), fullFiles);
  assert.equal(base, await gitFile('site.sha256'));
  assert.equal(full, await gitFile('full-site.sha256'));
  assert.equal(formatPins(source), base);
  assert.deepEqual([...readPins(base).keys()], sourceFiles.slice().sort());
  assert.deepEqual([...readPins(full).keys()], fullFiles);
  const stage = new Map([...await stagePins(), ...await filmPins()]);
  for (const file of files) {
    const name = file.path.slice(5);
    assert.match(file.path, /^site\/[a-z0-9._\/-]+$/);
    assert.equal(file.android9, viewerFiles.includes(name));
    assert.ok(file.bytes > 0 && (!file.android9 || file.bytes < 4 * 1024 ** 2));
    assert.match(file.mime, /^(?:video\/mp4|image\/(?:webp|png)|(?:text\/(?:html|javascript|css)|application\/json); charset=utf-8)$/);
    if (stage.has(name)) {
      assert.equal(stage.get(name).bytes, file.bytes);
      assert.equal(stage.get(name).sha256, file.sha256);
    } else {
      const data = await readFile(join(root, file.path));
      assert.equal(sha(data), file.sha256);
      assert.equal(data.length, file.bytes);
    }
  }
});

test('inventories refuse omitted, duplicated, ambiguous, unauthorized and noncanonical paths', async () => {
  const text = await gitFile('full-site.sha256');
  const [first, second, ...rest] = text.split('\n');
  for (const bad of ['\ufeff'+text, text.replaceAll('\n','\r\n'), text.trimEnd(), text+'\n',
    [second, first, ...rest].join('\n'), [second, second, ...rest].join('\n'),
    [first, ...rest].join('\n'), text.replace('site/', 'site/../'), text.replace('site/', 'SITE/'),
    text.replace('site/', '/site/'), text.replace('  site/', '\tsite/'),
    text.replace('media/stage/mia.json','media/stage/mia.json.bak'), text.replace('  site/', '   site/'),
    text.replace('site/index.html', 'site/main.js'), text.slice(1)]) {
    assert.throws(()=>readPins(bad));
  }
});

test('absent or damaged stage serves the approved static site without any private module', async t => {
  const {site} = await scratch(t);
  for (const value of [null,'bad']) {
    if (value) {
      for (const name of stageFiles) {
        await mkdir(dirname(join(site, name)), {recursive:true});
        await writeFile(join(site, name), value);
      }
    }
    const mount = await prepareMount(site, true);
    assert.equal(mount.hasStage,false);
    for (const name of [...stageFiles, 'media/stage/LICENSE.txt','provenance.json','../site.sha256',
      'media/screens/web-face.webp.bak', 'MAIN.JS', 'media//mia.webp']) {
      assert.equal(await mount.open(name), null);
    }
    for(const name of sourceFiles){
      const item=await mount.open(name);
      try {assert.equal(item.type, typeFor(name));} finally {await item.file.close();}
    }
  }
});

test('absent or damaged motion picture cannot be mounted as a full release', async t => {
  const {site} = await scratch(t,true);
  await assert.rejects(prepareMount(site,true), {code:'ENOENT'});
  await mkdir(join(site,'media/film'));
  for(const name of filmFiles)await writeFile(join(site,name),'wrong');
  await assert.rejects(prepareMount(site,true), /Unexpected resource size/);
});

test('a changed source file is rejected both before startup and while a preview runs', async t => {
  const {site} = await scratch(t);
  const mount = await prepareMount(site,true);
  assert.equal(mount.hasStage,false);
  await writeFile(join(site,'main.js'),'different bytes');
  await assert.rejects(mount.open('main.js'));
  await assert.rejects(prepareMount(site,true), /Local resource mismatch/);
});

test('assembly refuses output inside the source tree, inside a stage or with changed review evidence', async t => {
  const {dir} = await scratch(t);
  const stage = join(dir, 'prepared');
  await mkdir(stage);
  await assert.rejects(assemble(stage, join(root,'invalid-output')), /outside the worktree/);
  await assert.rejects(assemble(stage, join(stage,'invalid-output')), /immutable/);
  const layers=(await sourcePlan()).files.filter(f=>stageFiles.includes(f.path.slice(5)));
  await writeFile(join(stage,'site.sha256'),formatPins(layers));
  await writeFile(join(stage,'SPINE-RUNTIMES-LICENSE-3.8.95.txt'),'fixture');
  await writeFile(join(stage,'provenance.json'),'{}');
  await assert.rejects(assemble(stage,join(dir,'output')), /provenance/);
  await assert.rejects(readFile(join(dir,'output','site.sha256')), {code:'ENOENT'});
});
