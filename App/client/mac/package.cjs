"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { parseArgs } = require("node:util");
const plist = require("plist");
const { Arch, Platform, Packager, build, getArchSuffix } = require("electron-builder");
const pkg = require("../package.json");
const { target } = require("../shell/updates.cjs");
const { lockedPayload } = require("../tools/pack.cjs");
const { lockArgs } = require("../tools/payload-lock.cjs");
const builder = require("./builder.cjs");
const { ROOT, APP, FRAMEWORK, checkMachO, hooks, inspectBundle, digest } = require("./payload.cjs");
const { JIT, releaseIdentity, seal, run, verifySignature, checkTicket } = require("./sign.cjs");

const OUTPUT = path.join(ROOT, "dist");
const DIST = path.join(ROOT, pkg.build.electronDist);
const ELECTRON = path.join(DIST, "Electron.app", "Contents");

function options(stage, arch, prepackaged) {
  const config = structuredClone(builder);
  config.directories = { output: stage };
  config.electronVersion = pkg.devDependencies.electron;
  config.npmRebuild = false;
  config.dmg.title = pkg.build.productName + " " + pkg.version + " " + arch;
  Object.assign(config, hooks(stage, ELECTRON));
  return {
    projectDir: ROOT, publish: "never", prepackaged, config,
    targets: Platform.MAC.createTarget(prepackaged ? "dmg" : "dir", Arch[arch]),
  };
}

function source() {
  const git = (...args) => run("git", args, { cwd: ROOT }).stdout.trim();
  const commit = git("rev-parse", "HEAD");
  assert.match(commit, /^[0-9a-f]{40}$/);
  const clean = !git("--no-optional-locks", "status", "--porcelain", "--untracked-files=normal", "--", ".");
  return { commit, clean };
}

async function preflight(arch, release, values) {
  const { directory } = target("darwin", arch);
  const client = source();
  const lock = lockedPayload(values, { release, commit: client.commit });
  if (release) assert.ok(client.clean, "Release requires a clean client checkout");
  const packager = new Packager(options(OUTPUT, arch));
  await packager.validateConfig();
  const { config } = packager;
  assert.equal(config.appId, "com.projectsnow.mvp");
  assert.equal(config.productName, "小吉终端");
  assert.equal(config.publish, null);
  assert.equal(config.asar, true);
  assert.equal(typeof config.afterPack, "function");
  for (const file of [config.mac.entitlements, config.mac.entitlementsInherit])
    assert.deepEqual(plist.parse(fs.readFileSync(path.join(ROOT, file), "utf8")), JIT);
  if (process.platform === "darwin") {
    assert.equal(fs.readFileSync(path.join(DIST, "version"), "utf8").trim().replace(/^v/, ""), config.electronVersion);
    checkMachO(path.join(ELECTRON, "MacOS", "Electron"), arch);
    checkMachO(path.join(ELECTRON, FRAMEWORK), arch);
    for (const tool of ["codesign", "hdiutil", ...(release ? ["xcrun", "ditto"] : [])])
      fs.accessSync("/usr/bin/" + tool, fs.constants.X_OK);
    if (release) for (const tool of ["notarytool", "stapler"]) run("/usr/bin/xcrun", ["--find", tool]);
  }
  const name = config.dmg.artifactName.replace("${version}", pkg.version).replace("${arch}", arch);
  const file = release ? name : name.replace(".dmg", "-adhoc.dmg");
  return { platform: "darwin", arch, native: process.platform === "darwin", version: pkg.version,
    mode: release ? "developer-id" : "adhoc", file, feed: directory + "current.json", client, ...lock };
}

async function mounted(image, stage, inspect, invoke = run) {
  const volume = fs.mkdtempSync(path.join(stage, "mount-"));
  invoke("/usr/bin/hdiutil", ["verify", image]);
  invoke("/usr/bin/hdiutil", ["attach", "-readonly", "-nobrowse", "-noautoopen", "-mountpoint", volume, image]);
  try {
    return await inspect(volume);
  } finally {
    invoke("/usr/bin/hdiutil", ["detach", volume]);
  }
}

function smoke(binary, scratch, { arch, payload }, invoke = run) {
  const env = { HOME: scratch, CFFIXED_USER_HOME: scratch, TMPDIR: scratch, PATH: "/usr/bin:/bin:/usr/sbin:/sbin" };
  const launch = JSON.parse(invoke(binary, ["--verify-offline"], { env, cwd: scratch, timeout: 60000 }).stdout);
  assert.deepEqual(launch, { status: "ok", version: pkg.version, packaged: true, electron: pkg.devDependencies.electron,
    platform: "darwin", arch, entries: payload.files, offline: true });
  return launch;
}

async function packageMac(plan, release) {
  fs.mkdirSync(OUTPUT, { recursive: true });
  assert.equal(fs.realpathSync(OUTPUT), OUTPUT);
  const destination = path.join(OUTPUT, plan.file);
  const receipt = destination + ".json";
  assert.ok(!fs.existsSync(destination) && !fs.existsSync(receipt), "Preserve the previous DMG and receipt first");
  const stage = fs.mkdtempSync(path.join(OUTPUT, ".mac-" + plan.arch + "-"));
  // Sign after the builder has flipped Electron's fuses, then freeze that exact
  // app into a DMG. No builder pass may re-sign or edit the notarized bundle.
  await build(options(stage, plan.arch));
  const app = path.join(stage, "mac" + getArchSuffix(Arch[plan.arch]), APP);
  await inspectBundle(app, plan.arch, plan.payload);
  const codeHash = await seal(app, release);
  const disk = options(stage, plan.arch, app);
  disk.config.dmg.artifactName = plan.file;
  const image = path.join(stage, plan.file);
  assert.deepEqual(await build(disk), [image]);
  assert.ok(fs.lstatSync(image).isFile());
  const imageHash = await seal(image, release);
  const bytes = fs.statSync(image).size;
  assert.ok(bytes > 0 && bytes <= 1536 * 1024 * 1024);
  const sha256 = await digest(image);
  const launch = await mounted(image, stage, async volume => {
    assert.deepEqual(fs.readdirSync(volume).filter(name => !name.startsWith(".")).sort(), ["Applications", APP]);
    assert.equal(fs.readlinkSync(path.join(volume, "Applications")), "/Applications");
    const copy = path.join(volume, APP);
    assert.equal(verifySignature(copy, release), codeHash);
    if (release) checkTicket(copy);
    const binary = await inspectBundle(copy, plan.arch, plan.payload);
    return smoke(binary, fs.mkdtempSync(path.join(stage, "offline-")), plan);
  });
  assert.equal(await digest(image), sha256);
  assert.deepEqual(source(), plan.client, "Client checkout changed during packaging");
  const result = { ...plan, bytes, sha256, codeHash, imageHash, notarized: Boolean(release), launch };
  // Exclusive publication on the same volume. Keep staging and failed attempts
  // for local review. Never overwrite another build or an earlier rollback file.
  fs.linkSync(image, destination);
  fs.unlinkSync(image);
  fs.writeFileSync(receipt, JSON.stringify(result, null, 2) + "\n", { flag: "wx" });
  return result;
}

async function main() {
  const { values } = parseArgs({ options: {
    ...lockArgs,
    arch: { type: "string", default: process.arch }, preflight: { type: "boolean" }, release: { type: "boolean" },
  } });
  if (!values.preflight && process.platform !== "darwin")
    throw new Error("DMG packaging requires macOS. Use --preflight for portable checks.");
  const plan = await preflight(values.arch, values.release, values);
  const release = releaseIdentity(values.release);
  if (values.preflight) return plan;
  return packageMac(plan, release);
}

if (require.main === module) main().then(result => console.log(JSON.stringify(result))).catch(error => {
  console.error(error.message);
  process.exitCode = 1;
});

module.exports = { options, preflight, mounted, smoke };
