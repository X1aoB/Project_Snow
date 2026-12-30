"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const os = require("node:os");
const test = require("node:test");
const plist = require("plist");
const asar = require("@electron/asar");
const { SENTINEL } = require("@electron/fuses/dist/constants");
const { writePack } = require("../tools/pack.cjs");
const { sha } = require("../shell/manifest.cjs");
const pkg = require("../package.json");
const { ROOT, APP, FRAMEWORK, hooks, inspectBundle } = require("./payload.cjs");

function put(name, value) {
  fs.mkdirSync(path.dirname(name), { recursive: true });
  fs.writeFileSync(name, value);
}

function work(t) {
  const dir = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), "snow-mac-test-")));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  return dir;
}

test("only the matching staged Electron demo may be removed", async t => {
  const stage = work(t);
  const electron = path.join(stage, "original");
  const { afterExtract } = hooks(stage, electron);
  const context = { electronPlatformName: "darwin", appOutDir: path.join(stage, "mac-arm64") };
  const demo = "Resources/default_app.asar";
  const source = path.join(electron, demo);
  const file = path.join(context.appOutDir, "Electron.app/Contents", demo);
  put(source, "electron");
  put(file, "changed");
  await assert.rejects(afterExtract(context));
  assert.equal(fs.readFileSync(file, "utf8"), "changed");
  put(file, "electron");
  await assert.rejects(afterExtract({ ...context, electronPlatformName: "win32" }));
  await assert.rejects(hooks(work(t), electron).afterExtract(context));
  await afterExtract(context);
  assert.equal(fs.existsSync(file), false);
  assert.equal(fs.readFileSync(source, "utf8"), "electron");
});

async function fixture(t, arch) {
  const stage = work(t);
  const appOutDir = path.join(stage, arch === "x64" ? "mac" : "mac-arm64");
  const app = path.join(appOutDir, APP);
  const contents = path.join(app, "Contents");
  const resources = path.join(contents, "Resources");
  const framework = path.join(contents, FRAMEWORK);
  const header = Buffer.from(arch === "arm64" ? "cffaedfe0c000001" : "cffaedfe07000001", "hex");
  put(path.join(contents, "MacOS", pkg.build.productName), header);
  put(framework, Buffer.concat([header, Buffer.from(SENTINEL), Buffer.from([1, 8]), Buffer.from("01001100")]));
  put(path.join(resources, "icon.icns"), "fixture");
  const root = path.join(stage, "code");
  for (const name of ["main.js", "preload.js", "assets", "shell"])
    fs.cpSync(path.join(ROOT, name), path.join(root, name), { recursive: true });
  put(path.join(root, "package.json"), JSON.stringify({ name: pkg.name, version: pkg.version, main: pkg.main }));
  const code = Buffer.from("export default 42");
  const entry = "/app." + sha(code).slice(0, 16) + ".js";
  const receipt = writePack(path.join(root, "generated"), "a".repeat(40), entry, [[entry, code]]);
  fs.renameSync(path.join(root, "generated/resident"), path.join(resources, "resident"));
  const archive = path.join(resources, "app.asar");
  await asar.createPackage(root, archive);
  const info = path.join(contents, "Info.plist");
  put(info, plist.build({
    NSAppTransportSecurity: { NSAllowsArbitraryLoads: true }, NSCameraUsageDescription: "test",
    NSMicrophoneUsageDescription: "test", CFBundleIdentifier: "com.projectsnow.mvp",
    CFBundleShortVersionString: pkg.version, CFBundleExecutable: "小吉终端", CFBundleIconFile: "icon.icns",
    ElectronAsarIntegrity: { "Resources/app.asar": {
      algorithm: "SHA256", hash: sha(asar.getRawHeader(archive).headerString),
    } },
  }));
  const inspect = () => inspectBundle(app, arch, receipt, root);
  await assert.rejects(inspect(), /NSAppTransportSecurity/);
  await hooks(stage).afterPack({ appOutDir, electronPlatformName: "darwin" });
  return { app, root, receipt, inspect, resources, framework, info };
}

for (const arch of ["x64", "arm64"]) {
  test("real ASAR and fuse readers reject wrong CPU, changed app, resource and fuse on " + arch, async t => {
    const f = await fixture(t, arch);
    assert.equal(await f.inspect(), path.join(f.app, "Contents/MacOS/小吉终端"));
    await assert.rejects(inspectBundle(f.app, arch === "x64" ? "arm64" : "x64", f.receipt, f.root),
      /architecture mismatch/);
    const source = path.join(f.root, "main.js");
    fs.appendFileSync(source, "changed");
    await assert.rejects(f.inspect(), /main.js/);
    fs.copyFileSync(path.join(ROOT, "main.js"), source);
    const archive = path.join(f.resources, "resident/resources.bin");
    const bytes = fs.readFileSync(archive);
    put(archive, Buffer.alloc(bytes.length));
    await assert.rejects(f.inspect());
    put(archive, bytes);
    const wire = fs.readFileSync(f.framework);
    wire[wire.length - 8] = 49;
    put(f.framework, wire);
    await assert.rejects(f.inspect(), /RunAsNode/);
    const info = plist.parse(fs.readFileSync(f.info, "utf8"));
    info.ElectronAsarIntegrity["Resources/app.asar"].hash = "0".repeat(64);
    put(f.info, plist.build(info));
    await assert.rejects(f.inspect(), /SHA256/);
  });
}
