import assert from "node:assert/strict";
import test from "node:test";
import { sealBackup, openBackup, isSealed, MAX_BYTES, ENVELOPE_BYTES } from "../public_frontend/ui/backup-crypto.js";

const json = JSON.stringify({ schema: "project-snow-history-1", fixture: "合成记录 🌊" });
const plain = new TextEncoder().encode(json);
const pass = "  local fixture ⛅  ";
const sealed = async () => new Uint8Array(await (await sealBackup(plain, pass)).arrayBuffer());

test("a new salt and nonce protect each copy, including Unicode and spaces", async () => {
  const a = await sealed(), b = await sealed();
  assert.ok(isSealed(a) && !isSealed(plain));
  assert.equal(a.length, plain.length + ENVELOPE_BYTES);
  assert.notDeepEqual(a.subarray(7, 23), b.subarray(7, 23));
  assert.notDeepEqual(a.subarray(23, 35), b.subarray(23, 35));
  assert.equal(Buffer.from(a).includes(Buffer.from(json)), false);
  assert.equal(await openBackup(a, pass), json);
  await assert.rejects(openBackup(a, pass.trim()), /backup_locked/);
});

test("reject a damaged salt, nonce, message or tag, a truncated copy and unknown versions", async () => {
  const a = await sealed();
  for (const offset of [7, 23, 35, a.length - 1]) {
    const damaged = a.slice();
    damaged[offset] ^= 1;
    await assert.rejects(openBackup(damaged, pass), /backup_locked/);
  }
  await assert.rejects(openBackup(a.slice(0, -1), pass), /backup_locked/);
  a[6]++;
  await assert.rejects(openBackup(a, pass), /backup_version/);
});

test("validate lengths before derivation", async () => {
  await assert.rejects(sealBackup(plain, "    ⛅   "), /backup_password_short/);
  await assert.rejects(openBackup(new Uint8Array(ENVELOPE_BYTES), pass), /backup_invalid/);
  await assert.rejects(sealBackup({ length: MAX_BYTES + 1 }, pass), /backup_too_large/);
  await assert.rejects(openBackup({ length: MAX_BYTES + ENVELOPE_BYTES + 1 }, pass), /backup_too_large/);
});
