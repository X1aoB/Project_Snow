"use strict";

// No globbing. The pinned mobile index selects the baseline bytes. The normal
// public release fingerprinter or the explicit isolated preview selects the UI.
const fs = require("node:fs");
const path = require("node:path");
const { createHash } = require("node:crypto");
const { execFileSync } = require("node:child_process");
const { isDeepStrictEqual, parseArgs } = require("node:util");
const { BASE, FORMAT, MAX_ITEM, assetType, readIndex, sha } = require("../shell/manifest.cjs");
const { writeLock, readLock } = require("./payload-lock.cjs");

const ROOT = path.resolve(__dirname, "..");
const OUTPUT = path.join(ROOT, "generated");
const ARCHIVE = path.join("resident", "resources.bin");

function regular(file, maxBytes) {
  const stats = fs.lstatSync(file);
  if (!stats.isFile() || !stats.size || stats.size > maxBytes) throw new Error("Invalid pack input");
  return stats.size;
}

function* baseline(base) {
  const dir = fs.realpathSync(base);
  const file = path.join(dir, "pack.json");
  regular(file, 2 * 1024 * 1024);
  const raw = fs.readFileSync(file);
  if (sha(raw) !== BASE) throw new Error("Expected the pinned 2.0.0 public derivative index");
  for (const [url, digest] of Object.entries(JSON.parse(raw).files)) {
    if (!assetType(url, digest)) throw new Error("Unexpected baseline asset");
    const source = path.join(dir, "resident", url.slice(1));
    if (fs.realpathSync(source) !== source) throw new Error("Unexpected baseline link");
    regular(source, MAX_ITEM);
    yield [url, fs.readFileSync(source), digest];
  }
}

function* combined(base, ui) {
  yield* baseline(base);
  for (const [url, data] of Object.entries(ui.files)) yield [url, Buffer.from(data, "base64")];
}

function verify(dir = OUTPUT, expected, pin) {
  const file = path.join(dir, "index.json");
  regular(file, 6 * 1024 * 1024);
  const raw = fs.readFileSync(file);
  if (expected || pin) {
    if (fs.lstatSync(dir).isSymbolicLink() || fs.lstatSync(path.join(dir, "resident")).isSymbolicLink() ||
        fs.readdirSync(dir).sort().join("/") !== "index.json/resident" ||
        fs.readdirSync(path.join(dir, "resident")).join("/") !== "resources.bin" ||
        (expected && !raw.equals(Buffer.from(JSON.stringify(expected)))) ||
        (pin && sha(raw) !== pin.index)) throw new Error("Pack differs from candidate inputs or payload lock");
  }
  const index = JSON.parse(raw);
  const entries = readIndex(index);
  const archive = path.join(dir, ARCHIVE);
  if (fs.realpathSync(archive) !== path.join(fs.realpathSync(dir), ARCHIVE) ||
      regular(archive, index.bytes) !== index.bytes) throw new Error("Unexpected resource archive");
  const fd = fs.openSync(archive, "r");
  const hash = createHash("sha256");
  try {
    for (const { offset, bytes, digest } of entries.values()) {
      const data = Buffer.alloc(bytes);
      if (fs.readSync(fd, data, 0, bytes, offset) !== bytes || sha(data) !== digest)
        throw new Error("Resource validation failed");
      hash.update(data);
    }
  } finally { fs.closeSync(fd); }
  if (hash.digest("hex") !== index.sha256) throw new Error("Resource archive digest mismatch");
  const receipt = { source: index.source, entry: index.entry, files: entries.size, bytes: index.bytes,
    sha256: index.sha256, index: sha(raw),
    ...(Object.hasOwn(index, "candidate") && { candidate: index.candidate }) };
  if (pin && !isDeepStrictEqual(receipt, pin)) throw new Error("Desktop resources differ from the payload lock");
  return receipt;
}

function lockedPayload(values, { release = false, dir = OUTPUT, commit } = {}) {
  const lock = readLock(values, release);
  if (lock.payload.candidate) {
    const head = commit ?? execFileSync("git", ["rev-parse", "HEAD"], {
      cwd: ROOT, windowsHide: true, encoding: "utf8", timeout: 15000,
    }).trim();
    if (lock.payload.source !== head) throw new Error("Isolated candidate differs from client HEAD");
  }
  verify(dir, undefined, lock.payload);
  return lock;
}

function packIndex(source, entry, items, candidate, append = () => {}) {
  const files = {};
  let bytes = 0;
  const hash = createHash("sha256");
  for (const [url, data, expected] of items) {
    const digest = sha(data);
    if (!assetType(url, digest) || !data.length || data.length > MAX_ITEM ||
        (expected && digest !== expected)) throw new Error("Unexpected or corrupt resource");
    if (Object.hasOwn(files, url)) {
      if (files[url][2] !== digest) throw new Error("Conflicting immutable resources");
      continue;
    }
    files[url] = [bytes, data.length, digest];
    append(data);
    bytes += data.length;
    hash.update(data);
  }
  return { format: FORMAT, base: BASE, source, entry, files, bytes, sha256: hash.digest("hex"), candidate };
}

function writePack(dir, source, entry, items, candidate) {
  if (fs.existsSync(dir)) throw new Error("Use a fresh generated directory, preserve previous packages");
  const scratch = fs.mkdtempSync(path.join(path.dirname(dir), ".pack-"));
  fs.mkdirSync(path.join(scratch, "resident"));
  const fd = fs.openSync(path.join(scratch, ARCHIVE), "wx");
  let index;
  try {
    index = packIndex(source, entry, items, candidate, data => fs.writeFileSync(fd, data));
  } finally { fs.closeSync(fd); }
  fs.writeFileSync(path.join(scratch, "index.json"), JSON.stringify(index), { flag: "wx" });
  const receipt = verify(scratch, index);
  // Windows scanners can keep a newly verified file open briefly. Retry
  // publication only, never replace an output that appeared meanwhile.
  for (let attempt = 0; ; attempt++) {
    try {
      fs.renameSync(scratch, dir);
      break;
    } catch (err) {
      if (process.platform !== "win32" || attempt >= 5 || fs.existsSync(dir) ||
          !["EPERM", "EACCES", "EBUSY"].includes(err.code)) throw err;
      Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 40 * (2 ** attempt));
      if (fs.existsSync(dir)) throw err;
    }
  }
  return receipt;
}

function main() {
  const { values } = parseArgs({ options: {
    verify: { type: "boolean" }, base: { type: "string" }, revision: { type: "string" },
    lock: { type: "string" },
    "candidate-210": { type: "string" },
    python: { type: "string", default: "python" },
  } });
  const preview = values["candidate-210"];
  if (values.lock !== undefined && (!values.verify || !values.lock))
    throw new Error("Use --verify with --lock <new receipt file> and explicit inputs");
  if (values.verify && preview === undefined && values.lock === undefined &&
      values.base === undefined && values.revision === undefined) return verify();
  if (!values.base || !/^[a-f0-9]{40}$/.test(values.revision))
    throw new Error("Pass --base <2.0.0 pack> --revision <reviewed public commit> [--python <executable>]");
  if (preview === "") throw new Error("Supply the isolated candidate directory");
  const ui = JSON.parse(execFileSync(values.python, ["-I", "-B", "-X", "utf8",
    path.join(__dirname, "export_ui.py"), values.revision, ...(preview ? ["--candidate-210", preview] : [])], {
    windowsHide: true, timeout: 150000, maxBuffer: 32 * 1024 * 1024,
  }));
  if (preview && (ui.candidate?.app_version !== "2.1.0" || ui.candidate.source_commit !== values.revision ||
      ui.candidate.entry !== ui.entry || !Object.hasOwn(ui.files, ui.entry) ||
      ui.candidate.asset_count !== Object.keys(ui.files).length)) throw new Error("Invalid candidate UI export");
  const items = combined(values.base, ui);
  if (values.verify) {
    // Only issue a lock after independently reconstructing the complete index
    // from the pinned 2.0.0 baseline and the explicitly selected source.
    const result = verify(OUTPUT, packIndex(values.revision, ui.entry, items, ui.candidate));
    if (values.lock) return writeLock(values.lock, result, [OUTPUT, values.base, ...(preview ? [preview] : [])]);
    return result;
  }
  return writePack(OUTPUT, values.revision, ui.entry, items, ui.candidate);
}

if (require.main === module) console.log(JSON.stringify(main()));
module.exports = { baseline, packIndex, verify, writePack, lockedPayload };
