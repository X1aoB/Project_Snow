"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const test = require("node:test");
const asar = require("@electron/asar");
const { Arch, Platform, Packager } = require("electron-builder");
const pkg = require("../package.json");
const { options } = require("../tools/package-win.cjs");
const { checkResources } = require("../tools/windows-payload.cjs");
const { sha } = require("../shell/manifest.cjs");

test("Windows wrapper retains the unsigned x64 NSIS target, identity, fuses and pinned afterPack hook", async () => {
  const input = options({});
  assert.equal(input.publish, "never");
  assert.deepEqual(input.targets.get(Platform.WINDOWS), new Map([[Arch.x64, ["nsis"]]]));
  const packager = new Packager(input);
  await packager.validateConfig();
  const { config } = packager;
  assert.equal(config.appId, "com.projectsnow.mvp");
  assert.equal(config.publish, null);
  assert.equal(config.afterPack, input.config.afterPack);
  assert.equal(typeof config.afterPack, "function");
  assert.deepEqual(config.extraResources, pkg.build.extraResources);
  assert.deepEqual(config.electronFuses, pkg.build.electronFuses);
  assert.equal(config.win.signExecutable, false);
  assert.equal(config.win.requestedExecutionLevel, "asInvoker");
  assert.equal(config.nsis.allowElevation, false);
  assert.equal(config.nsis.packElevateHelper, false);
});

test("Windows staged ASAR index and resident bytes must still match their pre-build digests", async t => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "desktop-win-lock-"));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const source = path.join(root, "source"), output = path.join(root, "resources");
  const index = Buffer.from('{"illustrative":true}'), data = Buffer.from("inert synthetic payload");
  const file = path.join(output, "resident", "resources.bin");
  const expected = { index: sha(index), bytes: data.length, sha256: sha(data) };
  fs.mkdirSync(path.join(source, "generated"), { recursive: true });
  fs.writeFileSync(path.join(source, "generated", "index.json"), index);
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, data);
  await asar.createPackage(source, path.join(output, "app.asar"));
  await checkResources(output, expected);
  await assert.rejects(checkResources(output), /payload lock/);
  await assert.rejects(checkResources(output, { ...expected, index: sha(data) }), /staged index/);
  fs.writeFileSync(file, Buffer.alloc(data.length));
  await assert.rejects(checkResources(output, expected), /archive/);
  fs.truncateSync(file, 1);
  await assert.rejects(checkResources(output, expected), /size/);
});
