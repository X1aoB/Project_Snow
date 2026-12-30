"use strict";

// Offline cross-check of a retained installer, its native verification receipt
// and the independently pinned resources. Does not execute the installer.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { parseArgs } = require("node:util");
const { lockArgs, readLock, fileDigest } = require("./payload-lock.cjs");
const pkg = require("../package.json");

async function checkArtifact(values) {
  const { artifact, receipt } = values;
  if (!artifact || !receipt) throw new Error("Supply --artifact and --receipt");
  const stats = fs.lstatSync(receipt);
  assert.ok(stats.isFile() && stats.size <= 64 * 1024, "Invalid verification receipt");
  const result = JSON.parse(fs.readFileSync(receipt, "utf8"));
  const { launch } = result;
  assert.ok(launch?.offline === true && launch.packaged === true && launch.status === "ok",
    "Expected a completed native verification receipt");
  const { platform, arch } = launch;
  const release = platform === "darwin" && result.mode === "developer-id";
  const lock = readLock(values, release);
  assert.equal(result.lockSha256, lock.lockSha256);
  assert.deepEqual(result.payload, lock.payload);
  assert.equal(launch.entries, lock.payload.files);
  assert.equal(launch.electron, pkg.devDependencies.electron);
  assert.equal(launch.version, pkg.version);
  const name = path.basename(artifact);
  if (platform === "win32") {
    assert.equal(arch, "x64");
    assert.equal(result.unsigned, true);
    assert.equal(result.installer, name);
    assert.equal(name, "Xiaoji-" + pkg.version + "-win32-x64-unsigned.exe");
  } else {
    assert.ok(platform === "darwin" && ["arm64", "x64"].includes(arch));
    assert.equal(result.native, true);
    assert.equal(result.platform, platform);
    assert.equal(result.arch, arch);
    assert.equal(result.version, pkg.version);
    assert.equal(result.mode, release ? "developer-id" : "adhoc");
    assert.equal(result.notarized, release);
    if (lock.payload.candidate) assert.equal(result.client.commit, lock.payload.source);
    assert.equal(result.file, name);
    assert.equal(name, "Xiaoji-" + pkg.version + "-darwin-" + arch + (release ? "" : "-adhoc") + ".dmg");
  }
  const item = fs.lstatSync(artifact);
  assert.ok(item.isFile() && item.size > 0 && item.size === result.bytes, "Unexpected installer size");
  assert.equal(await fileDigest(artifact), result.sha256, "Installer digest mismatch");
  return { platform, arch, name, bytes: item.size, sha256: result.sha256, ...lock };
}

async function main() {
  const { values } = parseArgs({ options: { ...lockArgs, receipt: { type: "string" }, artifact: { type: "string" } } });
  return checkArtifact(values);
}

if (require.main === module) main().then(result => console.log(JSON.stringify(result))).catch(error => {
  console.error(error.message);
  process.exitCode = 1;
});

module.exports = { checkArtifact };
