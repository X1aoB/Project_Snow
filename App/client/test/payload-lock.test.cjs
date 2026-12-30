"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const os = require("node:os");
const test = require("node:test");
const { sha } = require("../shell/manifest.cjs");
const { writeLock, readLock } = require("../tools/payload-lock.cjs");
const { packIndex, verify, writePack, lockedPayload } = require("../tools/pack.cjs");
const { checkArtifact } = require("../tools/check-payload.cjs");
const pkg = require("../package.json");

const source = "a".repeat(40), other = "b".repeat(40);
const code = Buffer.from("export const demo = true");
const entry = "/app." + sha(code).slice(0, 16) + ".js";
const items = [[entry, code], ["/media/synthetic.webp", Buffer.from("test")]];
const preview = { app_version: "2.1.0", source_commit: source, entry, asset_count: 1,
  bundle_sha256: "b".repeat(64), ui_assets_sha256: "c".repeat(64) };

function fixture(t, candidate) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "desktop-lock-"));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const dir = path.join(root, "generated"), file = path.join(root, "lock.json");
  const payload = writePack(dir, source, entry, items, candidate);
  const expected = packIndex(source, entry, items, candidate);
  const receipt = writeLock(file, verify(dir, expected), [dir]);
  const args = { "payload-lock": file, "payload-sha256": receipt.lockSha256 };
  const lock = { payload, lockSha256: receipt.lockSha256 };
  return { root, dir, file, args, lock };
}

test("explicit input check pins the full desktop receipt and keeps old locks and inputs immutable", t => {
  const { dir, file, args, lock } = fixture(t);
  assert.deepEqual(lockedPayload(args, { dir, release: true, commit: other }), lock);
  assert.equal(sha(fs.readFileSync(file)), lock.lockSha256);
  assert.throws(() => writeLock(file, lock.payload, [dir]), /EEXIST/);
  assert.throws(() => writeLock(path.join(dir, "resident", "hint"), lock.payload, [dir]), /outside/);
  for (const bad of [{}, { ...args, "payload-lock": "" }, { ...args, "payload-sha256": undefined },
    { ...args, "payload-sha256": "0".repeat(64) }]) assert.throws(() => lockedPayload(bad, { dir }));
  fs.appendFileSync(file, " ");
  assert.throws(() => readLock(args), /digest/);
  assert.throws(() => readLock({ ...args, "payload-sha256": sha(fs.readFileSync(file)) }), /format/);
});

test("a different self-consistent pack, a changed candidate or a damaged archive never satisfies the reviewed lock", t => {
  const { args, lock, dir, root } = fixture(t, preview);
  assert.deepEqual(lockedPayload(args, { dir, commit: source }), lock);
  assert.throws(() => lockedPayload(args, { dir, commit: other }), /HEAD/);
  assert.throws(() => lockedPayload(args, { dir, release: true, commit: source }), /cannot be released/);
  for (const [kind, revision, files, candidate] of [
    ["public", source, items, undefined],
    ["stale", other, items, undefined],
    ["alternate", source, items, { ...preview, bundle_sha256: "1".repeat(64) }],
    ["different", source, [items[0], [items[1][0], Buffer.from("swap")]], preview],
  ]) {
    const target = path.join(root, kind);
    const changed = writePack(target, revision, entry, files, candidate);
    assert.deepEqual(verify(target), changed);
    assert.throws(() => lockedPayload(args, { dir: target, commit: source }), /differs/);
  }
  const archive = path.join(dir, "resident", "resources.bin");
  fs.writeFileSync(archive, Buffer.alloc(lock.payload.bytes));
  assert.throws(() => lockedPayload(args, { dir, commit: source }), /validation/);
});

test("changing a declared entry, count, source, size or hash cannot override even a valid index", t => {
  const { dir, root, lock } = fixture(t);
  for (const change of [{ entry: "/app.aaaaaaaaaaaaaaaa.js" }, { files: 3 }, { bytes: 77 },
    { source: other }, { sha256: "e".repeat(64) }, { index: "d".repeat(64) }]) {
    const file = path.join(root, Object.keys(change)[0] + ".json");
    const pin = writeLock(file, { ...lock.payload, ...change }, [dir]);
    assert.throws(() => lockedPayload({ "payload-lock": file, "payload-sha256": pin.lockSha256 }, { dir }), /differ/);
  }
  for (const candidate of [null, {}, { ...preview, source_commit: other }, { ...preview, private: true }])
    assert.throws(() => writeLock(path.join(root, "invalid"), { ...lock.payload, candidate }, [dir]));
  fs.writeFileSync(path.join(dir, "resident", "foreign"), "extra");
  assert.throws(() => lockedPayload({ "payload-lock": path.join(root, "lock.json"),
    "payload-sha256": lock.lockSha256 }, { dir }), /differs/);
});

for (const [platform, arch] of [["win32", "x64"], ["darwin", "arm64"], ["darwin", "x64"]]) {
  test(platform + " " + arch + " retained receipt must match the reviewed lock and the exact artifact", async t => {
    const { root, args, lock } = fixture(t, preview);
    const windows = platform === "win32";
    const name = "Xiaoji-" + pkg.version + (windows ? "-win32-x64-unsigned.exe" : "-darwin-" + arch + "-adhoc.dmg");
    const options = { ...args, artifact: path.join(root, name), receipt: path.join(root, "verification.json") };
    const bytes = Buffer.from("inert QA sample");
    const launch = { offline: true, packaged: true, status: "ok", platform, arch,
      version: pkg.version, entries: lock.payload.files, electron: pkg.devDependencies.electron };
    const result = { ...lock, launch, bytes: bytes.length, sha256: sha(bytes),
      ...(windows ? { unsigned: true, installer: name } : { platform, arch, native: true, version: pkg.version,
        notarized: false, client: { commit: source }, mode: "adhoc", file: name }) };
    fs.writeFileSync(options.artifact, bytes);
    const check = change => {
      fs.writeFileSync(options.receipt, JSON.stringify({ ...result, ...change }));
      return checkArtifact(options);
    };
    assert.equal((await check({})).sha256, sha(bytes));
    for (const change of [{ launch: undefined }, { lockSha256: "9".repeat(64) },
      { payload: { ...lock.payload, source: other } }, { launch: { ...launch, entries: 0 } },
      windows ? { unsigned: false } : { native: false }]) await assert.rejects(check(change));
    if (!windows) await assert.rejects(check({ mode: "developer-id", notarized: true }), /cannot be released/);
    fs.writeFileSync(options.artifact, Buffer.alloc(bytes.length));
    await assert.rejects(check({}), /digest/);
  });
}
