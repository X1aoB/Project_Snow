"use strict";

// Inspect the NSIS payload and boot the binary extracted from that exact file.
// Never execute the installer, uninstaller, or the user's installed application.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { execFileSync } = require("node:child_process");
const { parseArgs } = require("node:util");
const asar = require("@electron/asar");
const { getCurrentFuseWire, FuseV1Options } = require("@electron/fuses");
const { lockedPayload } = require("./pack.cjs");
const { lockArgs, fileDigest } = require("./payload-lock.cjs");
const { checkResources } = require("./windows-payload.cjs");
const pkg = require("../package.json");

const ROOT = path.resolve(__dirname, "..");
const OUTPUT = path.resolve(ROOT, "dist");

function checkUnsigned(file, x64) {
  const fd = fs.openSync(file, "r");
  const header = Buffer.alloc(4096);
  try { fs.readSync(fd, header); } finally { fs.closeSync(fd); }
  assert.equal(header.toString("ascii", 0, 2), "MZ");
  const pe = header.readUInt32LE(60);
  assert.equal(header.readUInt32LE(pe), 0x4550);
  if (x64) assert.equal(header.readUInt16LE(pe + 4), 0x8664);
  const optional = pe + 24;
  const kind = header.readUInt16LE(optional);
  assert.ok(kind === 0x20b || kind === 0x10b);
  const directory = optional + (kind === 0x20b ? 112 : 96);
  assert.equal(header.readBigUInt64LE(directory + 4 * 8), 0n, "Expected unsigned PE");
}

async function checkContents(dir, receipt) {
  const resources = path.join(dir, "resources");
  assert.deepEqual(fs.readdirSync(resources).sort(), ["app.asar", "resident"]);
  const archive = path.join(resources, "app.asar");
  const code = ["main.js", "preload.js", "assets/xiaoji-icon.ico", "assets/xiaoji-icon.png", "generated/index.json",
    ...fs.readdirSync(path.join(ROOT, "shell")).filter(name => name.endsWith(".cjs")).map(name => "shell/" + name)];
  const names = asar.listPackage(archive).map(name => name.slice(1).replaceAll("\\", "/"));
  assert.deepEqual(names.sort(), [...code, "assets", "generated", "shell", "package.json"].sort());
  const metadata = JSON.parse(asar.extractFile(archive, "package.json"));
  for (const key of ["name", "version", "main"]) assert.equal(metadata[key], pkg[key]);
  for (const file of code)
    assert.ok(asar.extractFile(archive, file).equals(fs.readFileSync(path.join(ROOT, file))), file);
  await checkResources(resources, receipt);
  const file = path.join(dir, "小吉终端.exe");
  checkUnsigned(file, true);
  const wire = await getCurrentFuseWire(file);
  for (const [name, enabled] of Object.entries(pkg.build.electronFuses)) {
    const key = name[0].toUpperCase() + name.slice(1);
    assert.equal(wire[FuseV1Options[key]], enabled ? 49 : 48, key);
  }
  return file;
}

async function run() {
  assert.equal(process.platform, "win32");
  const { values } = parseArgs({ options: { ...lockArgs, "seven-zip": { type: "string", default: "7z.exe" } } });
  const lock = lockedPayload(values);
  const unpack = (cmd, source, dest, ...files) => execFileSync(values["seven-zip"],
    [cmd, source, "-o" + dest, "-y", ...files], { windowsHide:true, timeout:180000, stdio:"pipe" });
  const installer = path.join(OUTPUT, "Xiaoji-" + pkg.version + "-win32-x64-unsigned.exe");
  checkUnsigned(installer, false);
  const before = await fileDigest(installer);
  const scratch = fs.mkdtempSync(path.join(OUTPUT, "verify-"));
  try {
    const app = path.join(scratch, "payload");
    unpack("e", installer, scratch, "$PLUGINSDIR\\app-64.7z");
    unpack("x", path.join(scratch, "app-64.7z"), app);
    const file = await checkContents(app, lock.payload);
    const launch = JSON.parse(execFileSync(file, ["--verify-offline"], {
      cwd:app, windowsHide:true, timeout:30000, encoding:"utf8", stdio:"pipe",
      env: { ...process.env, APPDATA:scratch, LOCALAPPDATA:scratch, TMP:scratch, TEMP:scratch },
    }).trim());
    assert.equal(launch.status, "ok");
    assert.equal(launch.platform, "win32");
    assert.equal(launch.arch, "x64");
    assert.equal(launch.packaged && launch.offline, true);
    assert.equal(launch.version, pkg.version);
    assert.equal(launch.entries, lock.payload.files);
    assert.equal(launch.electron, pkg.devDependencies.electron);
    assert.equal(before, await fileDigest(installer));
    return { installer:path.basename(installer), bytes:fs.statSync(installer).size, sha256:before,
      unsigned:true, ...lock, launch };
  } finally {
    assert.equal(path.dirname(fs.realpathSync(scratch)), fs.realpathSync(OUTPUT));
    fs.rmSync(scratch, { recursive:true, force:true, maxRetries:5, retryDelay:300 });
  }
}

run().then(result => console.log(JSON.stringify(result))).catch(error => {
  console.error(error.message);
  process.exitCode = 1;
});
