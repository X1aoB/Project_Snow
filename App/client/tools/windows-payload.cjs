"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const path = require("node:path");
const { sha } = require("../shell/manifest.cjs");
const { fileDigest } = require("./payload-lock.cjs");

// Bind both the staged application and the independently extracted installer
// to the same pre-build lock, even if generated/ changes during the copy.
async function checkResources(output, expected) {
  assert.ok(expected, "Run package:win with a reviewed payload lock");
  const archive = path.join(output, "app.asar");
  const resident = path.join(output, "resident");
  const file = path.join(resident, "resources.bin");
  assert.ok((await fs.lstat(archive)).isFile() && (await fs.lstat(resident)).isDirectory());
  assert.deepEqual(await fs.readdir(resident), ["resources.bin"]);
  const stats = await fs.lstat(file);
  assert.ok(stats.isFile() && stats.size === expected.bytes, "Wrong staged resident size");
  const asar = require("@electron/asar");
  assert.equal(sha(asar.extractFile(archive, "generated/index.json")), expected.index, "Wrong staged index");
  assert.equal(await fileDigest(file), expected.sha256, "Wrong staged resident archive");
}

// When using a pre-extracted Electron distribution, electron-builder leaves
// its sample application behind. Only remove the exact copy in our staging tree.
module.exports = async ({ electronPlatformName, appOutDir }, expected) => {
  if (electronPlatformName !== "win32") return;
  const root = path.resolve(__dirname, "..");
  const output = path.join(root, "dist", "win-unpacked", "resources");
  assert.equal(await fs.realpath(path.join(appOutDir, "resources")), output);
  await checkResources(output, expected);
  const demo = path.join(output, "default_app.asar");
  const original = path.join(root, "node_modules", "electron", "dist", "resources", "default_app.asar");
  assert.ok((await fs.readFile(demo)).equals(await fs.readFile(original)));
  await fs.unlink(demo);
};

module.exports.checkResources = checkResources;
