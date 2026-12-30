"use strict";

const { randomUUID } = require("node:crypto");
const fs = require("node:fs/promises");
const path = require("node:path");
const { readIndex, sha } = require("./manifest.cjs");

const ORIGIN = "https://snow.xiaob.dev";
const MAX_REPAIR = 32 * 1024 * 1024;

// Keep bounded reads even if a server omits Content-Length or compresses bytes.
async function receive(response, limit, write) {
  if (response.status !== 200 || response.redirected || !response.body) throw new Error("Download rejected");
  let total = 0;
  for await (const chunk of response.body) {
    total += chunk.byteLength;
    if (total > limit) throw new Error("Download exceeds budget");
    await write(chunk);
  }
  return total;
}

async function readItem(file, item, repair = false) {
  const handle = await fs.open(file, "r");
  try {
    const data = Buffer.alloc(item.bytes);
    const { bytesRead } = await handle.read(data, 0, item.bytes, repair ? 0 : item.offset);
    if (bytesRead === item.bytes && sha(data) === item.digest) return data;
  } finally { await handle.close(); }
  throw new Error("Corrupt resource");
}

class Resources {
  constructor(index, file, cache, transport) {
    this.entries = readIndex(index);
    this.entry = index.entry;
    this.file = file;
    this.cache = cache;
    this.transport = transport;
    this.inflight = new Map();
    this.stats = { hits: 0, reused: 0, repaired: 0, failed: 0 };
    this.remaining = MAX_REPAIR;
  }

  async get(url) {
    const item = this.entries.get(url);
    if (!item) return null;
    // A burst of portraits can reference the same damaged object concurrently.
    if (!this.inflight.has(url)) {
      this.inflight.set(url, this.load(url, item).finally(() => this.inflight.delete(url)));
    }
    return this.inflight.get(url);
  }

  async load(url, item) {
    try {
      const data = await readItem(this.file, item);
      this.stats.hits++;
      return data;
    } catch { /* Only a file matching this installed item's digest may replace it. */ }
    const target = path.join(this.cache, item.digest);
    try {
      const data = await readItem(target, item, true);
      this.stats.reused++;
      return data;
    } catch { /* The original and repaired copy are missing or damaged. */ }
    try {
      if (this.remaining < item.bytes) throw new Error("Repair budget exceeded");
      this.remaining -= item.bytes;
      const response = await this.transport(ORIGIN + url, {
        method: "GET", credentials: "omit", referrerPolicy: "no-referrer", cache: "no-store",
        redirect: "error", signal: AbortSignal.timeout(12000),
      });
      const chunks = [];
      const size = await receive(response, item.bytes, chunk => { chunks.push(chunk); });
      const data = Buffer.concat(chunks);
      if (size !== item.bytes || sha(data) !== item.digest) throw new Error("Invalid replacement");
      await fs.mkdir(this.cache, { recursive: true });
      const staging = path.join(this.cache, randomUUID() + ".part");
      try {
        await fs.writeFile(staging, data, { flag: "wx", mode: 0o600 });
        await fs.rename(staging, target);
      } finally { await fs.unlink(staging).catch(() => {}); }
      this.stats.repaired++;
      return data;
    } catch {
      this.stats.failed++;
      throw new Error("Could not repair resource");
    }
  }
}

function localPath({ request, resourceType }, entries) {
  if (resourceType === "Document" || request.method !== "GET" ||
      !request.url.startsWith(ORIGIN + "/") ||
      Object.keys(request.headers).some(name => name.toLowerCase() === "range")) return;
  const url = request.url.slice(ORIGIN.length);
  return entries.has(url) ? url : undefined;
}

// Scope the in-process Chromium Fetch interception to *exact* static URLs.
// No debugger server, Network domain or IPC to the renderer. Leave cookies,
// Origins, request bodies, redirects, streaming and TLS to Chromium itself.
async function installResources(contents, resources, onFailure) {
  const hooks = contents.debugger;
  hooks.attach("1.3");
  const paused = async (_, method, params) => {
    if (method !== "Fetch.requestPaused") return;
    const { requestId } = params;
    const url = localPath(params, resources.entries);
    if (!url) return hooks.sendCommand("Fetch.continueRequest", { requestId }).catch(() => {});
    let bytes;
    try {
      bytes = await resources.get(url);
    } catch {
      await hooks.sendCommand("Fetch.failRequest", { requestId, errorReason: "Failed" }).catch(() => {});
      onFailure(url);
      return;
    }
    const type = resources.entries.get(url).type;
    await hooks.sendCommand("Fetch.fulfillRequest", {
      requestId, responseCode: 200, body: bytes.toString("base64"), responseHeaders: [
        { name: "Content-Type", value: type },
        { name: "Cache-Control", value: "private, no-store" },
        { name: "X-Content-Type-Options", value: "nosniff" },
        { name: "Cross-Origin-Resource-Policy", value: "same-origin" },
      ],
    }).catch(() => hooks.sendCommand("Fetch.failRequest", { requestId, errorReason: "Failed" }).catch(() => {}));
  };
  hooks.on("message", paused);
  hooks.once?.("detach", () => hooks.off("message", paused));
  const patterns = Array.from(resources.entries.keys(), url => ({
    urlPattern: ORIGIN + url, requestStage: "Request",
  }));
  try {
    await hooks.sendCommand("Fetch.enable", { patterns });
  } catch (error) {
    if (hooks.isAttached()) hooks.detach();
    throw error;
  }
}

module.exports = { ORIGIN, Resources, installResources, localPath, receive };
