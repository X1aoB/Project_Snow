"use strict";

const { createHash, createPublicKey, verify } = require("node:crypto");
const { execFile } = require("node:child_process");
const { promisify } = require("node:util");
const fs = require("node:fs/promises");
const path = require("node:path");
const { ORIGIN, receive } = require("./resources.cjs");

// Public pins belong in a separately reviewed release commit and in the
// integrity-protected ASAR. No discovery from the feed or local environment.
const TRUST = Object.freeze({ key: null, windowsSignerSha256: null, macTeam: null });
const verified = new WeakSet();

function check(valid) {
  if (!valid) throw new Error("Desktop update verification failed");
}

function target(platform, arch) {
  check(platform === "win32" && arch === "x64" ||
    platform === "darwin" && ["arm64", "x64"].includes(arch));
  return Object.freeze({ platform, arch, extension: platform === "win32" ? "exe" : "dmg",
    directory: ORIGIN + "/downloads/desktop/" + platform + "/" + arch + "/" });
}

function parts(version) {
  check(typeof version === "string" && /^(?:0|[1-9]\d{0,4})(?:\.(?:0|[1-9]\d{0,4})){2}$/.test(version));
  return version.split(".").map(Number);
}

function compare(a, b) {
  const x = parts(a), y = parts(b);
  return x[0] - y[0] || x[1] - y[1] || x[2] - y[2];
}

function release(item, identity) {
  const { version, bytes, sha256, notes, file } = item;
  parts(version);
  check(Number.isSafeInteger(bytes) && bytes > 0 && bytes <= 1536 * 1024 * 1024 &&
    typeof sha256 === "string" && /^[a-f0-9]{64}$/.test(sha256) &&
    typeof notes === "string" && notes.trim() && notes.length <= 800 &&
    !/[\x00-\x09\x0b-\x1f\u202a-\u202e\u2066-\u2069]/.test(notes) &&
    file === `Xiaoji-${version}-${identity.platform}-${identity.arch}.${identity.extension}`);
  return { version, bytes, sha256, notes, file, url: identity.directory + file };
}

function decode(data) {
  check(typeof data === "string" && data);
  const raw = Buffer.from(data, "base64");
  check(raw.toString("base64") === data);
  return raw;
}

const options = timeout => ({ method:"GET", credentials:"omit", referrerPolicy:"no-referrer",
  cache:"no-store", redirect:"error", signal:AbortSignal.timeout(timeout) });

async function select(transport, identity, key, installed, rollback = false) {
  const publicKey = createPublicKey({ key:decode(key), type:"spki", format:"der" });
  check(publicKey.asymmetricKeyType === "ed25519");
  const response = await transport(identity.directory + "current.json", options(10000));
  const chunks = [];
  await receive(response, 16384, chunk => { chunks.push(chunk); });
  const { data, signature } = JSON.parse(Buffer.concat(chunks));
  const raw = decode(data);
  check(verify(null, raw, publicKey, decode(signature)));
  const feed = JSON.parse(new TextDecoder("utf8", { fatal:true }).decode(raw));
  const now = Math.floor(Date.now() / 1000);
  check(feed.schema === "project-snow-desktop-updates-1" && feed.appId === "com.projectsnow.mvp" &&
    feed.platform === identity.platform && feed.arch === identity.arch &&
    Number.isSafeInteger(feed.issuedAt) && Number.isSafeInteger(feed.expiresAt) &&
    feed.issuedAt <= now + 300 && feed.expiresAt > now && feed.expiresAt > feed.issuedAt &&
    feed.expiresAt - feed.issuedAt <= 90 * 86400);
  const current = release(feed.current, identity);
  const previous = feed.previous && release(feed.previous, identity);
  if (previous) check(compare(previous.version, current.version) < 0);
  const delta = compare(current.version, installed);
  const chosen = rollback ? delta === 0 && previous : delta > 0 && current;
  if (!chosen) return null;
  const item = Object.freeze({ ...chosen, expiresAt:feed.expiresAt });
  verified.add(item);
  return item;
}

async function platformSignature(file) {
  const run = (tool, args, env) => promisify(execFile)(tool, args, {
    timeout:60000, windowsHide:true, maxBuffer:16384, env,
  });
  if (process.platform === "win32" && /^[0-9a-f]{64}$/.test(TRUST.windowsSignerSha256)) {
    const script = [
      "$ErrorActionPreference = 'Stop'",
      "$signature = Get-AuthenticodeSignature -LiteralPath $env:SNOW_VERIFIED_FILE",
      "if ($signature.Status -ne 'Valid') { exit 1 }",
      "$digest = [Security.Cryptography.SHA256]::Create().ComputeHash($signature.SignerCertificate.RawData)",
      "[BitConverter]::ToString($digest).Replace('-', '').ToLowerInvariant()",
    ].join("\n");
    const exe = path.join(process.env.SystemRoot, "System32", "WindowsPowerShell", "v1.0", "powershell.exe");
    const { stdout } = await run(exe, ["-NoProfile", "-NonInteractive", "-Command", script],
      { ...process.env, SNOW_VERIFIED_FILE:file });
    return stdout.trim() === TRUST.windowsSignerSha256;
  }
  if (process.platform === "darwin" && /^[A-Z0-9]{10}$/.test(TRUST.macTeam)) {
    await run("/usr/bin/codesign", ["--verify", "--strict", "-R",
      `anchor apple generic and certificate leaf[subject.OU] = "${TRUST.macTeam}"`, file]);
    await run("/usr/sbin/spctl", ["--assess", "--type", "open", "--context", "context:primary-signature", file]);
    return true;
  }
  return false;
}

async function save(transport, selected, directory, signature = platformSignature, progress = () => {}) {
  check(verified.has(selected) && selected.expiresAt * 1000 > Date.now());
  const destination = path.join(directory, selected.file);
  const scratch = await fs.mkdtemp(path.join(directory, ".xiaoji-"));
  const staging = path.join(scratch, "download.part");
  const candidate = path.join(scratch, selected.file);
  try {
    const hash = createHash("sha256");
    const response = await transport(selected.url, options(10 * 60000));
    const out = await fs.open(staging, "wx", 0o600);
    let bytes = 0;
    try {
      await receive(response, selected.bytes, async chunk => {
        await out.writeFile(chunk);
        hash.update(chunk);
        bytes += chunk.byteLength;
        progress(bytes / selected.bytes);
      });
      await out.sync();
    } finally { await out.close(); }
    check(bytes === selected.bytes && hash.digest("hex") === selected.sha256);
    await fs.rename(staging, candidate);
    check(await signature(candidate) && selected.expiresAt * 1000 > Date.now());
    // Exclusive publication. Never overwrite an earlier installer or run one.
    await fs.link(candidate, destination);
    return destination;
  } finally {
    await fs.unlink(staging).catch(() => {});
    await fs.unlink(candidate).catch(() => {});
    await fs.rmdir(scratch).catch(() => {});
  }
}

module.exports = { target, select, save, TRUST };
