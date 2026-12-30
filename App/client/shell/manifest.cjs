"use strict";

const { createHash } = require("node:crypto");
const { extname } = require("node:path");

const BASE = "ba78f4b717f1f3ede1652c13370d3abc8d6cdbc288916be3eaf0d3fdaf995ed5";
const FORMAT = "project-snow-desktop-resident-1";
const MAX_ITEM = 16 * 1024 * 1024;
const TYPE = {
  ".webp": "image/webp", ".png": "image/png", ".svg": "image/svg+xml", ".ico": "image/x-icon",
  ".js": "text/javascript", ".mjs": "text/javascript", ".css": "text/css",
  ".json": "application/json", ".atlas": "text/plain", ".txt": "text/plain",
};
const HASH = /^[a-f0-9]{64}$/;
const ENTRY = /^\/app\.[0-9a-f]{16}\.js$/;
const FINGERPRINT = /^\/(?:(?:ui|privacy|modules(?:\/character-stage)?|shared|assets(?:\/[\w-]+)*|shared\/brand)\/)?[\w-]+\.([0-9a-f]{16})\.(?:m?js|css|png|webp|svg|ico)$/;
const sha = data => createHash("sha256").update(data).digest("hex");

// A manifest is a list of exact resource URLs, never a directory mapping.
// Explicitly exclude documents, APIs, ambiguous path segments and query strings.
function assetType(url, digest) {
  if (typeof url !== "string" || url.length > 400 || url.includes("..") ||
      !/^(?:\/[\w-][\w.-]*)+$/.test(url) || !HASH.test(digest)) return;
  const match = FINGERPRINT.exec(url);
  const type = TYPE[extname(url)];
  if (match) return digest.startsWith(match[1]) ? type : undefined;
  if (!type || !/^\/(?:media|assets|wardrobe|spine-stage)\//.test(url)) return;
  if (/\.(?:m?js|css)$/.test(url) && url !== "/spine-stage/spine-webgl-3.8.95.mjs" &&
      !/^\/spine-stage\/controllers\/[a-f0-9]{64}\.mjs$/.test(url)) return;
  return type;
}

function readIndex(index) {
  const invalid = () => { throw new Error("Invalid desktop resource index"); };
  if (!index || index.format !== FORMAT || index.base !== BASE || !HASH.test(index.sha256) ||
      !/^[0-9a-f]{40}$/.test(index.source) || !ENTRY.test(index.entry) ||
      !index.files || !Object.hasOwn(index.files, index.entry)) invalid();
  let position = 0;
  const entries = new Map();
  for (const [url, item] of Object.entries(index.files)) {
    if (!Array.isArray(item) || item.length !== 3) invalid();
    const [offset, bytes, digest] = item;
    const type = assetType(url, digest);
    if (!type || offset !== position || !Number.isSafeInteger(bytes) || bytes < 1 ||
        bytes > MAX_ITEM || typeof digest !== "string") invalid();
    position += bytes;
    entries.set(url, { offset, bytes, digest, type });
  }
  if (position !== index.bytes || position > 1024 ** 3 || entries.size > 16000) invalid();
  return entries;
}

module.exports = { BASE, FORMAT, MAX_ITEM, assetType, readIndex, sha };
