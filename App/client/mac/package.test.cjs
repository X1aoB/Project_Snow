"use strict";

const assert = require("node:assert/strict");
const crypto = require("node:crypto");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const test = require("node:test");
const plist = require("plist");
const { Packager, Platform, Arch } = require("electron-builder");
const { target, select, save } = require("../shell/updates.cjs");
const { sha } = require("../shell/manifest.cjs");
const pkg = require("../package.json");
const { ROOT, APP } = require("./payload.cjs");
const { options, mounted, smoke } = require("./package.cjs");
const { releaseIdentity, signOptions, verifySignature, notarize, JIT } = require("./sign.cjs");

const keys = crypto.generateKeyPairSync("ed25519");
const pins = { key: keys.publicKey.export({ type: "spki", format: "der" }).toString("base64"), macTeam: "TEST123456" };
const env = { SNOW_MAC_IDENTITY_SHA1: "A".repeat(40), SNOW_MAC_NOTARY_PROFILE: "synthetic" };
const release = releaseIdentity(true, pins, env);

function temp(t) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "snow-dmg-"));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  return dir;
}

test("locked builder merges only macOS hooks, pinned assets and one explicit target at a time", async t => {
  const stage = temp(t);
  for (const arch of ["arm64", "x64"]) {
    for (const app of [undefined, path.join(stage, APP)]) {
      const settings = options(stage, arch, app);
      assert.equal(settings.publish, "never");
      assert.deepEqual(settings.targets.get(Platform.MAC), new Map([[Arch[arch], [app ? "dmg" : "dir"]]]));
      const packager = new Packager(settings);
      await packager.validateConfig();
      const c = packager.config;
      assert.equal(c.publish, null);
      assert.equal(c.appId, "com.projectsnow.mvp");
      assert.deepEqual(c.files, [{ filter: pkg.build.files }]);
      assert.deepEqual(c.extraResources, pkg.build.extraResources);
      assert.deepEqual(c.electronFuses, pkg.build.electronFuses);
      assert.equal(c.electronDist, pkg.build.electronDist);
      assert.equal(typeof c.afterExtract, "function");
      assert.equal(typeof c.afterPack, "function");
      assert.equal(c.mac.identity, null);
      assert.equal(c.mac.notarize, false);
      assert.equal(c.dmg.writeUpdateInfo, false);
      assert.equal(c.dmg.contents[1].path, "/Applications");
      for (const file of [c.mac.entitlements, c.mac.entitlementsInherit])
        assert.deepEqual(plist.parse(fs.readFileSync(path.join(ROOT, file), "utf8")), JIT);
      assert.equal(c.dmg.artifactName.replace("${version}", pkg.version).replace("${arch}", arch),
        "Xiaoji-" + pkg.version + "-darwin-" + arch + ".dmg");
    }
  }
  assert.equal(pkg.build.afterPack, "./tools/windows-payload.cjs");
});

test("no implicit developer signing, missing release pins and credentials fail closed", () => {
  assert.equal(releaseIdentity(false, pins, env), null);
  assert.throws(() => releaseIdentity(true, {}, env), /release pins/);
  assert.throws(() => releaseIdentity(true, { ...pins, key: pins.key + "!" }, env));
  assert.throws(() => releaseIdentity(true, pins, {}), /IDENTITY/);
  assert.throws(() => releaseIdentity(true, pins, { ...env, SNOW_MAC_NOTARY_PROFILE: "" }), /PROFILE/);
  const local = signOptions(APP, null);
  assert.equal(local.identity, "-");
  assert.equal(local.optionsForFile(APP).timestamp, "none");
  const signed = signOptions(APP, release);
  assert.equal(signed.identity, env.SNOW_MAC_IDENTITY_SHA1);
  assert.equal(signed.strictVerify, true);
  assert.equal(signed.optionsForFile(APP).hardenedRuntime, true);
  assert.equal(signed.optionsForFile(APP + "/Helper").hardenedRuntime, true);
  assert.equal(signed.preEmbedProvisioningProfile, false);
  assert.equal(signed.preAutoEntitlements, false);
  assert.equal(signed.ignore(path.join(APP, "Contents", "Resources", "resident", "resources.bin")), true);
});

test("require Developer ID, fixed team, runtime, timestamp and minimal entitlements before accepting the app", () => {
  const calls = [];
  const codeHash = "b".repeat(40);
  const result = { stdout: plist.build(JIT), stderr: "flags=0x10000(runtime)\nTimestamp=test\nCDHash=" + codeHash };
  const invoke = (tool, args) => {
    assert.equal(tool, "/usr/bin/codesign");
    calls.push(args);
    return result;
  };
  assert.equal(verifySignature(APP, release, invoke), codeHash);
  assert.deepEqual(calls[0], ["--verify", "--deep", "--strict", APP]);
  for (const value of [pins.macTeam, "com.projectsnow.mvp", "1.2.840.113635.100.6.1.13"])
    assert.ok(calls[1][3].includes(value));
  assert.equal(verifySignature("fixture.dmg", release, invoke), codeHash);
  assert.ok(!calls.at(-2)[3].includes("identifier"));
  assert.throws(() => verifySignature(APP, release, () => { throw new Error("wrong signer"); }), /wrong signer/);
  for (const invalid of [{ stdout: plist.build({ ...JIT, "com.apple.security.get-task-allow": true }) },
    { stderr: result.stderr.replace("runtime", "debug") }, { stderr: result.stderr.replace("Timestamp", "Signed Time") }])
    assert.throws(() => verifySignature(APP, release, () => ({ ...result, ...invalid })));
});

test("notarize both containers, staple only on Accepted, require Gatekeeper, never retry unknown results", () => {
  for (const file of [APP, "fixture.dmg"]) {
    const calls = [];
    const invoke = (tool, args) => {
      calls.push([tool, ...args]);
      return { stdout: JSON.stringify({ status: "Accepted" }) };
    };
    notarize(file, release, invoke);
    const image = file.endsWith(".dmg");
    if (!image) assert.deepEqual(calls.shift(), ["/usr/bin/ditto", "-c", "-k", "--keepParent", APP, APP + ".zip"]);
    assert.deepEqual(calls[0].slice(1, 4), ["notarytool", "submit", image ? file : file + ".zip"]);
    assert.deepEqual(calls[1].slice(1), ["stapler", "staple", file]);
    assert.deepEqual(calls[2].slice(1), ["stapler", "validate", file]);
    assert.deepEqual(calls[3].slice(0, 4), ["/usr/sbin/spctl", "--assess", "--type", image ? "open" : "execute"]);
    if (image) assert.ok(calls[3].includes("context:primary-signature"));
  }
  for (const stdout of ["", '{"status":"Invalid"}', '{"status":"In Progress"}']) {
    let attempts = 0;
    assert.throws(() => notarize("fixture.dmg", release, () => { attempts++; return { stdout }; }), /Notarization/);
    assert.equal(attempts, 1);
  }
});

test("image check mounts read-only and detaches on failed inspection, never detaches a failed attach", async t => {
  const stage = temp(t);
  const calls = [];
  const invoke = (tool, args) => { assert.equal(tool, "/usr/bin/hdiutil"); calls.push(args); };
  await assert.rejects(mounted("file.dmg", stage, async () => { throw new Error("bad payload"); }, invoke), /bad payload/);
  assert.deepEqual(calls[0], ["verify", "file.dmg"]);
  assert.deepEqual(calls[1].slice(0, 5), ["attach", "-readonly", "-nobrowse", "-noautoopen", "-mountpoint"]);
  assert.deepEqual(calls[2], ["detach", calls[1][5]]);
  await assert.rejects(mounted("bad.dmg", stage, null, (tool, args) => {
    invoke(tool, args);
    if (args[0] === "attach") throw new Error("not mounted");
  }), /not mounted/);
  assert.equal(calls.length, 5);
});

test("packaged smoke accepts only the offline binary result for the right architecture and pack", () => {
  const plan = { arch: "arm64", payload: { files: 2 } };
  const launch = { version: pkg.version, packaged: true, electron: pkg.devDependencies.electron,
    status: "ok", platform: "darwin", arch: plan.arch, entries: 2, offline: true };
  const invoke = (tool, args, options) => {
    assert.deepEqual(args, ["--verify-offline"]);
    assert.equal(options.env.HOME, "scratch");
    assert.equal(options.env.NODE_OPTIONS, undefined);
    return { stdout: JSON.stringify(launch) };
  };
  assert.deepEqual(smoke("binary", "scratch", plan, invoke), launch);
  launch.offline = false;
  assert.throws(() => smoke("binary", "scratch", plan, invoke));
});

for (const arch of ["arm64", "x64"]) {
  test("signed " + arch + " DMG feed, explicit rollback, no foreign build or unverified download", async t => {
    const dir = temp(t);
    const data = Buffer.from("synthetic disk image");
    const identity = target("darwin", arch);
    const url = "https://snow.xiaob.dev/downloads/desktop/darwin/" + arch + "/";
    const item = version => ({ version, file: "Xiaoji-" + version + "-darwin-" + arch + ".dmg",
      sha256: sha(data), bytes: data.length, notes: "合成测试" });
    const now = Math.floor(Date.now() / 1000);
    const feed = { schema: "project-snow-desktop-updates-1", appId: pkg.build.appId,
      platform: "darwin", arch, issuedAt: now - 10, expiresAt: now + 600,
      current: item("2.1.0"), previous: item("2.0.0") };
    const transport = async (file, options) => {
      assert.equal(options.credentials, "omit");
      assert.equal(options.redirect, "error");
      if (file === url + feed.previous.file) return new Response(data);
      assert.equal(file, url + "current.json");
      const raw = Buffer.from(JSON.stringify(feed));
      return Response.json({ data: raw.toString("base64"),
        signature: crypto.sign(null, raw, keys.privateKey).toString("base64") });
    };
    const read = (installed, rollback = false) => select(transport, identity, pins.key, installed, rollback);
    assert.equal((await read("2.0.0")).url, url + feed.current.file);
    assert.equal(await read("2.1.0"), null);
    assert.equal(await read("2.0.0", true), null);
    const previous = await read("2.1.0", true);
    await assert.rejects(save(transport, previous, dir, async () => false));
    assert.deepEqual(fs.readdirSync(dir), []);
    assert.equal(await save(transport, previous, dir, async file => fs.readFileSync(file).equals(data)),
      path.join(dir, feed.previous.file));
    feed.current.file = feed.current.file.replace(".dmg", "-adhoc.dmg");
    await assert.rejects(read("2.0.0"));
    feed.current = item("2.1.0");
    feed.arch = arch === "arm64" ? "x64" : "arm64";
    await assert.rejects(read("2.0.0"));
  });
}
