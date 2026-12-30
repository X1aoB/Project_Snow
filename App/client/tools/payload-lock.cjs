"use strict";

// Build-time only. The expected hash comes from the reviewed input check,
// separately from the lock file and the transferable generated directory.
const fs = require("node:fs");
const { createHash } = require("node:crypto");
const path = require("node:path");
const { isDeepStrictEqual } = require("node:util");
const { BASE, FORMAT, sha } = require("../shell/manifest.cjs");

const lockArgs = { "payload-lock": { type: "string" }, "payload-sha256": { type: "string" } };
const digest = value => typeof value === "string" && /^[a-f0-9]{64}$/.test(value);
const count = (value, max) => Number.isSafeInteger(value) && value > 0 && value <= max;

// Never infer a release classification from a loosely typed flag. Pin the
// candidate metadata, including both UI hashes, as part of the same receipt.
function encode(payload) {
  const { source, entry, files, bytes, sha256, index, candidate } = payload;
  const isolated = Object.hasOwn(payload, "candidate");
  if (typeof source !== "string" || !/^[a-f0-9]{40}$/.test(source) ||
      typeof entry !== "string" || !/^\/app\.[a-f0-9]{16}\.js$/.test(entry) ||
      !count(files, 16000) || !count(bytes, 1024 ** 3) || !digest(sha256) || !digest(index))
    throw new Error("Invalid desktop payload receipt");
  const fields = { source, entry, files, bytes, sha256, index };
  if (isolated) {
    if (candidate?.app_version !== "2.1.0" || candidate.source_commit !== source || candidate.entry !== entry ||
        !count(candidate.asset_count, files) || !digest(candidate.bundle_sha256) || !digest(candidate.ui_assets_sha256))
      throw new Error("Invalid isolated candidate receipt");
    fields.candidate = { app_version: "2.1.0", source_commit: source, entry, asset_count: candidate.asset_count,
      bundle_sha256: candidate.bundle_sha256, ui_assets_sha256: candidate.ui_assets_sha256 };
  }
  if (!isDeepStrictEqual(fields, payload)) throw new Error("Unexpected desktop payload fields");
  return Buffer.from(JSON.stringify({ schema: "project-snow-desktop-payload-1", format: FORMAT, base: BASE,
    mode: isolated ? "isolated-210" : "public", payload: fields }) + "\n");
}

function writeLock(file, payload, inputs) {
  const parent = fs.realpathSync(path.dirname(path.resolve(file)));
  for (const input of inputs) {
    const relative = path.relative(fs.realpathSync(input), parent);
    if (relative !== ".." && !relative.startsWith(".." + path.sep) && !path.isAbsolute(relative))
      throw new Error("Keep the lock outside the pack and its inputs");
  }
  const raw = encode(payload);
  fs.writeFileSync(file, raw, { flag: "wx" });
  return { ...payload, lockSha256: sha(raw) };
}

function readLock(values, release = false) {
  const file = values["payload-lock"], lockSha256 = values["payload-sha256"];
  if (!file || !digest(lockSha256)) throw new Error("Supply --payload-lock and the reviewed --payload-sha256");
  const stats = fs.lstatSync(file);
  if (!stats.isFile() || !count(stats.size, 4096)) throw new Error("Invalid payload lock file");
  const raw = fs.readFileSync(file);
  if (sha(raw) !== lockSha256) throw new Error("Payload lock digest mismatch");
  const { payload } = JSON.parse(raw);
  if (!payload || !raw.equals(encode(payload))) throw new Error("Unexpected payload lock format");
  if (release && payload.candidate) throw new Error("Isolated candidate cannot be released");
  return { lockSha256, payload };
}

async function fileDigest(file) {
  const hash = createHash("sha256");
  for await (const chunk of fs.createReadStream(file)) hash.update(chunk);
  return hash.digest("hex");
}

module.exports = { lockArgs, writeLock, readLock, fileDigest };
