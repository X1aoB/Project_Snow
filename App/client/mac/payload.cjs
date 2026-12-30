"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { fileDigest: digest } = require("../tools/payload-lock.cjs");
const plist = require("plist");
const asar = require("@electron/asar");
const { getCurrentFuseWire, FuseV1Options } = require("@electron/fuses");
const { sha } = require("../shell/manifest.cjs");
const pkg = require("../package.json");

const ROOT = path.resolve(__dirname, "..");
const APP = pkg.build.productName + ".app";
const FRAMEWORK = "Frameworks/Electron Framework.framework/Electron Framework";

function checkMachO(file, arch) {
  const header = Buffer.alloc(8);
  const fd = fs.openSync(file, "r");
  try { assert.equal(fs.readSync(fd, header), header.length); }
  finally { fs.closeSync(fd); }
  assert.equal(header.readUInt32LE(0), 0xfeedfacf, "Expected a thin 64-bit Mach-O");
  assert.equal(header.readUInt32LE(4), { arm64: 0x100000c, x64: 0x1000007 }[arch],
    "Electron architecture mismatch");
}

function regular(file) {
  assert.equal(fs.realpathSync(file), file);
  assert.ok(fs.lstatSync(file).isFile());
  return file;
}

function hooks(stage, electron) {
  function contents(context, name) {
    assert.equal(context.electronPlatformName, "darwin");
    const out = fs.realpathSync(context.appOutDir);
    assert.equal(path.dirname(out), fs.realpathSync(stage));
    assert.match(path.basename(out), /^mac(?:-arm64)?$/);
    return path.join(out, name, "Contents");
  }
  return {
    // Remove only the known demo copy BEFORE ElectronAsarIntegrity is computed.
    afterExtract: async context => {
      const demo = "Resources/default_app.asar";
      const file = regular(path.join(contents(context, "Electron.app"), demo));
      assert.ok(fs.readFileSync(file).equals(fs.readFileSync(path.join(electron, demo))));
      fs.unlinkSync(file);
    },
    afterPack: async context => {
      const file = regular(path.join(contents(context, APP), "Info.plist"));
      const info = plist.parse(fs.readFileSync(file, "utf8"));
      // electron-builder enables HTTP/localhost for electron-updater's proxy.
      // This client uses the pinned HTTPS feed and needs no ATS exceptions.
      delete info.NSAppTransportSecurity;
      delete info.NSCameraUsageDescription;
      delete info.NSMicrophoneUsageDescription;
      fs.writeFileSync(file, plist.build(info));
    },
  };
}

async function inspectBundle(app, arch, receipt, root = ROOT) {
  assert.equal(fs.realpathSync(app), app);
  const contents = path.join(app, "Contents");
  const info = plist.parse(fs.readFileSync(regular(path.join(contents, "Info.plist")), "utf8"));
  assert.equal(info.CFBundleIdentifier, pkg.build.appId);
  assert.equal(info.CFBundleShortVersionString, pkg.version);
  assert.equal(info.CFBundleExecutable, pkg.build.productName);
  assert.equal(info.CFBundleIconFile, "icon.icns");
  for (const key of ["NSAppTransportSecurity", "NSCameraUsageDescription", "NSMicrophoneUsageDescription"])
    assert.ok(!Object.hasOwn(info, key), key);
  const binary = regular(path.join(contents, "MacOS", info.CFBundleExecutable));
  checkMachO(binary, arch);
  const framework = fs.realpathSync(path.join(contents, FRAMEWORK));
  assert.ok(framework.startsWith(contents + path.sep));
  checkMachO(framework, arch);

  const resources = path.join(contents, "Resources");
  const archive = regular(path.join(resources, "app.asar"));
  regular(path.join(resources, info.CFBundleIconFile));
  assert.deepEqual(fs.readdirSync(resources).filter(name => /^app$|\.asar(?:\.unpacked)?$/.test(name)), ["app.asar"]);
  assert.deepEqual(info.ElectronAsarIntegrity, {
    "Resources/app.asar": { algorithm: "SHA256", hash: sha(asar.getRawHeader(archive).headerString) },
  });
  const code = ["main.js", "preload.js", "assets/xiaoji-icon.ico", "assets/xiaoji-icon.png", "generated/index.json",
    ...fs.readdirSync(path.join(root, "shell")).filter(name => name.endsWith(".cjs")).map(name => "shell/" + name)];
  const names = asar.listPackage(archive).map(name => name.slice(1).replaceAll("\\", "/"));
  assert.deepEqual(names.sort(), [...code, "assets", "generated", "shell", "package.json"].sort());
  const metadata = JSON.parse(asar.extractFile(archive, "package.json"));
  for (const key of ["name", "main", "version"]) assert.equal(metadata[key], pkg[key]);
  for (const name of code)
    assert.ok(asar.extractFile(archive, name).equals(fs.readFileSync(path.join(root, name))), name);
  assert.equal(sha(asar.extractFile(archive, "generated/index.json")), receipt.index);
  assert.deepEqual(fs.readdirSync(path.join(resources, "resident")), ["resources.bin"]);
  const pack = regular(path.join(resources, "resident", "resources.bin"));
  assert.equal(fs.statSync(pack).size, receipt.bytes);
  assert.equal(await digest(pack), receipt.sha256);

  const wire = await getCurrentFuseWire(app);
  for (const [name, enabled] of Object.entries(pkg.build.electronFuses)) {
    const key = name[0].toUpperCase() + name.slice(1);
    assert.equal(wire[FuseV1Options[key]], enabled ? 49 : 48, key);
  }
  return binary;
}

module.exports = { ROOT, APP, FRAMEWORK, checkMachO, digest, hooks, inspectBundle };
