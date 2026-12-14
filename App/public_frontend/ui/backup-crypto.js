// Binary envelope v1. Authenticate the fixed header as well as the original UTF-8 JSON.
// No file-controlled algorithm, iteration count, length or allocation hints.
const MAGIC = new TextEncoder().encode("SNOWBK");
const VERSION = 1, SALT = 16, NONCE = 12, TAG = 16;
const START = MAGIC.length + 1, HEADER = START + SALT + NONCE;
export const MAX_BYTES = 80 * 1024 * 1024;
export const ENVELOPE_BYTES = HEADER + TAG;
export const isSealed = bytes => MAGIC.every((value, i) => bytes[i] === value);

async function keyFor(password, header, usage) {
  if (!globalThis.crypto?.subtle) throw Error("crypto_unavailable");
  const raw = new TextEncoder().encode(password);
  try {
    const material = await crypto.subtle.importKey("raw", raw, "PBKDF2", false, ["deriveKey"]);
    return await crypto.subtle.deriveKey({
      name: "PBKDF2", hash: "SHA-256", iterations: 600000, salt: header.subarray(START, START + SALT),
    }, material, { name: "AES-GCM", length: 256 }, false, [usage]);
  } finally { raw.fill(0); }
}

const params = header => ({
  name: "AES-GCM", iv: header.subarray(HEADER - NONCE), additionalData: header, tagLength: 128,
});

export async function sealBackup(plain, password) {
  if (plain.length > MAX_BYTES) throw Error("backup_too_large");
  if (typeof password !== "string" || [...password.trim()].length < 10) throw Error("backup_password_short");
  const header = new Uint8Array(HEADER);
  header.set(MAGIC);
  header[MAGIC.length] = VERSION;
  crypto.getRandomValues(header.subarray(START));
  const key = await keyFor(password, header, "encrypt");
  const ciphertext = await crypto.subtle.encrypt(params(header), key, plain);
  return new Blob([header, ciphertext], { type: "application/octet-stream" });
}

export async function openBackup(bytes, password) {
  if (bytes.length > MAX_BYTES + ENVELOPE_BYTES) throw Error("backup_too_large");
  if (bytes.length <= ENVELOPE_BYTES || !isSealed(bytes)) throw Error("backup_invalid");
  if (bytes[MAGIC.length] !== VERSION) throw Error("backup_version");
  const header = bytes.subarray(0, HEADER);
  const key = await keyFor(password, header, "decrypt");
  let plain;
  try { plain = new Uint8Array(await crypto.subtle.decrypt(params(header), key, bytes.subarray(HEADER))); }
  catch { throw Error("backup_locked"); }
  try { return new TextDecoder("utf-8", { fatal: true }).decode(plain); }
  finally { plain.fill(0); }
}
