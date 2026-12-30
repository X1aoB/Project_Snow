"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const os = require("node:os");
const test = require("node:test");
const { assetType, sha, readIndex } = require("../shell/manifest.cjs");
const { baseline, packIndex, verify, writePack } = require("../tools/pack.cjs");

const source = "a".repeat(40);
const code = Buffer.from("export const value = 7");
const entry = "/app." + sha(code).slice(0, 16) + ".js";
const art = Buffer.from("synthetic");
const items = [[entry, code], ["/media/2026.12/example.webp", art, sha(art)], [entry, code]];

function work(t) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "snow-pack-"));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  return path.join(root, "out");
}

test("desktop pack preserves immutable input, includes each byte once and rejects damaged output", (t) => {
  const dir = work(t);
  const receipt = writePack(dir, source, entry, items);
  assert.equal(receipt.files, 2);
  assert.equal(receipt.sha256, sha(Buffer.concat([code, art])));
  assert.deepEqual(verify(dir), receipt);
  assert.throws(() => writePack(dir, source, entry, items), /fresh/);
  assert.deepEqual(verify(dir), receipt);
  const archive = path.join(dir, "resident/resources.bin");
  fs.writeFileSync(archive, Buffer.alloc(receipt.bytes));
  assert.throws(() => verify(dir), /validation/);
  fs.truncateSync(archive, 1);
  assert.throws(() => verify(dir), /archive/);
});

test("rejects invalid inputs before publication", (t) => {
  const dir = work(t);
  fs.mkdirSync(dir);
  fs.writeFileSync(path.join(dir, "pack.json"), "{}");
  assert.throws(() => Array.from(baseline(dir)), /pinned/);
  for (const extra of [
    ["/media/file.webp", art, sha(code)], ["/media/2026.12/example.webp", code],
    ["/modules/exec.js", code], ["/app.8888888888888888.js", code],
  ]) {
    const output = work(t);
    assert.throws(() => writePack(output, source, entry, [...items, extra]), /resource/);
    assert.equal(fs.existsSync(output), false);
  }
});

test("candidate verification compares the whole archive and index to independent inputs", (t) => {
  const dir = work(t);
  const candidate = { app_version: "2.1.0", source_commit: source, entry, asset_count: 1,
    bundle_sha256: "b".repeat(64), ui_assets_sha256: "a".repeat(64) };
  const expected = packIndex(source, entry, items, candidate);
  const receipt = writePack(dir, source, entry, items, candidate);
  assert.deepEqual(receipt.candidate, candidate);
  assert.deepEqual(verify(dir, expected), receipt);
  for (const change of [{ source: "c".repeat(40) }, { candidate: undefined },
    { candidate: { ...candidate, bundle_sha256: "d".repeat(64) } }]) {
    assert.throws(() => verify(dir, { ...expected, ...change }), /differs/);
  }
  fs.writeFileSync(path.join(dir, "resident/api.env"), "synthetic");
  assert.throws(() => verify(dir, expected), /differs/);
  const other = work(t);
  const changed = [...items, ["/media/2026.12/other.webp", Buffer.from("extra")]];
  writePack(other, source, entry, changed, candidate);
  assert.equal(verify(other).files, 3);
  assert.throws(() => verify(other, expected), /differs/);
});

test("no ambiguous names, documents, API paths, arbitrary executables or overlapping ranges", (t) => {
  for (const url of ["/", "/index.html", "/public/v2/account.json", "/assets/thing.exe",
    "/media/../file.webp", "/media//file.webp", "/media/%2e/file.webp", "/media/\\other.png",
    "/media/this.js", "/wardrobe/data.html", "/media/p.webp?q", "/media/p.webp#h",
    "/C:/file.webp", "/spine-stage/missing.mjs", "/assets/avatar.webp:stream"]) {
    assert.equal(assetType(url, sha(code)), undefined, url);
  }
  const dir = work(t);
  writePack(dir, source, entry, items);
  const index = JSON.parse(fs.readFileSync(path.join(dir, "index.json")));
  assert.equal(readIndex(index).get(entry).type, "text/javascript");
  for (const change of [{ bytes: 1 }, { source: "0" }, { format: "future" }, { entry: "/unknown.js" }])
    assert.throws(() => readIndex({ ...index, ...change }), /Invalid/);
  index.files[entry][0] = 1;
  assert.throws(() => readIndex(index), /Invalid/);
});
