// Combine the checked-in site with the eight independently verified, private Spine files.
// The output is a new, local review directory. Only <output>/site may be mounted.
import { mkdir, readFile, realpath, writeFile } from 'node:fs/promises';
import { basename, dirname, isAbsolute, join, relative, resolve, sep } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { inspect, readPins, prepareMount, sha, sourceFiles, stageFiles,
  stagePins, filmPins, filmFiles, fullFiles, typeFor, viewerFiles } from './preview/inventory.mjs';

const HERE = dirname(fileURLToPath(import.meta.url));
const LICENSE = 'SPINE-RUNTIMES-LICENSE-3.8.95.txt';

function requireValue(value, message) {
  if (!value) throw Error(message);
}
const outside = (base, file) => {
  const rel = relative(base, file);
  return isAbsolute(rel) || rel === '..' || rel.startsWith('..' + sep);
};

export function formatPins(records) {
  return records.map(f => f.sha256 + '  ' + f.path + '\n').join('');
}

export async function sourcePlan() {
  const reviewed = new Map([...await stagePins(), ...await filmPins()]);
  const files = [];
  for (const name of fullFiles) {
    const path = 'site/' + name;
    const record = reviewed.get(name);
    const info = { path, mime: typeFor(name), android9: viewerFiles.includes(name) };
    if (record) {
      files.push({ ...info, bytes: record.bytes, sha256: record.sha256 });
    } else {
      const { data } = await inspect(join(HERE, 'site'), name);
      files.push({ ...info, bytes: data.length, sha256: sha(data) });
    }
  }
  const source = files.filter(x => sourceFiles.includes(x.path.slice(5)));
  return { files, source, full: formatPins(files), base: formatPins(source) };
}

export async function assemble(stageRoot, output, filmRoot) {
  const target = resolve(output);
  const parent = await realpath(dirname(target));
  const dest = join(parent, basename(target));
  requireValue(outside(await realpath(join(HERE, '../..')), dest), 'Use a new directory outside the worktree.');
  const stage = await realpath(stageRoot);
  requireValue(outside(stage, dest), 'Keep the stage build immutable.');
  const { files, full, base } = await sourcePlan();
  const layers = files.filter(x => stageFiles.includes(x.path.slice(5)));
  const primary = await readFile(join(HERE, 'site.sha256'), 'utf8');
  const combined = await readFile(join(HERE, 'full-site.sha256'), 'utf8');
  requireValue(primary === base && combined === full, 'Review the source and full inventories before assembly.');
  requireValue(readPins(full).size === fullFiles.length, 'Incomplete static inventory.');
  requireValue(await readFile(join(stage, 'site.sha256'), 'utf8') === formatPins(layers), 'Unexpected stage inventory.');
  const license = (await inspect(stage, LICENSE)).data;
  const evidence = (await inspect(stage, 'provenance.json')).data;
  requireValue(sha(evidence) === '03bb5a6237f8fec01ba0931b018c5f9edaa8bee3eeff30d4bd797fe12dcb0649',
    'Unexpected stage provenance.');
  const origin = JSON.parse(evidence);
  requireValue(origin.apk === 'ae4f25f1e25ed348d810f0db6390a65f311d2fae99421a0c8b5e3a014b501deb' &&
    origin.product === '79ce36928492ac4694adb3084f15f318026c015a15b598fce09aeed2db6fc3c6' &&
    origin.approvals === '44ff60d3297408c9480545a1db0b3bd3ecdc1020ecd218676677445e5631adfe' &&
    origin.license === sha(license) && origin.license === '6142ee6cc2c03d3a918793e4750ae772bd3755c534d4a35e559e301acf51ec39',
  'Input is not the reviewed stage build.');
  const film = await realpath(filmRoot);
  requireValue(outside(film, dest), 'Keep the film build immutable.');
  const contents = new Map();
  for (const item of files) {
    const name = item.path.slice(5);
    const from = stageFiles.includes(name) ? stage : filmFiles.includes(name) ? film : HERE;
    const { data } = await inspect(from === film ? film : join(from, 'site'), name, item.sha256, item.bytes);
    contents.set(item.path, data);
  }
  const mount = {
    version: '2.1.0', access: 'private', index: '/official/', siteSHA256: sha(full),
    totalBytes: files.reduce((sum, f) => sum + f.bytes, 0), files,
  };
  contents.set('site.sha256', full);
  contents.set('mount.json', JSON.stringify(mount, null, 2) + '\n');
  contents.set('android-stage.sha256', formatPins(files.filter(f => !filmFiles.includes(f.path.slice(5)))));
  contents.set('android9.sha256', formatPins(files.filter(f => f.android9)));
  contents.set(LICENSE, license);
  contents.set('provenance.json', evidence);
  for (const name of ['stage/assets.json', 'film/assets.json', 'preview/inventory.mjs', 'preview/files.mjs',
    'preview/gate.mjs', 'preview/server.mjs', 'preview/双击预览.cmd']) {
    contents.set(name, await readFile(join(HERE, name)));
  }

  // Check everything before writing. A previous review, even an empty directory, is never replaced.
  await mkdir(dest);
  for (const [name, bytes] of contents) {
    const file = join(dest, name);
    await mkdir(dirname(file), { recursive: true });
    await writeFile(file, bytes, { flag: 'wx' });
  }
  const checked = await prepareMount(join(dest, 'site'), true);
  requireValue(checked.hasStage && checked.hasFilm, 'The assembled preview could not verify the stage.');
  return mount;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  try {
    requireValue(process.argv.length === 5, 'Use node App/official/assemble.mjs <verified-stage-build> <new-official-directory> <verified-film-root>.');
    const mount = await assemble(process.argv[2], process.argv[3], process.argv[4]);
    console.log(mount.files.length + ' private files, ' + mount.totalBytes + ' bytes, SHA-256 ' + mount.siteSHA256);
  } catch (e) {
    console.error(e.code || e.message);
    process.exitCode = 1;
  }
}
