"use strict";

const assert = require("node:assert/strict");
const { spawnSync } = require("node:child_process");
const { createPublicKey } = require("node:crypto");
const path = require("node:path");
const plist = require("plist");
const { signAsync } = require("@electron/osx-sign");
const { TRUST } = require("../shell/updates.cjs");
const { ROOT } = require("./payload.cjs");
const { mac } = require("./builder.cjs");
const pkg = require("../package.json");

const JIT = { "com.apple.security.cs.allow-jit": true };

// The same reviewed public pins must be baked into the protected app.asar.
// A developer machine with a valid certificate must still default to ad hoc.
function releaseIdentity(release, pins = TRUST, env = process.env) {
  if (!release) return null;
  assert.ok(/^[A-Z0-9]{10}$/.test(pins.macTeam) && pins.key, "Missing reviewed macOS release pins");
  const key = createPublicKey({ key: Buffer.from(pins.key, "base64"), type: "spki", format: "der" });
  assert.equal(key.asymmetricKeyType, "ed25519");
  assert.ok(key.export({ type: "spki", format: "der" }).toString("base64") === pins.key);
  const identity = env.SNOW_MAC_IDENTITY_SHA1;
  const profile = env.SNOW_MAC_NOTARY_PROFILE;
  assert.ok(/^[A-F0-9]{40}$/.test(identity), "Set SNOW_MAC_IDENTITY_SHA1 to the local Developer ID certificate fingerprint");
  assert.ok(profile && /^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,99}$/.test(profile), "Set SNOW_MAC_NOTARY_PROFILE to a Keychain profile name");
  return { identity, profile, team: pins.macTeam };
}

// Keep Keychain and signer details out of build logs, including command errors.
function run(tool, args, options = {}) {
  const result = spawnSync(tool, args, { encoding: "utf8", stdio: "pipe", timeout: 180000, ...options });
  if (result.error || result.status !== 0)
    throw new Error(path.basename(tool) + " failed during " + args[0] + " (status " + result.status + ")");
  return result;
}

function signOptions(app, release) {
  return {
    app, type: mac.type, platform: "darwin", version: pkg.devDependencies.electron,
    identity: release?.identity ?? "-", identityValidation: false,
    strictVerify: mac.strictVerify, preAutoEntitlements: false, preEmbedProvisioningProfile: false,
    // Resources are sealed by their enclosing bundle, never signed as binaries.
    ignore: file => file.startsWith(path.join(app, "Contents", "Resources") + path.sep),
    optionsForFile: file => ({
      entitlements: path.join(ROOT, file === app ? mac.entitlements : mac.entitlementsInherit),
      hardenedRuntime: release ? mac.hardenedRuntime : false,
      timestamp: release ? undefined : "none",
    }),
  };
}

function verifySignature(file, release, invoke = run) {
  const image = file.endsWith(".dmg");
  if (image && !release) return;
  const sign = (args) => invoke("/usr/bin/codesign", [...args, file]);
  if (!image) sign(["--verify", "--deep", "--strict"]);
  if (release) {
    const requirement = 'anchor apple generic and certificate 1[field.1.2.840.113635.100.6.2.6] exists' +
      ' and certificate leaf[field.1.2.840.113635.100.6.1.13] exists' +
      ' and certificate leaf[subject.OU] = "' + release.team + '"' +
      (image ? "" : ' and identifier "' + pkg.build.appId + '"');
    sign(["--verify", "--strict", "-R", requirement]);
  }
  const { stderr } = sign(["--display", "--verbose=4"]);
  if (release) {
    assert.ok(/^Timestamp=.+/m.test(stderr), "Secure timestamp missing");
    if (!image) assert.ok(/flags=.*\bruntime\b/.test(stderr), "Hardened Runtime missing");
  } else {
    assert.ok(/^Signature=adhoc$/m.test(stderr), "Expected an ad-hoc signature");
  }
  if (!image) {
    const { stdout } = sign(["--display", "--xml", "--entitlements", "-"]);
    assert.deepEqual(plist.parse(stdout), JIT);
  }
  const hash = /^CDHash=([0-9a-f]{40})$/m.exec(stderr);
  assert.ok(hash, "Missing code directory hash");
  return hash[1];
}

function checkTicket(file, invoke = run) {
  invoke("/usr/bin/xcrun", ["stapler", "validate", file]);
  const type = file.endsWith(".dmg") ? ["open", "--context", "context:primary-signature"] : ["execute"];
  invoke("/usr/sbin/spctl", ["--assess", "--type", ...type, file]);
}

function notarize(file, release, invoke = run) {
  const image = file.endsWith(".dmg");
  const archive = image ? file : file + ".zip";
  if (!image) invoke("/usr/bin/ditto", ["-c", "-k", "--keepParent", file, archive]);
  let status;
  try {
    const result = invoke("/usr/bin/xcrun", ["notarytool", "submit", archive,
      "--keychain-profile", release.profile, "--wait", "--output-format", "json"], { timeout: 1800000 });
    status = JSON.parse(result.stdout).status;
  } catch {
    throw new Error("Notarization result unknown. Reconcile notarytool history before any resubmission.");
  }
  assert.equal(status, "Accepted", "Notarization was not accepted");
  invoke("/usr/bin/xcrun", ["stapler", "staple", file]);
  checkTicket(file, invoke);
}

async function seal(file, release) {
  if (file.endsWith(".dmg")) {
    if (!release) return;
    run("/usr/bin/codesign", ["--sign", release.identity, "--timestamp", file]);
  } else {
    try { await signAsync(signOptions(file, release)); }
    catch { throw new Error("App signing failed. Check signing identity, entitlements and nested code."); }
  }
  const hash = verifySignature(file, release);
  if (release) {
    notarize(file, release);
    assert.equal(verifySignature(file, release), hash);
  }
  return hash;
}

module.exports = { JIT, releaseIdentity, signOptions, verifySignature, checkTicket, notarize, seal, run };
