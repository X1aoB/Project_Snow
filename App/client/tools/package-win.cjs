"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { parseArgs } = require("node:util");
const pkg = require("../package.json");
const { lockedPayload } = require("./pack.cjs");
const { lockArgs } = require("./payload-lock.cjs");
const afterPack = require("./windows-payload.cjs");

const ROOT = path.resolve(__dirname, "..");

function options(payload) {
  const { Arch, Platform } = require("electron-builder");
  return {
    projectDir: ROOT, publish: "never", targets: Platform.WINDOWS.createTarget("nsis", Arch.x64),
    config: { afterPack: context => afterPack(context, payload) },
  };
}

async function main() {
  const { values } = parseArgs({ options: { ...lockArgs, preflight: { type: "boolean" } } });
  const lock = lockedPayload(values);
  const installer = "Xiaoji-" + pkg.version + "-win32-x64-unsigned.exe";
  const plan = { platform: "win32", arch: "x64", version: pkg.version, installer, ...lock };
  if (values.preflight) return plan;
  assert.equal(process.platform, "win32", "Use --preflight outside Windows");
  const destination = path.join(ROOT, "dist", installer);
  assert.ok(!fs.existsSync(destination), "Preserve the previous installer first");
  const { build } = require("electron-builder");
  const artifacts = await build(options(lock.payload));
  assert.ok(artifacts.includes(destination) && fs.lstatSync(destination).isFile());
  // The independent verify-win command inspects and boots this exact installer.
  return plan;
}

if (require.main === module) main().then(result => console.log(JSON.stringify(result))).catch(error => {
  console.error(error.message);
  process.exitCode = 1;
});

module.exports = { options };
